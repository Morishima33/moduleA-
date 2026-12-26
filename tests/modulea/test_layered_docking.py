"""分层边界、逐组合复验和复用，不依赖网络。"""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from storage import write_json,file_record,read_json,verified_file
from science_modules.a06 import layered as L,layer_runner as R,site_policy as P


def site(grade='C'):
    return dict(version=L.VERSION,physical_site='p',uniprot='U',chains=['A'],structure='AF',
        structure_grade='Q1',mode='standard',limits=L.rules('standard'),layer='standard',grade=grade,
        geometry=dict(residues=[dict(id='A:1',position=1,atoms=[[-3.,-1.,-1.]]),
                      dict(id='A:2',position=2,atoms=[[3.,1.,1.]])],critical=[1],
                      reference=[[0,0,0]],expansion_ok=True),box=dict(center=[0,0,0],size=[10,10,10]))


def atom(x):
    return f'ATOM      1  C   LIG A   1    {x:8.3f}{0:8.3f}{0:8.3f}  1.00  0.00    +0.000 C\n'


class LayerTests(unittest.TestCase):
    def test_thresholds(self):
        def q(p,pae,mode='extended',mean=80,low=70):
            return L.tier(p,dict(mean_plddt=mean,min_plddt=low,max_bidirectional_pae_A=pae),mode)
        self.assertEqual(q(.5,10),'Q1')
        self.assertEqual(q(.5,15),'Q2')
        for args in [(.499,10),(.5,15.01),(.99,10,'strict'),(.6,10.001,'standard'),
                     (.6,10,'extended',79),(.6,10,'extended',80,69),(True,10)]:
            with self.assertRaises(ValueError):q(*args)

    def test_position(self):
        for g in 'ABC':
            self.assertEqual(L.classify(site(g),[[0,0,0]])['grade'],g)
        self.assertEqual(L.classify(site(),[[0,2,0]])['grade'],'C*')
        self.assertEqual(L.classify(site(),[[100,0,0]])['grade'],'D')
        self.assertEqual(L.classify(site(),[[0,0,0]],True)['grade'],'D')
        self.assertEqual(L.classify(site('A'),[[0,10,0]])['grade'],'D')
        self.assertEqual(L.classify(site(),[[-3,-1,-1]])['grade'],'C*')

    def test_seal(self):
        s=site()
        row=dict(s,id='p2',target_id='T',structure_id='AF',strategy='predicted',rank=2,
             pure=True,quality_ok=True,predicted_residues=[1,2],receptor={'sha256':'test'},spatial=True,
             structure_source='AlphaFold',supported=False,probability=.5,mean_plddt=80,
             min_plddt=70,max_pae=10,direct=False,overlap=dict(coverage=None,critical=None))
        report=dict(version=L.VERSION,mode='standard',rules=L.rules('standard'),strategies=['experimental'],
                    rows=[dict(row,id='p1',rank=1,probability=.49),row],compound_count=2)
        self.assertEqual(P.seal(report,{})['selected'],{'T':'p2'})
        with self.assertRaises(ValueError):
            P.seal(dict(report,mode='strict',rules=L.rules('strict')),{})
        with self.assertRaises(ValueError):
            P.seal(dict(report,version=P.VERSION),{})

    def exercise(self, boundary=False):
        with TemporaryDirectory() as tmp:
            root=Path(tmp).resolve()
            binary=b'vina'
            config=dict(vina_version='1.2.7',cpu_per_pair=1,timeout_seconds=1,
                vina_parameters=dict(seed=1,exhaustiveness=8,num_modes=9,energy_range_kcal_mol=3.,scoring='vina'))
            def run(home):
                home.mkdir(parents=True,exist_ok=True)
                def raw(name,data):
                    p=home/name
                    if not p.exists():p.write_bytes(data)
                    return file_record(home,p,name)
                raw('vina',binary)
                l=raw('prepared_ligand',atom(0).encode())
                s=dict(site(),receptor=raw('receptor',atom(12).encode()))
                lock=home/'lock.json'
                if not lock.exists():write_json(lock,dict(version=L.VERSION,pockets={'T':s}))
                r=dict(target_id='T',symbol='TEST',quality='探索',accepted=s,freeze=file_record(home,lock,'pocket_freeze'))
                c=dict(compound_id='C',files=[l],state='ready')
                p=dict(compound_id='C',target_id='T',state='ready',score=None,reason_zh='')
                rows=R.run(home,home/'pairs',[c],[r],[p],config,home/'vina',lambda x:None,lambda:None)
                out=R.verify(home,home/'pairs/pair_000001',home/'vina',config,dict(p,quality='探索'),l,s,rows[0])
                self.assertEqual(out,rows[0])
                self.assertEqual(out['audit']['expanded'],boundary)
                self.assertEqual(out['audit']['grade'],'C')
                return out
            calls=[]
            def fake(args,**kwargs):
                import subprocess
                calls.append(args)
                x=5.2 if boundary and len(calls)==1 else 0
                Path(args[args.index('--out')+1]).write_text('MODEL 1\nREMARK VINA RESULT: -8.0 0 0\n'+atom(x)+'ENDMDL\n',encoding='ascii')
                return subprocess.CompletedProcess(args,0,b'',b'')
            with patch('subprocess.run',side_effect=fake):
                a=root/'studies'/'one'
                first=run(a)
                self.assertEqual(first,run(a))
                self.assertEqual(len(calls),1+int(boundary))
                if not boundary:
                    b=root/'studies'/'two'
                    self.assertEqual(run(b)['score'],-8)
                    self.assertEqual(len(calls),1)
                    config['vina_parameters']['seed']=2
                    run(root/'studies'/'three')
                    self.assertEqual(len(calls),2)
                    (a/'prepared_ligand').write_bytes(b'changed')
                    with self.assertRaises(ValueError):run(a)

    def test_source_snapshot(self):
        from science_modules.a06.layer_cache import snapshot
        with TemporaryDirectory() as tmp:
            root=Path(tmp).resolve()/'studies'
            def create():
                f=root/'one'/'input'
                f.mkdir(parents=True)
                (f/'pdb').write_bytes(b'original')
                return {'site':'a'},f
            data,files=snapshot(root/'one','site',['T'],create,bool,print)
            second=snapshot(root/'two','site',['T'],None,bool,print)
            self.assertEqual((data,files),second)
            self.assertEqual(verified_file(root/'two',files[0]).read_bytes(),b'original')
            (root/'one'/'input'/'pdb').write_bytes(b'changed')
            with self.assertRaises(ValueError):
                snapshot(root/'three','site',['T'],None,bool,print)

    def test_reuse(self):
        self.exercise()

    def test_expand_once(self):
        self.exercise(True)

    def test_displaced_or_same_pocket_only(self):
        s=site()
        s['geometry']['others']=[dict(low=[-1,1,-1],high=[1,3,1],atoms=[[[0,2,0]],[[0,3,0]]])]
        self.assertEqual(L.classify(s,[[0,2,0]])['grade'],'D')
        s=site('B')
        s['geometry']['critical']=[3]
        self.assertEqual(L.classify(s,[[0,0,0]])['grade'],'D')
        s['geometry']['predicted']=s['geometry']['residues']
        self.assertEqual(L.classify(s,[[0,0,0]])['grade'],'C')
        self.assertEqual(L.classify(dict(s,mode='strict',limits=L.rules('strict')),[[0,0,0]])['grade'],'D')

    def test_pathways(self):
        compounds=[dict(compound_id=c,parent_compound_id=p) for c,p in zip('abcdef','112345')]
        receptors=[dict(target_id=x,symbol=x) for x in 'XY']
        rows=[dict(compound_id=c,target_id=t,score=s,audit=dict(grade=g,included=g!='D'))
              for c,t,s,g in zip('abcdef','XYXYYX',[-8,-7,-8.001,-6,-12,None],['A','B','C*','C','D','NA'])]
        stats=L.statistics(rows,compounds,receptors,{'xy':['X','Y','Y'],'y':['Y']})
        self.assertEqual(stats[1],dict(pathway='xy',ab6=1,ab8=0,abc6=1,abc8=0,all6=2,all8=1))
        self.assertEqual(stats[2]['all6'],1)

    def test_pause_is_bound_to_job(self):
        from modulea.core import site_review as model
        with TemporaryDirectory() as tmp:
            base=Path(tmp).resolve()
            folder=base/'one'
            folder.mkdir()
            ctx=dict(home=base,base=base,context_hash='ctx')
            write_json(folder/'lock.json',{})
            state=dict(job='one',state='frozen',mode='standard',context_hash='ctx',
                       lock=file_record(base,folder/'lock.json','pocket_freeze'))
            model.save(ctx,state)
            body=dict(context_hash='ctx',job='one',action='pause')
            model.control(ctx,body)
            self.assertTrue(R.status(ctx,state)['paused'])
            with self.assertRaises(ValueError):model.control(ctx,dict(body,job='two',action='resume'))
            model.control(ctx,dict(body,action='resume'))
            self.assertFalse(R.status(ctx,state)['paused'])

    def test_extension_keeps_earlier_rows_and_frozen_pocket(self):
        from modulea.core import site_review as model,layer_extension as extra
        from contracts import fingerprint
        with TemporaryDirectory() as tmp:
            home=Path(tmp).resolve()
            installed=home/'installed-vina'
            installed.write_bytes(b'test')
            home=home/'study'
            base=home/'sites'
            path=base/'one'
            path.mkdir(parents=True)
            ctx=dict(home=home,base=base,context_hash='ctx',plan={},run_id='test',key='test')
            def save(name,doc):
                f=path/name
                write_json(f,doc)
                return file_record(home,f,name)
            frozen=dict(version=L.VERSION,pockets={'T':site()},selected={'T':'p'})
            lock=save('lock.json',frozen)
            binary=path/'vina'
            binary.write_bytes(b'test')
            old=dict(target_id='T',compound_id='C',state='NA',score=None,reason_zh='配体未通过')
            compounds=[dict(compound_id='C',state='NA',reason_zh=old['reason_zh'])]
            data=dict(lock=lock,compounds=compounds,receptors=[dict(target_id='T',symbol='TEST')],
                      rows=[old],planned=[old],config={},binary=file_record(home,binary,'vina'))
            prior=dict(job='one',state='completed',mode='standard',context_hash='ctx',
                       strategies=['experimental'],lock=lock,choices={},
                       scores=save('scores.json',dict(data=data,digest=fingerprint(data))))
            prior['request']={}
            prior['report']=save('report',dict(request={},version=L.VERSION,mode='standard',
                                             context_hash='ctx',counts=dict(total=2,included=1)))
            model.save(ctx,prior)
            body=dict(action='prepare',context_hash='ctx',mode='extended',trial_id='test',
                      strategies=['experimental'],previous_job='one')
            with self.assertRaises(ValueError):
                model.request(ctx,dict(body,mode='strict'),lambda x:x)
            model.request(ctx,body,lambda x:x)
            state=model.load(ctx)
            self.assertEqual(extra.previous(ctx,state),(prior,frozen))
            folder=base/state['job']
            f=folder/'lock.json'
            s=dict(site(),mode='extended',limits=L.rules('extended'))
            write_json(f,dict(frozen,pockets={'T':s}))
            state.update(state='frozen',lock=file_record(home,f,'pocket_freeze'))
            model.save(ctx,state)
            r=dict(target_id='T',symbol='TEST',quality='探索',accepted=s,freeze=state['lock'])
            with patch.object(model,'review',return_value={'pathways':{}}),patch(
                    'science_modules.a06.system_preparation_sources.configuration',return_value={}),patch(
                    'science_modules.a06.source_preparation._version',return_value=installed),patch(
                    'science_modules.a06.site_screen.verified',return_value=([],[r])):
                extra.extend(ctx,state,lambda _:None,home)
                installed.write_bytes(b'changed')
                with self.assertRaisesRegex(ValueError,'工具已改变'):
                    extra.extend(ctx,state,lambda _:None,home)
            self.assertEqual(read_json(folder/'completed.json')['data']['rows'],[old])
            self.assertEqual(read_json(folder/'progress.json')['view']['reused'],1)
            self.assertEqual(read_json(verified_file(home,prior['scores']))['data'],data)

    def test_a07_split_without_writing_reports(self):
        from docx import Document
        from modulea.core.automatic_report import _details
        doc=Document()
        layers=[dict(compound_id=str(i),target_id='T',grade=g,raw_score=x,reason_zh='test')
                for i,(g,x) in enumerate(zip(['A','B','C','C*','D','NA'],[-9,-6,-8,-9,-12,None]))]
        tables=dict(layered_docking=layers,layered_counts=[dict(pathway='全部',ab6=1,ab8=1,abc6=2,abc8=1,all6=3,all8=2)])
        _details(doc,None,dict(A06=dict(outcome='success',summary={},tables=tables)),None)
        values=[c.text for tab in doc.tables for row in tab.rows for c in row.cells]
        for expected in ['1 / 1','2 / 1','3 / 2','C*','D','NA','-12']:
            self.assertIn(expected,values)

    def test_structure_quality_and_identity(self):
        r=dict(quality_ok=False,mean_plddt=81,min_plddt=71,max_pae=11)
        self.assertEqual(L.structure_status(r,'extended'),'Q3')
        self.assertEqual(L.structure_status({},'standard'),'待核')
        self.assertEqual(L.structure_status(dict(quality_ok=True,structure_grade='Q2'),'extended'),'Q2')
        c=dict(compound_id='one',parent_compound_id='parent',inchi_key='SAME-FIRST')
        d=dict(c,inchi_key='SAME-SECOND')
        self.assertEqual(L.parent_id(c),L.parent_id(d))
        self.assertNotEqual(L.ligand_key(c),L.ligand_key(d))
