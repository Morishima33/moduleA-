"""正式受体审核。只读取实验结构和参考配体验证，不读取研究成分评分。"""
from math import isfinite
import re
from contracts import fingerprint, require
from storage import verified_file, read_json, file_record
from . import site_policy as policy, site_evidence, layered
from .two_pass import confidence


def blank(target, spec, site, issue=''):
    """初始化尚无计算资格的位点。"""
    ligand = site.get('ligand') or {}
    positions = sorted(set(r['position'] for r in site.get('residues', [])))
    acc = spec.get('uniprot') or target.get('uniprot') or ''
    structure = spec.get('pdb_id') or spec.get('model_id','')
    grade = site.get('grade','insufficient')
    if grade=='C' and site.get('kind')!='prediction':
        grade='insufficient'
    return dict(target_id=target['target_id'], symbol=target['symbol'],
        resolution=site.get('quality',{}).get('resolution_A'),
        protein_name=site.get('protein_name') or target['symbol'], uniprot=acc,
        species='人（9606）' if acc else '未核实',
        structure_source=('AlphaFold（实验位点转移）' if spec.get('source_type')=='alphafold' else
                          'PDB '+(site.get('quality',{}).get('method') or '') if structure else ''),
        structure_id=structure, chains=spec.get('chains',[]),
        ligand=' '.join(str(ligand.get(k,'')) for k in ('name','code','chain','sequence')).strip()
               or site.get('ligand_name',''), grade=grade, supported=bool(site.get('eligible')),
        sources=list(site.get('sources',[])), pmids=list(site.get('pmids',[])), dois=list(site.get('dois',[])),
        critical_positions=site.get('critical_positions',[]),
        key_residues=[f"{r['chain']}:{r['name']}{r['sequence']} → {r['position']}" for r in site.get('residues',[])],
        rank=None, probability=None, mean_plddt=None, min_plddt=None, max_pae=None, quality_ok=False, spatial=False,
        overlap=policy.overlap(dict(residues=site.get('residues',[])),[]),
        physical_site=fingerprint([acc,positions]) if positions else '',
        strategy='experimental' if grade in ('A','B') else '', direct=False,
        site_id=site.get('site_id',''), issue=issue or site.get('reason_zh',''))


def validate_confidence(row, spec, data, positions):
    """模型按具体口袋核查，实验结构不套用模型指标。"""
    if spec['source_type'] != 'alphafold':
        return
    require(row['grade'] in ('A','B') and row['supported'], '预测模型缺少实验定位')
    require(len(data['plddt'])==spec['sequence_end']-spec['sequence_start']+1,'模型范围不同')
    value=confidence(dict(data,pocket_indices=sorted({p-spec['sequence_start'] for p in positions})))
    row.update(mean_plddt=value['mean_plddt'],min_plddt=value['min_plddt'],max_pae=value['max_bidirectional_pae_A'])
    require(value['passed'],'口袋平均或最低 pLDDT、双向 PAE 未通过')


def predictions(home, pred, method):
    """按排名成对查验完整预测表。"""
    from docking_p2rank import verify_model_evidence, _prediction_rows
    from .pocket_selection import FIELDS
    verify_model_evidence(home,pred,method)
    tables=[_prediction_rows(verified_file(home,r)) for r in pred['files'] if r['role']=='p2rank_prediction']
    require(len(tables)==2,'缺少两次预测')
    for rank in sorted({int(r['rank']) for rows in tables for r in rows}):
        pair=[[{k:r[k] for k in FIELDS} for r in rows if int(r['rank'])==rank] for rows in tables]
        yield rank, pair[0][0] if rank>0 and len(pair[0])==1 and pair[0]==pair[1] else None


def environment_reason(env):
    """按原始链、作者编号列出具体缺失和伴随组分。"""
    reasons=[]
    for key,title in [('missing_pocket_atoms','缺原子'),('adjacent_unobserved_residues','相邻残基未解析'),
                      ('box_environment','盒内伴随组分待核')]:
        if env.get(key):
            labels=[f"{r['chain']}:{r.get('residue','')}{r['sequence']} {r.get('atom','')}".strip() for r in env[key]]
            reasons.append(title+' '+'、'.join(labels))
    return '；'.join(reasons)


def region(row, site, spec, protein, converted, cif, raw, mapped, padding):
    """比较同一坐标系内的真实残基及未外扩的包络。"""
    from docking_p2rank import _residue_keys
    from .plan_quality_engine_v2 import prediction_box, environment_audit, inside_box, reference_box
    from docking_top10_execute import _ligand_lines
    refs={(r['chain'],str(r['sequence'])) for r in site['residues']}
    local={k:v for k,v in spec.items() if not k.startswith('reference_')}
    ligand=site.get('ligand')
    if ligand:
        local.update(reference_code=ligand['code'],reference_chain=ligand['chain'],reference_sequence=ligand['sequence'])
    if raw is not None:
        keys=_residue_keys(raw['residue_ids'])
        require(len(keys)==len(re.split(r'[\s,;]+',raw['residue_ids'].strip())) and keys <= mapped.keys(),
                '预测残基或链无法唯一映射，需复核')
        residues=[dict(chain=c,sequence=s,name=mapped[c,s][0].name,position=mapped[c,s][1]) for c,s in sorted(keys)]
        box=prediction_box(protein,raw,padding)
        envelope=prediction_box(protein,raw,0)
        row.update(overlap=policy.overlap(site,residues),predicted_residues=residues,
                   spatial=bool(site['center'] and inside_box(site['center'],envelope)
                                and inside_box(envelope['p2rank_reported_center'],box)))
        require(isfinite(float(raw['score'])),'预测分值无效')
    else:
        keys=refs
        require(site.get('center') and refs,'缺少实验坐标')
        if ligand:
            ref=_ligand_lines(converted,ligand['code'],ligand['chain'],ligand['sequence'],spec.get('altloc'))
            box=reference_box(ref,padding)
        else:
            fields=dict(residue_ids=' '.join(f'{c}_{n}' for c,n in sorted(keys)))
            fields.update(zip(('center_x','center_y','center_z'),site['center']))
            box=prediction_box(protein,fields,padding)
        row.update(direct=True,spatial=True)
    env=environment_audit(cif,local,box,keys|refs)
    row.update(box=box,environment=env)
    if spec.get('source_type')=='experimental':
        full=environment_audit(cif,local,box)
        require(full['pocket_complete'] and full['environment_resolved'],environment_reason(full))
    require(env['pocket_complete'] and env['environment_resolved'],environment_reason(env))
    row.update(quality_ok=True,issue='')
    return local

def prepare_site(home,folder,tools,config,protein,target,candidate,spec,row):
    """复用原受体准备和 Top-1 重对接，核查只使用参考配体。"""
    from . import plan_quality_engine_v2 as engine
    from .receptor_cli_paths import prepare
    from .reference_prepare import complete_reference
    from .reference_candidates import discover
    from .automatic_engine import preparation_source
    from .system_preparation_sources import receptor_attempt
    if row['grade']=='B':
        folder.mkdir(parents=True,exist_ok=False)
        path=prepare(tools,protein,row['box'],target['symbol'],folder)
        row['receptor']=file_record(home,path,'receptor')
        return
    code=spec['reference_code']
    options=discover(home,dict(receptors=[dict(target,candidates=[candidate])]))
    require(any(r['selectable'] and r['component_id']==code and r['reference_chain']==spec['reference_chain']
                and str(r['reference_sequence'])==str(spec['reference_sequence']) for r in options),
            '共晶拓扑、共价连接或配体身份待复核')
    ccd=candidate.get('backup_basis',{}).get('ccd') if candidate['spec'].get('reference_code')==code else None
    definition=verified_file(home,ccd) if ccd else engine.download_ccd(code,folder.parent)
    spec=dict(spec,pocket='reference')
    source=complete_reference(home,dict(candidate,spec=spec),definition.read_text('utf-8'))
    conn=dict(id=row['id'],compounds=[],receptors=[dict(target,candidates=[source])])
    ev=receptor_attempt({'receptor_path_adapter':True})(home,preparation_source(conn),target,spec,
        1,folder,tools,lambda _:None,box_padding=config['box_padding'],vina_parameters=config['vina_parameters'],
        site_box=row['box'],site_ccd=definition)
    row.update(reference_check=ev,ccd=file_record(home,definition,'site_ccd'))
    require(ev.get('top1_rmsd') is not None,environment_reason(ev.get('environment_audit',{})) or ev.get('error_zh') or '参考配体未经重对接')
    require_strict(spec,ev,target,config)
    row.update(receptor=ev['receptor'],rmsd=ev['top1_rmsd'])
    check_redock(home,row,config)

def require_strict(spec,ev,target,config):
    from .plan_preparation_v2 import assess_plan_attempt
    result=assess_plan_attempt(dict(spec,pocket='reference'),ev,target,1,config)
    require(result['state']=='ready' and result['quality']=='严格',result['reason_zh'])


def check_redock(home,row,config):
    """复算参考配体首个构象的对称 RMSD，重验真实调用参数。"""
    from docking_redocking import _poses,symmetry_rmsd
    ev=row['reference_check']
    cmd=read_json(verified_file(home,next(r for r in ev['files'] if r['path'].endswith('/redocking/command.json'))))
    params=config['vina_parameters']
    require(cmd['parameters']==params and row['box']==cmd['box']==ev['box'],'重对接搜索盒或参数改变')
    args=cmd['arguments']
    expected=dict(scoring=params['scoring'],exhaustiveness=params['exhaustiveness'],num_modes=params['num_modes'],
                  energy_range=params['energy_range_kcal_mol'],seed=params['seed'])
    for key in ('center','size'):
        expected.update({key+'_'+axis:value for axis,value in zip('xyz',row['box'][key])})
    for key,value in expected.items():
        flag='--'+key
        require(args.count(flag)==1 and args[args.index(flag)+1]==str(value),'重对接命令与方案不符')
    pose=_poses(verified_file(home,ev['redocking_output']).read_text('ascii'))[0]
    rmsd=symmetry_rmsd(verified_file(home,ev['reference_sdf']).read_bytes(),
                       verified_file(home,ev['reference_pdbqt']).read_text('ascii'),pose)['rmsd_angstrom']
    limit=min(2.,config['strict_rmsd_A'],config['requested_rmsd_max_A'])
    require(abs(row['rmsd']-rmsd)<1e-9 and rmsd<=limit, f'共晶 Top-1 RMSD {rmsd:.3f} Å 未通过 {limit:g} Å 上限')

def screen(home,folder,tools,config,conn,options,progress,mode=None):
    """每个受体逐结构核查，只在选择预测策略时运行模型。"""
    import gemmi
    from docking_p2rank import predict_files,structure_method_from_cif
    from docking_top10_execute import _write_text,_protein_pdb
    from .pocket_selection import annotation
    from .official_structure_backups import validate
    target=conn['receptors'][0]
    if target.get('backup_search'):
        validate(home,target)
    rows,proofs=[],[]
    def evaluate(path,proof,spec,cif,mapped,usable,origin=None):
        block=gemmi.cif.read_string(cif).sole_block()
        converted=_write_text(path/'converted.pdb',gemmi.make_structure_from_block(block).make_pdb_string(),'ascii')
        protein=_protein_pdb(converted,set(spec['chains']),spec.get('altloc'))
        proof['converted']=file_record(home,converted,'site_conversion')
        all_rows=[]
        if 'experimental' in options:
            all_rows.append((None,None))
        if {'priority','standard'} & set(options):
            try:
                method=structure_method_from_cif(block,spec['source_type'])
                pdb=_write_text(path/'protein.pdb',protein,'ascii')
                proof['prediction']=predict_files(tools/'environments/p2rank_2.5',pdb,path/'prediction',home,method)
                predicted=list(predictions(home,proof['prediction'],method))
                if not predicted:
                    rows.extend(blank(target,spec,s,'两次预测均没有可用口袋') for s in usable)
                all_rows.extend(predicted)
            except (ValueError,OSError,KeyError,RuntimeError) as error:
                proof['prediction_error']=str(error)
                rows.extend(blank(target,spec,s,'预测失败，'+str(error)) for s in usable)

        for site in usable:
            for rank,raw in all_rows:
                row=blank(target,spec,site)
                rows.append(row)
                row.update(id=fingerprint([target['target_id'],index,site['site_id'],rank,origin is not None]),
                           candidate_index=index,transferred=origin is not None)
                try:
                    if rank is not None:
                        row.update(rank=rank,strategy='')
                        require(raw is not None,'预测口袋两次结果不一致')
                        p=float(raw['probability'])
                        row.update(strategy=policy.band(p),probability=p)
                    local=region(row,site,spec,protein,converted,cif,raw,mapped,config['box_padding'])
                    if origin:
                        validate_confidence(row,spec,origin['confidence'],
                            {r['position'] for r in site['residues']+row.get('predicted_residues',[])})
                    if not policy.gate(row,options):
                        if mode:
                            row['geometry']=layered.geometry(site,row,local,cif,mapped)
                        prepare_site(home,path/str(len(rows)),tools,config,protein,target,candidate,local,row)
                except (ValueError,OSError,KeyError,RuntimeError,IndexError,StopIteration) as error:
                    row.update(quality_ok=False,issue=str(error) or '参考配体核查不完整')

    candidates=target.get('candidates',[])
    for index,candidate in enumerate(candidates):
        spec=candidate['spec']
        path=folder/str(index)
        path.mkdir(parents=True,exist_ok=False)
        cif=verified_file(home,candidate['cif']).read_text('utf8')
        record,ref=annotation(home,conn['files'],spec['uniprot'])
        sites=site_evidence.extract(cif,spec,record,candidate)
        if spec['uniprot']!=target.get('uniprot'):
            sites=[dict(s,grade='insufficient',eligible=False,review_required=True,reason_zh='来源与受体身份不一致，需复核') for s in sites]
        proof=dict(sites=sites,annotation=ref,cif=candidate['cif'],candidate=index)
        proofs.append(proof)
        progress(f"核查 {target['symbol']} · {spec['pdb_id']}")
        rows.extend(blank(target,spec,s) for s in sites if not s['eligible'])
        usable=[s for s in sites if s['eligible']]
        if not usable:
            if not sites:
                rows.append(blank(target,spec,{},'缺乏可定位的实验结合区域'))
            continue
        block=gemmi.cif.read_string(cif).sole_block()
        mapped=site_evidence._context(block,spec,record,candidate,{})[0]
        evaluate(path,proof,spec,cif,mapped,usable)
        # 仅在已有可转移的独立实验功能证据且没有可用实验方案时核对单体模型。
        functional=[s for s in usable if s['grade']=='B']
        if (functional and not any(s['grade']=='A' for s in sites)
                and not any(not policy.gate(r,options) for r in rows)):
            from .coverage_sources import alphafold
            from .site_transfer import mapped_site
            try:
                origin=alphafold(home,spec,path/'af')
                proof['model']={'archive':file_record(home,path/'af/inspection.json','site_model')}
            except (ValueError,KeyError,TypeError,OSError,RuntimeError,IndexError,StopIteration) as error:
                proof['model_error']=str(error)
                rows.extend(blank(target,dict(source_type='alphafold'),s,'无法取得预测结构。'+str(error)) for s in functional)
                continue
            for pos,site in enumerate(functional):
                af=proof['model'][site['site_id']]={}
                try:
                    text,lookup,transferred=mapped_site(home,origin,site,record)
                    evaluate(path/'af'/str(pos),af,origin['spec'],text,lookup,[transferred],origin)
                except (ValueError,KeyError,TypeError,OSError,RuntimeError,IndexError,StopIteration) as error:
                    af['error']=str(error)
                    rows.append(blank(target,origin['spec'],site,'功能位点转移需复核。'+str(error)))
    if not rows:
        rows.append(blank(target,{}, {},target.get('reason_zh') or '没有可核查的实验结构'))
    for n,row in enumerate(rows):
        if row['grade']=='insufficient' and row['rank'] is None:
            row['strategy']=''
        if row['rank'] is not None and row['probability'] is not None and row['probability']<.3 and row['issue']:
            row['issue']='预测概率低于 30%。'+row['issue']
        row.setdefault('id',fingerprint([target['target_id'],n,row]))
    # 不允许同一实验区域借另一结构的功能注释跳过参考配体重对接。
    direct=[{r['position'] for r in s['residues']} for proof in proofs for s in proof['sites'] if s['grade']=='A']
    for row in rows:
        if row['grade']=='B' and row.get('supported') and 'candidate_index' in row:
            site=next(s for s in proofs[row['candidate_index']]['sites'] if s['site_id']==row['site_id'])
            if any(set(site['critical_positions']) & ref for ref in direct):
                row.update(supported=False,issue='与直接实验位点重叠，须先核查参考配体与重对接')
    if mode in ('standard','extended'):
        from .pure_sites import extend
        extend(home,folder,tools,config,conn,rows,proofs,mode,progress)
    return rows,proofs


def replay(home,entry,row,config,options,mode=None):
    """从原结构、注释和预测表重建入选位点，拒绝改盒、换模型、跨蛋白复用。"""
    import gemmi
    from docking_p2rank import structure_method_from_cif
    from docking_top10_execute import _protein_pdb
    conn=entry['connection']
    target=conn['receptors'][0]
    index=row['candidate_index']
    candidate=target['candidates'][index]
    proof=entry['proofs'][index]
    spec=candidate['spec']
    require(proof['cif']==candidate['cif'] and row['uniprot']==spec['uniprot']==target['uniprot'],
            '冻结受体与结构编号不一致')
    cif=verified_file(home,proof['cif']).read_text('utf8')
    from .pocket_selection import annotation
    record,ref=annotation(home,conn['files'],spec['uniprot'])
    sites=site_evidence.extract(cif,spec,record,candidate)
    require(ref and ref==proof['annotation'] and fingerprint(sites)==fingerprint(proof['sites']),'实验位点证据不一致')
    site=next(s for s in sites if s['site_id']==row['site_id'])
    block=gemmi.cif.read_string(cif).sole_block()
    mapped=site_evidence._context(block,spec,record,candidate,{})[0]
    if row.get('transferred'):
        from .site_transfer import mapped_site
        origin=read_json(verified_file(home,proof['model']['archive']))
        proof=proof['model'][site['site_id']]
        cif,mapped,site=mapped_site(home,origin,site,record)
        spec=origin['spec']
        block=gemmi.cif.read_string(cif).sole_block()
    converted=verified_file(home,proof['converted'])
    require(converted.read_text('ascii')==gemmi.make_structure_from_block(block).make_pdb_string(),'结构转换内容已变')
    protein=_protein_pdb(converted,set(spec['chains']),spec.get('altloc'))
    test=blank(target,spec,site)
    raw=None
    if row['rank'] is not None:
        method=structure_method_from_cif(block,spec['source_type'])
        pred=proof['prediction']
        raw=dict(predictions(home,pred,method))[row['rank']]
        require(raw and verified_file(home,pred['input_pdb']).read_text('ascii')==protein,'模型输入或口袋已改变')
        p=float(raw['probability'])
        test.update(strategy=policy.band(p),rank=row['rank'],probability=p)
    local=region(test,site,spec,protein,converted,cif,raw,mapped,config['box_padding'])
    if row.get('transferred'):
        validate_confidence(test,spec,origin['confidence'],
            {r['position'] for r in site['residues']+test.get('predicted_residues',[])})
    if mode:
        test['geometry']=layered.geometry(site,test,local,cif,mapped)
    require(not policy.gate(test,options) and fingerprint({k:row[k] for k in test})==fingerprint(test),'口袋核验未通过或搜索区域不一致')
    verified_file(home,row['receptor'])
    if test['grade']=='A':
        from .reference_prepare import complete_reference
        complete_reference(home,dict(candidate,spec=local),verified_file(home,row['ccd']).read_text('utf8'))
        require(row['reference_check']['receptor']==row['receptor'],'受体与重对接不一致')
        require_strict(local,row['reference_check'],target,config)
        check_redock(home,row,config)


def verified(home,lock,input_key,config,items,binary):
    """验证研究者选择、版本、全部证据及实际计算工具。只返回固定的一套受体。"""
    from hashlib import sha256
    from .official_structure_backups import validate
    frozen=read_json(verified_file(home,lock))
    report=read_json(verified_file(home,frozen['report']))
    request=read_json(verified_file(home,report['request']))
    require(report['input_key']==input_key and config==report['config']
            and all(frozen[k]==report[k]==request[k] for k in ('context_hash','strategies','version'))
            and report['vina_sha256']==sha256(binary.read_bytes()).hexdigest(),'输入、策略、配置或 Vina 已改变')
    mode=report.get('mode')
    require(request.get('mode')==mode,'选择的模式不一致')
    expected=policy.seal(report,frozen['choices'])
    require(all(frozen[k]==v for k,v in expected.items()),'审核表与冻结结果不同')
    require(len(items)==len(report['objects']),'受体数与冻结表不符')
    for ref in report['files']:
        verified_file(home,ref)
    conns,rows=[],[]
    for item,entry in zip(items,report['objects']):
        conn=entry['connection']
        conns.append(conn)
        for ref in conn['files']:
            verified_file(home,ref)
        target=conn['receptors'][0]
        tid=item['target_id']
        require(target['target_id']==tid and target['symbol']==item['symbol'],'固定蛋白不同')
        if target.get('backup_search'):
            validate(home,target)
        matched=[r for r in report['rows'] if r['target_id']==tid]
        require(matched,'冻结表缺少受体')
        row=dict(item,state='NA',quality='待核查',attempts=[],freeze=lock,site_selection=None)
        if tid in expected['selected']:
            r=next(r for r in matched if r['id']==expected['selected'][tid])
            if mode and r.get('pure'):
                from .pure_sites import replay as verify_pure
                candidate=verify_pure(home,entry,r,config,mode)
            else:
                replay(home,entry,r,config,report['strategies'],mode)
                candidate=target['candidates'][r['candidate_index']]
            detail=expected['pockets'][tid]
            if mode:
                require(r['uniprot']==candidate['spec']['uniprot'],'冻结蛋白身份不一致')
            row.update(state='ready',quality='严格' if r['grade']=='A' or mode and r['grade']=='B' else '探索',
                       reason_zh=(('C 级纯预测位点' if r.get('pure') else f"{r['grade']} 级实验位点")+f" · {r['structure_id']} · ")
                                 +('实验定位' if r['direct'] else f"口袋 {r['rank']}，概率 {r['probability']:.2%}"),
                       structure=r['structure_id'],accepted=detail,site_selection=dict(detail,
                           candidate=candidate))
        else:
            reasons=list(dict.fromkeys((layered.prediction_gate(r,mode) if r.get('pure') else
                            policy.gate(r,report['strategies'])) or '多个位点待选择' for r in matched))
            row.update(reason_zh='；'.join(reasons),failure_stage='pocket_screen',failure_code='no_eligible_site')
        if mode:
            statuses={layered.structure_status(x,mode) for x in matched}
            grades={x['grade'] for x in matched}
            row.update(structure_grade=next((g for g in ('Q1','Q2','Q3') if g in statuses),'待核'),
                       site_grade=next((g for g in ('A','B','C') if g in grades),'U'))
            if row.get('accepted'):
                row.update(structure_grade=row['accepted']['structure_grade'],site_grade=row['accepted']['grade'])
        rows.append(row)
    return conns,rows
