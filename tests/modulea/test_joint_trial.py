"""独立试跑的输入隔离、恢复、评分与附件核验。"""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from contracts import ContractError, fingerprint
from storage import file_record, write_json
from modulea.core import joint_trial as trial


class JointTrialTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_checkpoint_keeps_verified_pair_and_blocks_changed_or_broken_evidence(self):
        def calculate(folder):
            (folder/'pose').write_bytes(b'pose')
            return {'score':-1.5}
        run = Mock(side_effect=calculate)
        for _ in range(2):
            self.assertEqual(trial.checkpoint(self.root,'pair1',['tool','config'],run),{'score':-1.5})
        with self.assertRaises(ContractError):
            trial.checkpoint(self.root,'pair1',['other','config'],run)
        next(self.root.rglob('pose')).write_bytes(b'fake')
        with self.assertRaises(ContractError):
            trial.checkpoint(self.root,'pair1',['tool','config'],run)
        run.assert_called_once()

    def test_interrupted_checkpoint_does_not_publish_or_overwrite(self):
        def interrupt(folder):
            (folder/'partial').touch()
            raise TimeoutError()
        with self.assertRaises(TimeoutError):
            trial.checkpoint(self.root,'pair2',[],interrupt)
        self.assertFalse((self.root/'pair2.json').exists())
        self.assertEqual(trial.checkpoint(self.root,'pair2',[],lambda f: 9),9)
        self.assertEqual(len(list(self.root.rglob('partial'))),1)

    def test_no_score_on_missing_or_failed_preparation(self):
        ligand = dict(compound_id='c',name='test',state='NA',reason_zh='缺少三维')
        receptor = dict(target_id='t',symbol='T',quality='待核查',state='ready')
        result = trial.score(self.root,[ligand],[receptor],{'vina_parameters':{}},None,
                             {'parameter_hash':'key'},lambda _:None)
        self.assertEqual(result[0]['state'],'NA')
        self.assertIsNone(result[0]['score'])
        self.assertEqual(result[0]['reason_zh'],'缺少三维')

    def test_index_bound_to_input_and_all_attachments(self):
        refs = {}
        for key in trial.FILES:
            p = self.root/key
            p.write_bytes(b'ok')
            refs[key]=file_record(self.root,p,key)
        data = dict(files=refs,key=self.root.name)
        write_json(self.root/'published.json',dict(data=data,digest=fingerprint(data)))
        self.assertEqual(trial.published(self.root),data)
        (self.root/'matrix').write_bytes(b'no')
        with self.assertRaises(ContractError):
            trial.published(self.root)

    def test_changed_preview_cannot_be_used_for_independent_trial(self):
        source = dict(mode='supplement',issue_count=0,preview_hash='old',revision_id='x')
        with patch('modulea.core.independent_a05.get_result',return_value=(None,dict(input=source))), \
                patch('modulea.core.supplemental_targets.enrichment_receipt',return_value={'revision_id':'other'}):
            with self.assertRaisesRegex(ContractError,'交集不一致'):
                trial.inputs(None,'study_'+'0'*32,'task_'+'1'*32)

    def test_transient_source_is_not_cached_as_na(self):
        temporary = dict(compounds=[dict(state='NA',retryable=True)], receptors=[])
        with self.assertRaises(ConnectionError):
            trial.checkpoint(self.root,'source0',[],lambda _:temporary)
        self.assertFalse((self.root/'source0.json').exists())

    def test_string_binding_rejects_another_network_even_with_valid_file_digest(self):
        from science_modules.a04 import plan_flow
        def response(method,text):
            return dict(method=method,url=plan_flow.BASE+method,response_text=text,response_sha256=fingerprint(text))
        targets=[dict(symbol='S')]
        mapping = response('get_string_ids','[{"queryIndex":0,"ncbiTaxonId":9606,"preferredName":"S","stringId":"9606.S"}]')
        mapping['params']=dict(identifiers='S',species=9606,echo_query=1,caller_identity='ModuleA')
        bundle=dict(mapping=mapping,network=response('network','[]'),string_version='12.0',mapped_string_ids=['9606.S'])
        trial.check_network(bundle,targets,plan_flow.BASE)
        bundle['mapped_string_ids']=['9606.T']
        with self.assertRaises(ContractError):
            trial.check_network(bundle,targets,plan_flow.BASE)
