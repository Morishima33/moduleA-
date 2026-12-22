"""ChEMBL 补充层，合成小样本验证分流、版本、边界和重复写入。"""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from contracts import ContractError
from modulea.core import blood_chembl as science
from modulea.tasks import blood_chembl as job


def row(i):
    return dict(index=i,key='key'+str(i),name='成分'+str(i),cid=str(i),known=0,smiles='C',
                state='ready',duplicate_of=None)


def data():
    a = dict(assay_chembl_id='A1',molecule_chembl_id='M1',target_chembl_id='T1',target_tax_id=9606,
             assay_type='B',standard_type='Ki',standard_relation='=',standard_units='nM',
             activity_id=1,pchembl_value='5.0',standard_value='10000',potential_duplicate=0)
    assay = dict(target_chembl_id='T1',confidence_score=9,relationship_type='D',assay_type='B')
    gene = dict(gene='HGNC:1',symbol='abc',uniprot='P1',target='T1')
    return a, assay, gene


class BloodChemblTests(unittest.TestCase):
    def test_scope(self):
        queue = [row(1),dict(row(2),known=4),dict(row(3),key=''),dict(row(4),state='imported'),
                 dict(row(5),state='blocked'),dict(row(6),duplicate_of=1)]
        self.assertEqual(science.candidates({'rows':queue}),[row(1)])

    def test_unique_human_single_protein(self):
        t = dict(target_components=[dict(accession='P1',component_type='PROTEIN')],target_type='SINGLE PROTEIN',tax_id=9606)
        values = dict(T1=t,T2=dict(t,tax_id=10090),T3=dict(t,target_type='PROTEIN FAMILY'),
                      T4=dict(t,target_components=t['target_components']*2))
        self.assertEqual(list(science.target_genes(values,{'P1':{('HGNC:1','A')}})),['T1'])
        self.assertFalse(science.target_genes(values,{'P1':{('HGNC:1','A'),('HGNC:2','B')}}))

    def test_measurement_is_not_inferred_from_presence(self):
        a, assay, gene = data()
        def run(activity, assay):
            return science.measurements([activity],{'A1':assay},{'T1':gene},{'M1':'key1'})[0]
        self.assertEqual(run(a,assay)['key1'][0]['value'],10000)
        for change in [dict(standard_relation='>'),dict(standard_units='%'),dict(target_tax_id=10090),
                       dict(data_validity_comment='invalid'),dict(activity_comment='Inactive'),
                       dict(pchembl_value=None),dict(potential_duplicate=1),dict(assay_variant_mutation='mut')]:
            self.assertFalse(run(dict(a,**change),assay))
        for change in [dict(confidence_score=8),dict(relationship_type='H'),dict(assay_type='F')]:
            self.assertFalse(run(a,dict(assay,**change)))
        with self.assertRaises(ContractError):
            run(a,dict(assay,target_chembl_id='T2'))

    def test_score_boundary_and_deduplication(self):
        _,_,g = data()
        genes = {'T1':g, 'T2':dict(g,gene='HGNC:2'), 'T3':dict(g,gene='HGNC:3')}
        result = science.summarize([row(1),row(2)],{'key1':[g,g]},
                 {'key2':{'T1':.50001,'T2':.5,'T3':.7,'T4':1}},genes,{'HGNC:3'},'fixture')
        self.assertEqual([result[k] for k in ('experimental','predicted','total','overlap','added','union')],[1,2,2,1,1,2])
        self.assertEqual(result['prediction_only_new'],0)
        with self.assertRaises(ContractError):
            science.summarize([row(1)],{'key1':[g]},{'key1':{}},genes,set(),'fixture')

    def test_version_change_and_routing(self):
        a, assay, g = data()
        class Client:
            version = 'ChEMBL_1'

            def query(self,kind,*args,**kwargs):
                if kind=='activity':
                    return [a]
                return [{'molecule_chembl_id':'M1','molecule_structures':{'standard_inchi_key':'key1'}}]

            def dictionary(self,kind,*args):
                if kind=='assay':
                    return {'A1':assay}
                return {'T1':dict(target_type='SINGLE PROTEIN',tax_id=9606,
                                  target_components=[dict(component_type='PROTEIN',accession='P1')])}

            def status(self):
                return 'ChEMBL_2'
        with patch.object(job,'predict',return_value=({'key2':{'T1':.6}},{})) as predict:
            with self.assertRaisesRegex(ContractError,'版本'):
                job.calculate(Client(),None,[row(1),row(2)],{'P1':{('HGNC:1','abc')}},set(),lambda *_:None)
            predict.assert_called_once_with(None,[row(2)])

    def test_partial_pages_and_cache_repair(self):
        with tempfile.TemporaryDirectory() as tmp:
            status = b'{"status":"UP","chembl_db_version":"ChEMBL_1"}'
            page = dict(targets=[{'target_chembl_id':'T1'}],page_meta=dict(offset=0,total_count=1,next=None))
            with patch.object(job,'_download',return_value=status):
                client = job.Client(Path(tmp))
            with patch.object(job,'_download',return_value=json.dumps(page).encode()) as read:
                for _ in range(2):
                    client.dictionary('target',['T1'],'target_chembl_id')
                self.assertEqual(read.call_count,1)
                next(p for p in Path(tmp).rglob('*') if p.is_file() and not p.suffix).write_bytes(b'corrupt')
                client.dictionary('target',['T1'],'target_chembl_id')
                self.assertEqual(read.call_count,2)
            page['page_meta']['total_count']=2
            with patch.object(job,'_download',return_value=json.dumps(page).encode()):
                with self.assertRaises(ContractError):
                    client.dictionary('target',['T1','T2'],'target_chembl_id')

    def test_invalid_model_is_never_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp)/job.MODEL).write_bytes(b'not a model')
            with self.assertRaises(ContractError):
                job._asset(Path(tmp),job.MODEL)

    def test_upload_enqueues_only_if_enabled(self):
        from io import BytesIO
        from unittest.mock import Mock
        from openpyxl import Workbook
        from modulea.api.a01_pending_inputs import upload
        from tests.modulea.test_blood_stp import Fixture
        for enabled in (True,False):
            with tempfile.TemporaryDirectory() as tmp:
                wf=Fixture(Path(tmp))
                wf.run=Mock(return_value={"run_id":wf.manifest["current"]["A01"]})
                book=Workbook()
                book.active.append(['入血成分','文献来源','PubChem CID'])
                book.active.append(['成分甲','来源一','2'])
                stream=BytesIO()
                book.save(stream)
                app, req=Mock(), Mock()
                app.kernel.workflow.return_value=wf
                app.kernel.read_workflow.return_value=wf
                app.tasks.active_for.return_value=None
                app.tasks.submit.return_value=({'task_id':'fixture'},True)
                request={'expected_a01':wf.manifest['current']['A01']}
                if enabled:
                    request['auto_chembl']='1'
                req.multipart.return_value=(request,{'upload':{'name':'fixture.xlsx','data':stream.getvalue()}})
                upload(app,req,wf.manifest['study_id'])
                self.assertEqual(app.tasks.submit.call_count,int(enabled))
                if enabled:
                    self.assertEqual(app.tasks.submit.call_args.args[1],science.KIND)
                    self.assertEqual(set(app.tasks.submit.call_args.args[3]),{'binding'})
