import unittest

from contracts import ContractError
from modulea.core import a01_formal_exclusions as exclusions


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
