"""分阶段报告从这个实测病例只读核查，缺少本机病例时跳过。"""
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from modulea.config import load_settings
from modulea.core.kernel import Kernel
from modulea.core import report_registry, staged_plan_report
from storage import verified_file


class StagedReportFactsTests(unittest.TestCase):
    def test_all_na_can_end_only_after_reference_qualification(self):
        from science_modules.a07.staged_report_facts import preparation_has_no_pairs

        workflow = Mock()
        manifest = {'study_id': 'isolated', 'current': {'A06_PREP': 'preparation'}}
        workflow.run.return_value = {'config': {'version': 'A06.plan_reference_preparation.2'}}
        workflow.result.return_value = {'tables': {'planned_pairs': [{'state': 'NA', 'score': None}]}}
        with patch('modulea.core.reference_preparation.qualification') as qualify:
            qualify.return_value = {'qualified': False}
            self.assertFalse(preparation_has_no_pairs(workflow, manifest))
            qualify.return_value = {'qualified': True}
            self.assertTrue(preparation_has_no_pairs(workflow, manifest))
            workflow.result.return_value['tables']['planned_pairs'].append({'state': 'ready', 'score': None})
            self.assertFalse(preparation_has_no_pairs(workflow, manifest))

    def test_archived_staged_case_accepts_only_its_exact_input_chain(self):
        from science_modules.a07 import staged_report_facts

        settings = load_settings()
        sid = 'study_2dad2c09be494937949f3324c1fd9315'
        w = Kernel(settings).read_workflow()
        path = w.location(sid) / 'manifest.json'
        if not path.is_file():
            self.skipTest('本机未配置过敏性鼻炎实测病例')
        before = path.read_bytes()
        with w.handoff_read_cache():
            m = w.load(sid)
            self.assertTrue(staged_report_facts.supports(w, m))
            self.assertIs(report_registry.current(w, m), staged_plan_report)
            status = staged_plan_report.info(w, sid)
            self.assertTrue(status['supported'])
            if not m['current'].get('A06_PREP'):
                self.assertFalse(status['enabled'])
                self.assertTrue(any('A06_PREP' in reason for reason in status['blockers']))
            for module in ('A01', 'A02', 'A03', 'A04', 'A05'):
                verified_file(Path(path).parent, m['runs'][m['current'][module]]['result_file'])
            # 此测试只检查归档来源接线。正式报告另验完整 A05 快照和全部校验回执。
            with patch.object(staged_report_facts, 'enrichment_source', return_value=None):
                result = staged_report_facts.build(w, sid)
            for module in ('A01', 'A02', 'A03', 'A04', 'A05'):
                self.assertEqual(result['run_ids'][module], m['current'][module])
            self.assertTrue(any(row['label'] == '本批PPI身份清单限制' for row in result['sources']))
            altered = dict(m, current={**m['current'], 'A02':m['current']['A01']})
            self.assertFalse(staged_report_facts.supports(w, altered))
        self.assertEqual(path.read_bytes(), before)
