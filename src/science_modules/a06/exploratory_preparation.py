"""缺失残基用同目标独立实验对照复核，原结构坐标和搜索盒照常保留。"""
from contracts import fingerprint, require
from docking_redocking import _poses, symmetry_rmsd
from storage import file_record, read_json, verified_file, write_json

from .coverage_geometry import audit, compare_missing
from .exploratory_rules import VERSION, relaxed_reference
from .official_structure_backups import validate as validate_sources
from .plan_quality_engine_v2 import redock
from .plan_preparation_v2 import assess_plan_attempt


def resolved_missing(home, candidate, alternatives, evidence):
    if (candidate['spec']['pocket']!='reference' or not candidate.get('backup_basis')
            or evidence.get('top1_rmsd') is not None or evidence.get('pocket_complete')
            or not evidence.get('environment_resolved') or not evidence.get('receptor_ready')
            or evidence.get('error_zh')!='口袋缺原子或邻接未观测片段，保留待补，不自动补建'):
        return None
    spec=candidate['spec']
    text=verified_file(home,candidate['cif']).read_text('utf8')
    env=audit(text,spec,evidence['box'])
    if not env['environment_resolved'] or env['retained_cofactors'] or env['retained_partner_chains']:
        return None
    prior=evidence['environment_audit']
    key=lambda item:(item['chain'],item['sequence'],item.get('atom'))
    required={key(r) for r in env['unobserved_residues']+env['missing_pocket_atoms']+
              prior['adjacent_unobserved_residues']+prior['missing_pocket_atoms']}
    reviews={}
    controls=[]
    for other in alternatives:
        other_spec=other['spec']
        if (not other.get('backup_basis') or other_spec['pdb_id']==spec['pdb_id']
                or other_spec['uniprot']!=spec['uniprot'] or other_spec['source_type']!='experimental'):
            continue
        try:
            control={'spec':other_spec,'file':other['cif']}
            compare=compare_missing(text,spec,env,control,verified_file(home,other['cif']).read_text('utf8'))
        except (ValueError, KeyError, TypeError):
            continue
        reviews.update({key(row):row for row in compare if key(row) not in reviews})
        controls.append(other['backup_basis']['entity'])
        if required and required<=reviews.keys():
            return list(reviews.values()),controls
    return None


def reference_attempt(home,receptor,connected,config,binary,progress):
    """先看原 RMSD。缺少对照的结构仍不可用，复用已完成重对接。"""
    for attempt in receptor['attempts']:
        candidate=attempt['candidate']; spec=candidate['spec']; evidence=attempt['evidence']
        if accepted:=relaxed_reference(spec,evidence,receptor,config):
            return evidence,accepted,evidence['files']
        resolved=resolved_missing(home,candidate,connected['candidates'],evidence)
        if not resolved:
            continue
        validate_sources(home,connected)
        review,controls=resolved
        files={r['path'].rsplit('/',1)[-1]:r for r in evidence['files']}
        sdf=verified_file(home,files['reference.sdf']); qt=verified_file(home,files['reference.pdbqt'])
        receptor_path=verified_file(home,evidence['receptor'])
        binding={'version':VERSION,'candidate':candidate['cif'],'receiver':evidence['receptor'],
                 'reference':files['reference.pdbqt'],'box':evidence['box'],'parameters':config['vina_parameters'],
                 'binary':file_record(home,binary,'scoring_vina'),'comparison':review}
        folder=home/'decisions/analysis_plans/automatic_exploratory/redocking'/fingerprint(binding)
        packet=folder/'result.json'
        if packet.is_file():
            saved=read_json(packet)
            require(saved['binding']==binding,'探索重对接的原输入已经改变')
            ref=saved['output']
            pose=verified_file(home,ref)
        else:
            from storage import new_id
            progress('核对实验对照后重对接 '+receptor['symbol'])
            _,pose=redock(binary,receptor_path,qt,sdf,evidence['box'],receptor['symbol'],
                          folder/new_id('attempt'),config['vina_parameters'])
            ref=file_record(home,pose,'redocking_output')
            write_json(packet,{'binding':binding,'output':ref})
        value=symmetry_rmsd(sdf.read_bytes(),qt.read_text('ascii'),_poses(pose.read_text('ascii'))[0])
        reconstructed=dict(evidence,top1_rmsd=value['rmsd_angstrom'],pocket_complete=True)
        accepted=relaxed_reference(spec,reconstructed,receptor,config)
        if accepted is None:
            result=assess_plan_attempt(spec,reconstructed,receptor,1,config)
            if result['state']=='ready':
                accepted=dict(result,quality='探索',
                              reason_zh=f"独立实验结构复核缺失位置，RMSD {result['rmsd']:.3f} Å")
        if accepted:
            return reconstructed,accepted,[file_record(home,packet,'controlled_redock'),ref,
                *evidence['files'],*controls,*(r['control_file'] for r in review),
                file_record(home,pose.parent/'command.json','redocking_command')]
    return None
