import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from modulea.core import automatic_exploratory as supplement, system_execution
from science_modules.a06 import exploratory_preparation, exploratory_rules, system_scoring_sources
from science_modules.a06.plan_scoring_inputs import ligand_record


class ExploratoryRulesTests(unittest.TestCase):
    def test_first_pose_only_allows_one_hydrogen_within_distance_limit(self):
        box = {'center_angstrom': [0, 0, 0], 'size_angstrom': [2, 2, 2]}
        hydrogen = {'x': 1.137, 'y': 0, 'z': 0, 'atom_type': 'HD'}
        inspect = exploratory_rules.inspect_boundary
        self.assertTrue(inspect({'atoms': {20: hydrogen}}, box)['passed'])
        self.assertFalse(inspect({'atoms': {20: dict(hydrogen, atom_type='C')}}, box)['passed'])
        self.assertFalse(inspect({'atoms': {20: dict(hydrogen, atom_type='G0')}}, box)['passed'])
        self.assertFalse(inspect({'atoms': {20: dict(hydrogen, x=1.151)}}, box)['passed'])
        self.assertFalse(inspect({'atoms': {20: dict(hydrogen, y=1.09)}}, box)['passed'])
        self.assertFalse(inspect({'atoms': {20: hydrogen, 21: hydrogen}}, box)['passed'])

    def test_rmsd_exception_requires_other_reference_quality_checks(self):
        spec = {'source_type': 'experimental', 'pocket': 'reference', 'pdb_id': '7NG7', 'uniprot': 'P12931',
                'chains': ['A'], 'reference_code': 'UCW', 'reference_chain': 'A', 'reference_sequence': '602'}
        target = {'target_id': 'HGNC:11283'}
        evidence = {'identity': {'target_id': target['target_id'], 'uniprot': 'P12931', 'species': 9606,
                    'polymer_type': 'Protein', 'sequence_matches': True, 'chains': ['A']},
                    'structure_id': '7NG7', 'pocket_complete': True, 'environment_resolved': True,
                    'receptor_ready': True, 'reference': {k: v for k, v in spec.items() if k.startswith('reference_')},
                    'top1_rmsd': 2.22}
        config = {'strict_rmsd_A': 2.0,'requested_rmsd_max_A': 2.0}
        assess = exploratory_rules.relaxed_reference
        self.assertEqual(assess(spec, evidence, target, config)['quality'], '探索')
        for failure in (dict(evidence,pocket_complete=False),dict(evidence,environment_resolved=False),
                        dict(evidence,top1_rmsd=3.51),dict(evidence,top1_rmsd=1.5)):
            self.assertIsNone(assess(spec, failure, target, config))
        self.assertIsNone(assess(spec, evidence, target, dict(config,requested_rmsd_max_A=1.5)))

    def test_automatic_scoring_reuses_execution_and_only_runs_missing_pair(self):
        with TemporaryDirectory() as directory:
            home=Path(directory)
            binary=home/'source.exe'
            binary.write_bytes(b'fixture')
            prep={'run_id':'p','batch_file':{'path':'batch'},'inputs':{'source_preparation_fact':{'path':'source'}},'config':{}}
            run={'run_id':'s','module_id':'A06'}
            approved={'target_id':'R1','state':'ready'}
            missing={'target_id':'R2','state':'NA'}
            ligand={'compound_id':'C1','state':'ready','files':[{'path':'ligand','role':'prepared_ligand'}]}
            rows=[{'compound_id':'C0','target_id':'R1','score':-6.1},
                  {'compound_id':'C1','target_id':'R1','score':None},
                  {'compound_id':'C1','target_id':'R2','score':None}]
            qualified={'receptors':[approved,missing],'compounds':[ligand]}
            source={'vina_binary':{'path':'source.exe'},'connection':{'receptors':[approved,missing]}}
            result={'tables':{'scoring_packet':[{'path':'packet'}]}}
            original={'path':'old'}; latest={'path':'new'}
            packet={'pairs': [dict(rows[1],execution=original)]}
            evidence={'receptor':{'path':'receptor'},'box':{'center':[0,0,0],'size':[2,2,2]}}
            co_crystal={'reason_zh':'共晶 RMSD 2.22 Å，探索上限 3.5 Å'}
            resumed=({'state':'failed','files':[]},{},{'score':-4.1,'atom':{'distance_A':0.137}})
            fresh=({'state':'completed','score':-3.8,'files':[]},{},None)
            workflow=Mock()
            with (patch.object(supplement,'context',return_value=(prep,run)),
                  patch.object(supplement,'source_data',return_value=(home,{},qualified,result,rows)),
                  patch.object(supplement,'current',return_value=None),
                  patch.object(supplement,'verified_file',side_effect=lambda root,ref:root/ref['path']),
                  patch.object(supplement,'read_json',side_effect=lambda p:{'source':source,'packet':packet}[p.name]),
                  patch.object(supplement,'inspect_execution',side_effect=[resumed,fresh]) as inspect,
                  patch.object(supplement,'append_result') as publish,
                  patch.object(system_execution,'require_batch',return_value=({'automation_file':True},None)),
                  patch.object(system_scoring_sources,'configuration',return_value={}),
                  patch.object(system_scoring_sources,'check_tools',return_value=binary),
                  patch.object(exploratory_preparation,'reference_attempt',return_value=(evidence,co_crystal,[])),
                  patch.object(supplement.plan_score_pair,'execute',return_value=latest) as calculation):
                supplement.run(workflow,'study',home,Mock())
            self.assertEqual([call.args[1] for call in inspect.call_args_list],[original,latest])
            calculation.assert_called_once()
            self.assertEqual(calculation.call_args.args[3],ligand_record(ligand))
            updates=publish.call_args.args[3]
            self.assertEqual({key:item['score'] for key,item in updates.items()},{('C1','R1'):-4.1,('C1','R2'):-3.8})

    def test_published_preview_labels_exploratory_rows_and_uses_its_own_figure(self):
        record={'id':'a06explore_test','study_id':'study','source_run_id':'run',
                'counts':{'pair_count':2,'scored_pairs':2},'notes':['探索容差'],
                'preview':{'total':2,'rows':[{'state_zh':'已评分','reason_zh':''},
                                            {'state_zh':'已评分','reason_zh':'探索容差'}]}}
        stage=supplement.stage_row(record,{'stage':'A06'},preview=True)
        self.assertEqual(stage['state'],'complete')
        self.assertEqual([r['state_zh'] for r in stage['preview']['rows']],['已评分','探索评分'])
        self.assertIn('/exploratory/a06explore_test/files/1?inline=1',stage['heatmap_url'])
