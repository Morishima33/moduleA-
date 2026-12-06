"""自动流程的独立分支、缺项和原证据复用回归。"""
import unittest
import ssl
from threading import Barrier
from urllib.error import URLError
from unittest.mock import Mock, patch

from modulea.core import automatic_pipeline as automatic


class AutomationTests(unittest.TestCase):
    def test_rcsb_native_probe_keeps_tls_verification_enabled(self):
        from modulea.core.automatic_science import _prime_rcsb_trust

        with (patch('sys.platform', 'win32'), patch.dict('os.environ', {'SystemRoot': 'C:/Windows'}),
              patch('pathlib.Path.is_file', return_value=True),
              patch('urllib.request.urlopen', side_effect=[
                  URLError(ssl.SSLCertVerificationError(1, 'issuer certificate')), URLError('ordinary failure')]),
              patch('subprocess.run') as native):
            _prime_rcsb_trust(Mock())
        native.assert_called_once()
        command = native.call_args.args[0]
        self.assertIn('--head', command)
        self.assertIn('=https', command)
        self.assertNotIn('--insecure', command)
        self.assertEqual(command[-1], 'https://search.rcsb.org/rcsbsearch/v2/query')

    def test_two_ready_stages_run_in_parallel(self):
        gate = Barrier(2)
        rows = []

        def execute(stage):
            gate.wait(timeout=1)
            return {'stage': stage, 'state': 'complete', 'reason_zh': '完成'}

        automatic.run_graph({'A01': (), 'A02': ()}, execute, rows.append)
        self.assertEqual({row['state'] for row in rows}, {'complete'})

    def test_scoring_preview_limits_rows_and_keeps_zero_and_na(self):
        result = {'tables': {'plan_scoring_pairs': [
            {'compound_id': 'C', 'target_id': 'R', 'state': 'completed', 'score': 0},
            {'compound_id': 'C', 'target_id': 'R', 'state': 'NA', 'score': None, 'reason_zh': '缺少结构'},
        ] * 12}}
        workflow = Mock()
        workflow.run.return_value = {'inputs': {'system_input_ref': {'path': 'input'}}}
        workflow.result.return_value = result
        manifest = {'current': {'A06': 'score', 'A06_PREP': 'prep'}, 'study_id': 'isolated'}
        state = {'stages': {'A06_QUALIFY': {'run_id': 'prep'}}}
        scope = {'payload': {'compounds': [{'compound_id': 'C', 'name': '成分'}],
                             'receptors': [{'target_id': 'R', 'symbol': '受体'}]}}
        with patch.object(automatic, 'verified_file'), patch.object(automatic, 'read_json', return_value=scope):
            value = automatic._score_preview(workflow, manifest, state, {'run_id': 'score'})
        self.assertEqual(value['preview']['total'], 24)
        self.assertEqual(len(value['preview']['rows']), 20)
        self.assertEqual(value['preview']['rows'][0]['score'], 0)
        self.assertIsNone(value['preview']['rows'][1]['score'])
        self.assertEqual(value['preview']['rows'][1]['reason_zh'], '缺少结构')

    def test_independent_branch_advances_while_other_branch_fails(self):
        def execute(stage):
            if stage == 'A05':
                raise ValueError('富集工具缺失')
            return {'stage': stage, 'state': 'complete', 'reason_zh': '验证通过'}

        seen = {}
        automatic.run_graph({'A04': (), 'A05': (), 'A06': ('A04',), 'A07': ('A05',)},
                            execute, lambda row: seen.update({row['stage']: row}))
        self.assertEqual(seen['A06']['state'], 'complete')
        self.assertEqual(seen['A05']['state'], 'failed')
        self.assertIn('富集工具缺失', seen['A05']['reason_zh'])
        self.assertEqual(seen['A07']['state'], 'blocked')

    def test_result_preview_is_bounded_and_only_reads_the_current_run(self):
        workflow = Mock()
        manifest = {'current': {'A04': 'current'}}
        row = {'stage': 'A04', 'state': 'complete', 'run_id': 'previous'}
        self.assertEqual(automatic._result_preview(workflow, manifest, row), row)
        workflow.result.assert_not_called()
        workflow.result.return_value = {'tables': {
            'round2': [{'symbol': f'G{i}', 'target_id': str(i), 'degree': 40 - i} for i in range(12)],
            'round1': [{'symbol': 'Other'}],
        }}
        row['run_id'] = 'current'
        preview, = automatic._result_preview(workflow, manifest, row)['result_preview']
        workflow.result.assert_called_once_with(manifest, 'current')
        self.assertEqual(preview['total'], 12)
        self.assertEqual(len(preview['rows']), 5)
        self.assertEqual(preview['rows'][0], ['G0', '0', 40])

    def test_empty_intersection_marks_dependent_steps_inapplicable(self):
        seen = {}
        automatic.run_graph({'A03': (), 'A04': ('A03',), 'A06': ('A04',)},
                            lambda stage: {'stage': stage, 'state': 'not_applicable', 'reason_zh': '交集为空'},
                            lambda row: seen.update({row['stage']: row}))
        self.assertEqual(seen['A06']['state'], 'not_applicable')
