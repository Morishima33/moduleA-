"""全自动工作台的接口、已授权恢复和取消边界。"""
from contextlib import nullcontext
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from modulea.api.errors import ApiError
from modulea.api import automatic_pipeline
from modulea.config import Settings
from modulea.tasks.manager import TaskManager


KIND = 'plan_automatic_pipeline'
SID = 'study_' + '1' * 32
RUN = 'autorun_' + '2' * 32
SHA = '0' * 64


class AutomaticApiTests(unittest.TestCase):
    def setUp(self):
        """临时接口替身不触及真实研究或启动科学进程。"""
        self.app = SimpleNamespace(kernel=Mock(), tasks=Mock())
        self.app.tasks.active_for.return_value = None
        self.app.tasks.latest_automatic.return_value = None
        self.app.kernel.read_workflow.return_value.handoff_read_cache.side_effect = nullcontext
        self.core = Mock()
        self.core.info.return_value = {'supported': True, 'state': 'idle', 'can_start': True, 'downloads': []}
        self.core.start.return_value = {'run_id': RUN}
        self.app.tasks.submit.return_value = ({'task_id': 'task_fixture', 'kind': KIND}, True)
        self.patch = patch('modulea.core.automatic_pipeline', new=self.core, create=True)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def test_read_never_starts_compute(self):
        self.assertTrue(automatic_pipeline.info(self.app, SimpleNamespace(query={}), SID)['can_start'])
        self.core.start.assert_not_called()
        self.app.tasks.submit.assert_not_called()

    def test_only_one_supported_stage_preview_is_accepted(self):
        for stage in ('A03', 'A04', 'A05', 'A06'):
            automatic_pipeline.info(self.app, SimpleNamespace(query={'stage': [stage]}), SID)
            self.core.info.assert_called_with(self.app.kernel.read_workflow.return_value, SID, stage=stage)
        for query in ({'stage': ['A06', 'A06']}, {'stage': ['A07']}, {'stage': ['A03'], 'run_id': ['other']}):
            with self.assertRaises(ApiError):
                automatic_pipeline.info(self.app, SimpleNamespace(query=query), SID)
        self.app.tasks.submit.assert_not_called()

    def test_queued_task_only_receives_persisted_authorization_id(self):
        req = SimpleNamespace(json=lambda: {'expected_input_hash': SHA})
        _, status = automatic_pipeline.start(self.app, req, SID)
        self.assertEqual(status, 202)
        self.app.tasks.submit.assert_called_once_with(SID, KIND, '自动分析', {'run_id': RUN})

    def test_start_rejects_injected_params_and_busy_studies(self):
        with self.assertRaises(ApiError) as error:
            automatic_pipeline.start(self.app, SimpleNamespace(json=lambda: {'expected_input_hash': SHA, 'tools': 'x'}), SID)
        self.assertEqual(error.exception.status, 422)
        self.app.tasks.active_for.return_value = {'task_id': 'other', 'kind': 'continue'}
        with self.assertRaises(ApiError) as error:
            automatic_pipeline.start(self.app, SimpleNamespace(json=lambda: {'expected_input_hash': SHA}), SID)
        self.assertEqual(error.exception.status, 409)
        self.core.start.assert_not_called()

    def test_read_reports_user_cancellation_without_queuing(self):
        self.core.info.return_value['state'] = 'running'
        self.core.info.return_value['run_id'] = RUN
        self.core.info.return_value['pending_input_hash'] = SHA
        self.app.tasks.latest_automatic.return_value = {'state': 'cancelled', 'run_id': RUN}
        self.assertEqual(automatic_pipeline.info(self.app, SimpleNamespace(query={}), SID)['state'], 'paused')
        self.app.tasks.submit.assert_not_called()

    def test_saved_authorization_with_no_queue_row_can_be_submitted_again(self):
        """系统若在登记后、排队前中断，只提供原启动按钮，不由 GET 创建任务。"""
        self.core.info.return_value.update(state='running', run_id=RUN, can_start=False,
                                           expected_input_hash=None, pending_input_hash=SHA)
        value = automatic_pipeline.info(self.app, SimpleNamespace(query={}), SID)
        self.assertEqual(value['state'], 'idle')
        self.assertTrue(value['can_start'])
        self.assertEqual(value['expected_input_hash'], SHA)
        self.assertNotIn('pending_input_hash', value)
        self.core.start.assert_not_called()
        self.app.tasks.submit.assert_not_called()

    def test_download_returns_only_matching_verified_bytes(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / '主报告.docx'
            path.write_bytes(b'abc')
            self.core.report_file.return_value = (path, {'bytes': 3, 'sha256': hashlib.sha256(b'abc').hexdigest()})
            request = SimpleNamespace(query={})
            self.assertEqual(automatic_pipeline.report_file(self.app, request, SID, RUN, '0')[:2], ('verified_download', b'abc'))
            path.write_bytes(b'bad')
            with self.assertRaises(ApiError) as error:
                automatic_pipeline.report_file(self.app, request, SID, RUN, '0')
            self.assertEqual(error.exception.status, 503)


class AutomaticRecoveryTests(unittest.TestCase):
    def setUp(self):
        """以隔离的 SQLite 任务库模拟服务重启，科学 worker 启动器由测试替换。"""
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.manager = TaskManager(Settings(data_root=Path(folder.name) / 'data', runtime_dir=Path(folder.name) / 'runtime'))
        launcher = patch.object(self.manager, '_spawn')
        self.spawn = launcher.start()
        self.addCleanup(launcher.stop)

    def seed(self, task_id, state, *, study=SID, run=RUN, created='2026-01-01T00:00:00+00:00', pid=None):
        """登记原后台行，不向研究包写数据。"""
        with self.manager._connect() as db:
            db.execute('INSERT INTO tasks (task_id,study_id,kind,state,created_at,payload,log_path,pid) VALUES (?,?,?,?,?,?,?,?)',
                       (task_id, study, KIND, state, created, json.dumps({'run_id': run}),
                        str(self.manager.log_dir / (task_id + '.log')), pid))

    def test_joint_trial_interruption_uses_same_queue_and_honours_cancel(self):
        self.seed('task_trial', 'interrupted')
        with self.manager._connect() as db:
            db.execute("UPDATE tasks SET kind='joint_trial' WHERE task_id='task_trial'")
        with patch('modulea.tasks.manager._pid_alive', return_value=False):
            self.manager.resume_interrupted_automation()
            self.assertEqual(self.manager.get('task_trial')['state'], 'queued')
            self.manager.cancel('task_trial')
            self.manager.resume_interrupted_automation()
        self.assertEqual(self.manager.get('task_trial')['state'], 'cancelled')
        self.spawn.assert_called_once()

    def test_requeues_only_latest_interrupted_and_only_once(self):
        self.seed('task_recover', 'interrupted')
        with patch('modulea.tasks.manager._pid_alive', return_value=False):
            self.manager.resume_interrupted_automation()
            self.manager.resume_interrupted_automation()
        self.assertEqual(self.manager.get('task_recover')['state'], 'queued')
        self.assertEqual(self.manager.get('task_recover')['created_at'], '2026-01-01T00:00:00+00:00')
        self.spawn.assert_called_once()

    def test_repeated_interruption_stops_instead_of_respawning_forever(self):
        self.seed('task_repeat', 'interrupted')
        with patch('modulea.tasks.manager._pid_alive', return_value=False), patch('modulea.core.automatic_pipeline.fail') as fail:
            self.manager.resume_interrupted_automation()
            with self.manager._connect() as db:
                db.execute("UPDATE tasks SET state='interrupted' WHERE task_id='task_repeat'")
            self.manager.resume_interrupted_automation()
            self.assertEqual(self.manager.get('task_repeat')['state'], 'failed')
            fail.assert_called_once()
        self.spawn.assert_called_once()

    def test_cancelled_latest_and_live_process_are_not_resumed(self):
        self.seed('task_old', 'interrupted')
        self.seed('task_cancel', 'cancelled', created='2026-01-02T00:00:00+00:00')
        self.seed('task_live', 'running', study='study_live', pid=989)
        with patch('modulea.tasks.manager._pid_alive', side_effect=lambda pid: pid == 989):
            self.manager.resume_interrupted_automation()
        self.assertEqual(self.manager.get('task_cancel')['state'], 'cancelled')
        self.assertEqual(self.manager.get('task_live')['state'], 'running')
        self.spawn.assert_not_called()

    def test_worker_start_failure_remains_retryable_through_current_workbench(self):
        """启动器报错写入失败，研究内的批准态也同步结束。"""
        self.spawn.side_effect = OSError('fixture failure')
        with patch('modulea.core.automatic_pipeline.fail') as fail:
            task, created = self.manager.submit(SID, KIND, '自动分析', {'run_id': RUN})
        self.assertTrue(created)
        self.assertEqual(task['state'], 'failed')
        self.assertEqual(fail.call_args.args[1:3], (SID, RUN))
        self.assertIn('fixture failure', fail.call_args.args[3])

    def test_cancelled_interrupted_authorization_does_not_resume_on_restart(self):
        """明确取消覆盖尚未恢复的中断任务。"""
        self.seed('task_interrupted', 'interrupted')
        with patch('modulea.core.automatic_pipeline.cancel') as cancel:
            task = self.manager.cancel('task_interrupted')
        self.assertEqual(task['state'], 'cancelled')
        self.assertEqual(cancel.call_args.args[1:], (SID, RUN))
        self.manager.resume_interrupted_automation()
        self.spawn.assert_not_called()

    def test_completed_automatic_authorization_cannot_enqueue_twice(self):
        self.seed('task_existing', 'succeeded')
        task, created = self.manager.submit(SID, KIND, '自动分析', {'run_id': RUN})
        self.assertEqual(task['task_id'], 'task_existing')
        self.assertFalse(created)
        self.spawn.assert_not_called()

    def test_surviving_descendant_blocks_restart_even_with_another_old_slot_record(self):
        """多资源位的历史记录中，只要有原任务后代存活，就不能启动第二份计算。"""
        self.seed('task_interrupted', 'interrupted')
        folder = self.manager.settings.runtime_dir / 'compute_slots'
        folder.mkdir()
        for index, alive in enumerate((True, False)):
            (folder / f'slot_{index}.json').write_text(json.dumps(
                {'task_id': 'task_interrupted', 'tree': {'fixture_alive': alive}}), encoding='utf-8')
        with patch('modulea.tasks.process_tree.tree_alive', side_effect=lambda tree: tree['fixture_alive']):
            self.manager.resume_interrupted_automation()
        self.assertEqual(self.manager.get('task_interrupted')['state'], 'interrupted')
        self.spawn.assert_not_called()
