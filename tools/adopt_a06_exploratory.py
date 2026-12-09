"""归档同一研究已完成的独立探索执行，不启动 Vina 或替换原运行。"""
import argparse
from pathlib import Path
import shutil

from contracts import fingerprint, require
from docking_audit import receptor_identity
from docking_redocking import _poses, symmetry_rmsd
from docking_top10_execute import _ligand_lines
from modulea.core import automatic_exploratory as publication
from modulea.core.kernel import full_workflow
from science_modules.a06.coverage_geometry import audit, compare_missing
from science_modules.a06.exploratory_rules import HYDROGEN_LIMIT, relaxed_reference
from science_modules.a06.official_structure_backups import validate as validate_sources
from science_modules.a06.plan_quality_engine_v2 import reference_box
from science_modules.a06.plan_scoring_inputs import ligand_record
from science_modules.a06.system_scoring_sources import configuration
from storage import file_record, read_json, verified_file, write_json


def source_geometry(scratch, report, actual, target, cfg):
    source_record=read_json(scratch/'source.json')
    validate_sources(scratch,source_record)
    structure=next(c for c in source_record['candidates'] if c['spec']==report['reference'])
    spec=structure['spec']; cif=verified_file(scratch,structure['cif']).read_text('utf8')
    require(source_record['target_id']==target['target_id'] and source_record['symbol']==target['symbol'],
            '实验结构不是原固定受体')
    control_report=read_json(verified_file(scratch,report['control_entity']))
    control_id=control_report['rcsb_id'].split('_')[0]
    chain=sorted(control_report['rcsb_polymer_entity_container_identifiers']['auth_asym_ids'])[0]
    identity=receptor_identity(control_report,spec['uniprot'],chain)
    require(all(n==0 for n in identity['sequence_differences'].values()),'实验对照身份或序列不符')
    control={'spec':{'pdb_id':control_id,'uniprot':spec['uniprot'],'chains':[chain],'altloc':None},
             'file':report['control']}
    control_text=verified_file(scratch,control['file']).read_text('utf8')
    converted=next(r for r in actual['files'] if r['path'].endswith('/original_conversion.pdb'))
    original=verified_file(scratch,converted)
    import gemmi
    require(original.read_text('ascii')==gemmi.make_structure_from_block(
        gemmi.cif.read_string(cif).sole_block()).make_pdb_string(),'实际受体转换与官方原结构不符')
    ligand=_ligand_lines(original,spec['reference_code'],spec['reference_chain'],
                         spec['reference_sequence'],spec.get('altloc'))
    box=reference_box(ligand,cfg['box_padding'])
    require(box==actual['box']==report['box'],'搜索盒与原口袋或本批外扩参数不同')
    environment=audit(cif,spec,box)
    require(environment['environment_resolved'] and actual['environment_resolved']
            and not environment['retained_cofactors'] and not environment['retained_partner_chains'],
            '仍有未解决的环境问题')
    review=compare_missing(cif,spec,environment,control,control_text)
    keys=lambda values:{(r['chain'],r['sequence'],r.get('atom')) for r in values}
    require(keys(review)==keys(environment['missing_pocket_atoms']+environment['unobserved_residues'])
            and keys(actual['environment_audit']['adjacent_unobserved_residues'])<=keys(review)
            and fingerprint(review)==fingerprint(report['missing_reviews']),'未核实的缺失残基可能影响口袋')
    require(cfg==report['configuration'],'重对接没有沿用本批准备和评分参数')
    pose=verified_file(scratch,report['poses'])
    cmd=read_json(pose.parent/'command.json')
    require(cmd['parameters']==cfg['vina_parameters'] and cmd['box']==box,'重对接运行参数有误')
    arguments=cmd['arguments']
    for flag,name in (('scoring','scoring'),('exhaustiveness','exhaustiveness'),('num_modes','num_modes'),
                      ('energy_range','energy_range_kcal_mol'),('seed','seed')):
        require(arguments.count('--'+flag)==1 and arguments[arguments.index('--'+flag)+1]==str(cfg['vina_parameters'][name]),
                '实际重对接命令参数不同')
    for label,values in box.items():
        for axis,value in zip('xyz',values,strict=True):
            flag=f'--{label}_{axis}'
            require(arguments.count(flag)==1 and arguments[arguments.index(flag)+1]==str(value),'实际重对接搜索盒不同')
    for flag,path in (('--receptor',verified_file(scratch,actual['receptor'])),
                      ('--ligand',scratch/'quality/reference.pdbqt'),('--out',pose)):
        require(arguments.count(flag)==1 and Path(arguments[arguments.index(flag)+1]).resolve()==path.resolve(),
                '重对接命令输入或构象位置不同')
    rmsd=symmetry_rmsd((scratch/'quality/reference.sdf').read_bytes(),
                      (scratch/'quality/reference.pdbqt').read_text('ascii'),_poses(pose.read_text('ascii'))[0])
    require(rmsd['rmsd_angstrom']==report['top1_rmsd_A'],'重对接 RMSD 与实际第一构象不同')
    assessment=relaxed_reference(spec,dict(actual,pocket_complete=True,top1_rmsd=rmsd['rmsd_angstrom']),target,cfg)
    require(assessment,'该结构未达到探索性重对接条件')
    refs=[structure['cif'],*structure['backup_basis'].values()]
    refs=[ref for ref in refs if isinstance(ref,dict) and 'path' in ref]
    return assessment,[*refs,report['control'],report['control_entity'],report['poses'],
                      file_record(scratch,pose.parent/'command.json','redocking_command'),*actual['files']]


def adopt(workflow,sid,scratch):
    """只从原真实输出读取评分，输入候选必须属于当前批次的空格。"""
    manifest=workflow.load(sid); binding=publication.context(workflow,manifest)
    require(binding is not None,'找不到当前自动分析的资格和评分')
    if record:=publication.current(workflow,manifest,binding):
        return record
    home,fixed,qualified,_,rows=publication.source_data(workflow,manifest,binding)
    prep,run=binding
    candidate_file=read_json(scratch/'scores_boundary_review.json')
    require(candidate_file['score_run']==run['run_id'] and candidate_file['qualification']==prep['run_id']
            and candidate_file['source_result']==manifest['runs'][run['run_id']]['result_file'],
            '独立补算不属于当前固定运行或源结果')
    actual=read_json(scratch/'quality/evidence.json')
    report=read_json(scratch/'redock_result.json')
    target_id=actual['identity']['target_id']
    target=next(row for row in fixed['receptors'] if row['target_id']==target_id)
    receptor=next(row for row in qualified['receptors'] if row['target_id']==target_id)
    require(receptor['state']=='NA','已经具备资格的受体不能被独立补算替换')
    cfg=read_json(verified_file(home,prep['inputs']['source_preparation_fact']))['config']
    assessment,sources=source_geometry(scratch,report,actual,target,cfg)
    additions={}; ref_checks={}
    for proposed in candidate_file['pairs']:
        if proposed['target_id']!=target_id or proposed.get('score') is None:
            continue
        key=(proposed['compound_id'],target_id)
        require(any((r['compound_id'],r['target_id'])==key and r['score'] is None for r in rows),
                '独立补算试图覆盖先前评分或增加范围')
        ligand=ligand_record(next(r for r in qualified['compounds'] if r['compound_id']==key[0]))
        execution,command,relaxed=publication.inspect_execution(scratch,proposed['execution'])
        require(command['ligand']['sha256']==ligand['sha256'] and command['receptor']==actual['receptor']
                and command['box']==report['box'] and command['configuration']==configuration(prep),
                '实际组合使用的配体、受体、搜索盒或配置不同')
        require(command['executable']['sha256']==read_json(verified_file(
            home,prep['inputs']['source_preparation_fact']))['vina_sha256'],'独立补算没有沿用本批固定的 Vina')
        score=relaxed or execution
        require(score['score'] is not None and score['score']==proposed['score'],'独立评分与 Vina 第一构象不符')
        reason=assessment['reason_zh']
        if relaxed:
            reason+=f"；单个氢原子越界 {relaxed['atom']['distance_A']:.3f} Å，探索容差 {HYDROGEN_LIMIT:.2f} Å"
        additions[key]={'compound_id':key[0],'target_id':target_id,'score':score['score'],
                        'reason_zh':reason,'reference':assessment,'boundary':relaxed}
        ref_checks[key]=proposed['execution']
        sources += [proposed['execution'],*execution['files'],command['ligand'],command['executable']]
    require(additions,'没有经核验的补算组合')
    key=fingerprint((sid,run['run_id'],candidate_file))[:32]
    archive=home/'decisions/analysis_plans/automatic_exploratory/imports'/key
    copies={}
    for ref in {f['path']:f for f in sources}.values():
        source=verified_file(scratch,ref); target=archive/ref['path']
        target.parent.mkdir(parents=True,exist_ok=True)
        if not target.exists():
            shutil.copyfile(source,target)
        duplicate=file_record(home,target,ref['role'])
        require(duplicate['sha256']==ref['sha256'],'独立补算原件复制后不一致')
        copies[ref['path']]=duplicate
    for key, ref in ref_checks.items():
        additions[key]['execution']=copies[ref['path']]
    ledger=archive/'import.json'
    if not ledger.exists():
        write_json(ledger,{'source':candidate_file,'structure':report,'source_records':list(copies.values()),
                           'source_run':run['run_id'],'same_batch_configuration':configuration(prep)})
    return publication.append_result(workflow,sid,binding,additions,
                                     [*copies.values(),file_record(home,ledger,'source_import')])


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data-root',type=Path,required=True)
    parser.add_argument('--study',required=True)
    parser.add_argument('--evidence',type=Path,required=True)
    args=parser.parse_args()
    result=adopt(full_workflow(args.data_root.resolve()),args.study,args.evidence.resolve())
    print(result['id'],result['counts'])


if __name__=='__main__':
    main()
