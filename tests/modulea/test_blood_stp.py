"""STP 补充层仅使用临时目录、合成结构和虚构 CSV。"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from contracts import ContractError
from modulea.core import blood_stp as stp
from modulea.core import blood_component_evidence as blood
from storage import file_record

HEADER = 'Target,Common name,Uniprot ID,Probability*,Species\n'
RAW = (HEADER + 'One,ABC,P1,0.43,Human\nOne,ABC,P1,0.2,Human\nTwo,DEF,P2,0.1,9606\n'
       'Three,XYZ,P3,0.8,Human\nFour,BAD,P2,0.52,Human\nFive,ABC,P1,0,Human\n').encode()


def prop(n):
    return dict(CID=n, InChIKey=chr(64+n)*14+'-ABCDEFGHIJ-N', SMILES='C'*n, MolecularFormula='CH4',
                UndefinedBondStereoCount=0, UndefinedAtomStereoCount=0,
                DefinedAtomStereoCount=0, DefinedBondStereoCount=0)


def entry(n):
    return dict(index=n, name='成分'+str(n), pubchem_cids=[str(n)], archive_sources=[], status='candidate')


class Fixture:
    def __init__(self, root):
        self.root = root
        rid = 'run_'+'a'*32
        self.manifest = dict(study_id='study_'+'b'*32, current={'A01':rid}, runs={rid:{'result_file':{'sha256':'a'*64}}})
        path = root / 'mapping.tsv'
        path.write_text('hgnc_id\tsymbol\tuniprot_ids\tstatus\nHGNC:1\tABC\tP1\tApproved\n'
                        'HGNC:2\tDEF\tP2|P3\tApproved\nHGNC:3\tXYZ\tP3\tApproved\n', encoding='utf8')
        self.mapping = file_record(root, path, 'mapping_source')
        self.tables = dict(component_sources=[dict(source='BATMAN',source_id='1',compound_id='A')],
                           normalized_compound_targets=[dict(compound_id='A',species=9606,target_id='HGNC:1'),
                                                        dict(compound_id='B',species=10090,target_id='HGNC:9')])

    def load(self, sid):
        return self.manifest

    def result(self, manifest, rid):
        return dict(tables=self.tables)

    def run(self, manifest, rid):
        return {'inputs':{'mapping':{'mapping_file':self.mapping}}}

    def location(self, sid):
        return self.root

    def save(self, manifest):
        self.manifest = manifest


class StpTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.wf = Fixture(Path(tmp.name))
        self.sid = self.wf.manifest['study_id']
        self.rid = self.wf.manifest['current']['A01']
        entries = [dict(entry(n), literature='来源', reason='原件', links=[], source_rows=[n+1]) for n in (1,2,3)]
        for e in entries:
            e.pop('status')
        blood.register(self.wf, self.sid, self.rid, b'evidence', entries)

    def current(self):
        return stp.view(self.wf,self.sid)

    def prepare(self):
        def response(ids):
            data = {'PropertyTable':{'Properties':[prop(int(i)) for i in ids]}}
            return json.dumps(data).encode(), 'fixture'
        with patch.object(stp,'fetch',side_effect=response):
            stp.prepare(self.wf,self.sid,self.current()['binding'],'all')
        return self.current()

    def upload(self, info, n=2, mode='missing', confirmed='human_and_structure', data=RAW):
        stp.import_result(self.wf,self.sid,info['binding'],mode,prop(n)['InChIKey'],confirmed,data)

    def test_scope_and_integrity(self):
        before = json.dumps(self.wf.tables)
        info = self.prepare()
        self.assertEqual([r['state'] for r in info['rows']],['known','ready','ready'])
        self.assertIsNone(info['added_genes'])
        with self.assertRaises(ContractError):
            self.upload(info,1)
        with self.assertRaises(ContractError):
            self.upload(info,mode='off')
        with self.assertRaises(ContractError):
            self.upload(info,confirmed='')
        self.upload(info)
        updated = self.current()
        self.assertEqual((updated['predicted_genes'],updated['added_genes'],updated['supplemented_count']),(2,1,1))
        got = updated['rows'][1]['prediction']
        self.assertEqual((got['zero'],got['unresolved']),(1,2))
        self.assertEqual(json.dumps(self.wf.tables), before)
        for stale,n in [(info,3),(updated,2),(updated,3)]:
            with self.assertRaises(ContractError):
                self.upload(stale,n)
        self.upload(updated,1,mode='all',data=RAW.replace(b'0.43',b'0.48'))
        self.assertEqual(self.current()['added_genes'],1)
        (self.wf.root/'mapping.tsv').write_bytes(b'corrupt')
        with self.assertRaises(ContractError):
            self.current()

    def test_wrong_input(self):
        info = self.prepare()
        for data in [RAW.replace(b'Human',b'Mouse'),RAW.replace(b'0.43',b'NaN'),b'bad',
                     (HEADER.strip()+',CID\nOne,ABC,P1,0.43,Human,1\n').encode()]:
            with self.assertRaises(ContractError):
                self.upload(info,data=data)
        self.assertIsNone(self.current()['predicted_genes'])

    def test_conservative_structure_and_duplicates(self):
        entries = [entry(n) for n in range(1,8)]
        props = {str(n):prop(n) for n in range(1,8)}
        props['2']['UndefinedAtomStereoCount'] = 1
        props['3']['UndefinedBondStereoCount'] = 1
        props['4'].pop('SMILES')
        props['6']['InChIKey'] = props['5']['InChIKey']
        entries[6]['status'] = 'pending'
        info = stp.classify(entries,self.wf.tables,props,{}, {})
        self.assertEqual([r['state'] for r in info['rows']],['known','blocked','blocked','blocked','ready','blocked','blocked'])
        self.assertEqual(info['rows'][5]['duplicate_of'],5)

    def test_wrong_pubchem_response_and_tamper(self):
        with patch.object(stp,'fetch',return_value=(b'{"PropertyTable":{"Properties":[]}}','fixture')):
            with self.assertRaises(ContractError):
                stp.prepare(self.wf,self.sid,self.current()['binding'],'missing')
        self.prepare()
        next((self.wf.root/'decisions'/stp.INDEX).glob('*/0')).write_bytes(b'corrupt')
        with self.assertRaises(ContractError):
            self.current()

    def test_no_automatic_queries(self):
        with patch.object(stp,'fetch',side_effect=AssertionError):
            self.assertEqual(self.current()['missing_cids'],['1','2','3'])
            with self.assertRaises(ContractError):
                stp.prepare(self.wf,self.sid,self.current()['binding'],'off')

    def test_local_http_import(self):
        from http.client import HTTPConnection
        from threading import Thread
        from modulea.api.server import create_server
        from modulea.config import Settings
        info = self.prepare()
        server, app = create_server(Settings(data_root=self.wf.root, runtime_dir=self.wf.root/'runtime'),0)
        thread = Thread(target=server.serve_forever,daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        fields = dict(binding=info['binding'], mode='missing', key=prop(2)['InChIKey'], confirmed='human_and_structure')
        payload = ''.join('--fixture\r\nContent-Disposition: form-data; name="'+name+'"\r\n\r\n'+value+'\r\n'
                          for name,value in fields.items()).encode()
        payload += (b'--fixture\r\nContent-Disposition: form-data; name="upload"; filename="STP.csv"\r\n'
                    b'Content-Type: text/csv\r\n\r\n'+RAW+b'\r\n--fixture--\r\n')
        with patch.object(app.kernel,'workflow',return_value=self.wf), patch.object(app.kernel,'read_workflow',return_value=self.wf):
            conn = HTTPConnection('127.0.0.1',server.server_port,timeout=15)
            self.addCleanup(conn.close)
            conn.request('POST','/api/v1/studies/'+self.sid+'/modules/A01/stp',payload,
                         {'X-ModuleA-Token':app.token,'Content-Type':'multipart/form-data; boundary=fixture'})
            resp = conn.getresponse()
            data = json.loads(resp.read())
            self.assertEqual(resp.status,200,data)
            self.assertEqual(data['added_genes'],1)
