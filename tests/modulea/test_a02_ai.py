"""隔离验证当前范围建议、模型响应和失败回退；测试不连接外部模型。"""
from contextlib import nullcontext
from copy import deepcopy
from http.client import HTTPConnection
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from modulea.api import a02_ai as api
from modulea.api.errors import ApiError
from modulea.api.server import create_server
from modulea.config import Settings
from modulea.core import a02_ai as core
from storage import file_record


class _Response(BytesIO):
    """模拟对话服务的非流式 JSON 响应。"""

    status = 200


class A02AdviceTest(unittest.TestCase):
    """使用虚构 A00、A02 和原件验证证据边界、请求与版本绑定。"""

    sid = 'study_' + 'a' * 32
    config = core.Configuration('https://models.example.test/v1/chat/completions', 'fixture', 'project-fixture-key')

    def setUp(self):
        """创建隔离原件与已核 A00、A02 读取适配。"""
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)
        official = {'status': 'verified', 'mesh_year': '2025', 'mesh_id': 'D123456',
                    'preferred_term': 'Fictional disease', 'entry_terms': ['Fictional synonym'],
                    'descriptor_resource': 'https://example.test/D123456',
                    'evidence': dict.fromkeys(('years_sha256', 'descriptor_sha256', 'details_sha256'), 'x')}
        intake = {'mesh_term': official['preferred_term'], 'mesh_id': official['mesh_id'],
                  'mesh_verification': official, 'private_note': 'private original note'}
        source = self.home / 'disease.tsv'
        source.write_text('private original rows', encoding='utf-8')
        source_index = self.home / 'sources.json'
        source_index.write_text(json.dumps({'datasets': [{'database': 'PharmGKB',
            'source_record': file_record(self.home, source, 'raw')}]}), encoding='utf-8')
        self.groups = [
            {'scope_id': 'pending', 'database': 'PharmGKB', 'disease_term': 'Other fictional term', 'disease_id': 'X20', 'scope': 'pending'},
            {'scope_id': 'exact', 'database': 'PharmGKB', 'disease_term': 'Fictional synonym', 'disease_id': 'X21', 'scope': 'pending'},
            {'scope_id': 'saved', 'database': 'PharmGKB', 'disease_term': 'Saved term', 'disease_id': 'X23', 'scope': 'outside'},
        ]
        self.result = {'tables': {'scope_groups': self.groups},
                       'sources': [file_record(self.home, source_index, 'source_manifest')]}
        self.manifest = {'current': {'A00': 'a00', 'A02': 'a02'}}
        self.workflow = SimpleNamespace(
            run=lambda m, rid: {'config': {'version': 'A02.collect.2'}, 'artifact_id': rid},
            latest_review=lambda m, aid: None, load=lambda sid: self.manifest, approved=lambda m, run: True, active=lambda m, run: True,
            _analysis_plan_records=lambda m: [{'expected_a00': 'a00', 'plan_id': 'plan', 'plan': {'mode': 'personalized'}}],
            result=lambda m, run: {'summary': intake} if run == 'a00' else self.result,
            location=lambda sid: self.home, handoff_read_cache=nullcontext,
        )
        self.app = SimpleNamespace(tasks=SimpleNamespace(active_for=lambda sid: None), kernel=SimpleNamespace(read_workflow=lambda: self.workflow))

    def bound(self):
        """读取当前本地证据绑定。"""
        return core.context(self.workflow, self.sid)

    def request(self, **fields):
        """构造只携带当前输入指纹的 API 请求。"""
        payload = {'expected_input_hash': self.bound()['expected_input_hash'], **fields}
        return SimpleNamespace(query={}, json=lambda: payload)

    def test_missing_configuration_or_readiness_never_calls_provider(self):
        ambient = {'ANTHROPIC_AUTH_TOKEN': 'ambient-fixture-key', 'OPENAI_API_KEY': 'ambient-fixture-key'}
        self.assertIsNone(core.configuration(ambient))
        env = {'MODULEA_A02_AI_API_URL': self.config.url, 'MODULEA_A02_AI_MODEL': self.config.model,
               'MODULEA_A02_AI_API_KEY': self.config.key}
        self.assertEqual(core.configuration(env), self.config)
        self.assertIsNone(core.configuration({**env, 'MODULEA_A02_AI_API_URL': 'http://models.example.test/v1/chat/completions'}))
        with patch.object(core, 'configuration', return_value=None), patch.object(core, 'request_suggestions') as send:
            self.assertEqual(api.info(self.app, SimpleNamespace(query={}), self.sid)['state'], 'not_configured')
            self.assertEqual(api.suggest(self.app, self.request(), self.sid)['state'], 'not_configured')
            send.assert_not_called()
        with patch.object(core, 'configuration', return_value=self.config), patch.object(core, 'request_suggestions') as send:
            value = api.info(self.app, SimpleNamespace(query={}), self.sid)
            self.assertEqual((value['state'], value['pending_count'], value['submitted_count']), ('ready', 1, 1))
            send.assert_not_called()

    def test_only_deferred_rows_are_sent_and_original_rows_unchanged(self):
        row, exact, saved = self.groups
        self.result['tables']['scope_system_decisions'] = [
            dict(row, raw_scope='pending', effective_scope='pending', action='deferred', authority_kind='system_validation'),
            dict(exact, raw_scope='pending', effective_scope='direct', action='include', authority_kind='system_validation'),
            dict(saved, raw_scope='outside', effective_scope='outside', action='saved_exclusion', authority_kind='system_validation'),
        ]
        original = deepcopy(self.result)
        bound = self.bound()
        self.assertEqual((bound['pending_count'], bound['rule_verified_count']), (1, 1))

        def provider(request, *, timeout):
            self.assertEqual(timeout, 10)
            self.assertEqual(request.get_header('Authorization'), 'Bearer project-fixture-key')
            outgoing = json.loads(json.loads(request.data)['messages'][1]['content'])
            self.assertEqual(outgoing, {'identity': {'mesh_id': 'D123456', 'preferred_term': 'Fictional disease',
                                                    'entry_terms': ['Fictional synonym']},
                                        'rows': [{'id': 1, 'database': 'PharmGKB', 'disease_term': 'Other fictional term', 'disease_id': 'X20'}]})
            advice = {'suggestions': [{'id': 1, 'suggestion': 'outside', 'reason_zh': '名称可能超出范围'}]}
            return _Response(json.dumps({'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps(advice)}}]}).encode())

        suggestions = core.request_suggestions(self.config, bound, opener=provider)
        self.assertEqual(suggestions[0]['suggestion'], 'outside')
        self.assertEqual(suggestions[0]['scope_id'], 'pending')
        self.assertEqual(suggestions[0]['source_url'], f'/api/v1/studies/{self.sid}/modules/A02/sources/PharmGKB/file')
        with patch.object(core, 'configuration', return_value=self.config), patch.object(core, 'request_suggestions', return_value=suggestions):
            response = api.suggest(self.app, self.request(), self.sid)
        self.assertEqual((response['state'], response['suggestions']), ('suggested', suggestions))
        self.assertEqual(self.result, original)

    def test_request_uses_bounded_rows_and_retains_full_pending_count(self):
        original = self.groups[0]
        self.groups[:] = [dict(original, scope_id='long', disease_term='x' * 301)] + [
            dict(original, scope_id=f'fixture{index}') for index in range(core.MAX_ROWS + 2)]
        bound = self.bound()
        self.assertEqual(bound['pending_count'], core.MAX_ROWS + 3)
        self.assertEqual(len(bound['rows']), core.MAX_ROWS)
        self.assertEqual(bound['rows'][0]['scope_id'], 'fixture0')

    def test_direct_connection_and_safe_failure_codes(self):
        from urllib.error import URLError
        for failure, code in [(TimeoutError('private'), 'timeout'), (URLError('private'), 'network')]:
            with patch.object(core, 'configuration', return_value=self.config), patch.object(core, 'build_opener') as factory:
                factory.return_value.open.side_effect = failure
                response = api.suggest(self.app, self.request(), self.sid)
                self.assertEqual(factory.call_args.args[0].proxies, {})
                self.assertEqual(response['reason_code'], code)
                self.assertNotIn('private', str(response))
                self.assertEqual(response['suggestions'], [])

    def test_provider_failure_and_invented_or_duplicate_ids_fall_back(self):
        bound = self.bound()
        invalid = [{'id': 2, 'suggestion': 'outside', 'reason_zh': '虚构条目'},
                   {'id': 1, 'suggestion': 'force', 'reason_zh': '虚构分类'}]
        payloads = [[row] for row in invalid]
        valid = {'id': 1, 'suggestion': 'pending', 'reason_zh': '证据不足'}
        payloads.append([valid, valid])
        for rows in payloads:
            with self.subTest(rows=rows):
                data = {'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps({'suggestions': rows})}}]}
                opener = Mock(return_value=_Response(json.dumps(data).encode()))
                self.assertEqual(core.request_suggestions(self.config, bound, opener=opener), [])
        opener = Mock(side_effect=TimeoutError('private diagnostic'))
        self.assertEqual(core.request_suggestions(self.config, bound, opener=opener), [])
        with patch.object(core, 'configuration', return_value=self.config), patch.object(core, 'request_suggestions', return_value=[]):
            response = api.suggest(self.app, self.request(), self.sid)
            self.assertEqual((response['state'], response['suggestions']), ('fallback', []))

    def test_stale_or_extra_payload_is_rejected_before_outbound_request(self):
        with patch.object(core, 'configuration', return_value=self.config), patch.object(core, 'request_suggestions') as send:
            with self.assertRaises(ApiError) as error:
                api.suggest(self.app, self.request(expected_input_hash='0' * 64), self.sid)
            self.assertEqual(error.exception.status, 409)
            with self.assertRaises(ApiError) as error:
                api.suggest(self.app, self.request(url='https://other.example.test'), self.sid)
            self.assertEqual(error.exception.status, 422)
            send.assert_not_called()

    def test_scope_changes_while_provider_is_running_discard_response(self):
        def remote(*_args):
            self.groups[0]['scope'] = 'outside'
            return [{'scope_id': 'pending'}]

        with patch.object(core, 'configuration', return_value=self.config), patch.object(core, 'request_suggestions', side_effect=remote):
            with self.assertRaises(ApiError) as error:
                api.suggest(self.app, self.request(), self.sid)
            self.assertEqual(error.exception.status, 409)

    def test_http_get_and_unsigned_post_do_not_call_provider(self):
        server, app = create_server(Settings(data_root=self.home, runtime_dir=self.home / 'runtime'), 0)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        path = f'/api/v1/studies/{self.sid}/analysis-plan/a02-scope-advice'

        def call(method, body=None, token=None):
            headers = {'Content-Type': 'application/json'}
            if token:
                headers['X-ModuleA-Token'] = token
            connection = HTTPConnection('127.0.0.1', server.server_port, timeout=15)
            try:
                connection.request(method, path, body, headers)
                response = connection.getresponse()
                return response.status, json.loads(response.read())
            finally:
                connection.close()

        with patch.object(app.kernel, 'read_workflow', return_value=self.workflow), patch.object(core, 'configuration', return_value=self.config), patch.object(core, 'request_suggestions', return_value=[]) as send:
            code, ready = call('GET')
            self.assertEqual((code, ready['state']), (200, 'ready'))
            body = json.dumps({'expected_input_hash': ready['expected_input_hash']})
            self.assertEqual(call('POST', body)[0], 403)
            send.assert_not_called()
            code, fallback = call('POST', body, app.token)
            self.assertEqual((code, fallback['state']), (200, 'fallback'))
            send.assert_called_once()
            self.assertEqual(app.tasks.list(self.sid), [])
