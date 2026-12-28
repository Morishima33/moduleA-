"""对接热图模板。只用合成数据核查坐标、归属和显示边界。"""
from copy import deepcopy
from unittest import TestCase
from xml.etree import ElementTree as ET

from contracts import ContractError
from science_modules.a06 import protein_heatmap as plot


class ProteinHeatmapTests(TestCase):
    def setUp(self):
        self.part = dict(
            rows=[dict(compound_id='CHEM1', name='X & Y', cid=123),
                  dict(compound_id='CHEM2', name='B')],
            columns=[dict(target_id='T1', symbol='ABC', protein_group='组一', uniprot='P00001'),
                     dict(target_id='T2', symbol='DEF', protein_group='组一')],
            cells=[[dict(score=-8.0001), dict(score=None, reason_zh='缺失 <NA>')],
                   [dict(score=-7.9999), dict(score=0, display_grade='D')]])

    def test_positions_precision_and_raw_score_are_independent(self):
        before = deepcopy(self.part)
        graph = plot.figure(self.part)
        cells = [item for item in graph[2] if item[0]=='cell' and item[-1] is not None]
        self.assertEqual([c[-1]['score'] for c in cells], [-8.0001, -7.9999, None, 0])
        self.assertEqual(cells[0][2], cells[1][2])
        self.assertEqual(cells[0][1], cells[2][1])
        self.assertEqual(cells[2][-2], plot.NA)
        self.assertNotEqual(cells[0][-2], cells[1][-2])
        self.assertEqual(plot.shade(-8, -9, -7)[0], plot.PINK)
        root = ET.fromstring(plot.svg(graph))
        self.assertEqual(len(root.findall('{*}path')), 1)
        labels = [e.text for e in root.findall('{*}text')]
        self.assertEqual(labels.count('-8.000'), 2)
        for label in ('CID123','P00001','组一','X & Y','NA','0.000','D','kcal/mol'):
            self.assertIn(label, labels)
        self.assertEqual(root.findall('.//{*}title')[2].text, '缺失 <NA>')
        self.assertEqual(before, self.part)

    def test_missing_data_and_constant_scores(self):
        for score in (None, -8, -9, -7):
            for row in self.part['cells']:
                for item in row:
                    item['score'] = score
            graph = plot.figure(self.part)
            self.assertEqual(sum(t[0]=='bar' for t in graph[2]), int(score is not None))
            ET.fromstring(plot.svg(graph))

    def test_mismatch_is_blocked(self):
        self.assertEqual(plot.identifiers({'compound_id':'CHEM123'}), '')
        self.part['cells'][0][0]['target_id'] = 'T2'
        with self.assertRaises(ContractError):
            plot.figure(self.part)
        with self.assertRaises(ContractError):
            plot.limits([float('nan')])
        with self.assertRaises(ContractError):
            plot.packet_part(dict(compounds=self.part['rows'], receptors=self.part['columns'], pairs=[]))
