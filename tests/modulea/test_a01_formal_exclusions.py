"""核对正式 A01 排除规则及真实 HTTP 到后台子进程的交接。"""
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile

from contracts import ContractError, fingerprint
from modulea.api.server import create_server
from modulea.config import Settings
from modulea.core import a01_formal_exclusions as exclusions, system_acquisition, system_execution
from modulea.core.kernel import Kernel, full_workflow
from modulea.core.plan_creation import PlanCreation
from tests.modulea import plan_report_fixture, test_plan_creation_http, test_system_acquisition, test_system_acquisition_http
from tests.modulea.test_study_creation import official_fixture


def source_with_unresolved(database, *args, **kwargs):
    """让隔离 TCMSP 原件含 521 条不同的原始待核关系，保留三库真实解析。"""
    source = test_system_acquisition.synthetic_source(database, *args, **kwargs)
    if database != 'TCMSP':
        return source
    with ZipFile(BytesIO(source['data'])) as archive:
        files = {name: archive.read(name) for name in archive.namelist()}
    metadata = json.loads(files['modulea_source.json'])
    metadata['completeness']['测试药']['records'] += 521
    files['modulea_source.json'] = json.dumps(metadata, ensure_ascii=False).encode()
    files['references/tcmsp_snapshot.tsv'] += ''.join(
        f'测试药\tMOL1\tTest MOL1\t40\t0.3\t\tUNRESOLVED{index}\tHomo sapiens (Human)\n'
        for index in range(521)
    ).encode()
    output = BytesIO()
    with ZipFile(output, 'w', ZIP_DEFLATED) as archive:
        for name, raw in files.items():
            archive.writestr(name, raw)
    return dict(source, data=output.getvalue())


class FormalExclusionHttpTests(unittest.TestCase):
    """从真实 API 排队，经独立科学解释器发布，再由 A01/A03 使用的接口回读。"""
    call = test_plan_creation_http.PlanCreationHttpTests.call
    close = test_plan_creation_http.PlanCreationHttpTests.close
    wait_task = test_system_acquisition_http.SystemAcquisitionHttpTests.wait_task

    def test_formal_a01_exclusion_runs_full_worker_and_preserves_original(self):
        temporary = TemporaryDirectory(prefix='a01_formal_exclusions_http_')
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        data = root / 'data'
        self.settings = Settings(data_root=data, runtime_dir=root / 'runtime')
        plan_report_fixture.prepare(data, modern=True, stop_before_normalization=True)
        creation = PlanCreation(Kernel(self.settings))
        with patch('modulea.core.plan_creation.verify_mesh_identity', side_effect=lambda term, mesh_id:
                   official_fixture(term, mesh_id) | {'checked_at': '2026-12-12T00:00:00Z'}):
            preflight = creation.preflight({
                'intake': {'formula': '排除测试方', 'herbs': '测试药', 'disease': '合成病',
                           'mesh_term': 'Synthetic Disease', 'mesh_id': 'D123456',
                           'operator': '隔离 HTTP 测试', 'analysis_purpose': 'formal_research'},
                'specification': {'mode': 'standard'},
            })
            created = creation.create({'request_id': 'plancreate_' + uuid4().hex,
                                       'preflight_id': preflight['preflight_id'],
                                       'expected_input_hash': preflight['input_hash'], 'confirmed': True})
        sid = created['study_id']
        w = full_workflow(data)
        info = system_acquisition.info(w, sid)
        request = {key: info[key] for key in ('expected_a00', 'expected_plan_id', 'expected_input_hash')} | {
            'request_id': 'systemacqreq_' + uuid4().hex, 'author': '隔离 HTTP 测试',
            'note': '从隔离三库原件重建待核记录', 'confirmed': True,
        }
        with patch.object(test_system_acquisition.collection, 'acquire_for_plan', side_effect=source_with_unresolved):
            w.acquire_analysis_plan_system_a01_sources(sid, request)
        manifest = w.load(sid)
        w.bind_analysis_plan_system_a01_sources(sid, {
            'request_id': 'systemsourcebindreq_' + uuid4().hex, 'expected_acquisition_request_id': request['request_id'],
            'expected_record_sha256': manifest[system_acquisition.RECORDS][-1]['sha256'],
            'expected_input_hash': fingerprint(system_acquisition.snapshot(w, manifest)),
            'author': '隔离 HTTP 测试', 'note': '仅绑定隔离三库原件', 'confirmed': True,
        })
        info = system_execution.info(w, sid)
        batch = w.start_analysis_plan_system_batch(sid, {
            **{key: info[key] for key in ('expected_a00', 'expected_plan_id', 'expected_input_hash')},
            'request_id': 'systembatchreq_' + uuid4().hex, 'author': '隔离 HTTP 测试',
            'note': '仅通过正式协议生成隔离 A01', 'confirmed': True,
        })
        original = w.execute_analysis_plan_system_stage(
            sid, {'batch_id': batch['batch_id'], 'stage': 'A01', 'expected_current_run_id': None})
        before = w.load(sid)
        home = w.location(sid)
        decision_folder = home / 'decisions' / 'a01_formal_exclusions'

        self.server, self.app = create_server(self.settings, 0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.close)
        path = f'/studies/{sid}/modules/A01'
        status, pending = self.call('GET', path + '/pending-inputs')
        self.assertEqual(status, 200, pending)
        self.assertTrue(pending['can_exclude'])
        self.assertEqual(len(pending['pending']), 521)
        issue_keys = [row['issue_key'] for row in pending['pending']]
        request = {key: pending[key] for key in ('expected_a01', 'expected_result_sha256')} | {
            'issue_keys': issue_keys, 'note': '仅确认排除隔离样本待核关系', 'confirmed': True,
        }
        self.assertEqual(self.call('POST', path + '/actions/exclude-pending', request | {'issue_keys': issue_keys[:-1]})[0], 422)
        self.assertEqual(self.app.tasks.list(sid), [])
        self.assertFalse(decision_folder.exists())
        self.assertEqual(w.load(sid), before)

        # 发表校验晚失败时，仅清理本次的未登记运行与决定。
        run_folders = set((home / 'runs' / 'A01').iterdir())
        with patch.object(w, '_finish', side_effect=ContractError('隔离测试拒绝发表')):
            with self.assertRaisesRegex(ContractError, '隔离测试拒绝发表'):
                exclusions.publish(w, sid, request)
        self.assertEqual(list(decision_folder.glob('*.json')), [])
        self.assertEqual(set((home / 'runs' / 'A01').iterdir()), run_folders)
        self.assertEqual(w.load(sid), before)

        # 先单独核对 HTTP 队列写入，再启动同一登记任务的真实独立进程。
        with patch.object(self.app.tasks, '_spawn'):
            status, response = self.call('POST', path + '/actions/exclude-pending', request)
        self.assertEqual(status, 202, response)
        self.assertEqual(response['task']['state'], 'queued')
        self.assertEqual(list(decision_folder.glob('*.json')), [])
        self.assertEqual(w.load(sid), before)
        self.assertEqual(self.call('POST', path + '/actions/exclude-pending', request)[0], 409)
        task_id = response['task']['task_id']
        self.app.tasks._spawn(task_id, Path(self.app.tasks._raw(task_id)['log_path']))
        task = self.wait_task(task_id)
        self.assertEqual(task['state'], 'succeeded', self.app.tasks.log(task_id))
        self.assertEqual(self.call('GET', '/tasks/' + task_id)[1]['state'], 'succeeded')

        status, reread = self.call('GET', path + '/pending-inputs')
        self.assertEqual(status, 200, reread)
        self.assertFalse(reread['can_exclude'])
        self.assertEqual(reread['pending'], [])
        self.assertEqual({row['issue_key'] for row in reread['decisions']}, set(issue_keys))
        self.assertTrue(all(row['decision'] == '本批排除' for row in reread['decisions']))
        # A03 的 A01 核验记录组件使用同一待核接口。
        self.assertEqual(len(reread['decisions']), 521)
        after = w.load(sid)
        self.assertEqual(after['reviews'], before['reviews'])
        self.assertEqual(after['runs'][original['run_id']], before['runs'][original['run_id']])
        revised = w.result(after, after['current']['A01'])
        self.assertEqual(revised['tables']['normalized_compound_targets'], original['tables']['normalized_compound_targets'])
        self.assertEqual(self.call('POST', path + '/actions/exclude-pending', request)[0], 409)
        self.assertEqual(len(list(decision_folder.glob('*.json'))), 1)


class FormalExclusionTests(unittest.TestCase):
    def setUp(self):
        self.summary = {
            'analysis_purpose': 'formal_research', '完整性待核项数': 0,
            '未决身份组数': 2, 'handoff_blocked': True, 'candidate_only': True,
        }
        self.tables = {
            'identity_decisions': [
                {'issue_key': 'first', 'decision': '待核验'},
                {'issue_key': 'second', 'decision': '待核验'},
            ],
            'normalized_compound_targets': [{'symbol': 'IL6'}],
        }

    def test_outstanding_items_are_excluded_without_rewriting_normalized_links(self):
        summary, tables, _ = exclusions.apply_decision(
            (self.summary, self.tables, []), ['first', 'second'])
        self.assertFalse(summary['handoff_blocked'])
        self.assertEqual(summary['明确暂不采用身份组数'], 2)
        self.assertEqual(summary['未决身份组数'], 0)
        self.assertEqual(tables['normalized_compound_targets'], self.tables['normalized_compound_targets'])
        self.assertTrue(all(row['decision'] == '本批排除' for row in tables['identity_decisions']))
        self.assertEqual(self.tables['identity_decisions'][0]['decision'], '待核验')

    def test_stale_or_incomplete_scope_does_not_lift_gate(self):
        for keys in ([], ['first'], ['first', 'first'], ['first', 'second', 'third']):
            with self.subTest(keys=keys), self.assertRaises(ContractError):
                exclusions.apply_decision((self.summary, self.tables, []), keys)
        for summary in (self.summary | {'完整性待核项数': 1},
                        self.summary | {'analysis_purpose': 'workflow_test'}):
            with self.assertRaises(ContractError):
                exclusions.apply_decision((summary, self.tables, []), ['first', 'second'])
