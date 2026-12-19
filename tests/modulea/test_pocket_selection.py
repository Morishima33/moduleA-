"""预测口袋的合成边界测试，不改变旧协议、姿势排名或正式结果。"""
from copy import deepcopy
from unittest import TestCase
from unittest.mock import patch

from science_modules.a06 import pocket_selection as ps, system_quality, system_preparation_sources
from science_modules.a06.two_pass import pocket_key
from science_modules.a06.plan_preparation_v2 import assess_plan_attempt
from tests.modulea.test_system_quality import sample


def prediction(rank, prob):
    return dict(rank=str(rank), score='1.2', probability=str(prob), center_x='1', center_y='1',
                center_z='1', residue_ids=f'A_{rank}')


class PocketTests(TestCase):
    def setUp(self):
        self.spec, self.ev, self.target, self.config = sample()
        self.rows = [prediction(i, 0.9-i*0.1) for i in range(1, 7)]
        self.other = deepcopy(self.rows)
        self.incomplete = set()
        self.unresolved = set()

    def choose(self, sites=None):
        def audit(cif, spec, box, keys):
            rank = int(next(iter(keys))[1])
            return dict(pocket_complete=rank not in self.incomplete,
                        environment_resolved=rank not in self.unresolved)
        atoms = [dict(chain='A', residue=str(i)) for i in range(1, 7)]
        with patch.object(ps, '_pdb_atoms', return_value=atoms), \
             patch('science_modules.a06.plan_quality_engine_v2.prediction_box', return_value={}), \
             patch('science_modules.a06.plan_quality_engine_v2.environment_audit', side_effect=audit):
            return ps.choose([self.rows, self.other], 'pdb', 'cif', self.spec, 5, sites or {})

    def test_controlled_rescue_and_limit(self):
        self.incomplete.add(1)
        self.unresolved.add(2)
        row, audit = self.choose({('A','1'):'Active site 1', ('A','6'):'Active site 6'})
        self.assertEqual((row['rank'], len(audit['candidates'])), ('3', 5))
        self.incomplete.update((3,4,5))
        row, audit = self.choose()
        self.assertIsNone(row)
        self.assertIsNone(audit['selected_rank'])
        self.assertTrue(all(item['reason_zh'] for item in audit['candidates']))

    def test_annotation_then_probability_then_rank_without_score(self):
        self.assertEqual(self.choose({('A','3'):'Binding site 9'})[0]['rank'], '3')
        for rows in (self.rows,self.other):
            rows[0]['probability'] = '0.001'
            rows[2]['probability'] = rows[1]['probability']
            rows[2]['score'] = '999'
        self.assertEqual(self.choose()[0]['rank'], '2')

    def test_no_mixed_predictions_or_partial_coordinates(self):
        self.other[0]['center_y'] = '2'
        self.other.append(self.other[1])
        for rows in (self.rows,self.other):
            rows[2]['residue_ids'] = 'A_3 A_999'
            rows[3]['probability'] = 'NaN'
        self.assertEqual(self.choose()[0]['rank'], '5')
        self.other.pop(4)
        self.assertIsNone(self.choose()[0])

    def test_one_candidate_and_old_protocol(self):
        self.rows, self.other = self.rows[:1], self.other[:1]
        self.assertEqual(self.choose()[0]['rank'], '1')
        self.ev['pocket']['rank'] = 2
        self.assertEqual(system_quality.assess(self.spec,self.ev,self.target,self.config)['state'],'failed')
        self.assertNotIn('science_modules/a06/pocket_selection.py',system_preparation_sources.implementation_names({}))
        with self.assertRaises(ValueError):
            system_preparation_sources.implementation_names(dict(receptor_path_adapter=True,pocket_policy='unknown'))

    def test_no_usable_site_cannot_be_qualified(self):
        self.incomplete.update(range(1, 6))
        _, audit = self.choose()
        ev = self.ev
        ev['predicted_pocket'].update(selection=audit, selected_pocket_rank=None)
        ev.pop('pocket')
        ev['receptor_ready'] = False
        assessment = system_quality.assess(self.spec, ev, self.target, self.config)
        self.assertEqual(assessment['state'], 'failed')
        self.assertIn('没有合格的预测口袋',assessment['reason_zh'])

    def test_experimentally_supported_reference_still_has_priority(self):
        pred = dict(candidate=dict(spec=self.spec), evidence=dict(predicted_pocket=dict(selection={})))
        ref = dict(candidate=dict(spec=dict(pocket='reference')), evidence={})
        receptor = dict(self.target,attempts=[pred,ref])
        fact = dict(receptors=[receptor],connection=dict(receptors=[self.target]),config=self.config)
        def outcome(spec, *args):
            return dict(state='ready', quality='严格' if spec['pocket']=='reference' else '探索',reason_zh='ok')
        with patch.object(system_quality,'assess',side_effect=outcome):
            accepted = system_quality.qualify(fact)[0][0]['system_qualified_attempt']
        self.assertEqual(accepted['candidate'],ref['candidate'])

    def test_second_rank_bound_to_replay_and_automatic_only(self):
        self.incomplete.add(1)
        row, audit = self.choose()
        ev = self.ev
        pocket = ev['pocket']
        pocket.update(rank=2, runs=[row,row], mapped_indices=['A_2'])
        pocket['pocket_key'] = pocket_key(self.spec,pocket)
        pred = ev['predicted_pocket']
        pred['files'] = [dict(role='p2rank_prediction',path=str(i)) for i in (1,2)]
        pred.update(selection=audit, selected_pocket_rank=2, repeat_consistent=True,
                    probability=float(row['probability']), score=float(row['score']), box={})
        ev.update(box={},environment_audit=audit['candidates'][1]['environment'])
        self.assertEqual(system_quality.assess(self.spec,ev,self.target,self.config)['quality'], '探索')
        self.assertEqual(assess_plan_attempt(self.spec,ev,self.target,2,self.config)['state'], 'failed')
        trace = dict(evidence=ev,candidate=dict(spec=self.spec,cif={}))
        with patch.object(ps,'verified_file'), patch.object(ps,'select',return_value=(row,deepcopy(audit))), \
             patch('science_modules.a06.plan_quality_engine_v2.prediction_box',return_value={}):
            ps.replay(None,trace,[],5)
            ev['box'] = {'tampered':True}
            with self.assertRaises(ValueError):
                ps.replay(None,trace,[],5)
            ev['box'] = {}
            audit['selected_rank'] = 1
            with self.assertRaises(ValueError):
                ps.replay(None,trace,[],5)
        self.assertEqual(system_quality.assess(self.spec,ev,self.target,self.config)['state'], 'failed')
