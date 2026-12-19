"""A06 正式口袋规则和跨阶段输入不变量。"""
from itertools import combinations
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from contracts import fingerprint
from storage import verified_file,read_json
from science_modules.a06 import site_policy as p,site_screen as engine,system_quality
from modulea.core import site_review as review


def row(i,prob=None,**extra):
    hit=dict(experimental=4,predicted=3,count=2,coverage=.5,ratio=2/3,critical=True)
    value=dict(id=str(i),rmsd=1.5,target_id='T',physical_site='I',symbol='G',quality_ok=True,grade='A',supported=True,
        direct=prob is None,rank=None if prob is None else i,probability=prob,structure_source='PDB',
        structure_id='entry',mean_plddt=None,overlap=hit,spatial=True,
        strategy='experimental' if prob is None else p.band(prob),box=dict(center=[1,2,3]),receptor='R')
    return dict(value,**extra)


class SiteTests(unittest.TestCase):
    def test_null(self):
        for v in ([],None,['C'],['priority']*2,['blind'],{'experimental':1}):
            with self.assertRaises(ValueError):
                p.strategies(v)

    def test_seven_ranges(self):
        for n in (1,2,3):
            for combo in combinations(p.OPTIONS,n):
                result=p.summarize([row(1,.299),row(2,.499),row(3,.50),row(4)],list(combo),2)
                self.assertEqual(result['selected']['T'],'4' if 'experimental' in combo else '3' if 'priority' in combo else '2')
                self.assertEqual(result['counts']['pairs'],2)
                self.assertEqual(sum(r['included'] for r in result['rows']),1)

    def test_cutoffs(self):
        for value,grade in ((.299,''),(.30,'standard'),(.499,'standard'),(.50,'priority')):
            self.assertEqual(p.band(value),grade)
        for value in (True,float('nan'),1.01,-1):
            with self.assertRaises(ValueError):
                p.band(value)
        self.assertTrue(p.gate(row(1,.299),p.OPTIONS))
        self.assertFalse(p.gate(row(1,probability=.02),['experimental']))

    def test_no_single_hit(self):
        ref=[dict(position=i,chain='A',name='SER',sequence=str(i)) for i in range(4)]
        for ids,allowed in (([1],False),([2,3],False),([1,3],True)):
            hit=p.overlap(dict(residues=ref,critical_positions=[1]),[ref[i] for i in ids])
            self.assertEqual(not p.gate(row(2,.9,overlap=hit),['priority']),allowed)
        self.assertTrue(p.gate(row(1,.8,spatial=False),p.OPTIONS))

    def test_partial_region_and_seal_limits(self):
        # 已覆盖关键位点且绝对数足够，仍须单独检查实验区域占比。
        hit=dict(row(1)['overlap'],experimental=5,count=2,coverage=.4)
        self.assertTrue(p.gate(row(2,.98,overlap=hit),['priority']))
        def seal(rmsd,limit):
            report=dict(version=p.VERSION,strategies=['experimental'],compound_count=2,
                        rows=[row(1,rmsd=rmsd)],config=dict(requested_rmsd_max_A=limit))
            return p.seal(report,{})
        self.assertEqual(seal(2.,3.5)['selected'],{'T':'1'})
        for rmsd,limit in ((None,3.5),(True,2.),(-.1,2.),(2.001,3.5),(2.,1.9),(float('nan'),2.)):
            with self.assertRaises(ValueError):
                seal(rmsd,limit)

    def test_evidence(self):
        for grade in ('C','insufficient',''):
            for x in (row(1,.99,grade=grade),row(2,grade=grade)):
                self.assertTrue(p.gate(x,p.OPTIONS))
        self.assertTrue(p.gate(row(1,.9,quality_ok=False),p.OPTIONS))
        self.assertFalse(p.gate(row(2,.4,grade='B'),p.OPTIONS))

    def test_separate_sites(self):
        doc=dict(version=p.VERSION,rows=[row(1,.8),row(2,.7,physical_site='II',grade='B')],strategies=['priority'],compound_count=2)
        with self.assertRaises(ValueError):
            p.seal(doc,{})
        self.assertEqual(p.seal(doc,{'T':'2'})['pockets']['T']['id'],'2')
        with self.assertRaises(ValueError):
            p.seal(doc,{'T':'fake'})

    def test_model_confidence(self):
        for mean,low,pae,ok in ((80,70,10,True),(79,71,8,False),(84,69,9,False),(88,79,10.01,False)):
            x=row(2,.9,structure_source='AlphaFold',grade='B')
            data=dict(plddt=[low,2*mean-low],pae=[[0,5],[pae,0]])
            try:
                engine.validate_confidence(x,dict(source_type='alphafold',sequence_start=1,sequence_end=2),data,[1,2])
                passed=not p.gate(x,p.OPTIONS)
            except ValueError:
                passed=False
            self.assertEqual(passed,ok)

    def test_review_binding(self):
        with TemporaryDirectory() as d:
            ctx=dict(home=Path(d),base=Path(d)/'site',context_hash='context',run_id='r',historical=False)
            self.assertFalse(review.info(ctx,None)['can_freeze'])
            req=dict(context_hash='context',action='prepare',strategies=['priority'])
            with self.assertRaises(ValueError):
                review.request(ctx,dict(req,box={}),lambda x:x)
            queued=review.request(ctx,req,lambda x:x)
            phase=review.load(ctx)
            self.assertEqual(phase['job'],queued['site_job'])
            report=dict(request=phase['request'],context_hash='context',version=p.VERSION,rows=[row(1,.2),row(2,.65)],
                        strategies=phase['strategies'],compound_count=2)
            ref=review.archive(ctx,ctx['base']/phase['job'],'review',report)
            review.save(ctx,dict(phase,state='review',report=ref))
            page=review.info(ctx,False)
            self.assertTrue(page['can_freeze'])
            self.assertEqual(page['counts']['included'],1)
            body=dict(context_hash='context',action='freeze',review_hash=page['review_hash'],choices={})
            for invalid in (dict(body,review_hash='changed'),dict(body,context_hash='changed'),dict(body,strategies=[])):
                with self.assertRaises(ValueError):
                    review.request(ctx,invalid,lambda x:x)
            review.request(ctx,body,lambda x:x)
            state=review.load(ctx)
            locked=read_json(verified_file(ctx['home'],state['lock']))
            self.assertEqual(locked['selected'],{'T':'2'})
            self.assertEqual(locked['review_hash'],fingerprint(report))
            with self.assertRaises(ValueError):
                review.request(ctx,req,lambda x:x)
            verified_file(ctx['home'],ref).write_bytes(b'bad')
            with self.assertRaises(ValueError):
                review.info(ctx,False)

    def test_no_old_tasks(self):
        from modulea.tasks.manager import check_site_entry
        for k in ('a06_auto_run','a06_resume','native_a06','a06_trial','a06_plan_scoring','joint_trial'):
            with self.assertRaises(ValueError):
                check_site_entry(k,{'stage':'score'})

    def test_qualification(self):
        from science_modules.a06.system_scoring_sources import receptor_evidence
        item=dict(target_id='T',attempts=[],state='ready',quality='严格',reason_zh='ok',
                  accepted=dict(receptor='F',box={'center':[1,2,3]}),site_selection=dict(grade='A',candidate={}),freeze='lock')
        fact=dict(receptors=[item],connection=dict(receptors=[dict(target_id='T')]))
        qualified,_=system_quality.qualify(fact)
        self.assertEqual(receptor_evidence(qualified[0]),item['accepted'])
        item['site_selection']['grade']='C'
        with self.assertRaises(ValueError):
            system_quality.qualify(fact)

    def test_reference_must_obey_strict_limit(self):
        local=dict(source_type='experimental',pdb_id='1ABC',chains=['A'],uniprot='P',
                   reference_code='SUB',reference_chain='A',reference_sequence='111')
        identity=dict(target_id='T',uniprot='P',species=9606,polymer_type='Protein',sequence_matches=True,chains=['A'])
        ev=dict(identity=identity,structure_id='1ABC',receptor_ready=True,pocket_complete=True,environment_resolved=True,
                top1_rmsd=2.,reference={k:v for k,v in local.items() if k.startswith('reference')})
        cfg=dict(strict_rmsd_A=2.,requested_rmsd_max_A=3.5)
        engine.require_strict(local,ev,identity,cfg)
        for bad in (dict(ev,top1_rmsd=2.001),dict(ev,pocket_complete=False),dict(ev,environment_resolved=False)):
            with self.assertRaises(ValueError):
                engine.require_strict(local,bad,identity,cfg)
        with self.assertRaises(ValueError):
            engine.require_strict(local,ev,identity,dict(cfg,requested_rmsd_max_A=1.9))

    def test_automatic_block_and_pass_lock_to_preparation(self):
        from modulea.core.automatic_science import Stages
        from unittest.mock import MagicMock,patch
        stage=Stages.__new__(Stages)
        stage.intent={'pocket_policy':p.VERSION}
        for name in ('A06_PREP','A06_QUALIFY','A06'):
            self.assertEqual(stage.run(name)['state'],'blocked')
        token=dict(version=p.VERSION,lock={'role':'pocket_freeze'})
        stage.intent={'pocket_policy':token}
        stage.tools='tools'
        stage.progress=stage.begin=lambda *_:None
        stage.sid='study'
        workflow=MagicMock()
        stage._workflow=lambda:workflow
        stage._guard=lambda _:{'current':{}}
        stage._batch=lambda _:dict(batch_id='batch')
        stage._result=lambda w,s,r:r
        workflow.execute_analysis_plan_system_stage.return_value=dict(run_id='ok')
        with patch('modulea.core.automatic_science._prime_rcsb_trust'):
            self.assertEqual(stage.run('A06_PREP'),'ok')
        self.assertEqual(workflow.execute_analysis_plan_system_stage.call_args.args[1]['pocket_policy'],token)

    def test_same_frozen_region_for_all_ligands(self):
        from unittest.mock import patch
        from science_modules.a06 import system_scoring_sources as scorer
        accepted=dict(receptor='selected-receptor',box={'center':[1,2,3]})
        item=dict(target_id='T',attempts=[],state='ready',quality='严格',reason_zh='ok',accepted=accepted,
                  site_selection=dict(grade='A',candidate={}),freeze='lock')
        receptors,_=system_quality.qualify(dict(receptors=[item],connection=dict(receptors=[dict(target_id='T')])))
        planned=[dict(target_id='T',compound_id=i,state='ready') for i in (1,2)]
        data=dict(request={},planned_pairs=planned,config={},receptors=receptors,compounds=[dict(compound_id=i) for i in (1,2)])
        pairs=[dict(r,quality='严格',state='completed',score=-6,reason_zh='',
                execution=dict(path=f"runs/A06/run/system_scoring/scores/pair_{r['compound_id']:06d}/x/execution.json"))
               for r in planned]
        with patch.object(scorer,'ligand_record',side_effect=lambda r:r['compound_id']),patch.object(
            scorer,'validate_pair',return_value=dict(state='completed',score=-6,reason_zh='')) as verify:
            self.assertEqual(scorer.expected_rows(None,data,pairs,None,'run'),pairs)
            self.assertEqual([c.args[4:6] for c in verify.call_args_list],[('selected-receptor',accepted['box'])]*2)
            pairs[0]['execution']['path']='other/run/execution.json'
            with self.assertRaises(ValueError):
                scorer.expected_rows(None,data,pairs,None,'run')

    def test_frozen_artifact_tampering(self):
        from hashlib import sha256
        from unittest.mock import patch
        with TemporaryDirectory() as d:
            home=Path(d)
            ctx=dict(home=home)
            binary=home/'vina'
            binary.write_bytes(b'fixture')
            cfg=dict(strict_rmsd_A=2.)
            item=dict(target_id='T',symbol='G')
            entry=dict(connection=dict(receptors=[dict(item,candidates=[{}])],files=[]))
            request=dict(version=p.VERSION,strategies=['standard'],context_hash='x')
            report=dict(request,request=review.archive(ctx,home,'request',request),input_key='packet',config=cfg,
                rows=[row(3,.42,candidate_index=0,grade='B')],compound_count=2,objects=[entry],files=[],
                vina_sha256=sha256(binary.read_bytes()).hexdigest())
            lock=dict(p.seal(report,{}),context_hash='x',report=review.archive(ctx,home,'report',report))
            ref=review.archive(ctx,home,'freeze',lock)
            with patch.object(engine,'replay') as replay:
                _,rows=engine.verified(home,ref,'packet',cfg,[item],binary)
                replay.assert_called_once()
                self.assertEqual(rows[0]['accepted']['id'],'3')
                for key,config in [('other',cfg),('packet',{})]:
                    with self.assertRaises(ValueError):
                        engine.verified(home,ref,key,config,[item],binary)
                binary.write_bytes(b'new')
                with self.assertRaises(ValueError):
                    engine.verified(home,ref,'packet',cfg,[item],binary)
