"""受体审核与冻结。只在后台读取大型原件，浏览器提交范围和审核行编号。"""
from uuid import uuid4
from contracts import fingerprint, require
from storage import file_record, read_json, verified_file, write_json, now
from science_modules.a06 import site_policy as policy, layered
from . import automatic_pipeline as auto, joint_trial as joint


def context(settings,sid,tid=None,full=False):
    """独立试跑与正式输入使用不同的命名空间。"""
    if tid:
        home,w,m,row,plan,a05=joint.inputs(settings,sid,tid,full=full)
        return dict(home=home,base=home/'sites',run_id=tid,key=home.name,plan=plan,
                    context_hash=fingerprint([sid,tid,home.name,policy.VERSION]),historical=(home/'published.json').exists(),
                    data=(w,m,row,a05))
    from .kernel import Kernel,full_workflow
    from . import system_decisions as decisions
    w=full_workflow(settings.data_root) if full else Kernel(settings).workflow()
    m=w.load(sid)
    home=w.location(sid)
    if m.get('layer_trials') and not m.get('trashed'):
        from .layer_archive import context as archived
        return archived(w, m, home, full)
    history=bool(m['current'].get('A06'))
    wait=dict(historical=history,reason_zh='等待自动分析固定 A03 成分和 A04 受体。')
    if not m.get('trashed') and not m.get(auto.INDEX):
        from . import system_execution
        for batch in reversed(m.get(system_execution.BATCHES,[])):
            header=read_json(verified_file(home,batch))
            if header.get('foundation_stage') or header.get('automation_file'):
                continue
            run=header['batch_id']
            base=home/'decisions/analysis_plans/system_batches'/run/'sites'
            if header.get('preparation_protocol')!='A06.system_preparation.3':
                return dict(historical=True,reason_zh='旧版结构协议仅可查看，请按当前方案新建批次。')
            for source in reversed(m.get(decisions.INDEX,[])):
                record=read_json(verified_file(home,source))
                if record['stage']!='A06_INPUT' or record['batch_id']!=run:
                    continue
                if any(m['current'].get(k)!=v for k,v in record['binding']['parent_runs'].items()):
                    return wait
                if not (base/'current.json').exists() and any(
                    (v:=read_json(verified_file(home,f)))['batch_id']==run and v['stage']=='A06_PREP'
                    and v['state']=='completed' for f in m.get(system_execution.EVENTS,[])):
                    return dict(historical=True,reason_zh='旧批次仅可查看，请按当前方案新建批次。')
                packet,plan=record['payload'],None
                if full:
                    from science_modules.a06.system_preparation import read_input
                    packet,plan=read_input(w,m,source,batch)
                return dict(home=home,base=base,run_id=run,historical=history,plan=plan,packet=packet,w=w,
                    system_batch=True,preferences={},context_hash=fingerprint([sid,run,source,batch,policy.VERSION]))
            break
    if not m.get(auto.INDEX) or m.get('trashed'):
        return wait
    ref=m[auto.INDEX][-1]
    intent=auto.read_intent(w,m,ref)
    run=intent['run_id']
    value=auto._state(w,intent)
    stage=value['stages'].get('A06_INPUT',{})
    if stage.get('state') not in auto.ACCEPTED or not stage.get('evidence'):
        return wait
    did=stage['evidence'][0]['text']
    for source in reversed(m.get(decisions.INDEX,[])):
        record=read_json(verified_file(home,source))
        if record.get('decision_id')==did and record['stage']=='A06_INPUT':
            break
    else:
        return wait
    if any(m['current'].get(k)!=v for k,v in record['binding']['parent_runs'].items()):
        return wait
    base=auto._folder(w,sid,run)/'sites'
    if value['state']=='running' and not value.get('awaiting_sites') and not (base/'current.json').exists():
        return wait
    if not (base/'current.json').exists() and (value['state'] in ('complete','partial') or not value.get('awaiting_sites')):
        return dict(historical=True,reason_zh='旧批次只读。请按当前方案启动新批次，再核查结合口袋。')
    batch=record['binding']['batch_file']
    if full:
        from science_modules.a06.system_preparation import read_input
        packet,plan=read_input(w,m,source,batch)
        require(packet==record['payload'] and packet['plan_ref']==intent['plan_file'],'本批方案已变化')
    else:
        packet,plan=record['payload'],None
    return dict(home=home,base=base,run_id=run,historical=history,plan=plan,packet=packet,w=w,
                preferences=intent.get('a06_backup',{}).get('priorities',{}),
                context_hash=fingerprint([sid,run,source,ref,policy.VERSION]))


def load(ctx):
    """读取当前指针，所有归档按指纹取回。"""
    path=ctx['base']/'current.json'
    state=read_json(path) if path.exists() else {}
    if state:
        require(state['context_hash']==ctx['context_hash'],'上游资料已变，请刷新')
    return state


def save(ctx,state):
    write_json(ctx['base']/'current.json',state,replace=True)


def archive(ctx,folder,name,data):
    path=folder/(name+'.json')
    write_json(path,data)
    return file_record(ctx['home'],path,'pocket_'+name)


def review(ctx,state):
    doc=read_json(verified_file(ctx['home'],state['report']))
    require(doc['context_hash']==ctx['context_hash'] and doc['request']==state['request']
            and doc.get('mode')==state.get('mode') and doc['version']==(layered.VERSION if state.get('mode') else policy.VERSION),'审核表不属于当前输入')
    return doc


def info(ctx,active):
    """页面不接收可编辑的坐标、模型、文件路径或科学判定。"""
    out=dict(layered_version=layered.VERSION,state='waiting',historical=ctx['historical'],context_hash=ctx.get('context_hash',''),
             strategies=[],choices={},required_choices=[],rows=[],counts=dict.fromkeys(
             ('total','a','b','insufficient','quality','included','excluded','pairs'),0),
             review_hash='',can_freeze=False,reason_zh=ctx.get('reason_zh',''))
    if 'base' not in ctx:
        return out
    if ctx.get('archive'):
        out['archive'] = True
    state=load(ctx)
    if not state:
        return dict(out,state='ready')
    if state.get('reports') or state.get('previous'):
        from .layer_report import available
        out['reports'] = available(ctx, state)
    if state.get('mode'):
        out.update(mode=state['mode'],job=state['job'],active=bool(active))
        from science_modules.a06.layer_runner import status
        out.update(status(ctx,state))
    phase=state['state']
    if 'lock' in state and phase!='completed':
        phase='frozen'
        if active:
            out['reason_zh']='正在按冻结口袋计算。'
    if phase=='running' and not active:
        phase='failed'
    out.update(state=phase,strategies=state['strategies'],
               reason_zh=out['reason_zh'] or state.get('message',''))
    if 'report' not in state:
        return out
    doc=review(ctx,state)
    if state.get('previous'):
        out['supplement']=True
        if not state.get('lock'):
            parent=read_json(verified_file(ctx['home'],state['previous']))
            out['fixed_choices']=parent.get('choices',{})
    if doc.get('mode'):
        out['pathways']=doc.get('pathways',{})
        out['compound_count']=doc['compound_count']
        out['extendable']=bool(state.get('scores') and phase=='completed')
    choices=state.get('choices',{})
    view=policy.summarize(doc['rows'],doc['strategies'],doc['compound_count'],choices,mode=doc.get('mode'))
    rows=[{k:v for k,v in row.items() if k not in (
        'receptor','reference_check','ccd','environment','box','predicted_residues','geometry')} for row in view['rows']]
    rows.sort(key=lambda row:(row['symbol'],not row['eligible'],row['grade'] not in ('A','B'),row['rank'] or 0))
    if state.get('mode') and 'lock' in state:
        actual=len(view['selected'])
        view['counts'].update(included=actual,excluded=view['counts']['total']-actual,pairs=actual*doc['compound_count'])
    if phase=='completed' and state.get('scores'):
        packet=read_json(verified_file(ctx['home'],state['scores']))
        require(packet['data']['lock']==state['lock'] and packet['digest']==fingerprint(packet['data']),'评分归档不符')
        if out.get('live'):
            from science_modules.a06.protein_heatmap import identifiers, protein_info, annotated_targets
            data=packet['data']
            cs={row['compound_id']:row for row in data['compounds']}
            rs={row['target_id']:row for row in annotated_targets(data['receptors'],doc['rows'])}
            for item in out['live']['items']:
                compound=cs[item['compound_id']]
                code,group=protein_info(rs[item['target_id']])
                item.update(cid=identifiers(compound),uniprot=code,protein_group=group)
    if not view['counts']['included']:
        out.update(reason_zh='没有符合当前策略和质控要求的位点。本批未启动对接。')
    return dict(out,rows=rows,choices=choices,review_hash=fingerprint(doc),counts=view['counts'],
                required_choices=view['required_choices'],can_freeze=bool(view['counts']['pairs'] and (phase=='review' or (phase=='frozen' and not active))))


def request(ctx,body,submit):
    """先保存本轮完整选择再入队，审核表变更时拒绝冻结。"""
    require('base' in ctx and body.get('context_hash')==ctx['context_hash'],'输入已改变，请刷新')
    action=body.get('action')
    previous=load(ctx)
    if action=='prepare' and previous.get('previous') and not previous.get('lock'):
        previous=read_json(verified_file(ctx['home'],previous['previous']))
        body=dict(body,previous_job=previous['job'])
    extending=previous.get('state')=='completed'
    if extending:
        require(previous.get('mode') and previous.get('scores') and action=='prepare'
                and body.get('previous_job')==previous['job'],'本次口袋已冻结并使用')
    keys={'action','context_hash'} | ({'trial_id'} if 'key' in ctx else set())
    if action=='prepare':
        mode=body.get('mode')
        require(not ctx.get('archive') or mode, '独立试跑必须选用分层模式')
        if mode is not None:
            layered.rules(mode)
            keys.add('mode')
        if extending:
            keys.add('previous_job')
            parent=review(ctx,previous)
            previous_lock=read_json(verified_file(ctx['home'],previous['lock']))
            require(len(previous_lock['selected'])<parent['counts']['total'] and
                    (mode!=previous['mode'] or len(previous_lock['selected'])<parent['counts']['included']),
                    '所选模式没有待补算的蛋白')
            require(mode and layered.MODES.index(mode)>=layered.MODES.index(previous['mode'])
                    and body['strategies']==previous['strategies'],'补算不得改变已选策略或缩小模式')
        require(set(body)==keys|{'strategies'} and (extending or not previous.get('lock')),'冻结后不能切换策略')
        options=policy.strategies(body['strategies'])
        job=uuid4().hex[:16]
        folder=ctx['base']/job
        folder.mkdir(parents=True,exist_ok=False)
        state=dict(context_hash=ctx['context_hash'],job=job,strategies=options,state='running')
        if mode:
            state['mode']=mode
        if extending:
            state['previous']=archive(ctx,folder,'previous',previous)
            state['choices']=previous.get('choices',{})
        state['request']=archive(ctx,folder,'request',dict(state,version=layered.VERSION if mode else policy.VERSION,created=now()))
    else:
        require(action=='freeze' and set(body)==keys|{'choices','review_hash'} and (previous.get('state')=='review' or previous.get('lock')),
                '请先核查口袋')
        doc=review(ctx,previous)
        if previous.get('previous'):
            require(all(body['choices'].get(k)==v for k,v in previous.get('choices',{}).items()),'已有选择不可更换')
        frozen=policy.seal(doc,body['choices'])
        require(frozen['review_hash']==body['review_hash'],'审核表已更新')
        job=previous['job']
        record=dict(frozen,report=previous['report'],created=now(),context_hash=ctx['context_hash'])
        if previous.get('lock'):
            lock=previous['lock']
            saved=read_json(verified_file(ctx['home'],lock))
            require(all(saved[k]==v for k,v in frozen.items()),'不能更换已冻结的位点')
        else:
            lock=archive(ctx,ctx['base']/job,'freeze_'+uuid4().hex[:8],record)
        state=dict(previous,state='frozen',lock=lock,choices=body['choices'],message='已冻结，未完成时只能按原位点继续。')
    save(ctx,state)
    payload=dict(run_id=ctx['run_id'],site_job=job,site_action=action)
    if action=='freeze':
        if state.get('mode'):
            write_json(ctx['base']/job/'pause.json',dict(paused=False),replace=True)
        payload['site_resume']=uuid4().hex
    if 'key' in ctx:
        payload['key']=ctx['key']
    try:
        return submit(payload)
    except Exception:
        save(ctx,previous)
        raise

def pathways(ctx,settings,sid,targets):
    """只在准备时读取已归档结果，固定本批有对应受体的通路。"""
    if 'pathway_tables' in ctx:
        tables = ctx.pop('pathway_tables')
    elif 'key' in ctx:
        import json
        from .independent_a05 import get_result, read_checked
        folder,result=get_result(settings,sid,ctx['run_id'])
        tables=json.loads(read_checked(folder,result['files']['statistics']))['tables']
    else:
        workflow=ctx['w']
        m=workflow.load(sid)
        rid=m['current'].get('A05')
        if not rid or not workflow.active(m,rid):
            return {}
        tables=workflow.result(m,rid)['tables']
    out={}
    for name,records in tables.items():
        if not name.endswith('_significant'):
            continue
        for row in records:
            hits=sorted(set(str(row.get('gene_symbols','')).split('/')) & targets)
            if hits and row.get('ID'):
                out[row['ID']+' '+row.get('Description','')]=hits
    return out


def prepare(ctx,state,tools,progress,settings=None,sid=None):
    from .automatic_science import _configure_p2rank_java,_prime_rcsb_trust
    from science_modules.a06 import site_screen,source_preparation as engine,system_preparation_sources as adapter
    from hashlib import sha256
    home,plan=ctx['home'],ctx['plan']
    path=ctx['base']/state['job']
    folder=path/uuid4().hex[:8]
    config=adapter.configuration(plan)
    if 'key' in ctx:
        w,m,row,_=ctx['data']
        receptors,_,_=joint.network(home,row['intersection'],plan)
        compounds,_=joint.compounds(w,m,row,plan)
        scope=ctx['key']
    else:
        packet=ctx['packet']
        receptors,compounds,scope=packet['receptors'],packet['compounds'],packet['input_key']
    if 'key' not in ctx or not all((home/f'source{i}.json').exists() for i in (2,3)):
        _prime_rcsb_trust(progress)
    mode=state.get('mode')
    if mode in ('standard','extended') or set(state['strategies'])-{'experimental'}:
        _configure_p2rank_java(progress)
    rows,objects=[],[]
    from science_modules.a06.layer_cache import snapshot,tool_signature
    shared=[]
    binary_hash=sha256(engine._version(tools).read_bytes()).hexdigest()
    tool_id=tool_signature(tools) if mode else None
    if state.get('previous'):
        from .layer_extension import previous
        prior,old=previous(ctx,state)
        original=review(ctx,prior)
        shared.extend(original['files'])
    for i,item in enumerate(receptors):
        location=folder/str(i)
        target=item['target_id']
        if state.get('previous') and (target in old['selected'] or mode==prior['mode']):
            objects.append(original['objects'][i])
            rows.extend(r for r in original['rows'] if r['target_id']==target)
            continue
        pref=(joint.PREFERENCES if 'key' in ctx else ctx['preferences']).get(target)
        subset=dict(compounds=[],receptors=[item],source_identities={})
        name='source'+str(i+2)
        if ctx.get('archive'):
            conn=ctx['sources'][target]
        elif 'key' in ctx and (home/(name+'.json')).exists():
            conn=joint.checkpoint(home,name,[subset,pref],None)
        else:
            def connect():
                return engine.connect(home,subset,location/'raw',progress,retry_requests=True,
                                   backup_options=pref or {},backup_only=bool(pref)),location/'raw'
            if mode:
                conn,files=snapshot(home,'source',[subset,pref],connect,
                    lambda obj:obj['receptors'][0]['state']=='connected',progress)
                shared.extend(files)
            else:
                conn,_=connect()
        require(conn['receptors'][0]['target_id']==target,'来源对应的受体不同')
        if mode:
            def screen():
                return site_screen.screen(home,location/'screen',tools,config,conn,state['strategies'],progress,mode),location/'screen'
            (found,proofs),evidence=snapshot(home,'site',[conn,layered.rules(mode),state['strategies'],config,
                       binary_hash,tool_id],screen,lambda obj:any(r.get('receptor') for r in obj[0]),progress)
            shared.extend(evidence)
        else:
            found,proofs=site_screen.screen(home,location,tools,config,conn,state['strategies'],progress)
        if mode:
            for candidate in found:
                candidate['structure_grade']=layered.structure_status(candidate,mode)
        objects.append(dict(connection=conn,proofs=proofs))
        rows.extend(found)
    counts=policy.summarize(rows,state['strategies'],len(compounds),mode=mode)['counts']
    files=[file_record(home,f,'pocket_evidence') for f in sorted(folder.rglob('*')) if f.is_file()]
    if mode:
        files=list({r['path']:r for r in shared+files}.values())
    report=dict(version=policy.VERSION,request=state['request'],context_hash=ctx['context_hash'],input_key=scope,
                strategies=state['strategies'],rows=rows,objects=objects,compound_count=len(compounds),
                counts=counts,config=config,vina_sha256=binary_hash,
                files=files,created=now())
    if mode:
        report.update(mode=mode,rules=layered.rules(mode),version=layered.VERSION,
                      pathways=pathways(ctx,settings,sid,{r['symbol'] for r in receptors}))
    return archive(ctx,folder,'review',report)


def trial(ctx,state,settings,progress):
    from .automatic_pipeline import _label,_intake
    from science_modules.a06 import site_screen,system_preparation_sources as adapter,source_preparation as engine
    home,plan=ctx['home'],ctx['plan']
    w,m,row,a05=ctx['data']
    tools=settings.science_tools_root
    items,summary,issues=joint.network(home,row['intersection'],plan)
    selected,ids=joint.compounds(w,m,row,plan)
    lock=state['lock']
    _,receptors=site_screen.verified(home,lock,ctx['key'],adapter.configuration(plan),items,engine._version(tools))
    compounds,_,config,binary=joint.prepare(home,tools,plan,selected,[],ids,progress)
    scores=joint.score(home,compounds,receptors,config,binary,plan,progress,site_lock=lock)
    data=joint.exports(home,_label(_intake(w,m)),row,compounds,receptors,scores,summary,issues,a05)
    data.update(site_policy=layered.VERSION if state.get('mode') else policy.VERSION,freeze=lock)
    latest=joint.inputs(settings,m['study_id'],ctx['run_id'],full=True)
    require(latest[0]==home and latest[-1]==a05,'试跑期间输入已改变')
    archive(ctx,ctx['base']/state['job'],'result',dict(data=data,digest=fingerprint(data)))
    return dict(run_id=ctx['run_id'],state='complete' if data['scored']==4 else 'partial')


def control(ctx,body):
    state=load(ctx)
    require(set(body)=={'context_hash','job','action'}|({'trial_id'} if 'key' in ctx else set())
            and state.get('mode') and state.get('lock') and state['state']=='frozen'
            and body['context_hash']==ctx['context_hash'] and state['job']==body['job'],'请刷新当前对接任务')
    path=verified_file(ctx['home'],state['lock']).parent/'pause.json'
    write_json(path,dict(paused=body['action']=='pause'),replace=True)
    return dict(paused=body['action']=='pause')


def execute(settings,sid,payload,progress):
    """同一工作台任务队列中分开审核和计算。"""
    tid=payload['run_id'] if 'key' in payload else None
    progress('核查本批研究原件与固定输入')
    ctx=context(settings,sid,tid,True)
    require(ctx.get('run_id')==payload['run_id'] and ctx.get('key')==payload.get('key'),'上游输入已变化')
    state=load(ctx)
    progress('核查本批方案与位点证据')
    require(state.get('job')==payload['site_job'],'口袋审核已被替换')
    request=read_json(verified_file(ctx['home'],state['request']))
    require(request.get('mode')==state.get('mode') and all(request[k]==state[k] for k in ('job','strategies','context_hash')),'策略指纹已改变')
    require(request.get('previous')==state.get('previous'),'补算批次与原批次不符')
    tools=settings.science_tools_root
    try:
        if payload['site_action']=='prepare':
            require('lock' not in state,'口袋已冻结')
            ref=prepare(ctx,state,tools,progress,settings,sid)
            require(context(settings,sid,tid).get('context_hash')==ctx['context_hash'] and load(ctx)==state,'输入已变更')
            state=dict(state,state='review',report=ref,message='请查看口袋审核表。')
            save(ctx,state)
            if not state.get('mode') or not review(ctx,state)['counts']['included']:
                return dict(run_id=ctx['run_id'],state='paused',message_zh='请查看口袋审核表。')
            doc=review(ctx,state)
            summary=policy.summarize(doc['rows'],doc['strategies'],doc['compound_count'],mode=doc['mode'])
            if not summary['selected'] or (state.get('previous') and summary['required_choices']):
                return dict(run_id=ctx['run_id'],state='paused',message_zh='请为存在多个可用位点的蛋白选择口袋。')
            frozen=policy.seal(doc,{})
            lock=archive(ctx,ctx['base']/state['job'],'freeze_'+uuid4().hex[:8],
                         dict(frozen,report=ref,created=now(),context_hash=ctx['context_hash']))
            state=dict(state,state='frozen',lock=lock,choices={},message='已冻结唯一位点。存在歧义的蛋白单独待核。')
            save(ctx,state)
        require('lock' in state and payload['site_action'] in ('prepare','freeze'),'未冻结口袋')
        if state.get('previous'):
            from .layer_extension import extend
            result=extend(ctx,state,progress,tools)
        elif ctx.get('archive'):
            from .layer_archive import score
            result=score(ctx,state,progress,tools)
        elif tid:
            result=trial(ctx,state,settings,progress)
        elif ctx.get('system_batch'):
            from . import system_pipeline
            saved=system_pipeline.execute(ctx['w'],sid,dict(batch_id=ctx['run_id']),tools=tools,
                                          progress=progress,site_lock=state['lock'])
            require(saved['state']=='awaiting_report_review','系统批次尚未完成')
            result=dict(run_id=ctx['run_id'],state='complete')
        else:
            result=auto.execute(ctx['w'],sid,ctx['run_id'],tools=tools,progress=progress,site_lock=state['lock'])
            require(result['stages']['A06']['state'] in auto.ACCEPTED|{'partial'},
                    result['stages']['A06_PREP']['reason_zh']+' · '+result['stages']['A06']['reason_zh'])
        if state.get('mode'):
            path=verified_file(ctx['home'],state['lock']).parent/'completed.json'
            from .layer_report import publish
            progress('复验冻结口袋和评分，生成 A07 分层报告')
            scored=dict(state,scores=file_record(ctx['home'],path,'layered_scores'))
            reports=publish(ctx,scored,review(ctx,state),sid)
            require(load(ctx)==state,'生成报告期间批次已改变')
            state=dict(scored,reports=reports)
        save(ctx,dict(state,state='completed',message='补算已另存，原报告保持不变。' if state.get('previous') else '已按冻结位点执行。'))
        return result
    except Exception as exc:
        if load(ctx)==state:
            save(ctx,dict(state,state='failed',message='本次核查或计算未完成。'+str(exc)[:240]))
        raise
