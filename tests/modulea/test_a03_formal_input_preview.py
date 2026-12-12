"""正式 A01 排除与旧 A02 原候选仅提供可追溯核验预览。"""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from contracts import ContractError
from disease import CONFIG as CANDIDATE_CONFIG
from modulea.core import a01_formal_exclusions as exclusion, a03_input_review as review
from modulea.core import system_execution, system_execution_science
from science_modules.a01 import system_source_binding
from storage import file_record, verified_file


class FormalA03PreviewTest(unittest.TestCase):
    """测试实际归档绑定和正式复核门控；科学原件解析由单独集成检验覆盖。"""

    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.sid = 'study_' + 'a' * 32
        self.home = self.root / 'studies' / self.sid
        self.home.mkdir(parents=True)
        self.mapping = {'fixture': 'same mapping'}
        self.batch = {'request': {'expected_plan_id': 'plan'}, 'initial_binding': {'current': {'A02': 'candidate'}},
                      'mapping': self.mapping}
        self.batch_ref = self.archive('batch', self.batch)
        first = {'study_id': self.sid, 'run_id': 'initial-a01', 'artifact_id': 'initial-result', 'module_id': 'A01',
                 'config': {'version': system_source_binding.PUBLICATION}, 'batch_file': self.batch_ref,
                 'parent_runs': {'A00': 'intake'}, 'inputs': {'analysis_plan_id': 'plan', 'mapping': self.mapping},
                 'execution_protocol': 'ModuleA.system_execution.1'}
        self.facts = ({'analysis_purpose': 'formal_research', '标准化基因数': 7, '完整性待核项数': 0},
                      {'identity_decisions': [{'issue_key': 'excluded', 'decision': '待核验'}]}, [])
        first_result = self.result(first, self.facts)
        first_files = {'run_file': self.archive('original-run', first), 'result_file': self.archive('original-result', first_result)}
        self.receipt = self.archive('exclusion-decision', {
            'schema_version': exclusion.PROTOCOL, 'study_id': self.sid, 'source_run': first_files['run_file'],
            'source_result': first_files['result_file'], 'decision': {'authority': 'explicit_user_exclusion',
                'confirmed': True, 'note': '隔离夹具明确排除', 'issue_keys': ['excluded']},
        })
        formula = dict(first, run_id='current-a01', artifact_id='current-result',
                       config={'version': exclusion.VERSION, 'formal_exclusion_protocol': exclusion.PROTOCOL},
                       inputs=first['inputs'] | {'formal_exclusion_decision': self.receipt})
        self.formula_result = self.result(formula, exclusion.apply_decision(self.facts, ['excluded']), [self.receipt])
        runs = {'intake': {'artifact_id': 'intake'}, 'current-a01': formula,
                'candidate': {'run_id': 'candidate', 'artifact_id': 'candidate', 'config': CANDIDATE_CONFIG}}
        self.manifest = {'study_id': self.sid, 'current': {'A00': 'intake', 'A01': 'current-a01', 'A02': 'candidate'},
                         'runs': {**dict.fromkeys(runs, {}), 'initial-a01': first_files}, 'reviews': [{'synthetic': 'A00'}],
                         system_execution.BATCHES: [self.batch_ref]}
        self.w = SimpleNamespace(root=self.root, load=lambda sid: self.manifest, location=lambda sid: self.home,
            run=lambda manifest, rid: runs[rid], approved=lambda manifest, rid: rid == 'intake',
            active=lambda manifest, rid: True, latest_review=lambda manifest, artifact: None,
            _analysis_plan_records=lambda manifest: [{'plan_id': 'plan', 'expected_a00': 'intake', 'plan': {'mode': 'personalized'}}],
            save=lambda manifest: None, result=lambda manifest, rid: self.formula_result if rid == 'current-a01'
                else {'summary': {'analysis_purpose': 'formal_research'}})
        self.disease = ({'mapping': self.mapping}, {}, {'标准化基因数': 13}, {
            'identity_issues': [{'issue_id': 'unresolved', 'raw_symbol': 'Fixture'}],
            'scope_system_decisions': [{'scope_id': 'deferred', 'action': 'deferred'}],
        }, [], [])

    def archive(self, name, record):
        path = self.home / (name + '.json')
        path.write_text(json.dumps(record, ensure_ascii=False), encoding='utf-8')
        return file_record(self.home, path, name)

    def result(self, run, values, sources=None):
        summary, tables, anomalies = values
        return {**{key: run[key] for key in ('study_id', 'run_id', 'artifact_id', 'module_id')}, 'outcome': 'success',
                'summary': summary, 'tables': tables, 'anomalies': anomalies, 'sources': sources or []}

    def test_exact_formal_batch_previews_real_leftovers_without_a03_or_review(self):
        before = deepcopy(self.manifest)
        with patch.object(system_execution, 'require_batch', return_value=(self.batch, {'plan_id': 'plan'})), \
                patch.object(system_source_binding, 'facts', return_value=self.facts), \
                patch.object(system_execution_science, 'a02', return_value=self.disease) as disease:
            self.assertTrue(review.prepare(self.w, self.sid))
            self.assertTrue(review.prepare(self.w, self.sid))
            disease.assert_called_once_with(self.w, self.manifest, self.batch, {'plan_id': 'plan'}, self.batch_ref, review_preview=True)
        preview = review.current(self.w, self.manifest)
        self.assertEqual(preview['issues'], {'A01': [], 'A02': self.disease[3]['identity_issues'],
                                              'scope': self.disease[3]['scope_system_decisions']})
        self.assertEqual(preview['available_targets'], {'A01': 7, 'A02': 13})
        self.assertEqual(preview['purpose'], 'formal_research')
        with self.assertRaisesRegex(ContractError, '正式研究仍须补齐身份依据'):
            review.validate(self.w, self.sid, {'token': preview['token'], 'reviewer': '隔离测试', 'note': '核验',
                                               'omit': ['A02'], 'confirmed': True})
        refs = self.manifest[review.PREVIEWS]
        self.assertEqual(len(refs), 1)
        verified_file(self.home, refs[0])
        self.assertEqual({key: value for key, value in self.manifest.items() if key != review.PREVIEWS}, before)

    def test_unreproducible_formula_result_never_creates_preview(self):
        self.formula_result['summary']['标准化基因数'] = 9
        with patch.object(system_execution, 'require_batch', return_value=(self.batch, {'plan_id': 'plan'})), \
                patch.object(system_source_binding, 'facts', return_value=self.facts), \
                patch.object(system_execution_science, 'a02', return_value=self.disease):
            with self.assertRaisesRegex(ContractError, 'A01 排除后的结果与原件复算不一致'):
                review.prepare(self.w, self.sid)
        self.assertNotIn(review.PREVIEWS, self.manifest)

    def test_mismatched_legacy_mapping_never_starts_preview(self):
        self.batch['mapping'] = {'other': 'different mapping'}
        self.manifest[system_execution.BATCHES] = [self.archive('other-batch', self.batch)]
        with patch.object(system_execution_science, 'a02') as disease:
            self.assertFalse(review.prepare(self.w, self.sid))
            disease.assert_not_called()
        self.assertNotIn(review.PREVIEWS, self.manifest)
