"""仅为扩展集合建立交集，不重复计算方剂基因或丢弃疾病记录。"""
from unittest import TestCase
from modulea.core.supplemental_targets import compare


class SupplementalTargetsTests(TestCase):
    def test_reuses_existing_target_and_labels_new_disease_overlap(self):
        original, extended, rows = compare(
            {'HGNC:1', 'HGNC:2'}, {'HGNC:2', 'HGNC:3'},
            [{'target_id':'HGNC:2'}, {'target_id':'HGNC:3'}, {'target_id':'HGNC:4'}],
        )
        self.assertEqual((original['intersection'], extended['intersection']), (1,2))
        self.assertEqual((original['formula'], extended['formula']), (2,4))
        self.assertEqual([row['already_in_formula'] for row in rows], [True,False,False])
        self.assertEqual([row['in_disease'] for row in rows], [True,True,False])
