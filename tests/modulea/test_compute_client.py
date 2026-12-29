"""隔离 HTTP 测试。调用真实建档和队列，拦住联网科学子进程。"""
from importlib.util import module_from_spec, spec_from_file_location
import json
import os
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from tests.modulea import test_plan_creation_http as fixture

spec = spec_from_file_location('module_a_cli', Path(__file__).resolve().parents[2]/'skills/module-a/scripts/module_a.py')
cli = module_from_spec(spec)
spec.loader.exec_module(cli)


class ComputeClient(TestCase):
    def setUp(self):
        server = fixture.PlanCreationHttpTests()
        self.addCleanup(server.doCleanups)
        server.setUp()
        self.app = server.app
        self.folder = self.app.settings.runtime_dir
        self.folder.mkdir(parents=True,exist_ok=True)
        self.addCleanup(patch.stopall)
        patch.object(cli, 'PORT', server.server.server_port).start()
        patch.dict(os.environ, CODEX_THREAD_ID=str(uuid4())).start()
        self.spawn = patch.object(self.app.tasks,'_spawn').start()
        plan = self.folder/'plan.json'
        plan.write_text(json.dumps(server.body))
        preview = self.call('preflight',str(plan))
        self.request = ('create',preview['preflight_id'],preview['input_hash'],'--confirmed')
        self.sid = self.call(*self.request)['study_id']

    @staticmethod
    def call(*args):
        return cli.run(cli.parser().parse_args(args))

    def test_study_scope_and_queue(self):
        self.assertEqual(self.call('list')['items'][0]['study_id'],self.sid)
        self.assertFalse(self.call(*self.request)['created'])
        status = self.call('status',self.sid)
        key = status['expected_input_hash']
        self.assertTrue(status['can_start'])
        with patch.dict(os.environ,CODEX_THREAD_ID=str(uuid4())):
            self.assertEqual(self.call('status',self.sid)['state'],'idle')
            with self.assertRaisesRegex(ValueError,'403'):
                self.call('start',self.sid,key)
        with self.assertRaises(ValueError):
            self.call('start',self.sid,'0'*64)
        self.spawn.assert_not_called()
        job = self.call('start',self.sid,key)['task']
        self.assertEqual(job['study_id'],self.sid)
        self.assertEqual(self.call('wait',self.sid,job['task_id'],'--seconds','0')['task_id'],job['task_id'])
        with self.assertRaises(ValueError):
            self.call('start',self.sid,key)
        self.assertEqual(len(self.app.tasks.list(self.sid)),1)

    def test_compute_token_cannot_write_to_workspace_or_other_scope(self):
        headers = {'X-ModuleA-Scope':cli.identity()}
        headers['X-ModuleA-Token'] = cli.send('GET','/compute/session',headers=headers)['token']
        for path in ['/studies/'+self.sid+':continue','/analysis-plans/creation','/studies/'+self.sid+':trash']:
            with self.assertRaisesRegex(ValueError,'403'):
                cli.send('POST',path,b'{}',headers)
        with self.assertRaisesRegex(ValueError,'404'):
            cli.send('POST','/compute/'+self.sid+'/approve',b'{}',headers)
        headers['X-ModuleA-Scope']='f'*64
        with self.assertRaisesRegex(ValueError,'403'):
            cli.send('POST','/compute/'+self.sid+'/start',b'{}',headers)
        with patch.dict(os.environ,CODEX_THREAD_ID=''):
            with self.assertRaises(ValueError):
                self.call('start',self.sid,'0'*64)
        with self.assertRaises(ValueError):
            self.call('status','../session')
        with self.assertRaises(ValueError):
            cli.submit(self.sid+'/pockets',dict(action='pause'))
        self.spawn.assert_not_called()

    def test_partial_pipeline_downloads(self):
        from modulea.core import automatic_pipeline as pipeline
        from modulea.core.automatic_science import Stages
        workflow = self.app.kernel.workflow()
        info = self.call('status',self.sid)
        submitted = self.call('start', self.sid, info['expected_input_hash'])
        task = submitted['task']['task_id']
        run = self.call('status', self.sid)['run_id']
        # 模拟来源不可用，不访问第三方；工作流归档和两种下载均走原实现。
        with patch.object(Stages, 'run', side_effect=ValueError('合成资料不可用')):
            result = pipeline.execute(workflow,self.sid,run)
        self.assertEqual(result['state'],'partial',result.get('stages',{}).get('A07'))
        self.app.tasks.update(task,state='running')
        self.app.tasks.finish(task,'succeeded')
        self.assertEqual(len(self.call('status',self.sid)['downloads']),2)
        for kind in ('main','brief'):
            with patch.object(cli,'save_document',side_effect=lambda path,raw:raw) as save:
                raw=self.call('report',self.sid,kind,'example.docx','--run',run)
                self.assertTrue(raw.startswith(b'PK'))
                save.assert_called_once()
        with self.assertRaises(ValueError):
            self.call('report',self.sid,'main','example.docx','--run','autorun_'+'0'*32)

    def test_source_and_card(self):
        card = self.call('card',self.sid)
        self.assertEqual(card['card'],cli.send('GET','/studies')['items'][0])
        self.assertEqual(card['inbox'],cli.send('GET','/inbox')['items'])
        f=self.folder/'source.tsv'
        f.write_bytes(b'raw_symbol\tdisease_term\nA\tSynthetic Disease\n')
        meta=dict(author='隔离测试',note='隔离测试来源',database='GeneCards',format='tsv',query='Synthetic Disease',
                  retrieved_at='2026-10-31',version='synthetic',encoding='utf-8-sig',
                  query_quoted='unknown',export_completeness='complete')
        desc=self.folder/'metadata.json'
        desc.write_text(json.dumps(meta))
        with patch.dict(os.environ,CODEX_THREAD_ID=str(uuid4())):
            with self.assertRaisesRegex(ValueError,'403'):
                self.call('source',self.sid,str(desc),str(f))
        self.spawn.assert_not_called()
        task=self.call('source',self.sid,str(desc),str(f))['task']
        self.assertEqual(task['kind'],'plan_system_disease_manual_source')
        self.assertEqual(task['study_id'],self.sid)
