"""将当前 A06 探索补救作为独立归档发布，沿用固定范围和原矩阵导出。"""
from copy import deepcopy

from contracts import fingerprint, require, safe_id
from storage import file_record, new_id, read_json, verified_file, write_json, write_lock
from science_modules.a06 import exploratory_rules as rules, plan_score_pair

INDEX = 'automatic_a06_exploratory_records'
FORMATS = (('heatmap_png','探索补算热图（PNG）'), ('full_heatmap_png','完整热图（PNG）'),
           ('xlsx','完整对接矩阵（Excel）'))


def context(workflow, manifest):
    prep_id = manifest['current'].get('A06_PREP')
    if not prep_id or manifest.get('trashed'):
        return None
    prep = workflow.run(manifest, prep_id)
    if prep['config']['version'] != 'A06.system_qualification.3':
        return None
    score_id = manifest['current'].get('A06')
    score = workflow.run(manifest, score_id) if score_id else None
    if score and score['parent_runs'].get('A06_PREP') != prep_id:
        score = None
    if score and score['config']['version'] != 'A06.system_scoring.3':
        return None
    return prep, score or prep


def current(workflow, manifest, base=None):
    """只查当前已登记版本。源发生变化后旧导出仍可按其编号读取。"""
    if not manifest.get(INDEX):
        return None
    binding = context(workflow, manifest) if base is None else base
    if binding is None:
        return None
    prep, run = binding
    home = workflow.location(manifest['study_id'])
    for ref in reversed(manifest[INDEX]):
        record = read_json(verified_file(home, ref))
        if (record['preparation_run_id'], record['source_run_id']) == (prep['run_id'], run['run_id']):
            require(record['study_id']==manifest['study_id'] and record['schema_version']==rules.VERSION
                    and record['source_run']==manifest['runs'][run['run_id']], '探索归档与现有运行不同')
            for item in {x['run_id']:x for x in binding}.values():
                review=workflow.latest_review(manifest,item['artifact_id'])
                if review and review['decision']!='approved':
                    return None
            return record
    return None


def stage_row(record, row, *, preview=False):
    stage = dict(row, run_id=record['source_run_id'], counts=record['counts'], downloads=[
        {'label_zh': label,
         'url': f"/api/v1/studies/{record['study_id']}/analysis-plan/automatic-pipeline/exploratory/{record['id']}/files/{index}"}
        for index, (_,label) in enumerate(FORMATS)],
        state='complete' if record['counts']['scored_pairs']==record['counts']['pair_count'] else 'partial',
        reason_zh='探索补算已归档。详情见矩阵和图件。')
    stage['evidence']=[{'label_zh':'探索补算','text':line} for line in record['notes']]
    stage['exploratory_id']=record['id']
    stage['heatmap_url']=stage['downloads'][1]['url']+'?inline=1'
    if preview:
        stage['preview']=dict(record['preview'],rows=[
            dict(item,state_zh='探索评分') if item['reason_zh'] in record['notes'] else item
            for item in record['preview']['rows']])
    return stage


def source_data(workflow, manifest, binding):
    home=workflow.location(manifest['study_id'])
    prep, run=binding
    for item in {x['run_id']:x for x in binding}.values():
        review=workflow.latest_review(manifest,item['artifact_id'])
        require(not review or review['decision']=='approved','原准备或评分已有暂存、退回')
    result=workflow.result(manifest,run['run_id'])
    fixed=read_json(verified_file(home,prep['inputs']['system_input_ref']))['payload']
    qualified=read_json(verified_file(home,prep['inputs']['qualification_fact']))
    scoring=run['module_id']=='A06'
    rows=result['tables']['plan_scoring_pairs' if scoring else 'planned_pairs']
    return home, fixed, qualified, result, rows


def append_result(workflow, sid, binding, additions, evidence):
    """仅接受后台重核产生的补算事实，原组合顺序与已成功评分保持。"""
    from science_modules.a06 import system_exports_sources

    if not additions:
        return None
    manifest=workflow.load(sid)
    if saved:=current(workflow,manifest,binding):
        return saved
    home, fixed, _, result, rows=source_data(workflow,manifest,binding)
    prep, run=binding
    keys={(row['compound_id'],row['target_id']) for row in rows if row.get('score') is None}
    require(set(additions)<=keys,'探索补算尝试替换已有评分类别或固定范围')
    identifier=new_id('a06explore')
    folder=home/'decisions/analysis_plans/automatic_exploratory'/identifier
    folder.mkdir(parents=True,exist_ok=False)
    report=deepcopy(result)
    combined=[]; notes=[]
    for original in rows:
        key=(original['compound_id'],original['target_id'])
        detail=additions.get(key)
        row=deepcopy(original)
        if detail:
            row.update(state='completed',state_zh='已评分',score=detail['score'],quality='探索',
                       reason_zh=detail['reason_zh'],execution_path=detail['execution']['path'])
            if detail['reason_zh'] not in notes:
                notes.append(detail['reason_zh'])
        combined.append(row)
    totals={'pair_count':len(combined),'scored_pairs':sum(row['state']=='completed' for row in combined),
            'na_pairs':sum(row['state']=='NA' for row in combined),'failed_pairs':sum(row['state']=='failed' for row in combined)}
    report['summary'].update(totals)
    report['summary']['exploratory_scored_pairs']=sum(row['state']=='completed' and row.get('quality')=='探索' for row in combined)
    report['summary']['handoff_blocked']=not totals['scored_pairs']
    report['tables']['plan_scoring_pairs']=combined
    display_run=dict(run,module_id='A06',config=dict(run['config'],version='A06.system_scoring.3'))
    view=system_exports_sources.build_view(display_run,report,fixed)
    view['scope_note_zh']='探索补算 · '+ '。'.join(notes)
    produced=system_exports_sources.export(view,folder)
    files=[file_record(home,produced[key],'automatic_a06_exploratory') for key,_ in FORMATS]
    for ref in evidence:
        verified_file(home,ref)
    facts=folder/'facts.json'
    write_json(facts,{'policy':rules.VERSION,'evidence':evidence,'additions':list(additions.values()),'view':view})
    compounds={r['compound_id']:r.get('name_zh') or r.get('name') or r['compound_id'] for r in fixed['compounds']}
    targets={r['target_id']:r['symbol'] for r in fixed['receptors']}
    preview=[{'compound':compounds[r['compound_id']], 'receptor':targets[r['target_id']],
              'score':r['score'], 'state_zh':'已评分' if r['state']=='completed' else 'NA',
              'reason_zh':r['reason_zh']} for r in combined[:20]]
    with write_lock(workflow.root):
        manifest=workflow.load(sid)
        require(context(workflow,manifest)==binding,'补算发布前当前固定准备或评分已经改变')
        if saved:=current(workflow,manifest,binding):
            return saved
        source_data(workflow,manifest,binding)
        with workflow.handoff_read_cache():
            require(all(workflow.active(manifest,r['run_id']) for r in binding),'补算发布前原运行已失效')
        record={'schema_version':rules.VERSION,'id':identifier,'study_id':sid,'source_run_id':run['run_id'],
                'preparation_run_id':prep['run_id'],'source_run':manifest['runs'][run['run_id']],
                'counts':totals,'notes':notes,'files':files,'facts':file_record(home,facts,'exploratory_facts'),
                'preview':{'rows':preview,'total':len(combined)}}
        path=folder/'record.json'; write_json(path,record)
        manifest.setdefault(INDEX,[]).append(file_record(home,path,'automatic_a06_exploratory_record'))
        workflow.save(manifest)
    return record


def download(workflow,sid,identifier,index):
    safe_id(identifier,'a06explore')
    manifest=workflow.load(sid)
    home=workflow.location(sid)
    tail=f'/{identifier}/record.json'
    ref=next((r for r in manifest.get(INDEX,[]) if r['path'].endswith(tail)),None)
    if ref is None or index not in range(len(FORMATS)):
        raise FileNotFoundError(identifier)
    record=read_json(verified_file(home,ref))
    require(record['id']==identifier and record['study_id']==sid and record['schema_version']==rules.VERSION,
            '探索图件归属不同')
    file=record['files'][index]
    return verified_file(home,file),file


def inspect_execution(home, ref):
    """验证原工具命令与第一构象，必要时只复核轻微氢原子越界。"""
    value=read_json(verified_file(home,ref))
    command_ref=next(i for i in value['files'] if i['role']=='scoring_command')
    command=read_json(verified_file(home,command_ref))
    validate=plan_score_pair.validate
    validate(home,ref,verified_file(home,command['executable']),command['ligand'],command['receptor'],
             command['box'],command['configuration'])
    details=None
    if value['failure_kind']=='invalid_output' and value.get('pose'):
        details=rules.assess_execution(verified_file(home,command['ligand']).read_text('ascii'),
            verified_file(home,value['pose']).read_text('ascii'),command['box'],command['configuration'],value)
    return value,command,details


def run(workflow,sid,tools,progress):
    """先复用实际原评分；仅在归档的参考结构满足探索口径时计算新组合。"""
    from .system_execution import require_batch
    from science_modules.a06 import system_scoring_sources as scoring
    from science_modules.a06.exploratory_preparation import reference_attempt
    from science_modules.a06.plan_scoring_inputs import ligand_record

    manifest=workflow.load(sid); binding=context(workflow,manifest)
    if not binding:
        return None
    if saved:=current(workflow,manifest,binding):
        return saved
    home,_,qualified,result,rows=source_data(workflow,manifest,binding)
    if all(row.get('score') is not None for row in rows):
        return None
    prep,base=binding
    batch,_=require_batch(workflow,manifest,prep['batch_file'])
    require(batch.get('automation_file'),'探索补算仅可用于自动分析归档')
    source=read_json(verified_file(home,prep['inputs']['source_preparation_fact']))
    original_binary=verified_file(home,source['vina_binary'])
    source_receptors={r['target_id']:r for r in source['connection']['receptors']}
    preparations={r['target_id']:r for r in qualified['receptors']}
    ligands={r['compound_id']:r for r in qualified['compounds'] if r['state']=='ready'}
    original={}
    if base['module_id']=='A06':
        packet=read_json(verified_file(home,result['tables']['scoring_packet'][0]))
        original={(r['compound_id'],r['target_id']):r.get('execution') for r in packet['pairs']}
    additions={}; files=[]; references={}; config=scoring.configuration(prep)
    for row in rows:
        c,t=row['compound_id'],row['target_id']
        if row['score'] is not None or c not in ligands:
            continue
        receptor=preparations[t]; reference_info=None
        ref=original.get((c,t))
        if ref is None and receptor['state']=='NA':
            if t not in references:
                references[t]=reference_attempt(home,receptor,source_receptors[t],prep['config'],original_binary,progress)
            if not references[t]:
                continue
            actual, reference_info, reference_files=references[t]
            ligand=ligand_record(ligands[c])
            session=fingerprint((rules.VERSION,base['run_id'],ligand,actual['receptor'],actual['box']))
            work=home/'decisions/analysis_plans/automatic_exploratory/executions'/session
            binary=work/'vina.exe'
            executable=scoring.check_tools(tools)
            require(executable.read_bytes()==original_binary.read_bytes(),'探索补算的当前 Vina 与固定工具不同')
            if not binary.is_file():
                work.mkdir(parents=True,exist_ok=True); binary.write_bytes(executable.read_bytes())
            require(binary.read_bytes()==executable.read_bytes(),'探索补算工具已经改变')
            archived=list(work.glob('attempt_*/execution.json'))
            require(len(archived)<=1,'探索组合存在多份完整执行记录')
            ref=(file_record(home,archived[0],'scoring_execution') if archived else
                 plan_score_pair.execute(home,work/new_id('attempt'),binary,ligand,actual['receptor'],actual['box'],config))
            progress('探索评分 '+c+' / '+t)
        if ref:
            execution,_,relaxed=inspect_execution(home,ref)
            if relaxed or (reference_info and execution['state']=='completed'):
                reason=reference_info['reason_zh'] if reference_info else ''
                if relaxed:
                    tolerance=f"单个氢原子越界 {relaxed['atom']['distance_A']:.3f} Å，探索容差 {rules.HYDROGEN_LIMIT:.2f} Å"
                    reason='；'.join(x for x in (reason,tolerance) if x)
                additions[c,t]={'compound_id':c,'target_id':t,'score':(relaxed or execution)['score'],
                                'reason_zh':reason,'execution':ref,'reference':reference_info,'boundary':relaxed}
                files += [ref,*execution['files']]
                if reference_info:
                    files += reference_files
    return append_result(workflow,sid,binding,additions,files)
