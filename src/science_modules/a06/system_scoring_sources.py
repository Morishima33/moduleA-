"""第二版系统资格来源的真实评分；原Top1、NA和逐组合恢复科学规则保持。"""
from . import layer_runner, layered
from copy import deepcopy
from pathlib import Path
import shutil,subprocess
from contracts import fingerprint,require
from storage import file_record,new_id,read_json,verified_file,write_json
from .plan_score_pair import execute as execute_pair,validate as validate_pair
from .plan_scoring_inputs import ligand_record
from .plan_scoring_results import matrix_csv,table_rows

VERSION='A06.system_scoring.3'


def check_tools(tools):
    from .plan_preparation_v2 import _version
    return _version(Path(tools))


def configuration(preparation):
    return {'version':VERSION,'vina_version':'1.2.7','vina_parameters':deepcopy(preparation['config']['vina_parameters']),
        'analysis_parameter_hash':preparation['inputs']['analysis_parameter_hash'],'source_config_hash':preparation['config_hash'],
        'cpu_per_pair':1,'parallel_pairs':1,'timeout_seconds':1800,'automatic_approval':False}


def retained_binding(workflow,manifest,prep,previous_id):
    """只有本批临时来源补算可以引用原评分，主动换方案仍按原行为处理。"""
    home=workflow.location(manifest['study_id'])
    source=read_json(verified_file(home,prep['inputs']['source_preparation_run']))
    session=read_json(verified_file(home,source['inputs']['preparation_session']))
    prior=workflow.run(manifest,previous_id)
    retry_from=session['binding'].get('retry_from')
    if not retry_from:return None
    review=workflow.latest_review(manifest,prior['artifact_id']);result=workflow.result(manifest,previous_id)
    require(prior['config']==configuration(prep) and prior['parent_runs']=={'A06_PREP':retry_from}
        and prior['batch_file']==prep['batch_file'] and prior['inputs']['system_input_ref']==prep['inputs']['system_input_ref']
        and result and (not review or review['decision']=='approved'),'原评分与补算准备不同或已有暂存、退回')
    return deepcopy(manifest['runs'][previous_id])


def retained_pairs(home,data):
    """从已登记的旧评分包取本批原命令和构象，不重新执行旧组合。"""
    binding=data['request'].get('retained_scoring')
    if not binding:return {}
    prior=read_json(verified_file(home,binding['run_file']))
    result=read_json(verified_file(home,binding['result_file']))
    source=read_json(verified_file(home,data['preparation']['inputs']['source_preparation_run']))
    session=read_json(verified_file(home,source['inputs']['preparation_session']))
    require(prior['run_id']==result['run_id']==data['request']['request']['expected_scoring_run_id']
        and prior['study_id']==result['study_id']==data['preparation']['study_id']
        and prior['config']==data['config'] and prior['batch_file']==data['preparation']['batch_file']
        and prior['parent_runs']=={'A06_PREP':session['binding']['retry_from']}
        and prior['inputs']['system_input_ref']==data['preparation']['inputs']['system_input_ref'],'保留评分不是本批原固定范围')
    packet=read_json(verified_file(home,result['tables']['scoring_packet'][0]))
    require(packet['run_id']==prior['run_id'] and packet['configuration']==data['config']
        and [(x['compound_id'],x['target_id']) for x in packet['pairs']]==[
            (x['compound_id'],x['target_id']) for x in data['planned_pairs']],'原评分组合或顺序已改变')
    return {i:r for i,r in enumerate(packet['pairs'],1) if r['execution']}


def check_retained_active(workflow,manifest,request):
    """保留评分的原登记和最新科研决定在补算期间仍有效。"""
    retained=request.get('retained_scoring')
    if retained:
        previous=request['request']['expected_scoring_run_id']
        require(manifest['runs'].get(previous)==retained,'补算期间原评分登记已改变')
        review=workflow.latest_review(manifest,workflow.run(manifest,previous)['artifact_id'])
        require(not review or review['decision']=='approved','补算期间原评分被暂存或退回')


def validate_retained(home,row,ligand,receptor,box,config,binary):
    """原命令与构象仍需按现准备原件和真实工具指纹独立复验。"""
    ref=row['execution'];value=read_json(verified_file(home,ref))
    command=next(item for item in value['files'] if item['path'].endswith('/command.json'))
    executable=read_json(verified_file(home,command))['executable']
    require(executable['sha256']==file_record(home,binary,'scoring_vina')['sha256'],'原评分使用的Vina已改变')
    actual=validate_pair(home,ref,verified_file(home,executable),ligand,receptor,box,config)
    require(all(actual[k]==row[k] for k in ('state','score','reason_zh')),'原评分与实际构象不同')
    return actual


def derive(root,sid,inputs):
    from .system_qualification_sources import validator,VERSION as QUALIFICATION
    home=Path(root)/'studies'/sid;prep=read_json(verified_file(home,inputs['preparation_run']))
    result=read_json(verified_file(home,inputs['preparation_result']))
    require(prep['module_id']=='A06_PREP' and prep['config'].get('version')==QUALIFICATION
        and prep['study_id']==result['study_id']==sid and prep['run_id']==result['run_id'],'系统评分来源不是实际同研究资格准备')
    def reject(*args):require(False,'系统评分准备协议不能回退')
    validator(root,reject)(prep,result['summary'],result['tables'],result['anomalies'],result['outcome'])
    require(inputs['system_input_ref']==prep['inputs']['system_input_ref'] and inputs['analysis_plan_file']==prep['inputs']['analysis_plan_file'],
        '系统评分固定输入或原方案不同')
    request=read_json(verified_file(home,inputs['scoring_request']))
    require(request['schema_version']==VERSION and request['study_id']==sid and request['human_review_written'] is False
        and request['request_hash']==fingerprint(request['request']) and request['batch_file']==prep['batch_file']
        and request['request']['expected_preparation_run_id']==prep['run_id'],'系统评分缺少实际同批明确授权')
    fixed=read_json(verified_file(home,inputs['system_input_ref']))['payload']
    fact=read_json(verified_file(home,prep['inputs']['qualification_fact']))
    return {'preparation':prep,'preparation_result':result,'input':fixed,'request':request,'config':configuration(prep),
        'compounds':fact['compounds'],'receptors':fact['receptors'],'planned_pairs':result['tables']['planned_pairs']}


def receptor_evidence(row):
    require(row['state']=='ready' and row['quality'] in ('严格','探索'),'系统受体未具备真实资格')
    attempt=row.get('system_qualified_attempt');require(attempt and attempt['assessment']['state']=='ready'
        and attempt['assessment']['quality']==row['quality'],'系统受体资格不能唯一对应实际搜索区域')
    return attempt['evidence']


def expected_rows(home,data,pairs,binary,run_id):
    require(len(pairs)==len(data['planned_pairs']),'系统评分组合数不完整')
    compounds={r['compound_id']:r for r in data['compounds']};receptors={r['target_id']:r for r in data['receptors']};rows=[]
    retained=retained_pairs(home,data)
    for index,(planned,supplied) in enumerate(zip(data['planned_pairs'],pairs),1):
        receptor=receptors[planned['target_id']];row=dict(planned,quality=receptor['quality'],execution=None)
        if planned['state']=='ready':
            ref=supplied.get('execution');prefix=f'runs/A06/{run_id}/system_scoring/scores/pair_{index:06d}/'
            evidence=receptor_evidence(receptor)
            ligand=ligand_record(compounds[planned['compound_id']])
            if evidence.get('version')==layered.VERSION:
                require(not retained,'分层评分不能回退旧版评分')
                rows.append(layer_runner.verify(home,home/prefix,binary,data['config'],row,ligand,evidence,supplied,compounds[row['compound_id']]))
                continue
            if index in retained:
                old=retained[index];require(ref==old['execution'] and receptor['quality']==old['quality'],'原组合评分或质控等级被替换')
                value=validate_retained(home,old,ligand,evidence['receptor'],evidence['box'],data['config'],binary)
            else:
                require(ref and ref['path'].startswith(prefix) and ref['path'].endswith('/execution.json')
                    and '/' not in ref['path'][len(prefix):-len('/execution.json')],'系统评分执行证据不属于实际组合')
                value=validate_pair(home,ref,binary,ligand,evidence['receptor'],evidence['box'],data['config'])
            row.update(state=value['state'],score=value['score'],reason_zh=value['reason_zh'],execution=ref)
        else:require(index not in retained and planned['state']=='NA' and planned['score'] is None and planned['reason_zh'],
            '补算不能使原可评分组合失效或把未核实输入填零')
        rows.append(row)
    require(fingerprint(rows)==fingerprint(pairs),'系统评分与同批实际Top1证据不同')
    return rows


def original_summary(data,rows):
    scored=[r for r in rows if r['state']=='completed']
    return {'science_version':VERSION,'compound_count':len(data['compounds']),'receptor_count':len(data['receptors']),
        'pair_count':len(rows),'ready_input_pairs':sum(r['state']=='ready' for r in data['planned_pairs']),
        'scored_pairs':len(scored),'failed_pairs':sum(r['state']=='failed' for r in rows),'na_pairs':sum(r['state']=='NA' for r in rows),
        'strict_scored_pairs':sum(r['quality']=='严格' for r in scored),'exploratory_scored_pairs':sum(r['quality']=='探索' for r in scored),
        'handoff_blocked':not scored,'automatic_approval':False,'score_unit':'kcal/mol','input_key':data['input']['input_key'],
        'analysis_parameter_hash':data['config']['analysis_parameter_hash'],'source_preparation_run_id':data['preparation']['run_id'],
        'message_zh':'同批真实Vina评分和NA已归档，未生成人工批准' if scored else '本批评分未产生可用结果，失败和NA保留'}


def summary(data, rows):
    """分别统计固定来源行和实际核实结构，不改变组合范围。"""
    from .compound_sources_v2 import structure_counts
    return dict(original_summary(data, rows), **structure_counts(data['compounds']))


def result_tables(data,rows,ref,home=None):
    from .system_preparation_sources import diagnostics
    reasons=diagnostics(data['compounds'],data['receptors'])
    reasons.extend(dict(object_type='pair',object_id=row['compound_id']+' / '+row['target_id'],
        failure_stage='scoring',failure_code='scoring_execution_failed',retryable=False,reason_zh=row['reason_zh'])
        for row in rows if row['state']=='failed')
    if any(item.get('freeze') for item in data['receptors']):
        for diagnostic in reasons:
            if diagnostic['object_type']=='pair' and any(token in diagnostic['reason_zh']
                    for token in ('姿势','原子','Top-1','模式数','构象')):
                diagnostic.update(failure_stage='pose_quality',failure_code='pose_quality_failed')
    result={'scoring_packet':[ref],'plan_scoring_pairs':table_rows(rows),'source_diagnostics':reasons}
    if any('audit' in r for r in rows):
        rejected={r['compound_id']+' / '+r['target_id'] for r in rows if r.get('audit',{}).get('grade')=='D'}
        for item in reasons:
            if item['object_type']=='pair' and item['object_id'] in rejected:
                item.update(failure_stage='pose_quality',failure_code='pose_quality_failed')
        quality={r['target_id']:r for r in data['receptors']}
        result['layered_docking']=[dict(compound_id=r['compound_id'],target_id=r['target_id'],
            grade=r.get('audit',{}).get('grade','NA'),raw_score=r.get('audit',{}).get('raw_score'),
            layer=r.get('audit',{}).get('layer'),reason_zh=r['reason_zh'],
            site_grade=r.get('audit',{}).get('site_grade',quality[r['target_id']].get('site_grade','U')),
            structure_grade=r.get('audit',{}).get('structure_grade',quality[r['target_id']].get('structure_grade','待核')),
            pose_grade=r.get('audit',{}).get('pose_grade','NA')) for r in rows]
        lock=read_json(verified_file(home,data['receptors'][0]['freeze']))
        doc=read_json(verified_file(home,lock['report']))
        result['layered_counts']=layered.statistics(rows,data['compounds'],data['receptors'],doc['pathways'])
    return result


def compute(workflow,sid,run,tools,progress):
    """只计算未完成组合，完成原件先按原命令/输入/Top1复验，失败诊断不变成成功。"""
    home=workflow.location(sid);data=derive(workflow.root,sid,run['inputs']);folder=home/'runs/A06'/run['run_id']/'system_scoring'
    require(data['receptors'] and all(r.get('freeze') for r in data['receptors']),
            '原受体缺少实验位点审核，不能启动新评分')
    executable=check_tools(tools);binary=folder/'software/vina.exe'
    if binary.exists():require(binary.read_bytes()==executable.read_bytes(),'恢复时固定Vina字节已改变')
    else:binary.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(executable,binary)
    implementations=[]
    from . import plan_score_pair
    layered_run=any((r.get('accepted') or {}).get('version')==layered.VERSION for r in data['receptors'])
    extra=(Path(layered.__file__),Path(layer_runner.__file__)) if layered_run else ()
    for path in (Path(__file__),Path(plan_score_pair.__file__),*extra):
        destination=folder/'code'/path.name;destination.parent.mkdir(parents=True,exist_ok=True)
        if destination.exists():require(destination.read_bytes()==path.read_bytes(),'未完成评分的实际实现已改变，不能静默续算')
        else:destination.write_bytes(path.read_bytes())
        implementations.append(file_record(home,destination,'system_scoring_implementation'))
    compounds={r['compound_id']:r for r in data['compounds']};receptors={r['target_id']:r for r in data['receptors']};rows=[];recovered=[]
    retained=retained_pairs(home,data);retained_files=[]
    if layered_run:
        require(not retained,'分层计算不可引用旧评分包')
        def active():
            current=workflow.load(sid)
            require(workflow.active(current,run['run_id']),'评分中输入已改变')
            check_retained_active(workflow,current,data['request'])
        rows=layer_runner.run(home,folder/'scores',data['compounds'],data['receptors'],
            data['planned_pairs'],run['config'],binary,progress,active)
    for index,planned in enumerate([] if layered_run else data['planned_pairs'],1):
        m=workflow.load(sid);require(workflow.active(m,run['run_id']),'评分过程中实际准备或人工决定已改变，停止后续组合')
        check_retained_active(workflow,m,data['request'])
        receptor=receptors[planned['target_id']];row=dict(planned,quality=receptor['quality'],execution=None)
        if planned['state']=='ready':
            evidence=receptor_evidence(receptor);pair_folder=folder/'scores'/f'pair_{index:06d}'
            candidates=list(pair_folder.glob('*/execution.json')) if pair_folder.exists() else []
            require(len(candidates)<=1,'同组合存在多个完整执行结果，不能静默择优')
            if index in retained:
                old=retained[index];ref=old['execution']
                value=validate_retained(home,old,ligand_record(compounds[planned['compound_id']]),
                    evidence['receptor'],evidence['box'],run['config'],binary)
                recovered.append(ref);retained_files.extend([ref,*value['files']])
                progress(f'复用原组合评分记录 {index}/{len(data["planned_pairs"])}')
            elif candidates:
                ref=file_record(home,candidates[0],'scoring_execution')
                value=validate_pair(home,ref,binary,ligand_record(compounds[planned['compound_id']]),evidence['receptor'],evidence['box'],run['config'])
                recovered.append(ref)
            else:
                progress(f'执行本批评分组合 {index}/{len(data["planned_pairs"])}')
                ref=execute_pair(home,pair_folder/new_id('attempt'),binary,ligand_record(compounds[planned['compound_id']]),
                    evidence['receptor'],evidence['box'],run['config']);value=read_json(verified_file(home,ref))
            row.update(state=value['state'],score=value['score'],reason_zh=value['reason_zh'],execution=ref)
        rows.append(row)
    stats=summary(data,rows);matrix=folder/'matrix.csv'
    if matrix.exists():require(matrix.read_text('utf-8-sig')==matrix_csv(rows),'已有评分矩阵与实际组合不一致')
    else:matrix.write_text(matrix_csv(rows),encoding='utf-8-sig',newline='')
    recovery={'schema_version':'A06.system_scoring_recovery.1','study_id':sid,'run_id':run['run_id'],'reused_executions':recovered,
        'only_unfinished_pairs_executed':True,'human_review_written':False}
    if layered_run:
        snapshot=verified_file(home,data['receptors'][0]['freeze']).parent/'completed.json'
        session=read_json(snapshot)['data']
        recovery.update(workers=session['workers'],reused_count=session['reused'])
    recovery_path=folder/'recoveries'/(new_id('recovery')+'.json');write_json(recovery_path,recovery);recovery_ref=file_record(home,recovery_path,'system_scoring_recovery')
    files=[file_record(home,p,'system_scoring_evidence') for p in folder.rglob('*') if p.is_file() and p.name!='packet.json']+retained_files
    packet={'schema_version':VERSION,'study_id':sid,'run_id':run['run_id'],'inputs':run['inputs'],'configuration':run['config'],
        'binary':file_record(home,binary,'scoring_vina'),'pairs':rows,'summary':stats,'matrix_csv':file_record(home,matrix,'scoring_matrix_csv'),
        'files':files,'recovery':recovery_ref,'implementation_files':implementations}
    packet_path=folder/'packets'/(new_id('packet')+'.json');write_json(packet_path,packet);packet_ref=file_record(home,packet_path,'system_scoring_packet')
    return stats,result_tables(data,rows,packet_ref,home),[
        run['batch_file'],*run['parent_validation_records'].values(),*data['preparation_result']['files'],*files,packet_ref]


def validator(root,previous):
    def check(run,stats,tables,anomalies,outcome):
        if run['config'].get('version')!=VERSION:return previous(run,stats,tables,anomalies,outcome)
        home=Path(root)/'studies'/run['study_id'];data=derive(root,run['study_id'],run['inputs'])
        require(run['config']==data['config'] and run.get('execution_protocol')=='ModuleA.system_execution.1'
            and run['parent_runs']=={'A06_PREP':data['preparation']['run_id']} and run['parent_review_ids']=={}
            and run['batch_file']==data['preparation']['batch_file']==data['request']['batch_file']
            and run['parent_validation_records']==data['request']['parent_validation_records'],'系统评分真实准备、回执或参数不同')
        require(len(tables.get('scoring_packet',[]))==1,'系统评分缺少实际执行包')
        ref=tables['scoring_packet'][0];require(ref['path'].startswith(f'runs/A06/{run["run_id"]}/system_scoring/packets/'),'系统评分包路径不同')
        packet=read_json(verified_file(home,ref));require(packet['schema_version']==VERSION and packet['study_id']==run['study_id']
            and packet['run_id']==run['run_id'] and packet['inputs']==run['inputs'] and packet['configuration']==run['config'],'系统评分包归属不同')
        binary=verified_file(home,packet['binary'])
        require(packet['binary']['path']==f'runs/A06/{run["run_id"]}/system_scoring/software/vina.exe','系统评分工具快照位置不同')
        from .plan_quality_engine_v2 import tool_path
        version=subprocess.run([tool_path(binary),'--version'],capture_output=True,text=True,timeout=20)
        require(version.returncode==0 and version.stdout.strip()=='AutoDock Vina v1.2.7','系统评分固定工具版本不同')
        rows=expected_rows(home,data,packet['pairs'],binary,run['run_id']);expected=summary(data,rows)
        require(fingerprint(stats)==fingerprint(expected)==fingerprint(packet['summary'])
            and fingerprint(tables)==fingerprint(result_tables(data,rows,ref,home)) and anomalies==[]
            and outcome==('success' if expected['scored_pairs'] else 'failed'),'系统评分统计或NA与实际构型回算不同')
        require(verified_file(home,packet['matrix_csv']).read_text('utf-8-sig')==matrix_csv(rows),'完整系统评分矩阵与原值不同')
        for source in packet['files']:verified_file(home,source)
        required=[packet['binary'],packet['matrix_csv'],packet['recovery'],*packet['implementation_files']]
        for row in rows:
            for step in row.get('audit',{}).get('attempts',[]):
                execution=step['execution']
                required.extend([execution,*read_json(verified_file(home,execution))['files']])
            if row['execution']:
                required.extend([row['execution'],*read_json(verified_file(home,row['execution']))['files']])
        # 文件角色可不同，实际相对路径、长度和SHA必须完整覆盖本批评分证据。
        actual={(ref['path'],ref['bytes'],ref['sha256']) for ref in packet['files']}
        require(all((ref['path'],ref['bytes'],ref['sha256']) in actual for ref in required),'系统评分包遗漏实际命令、构型或恢复证据')
        recovery=read_json(verified_file(home,packet['recovery']));require(recovery['run_id']==run['run_id']
            and recovery['study_id']==run['study_id'] and recovery['only_unfinished_pairs_executed'] is True
            and recovery['human_review_written'] is False,'系统组合续算证据与本批不同')
        for source in recovery['reused_executions']:
            require(source in [r['execution'] for r in rows if r['execution']],'续算借用了非本批组合')
    return check
