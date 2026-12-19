"""受体审核与冻结。只在后台读取大型原件，浏览器提交范围和审核行编号。"""
from uuid import uuid4
from contracts import fingerprint, require
from storage import file_record, read_json, verified_file, write_json, now
from science_modules.a06 import site_policy as policy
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
    if value['state']=='running' and not value.get('awaiting_sites'):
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
            and doc['version']==policy.VERSION,'审核表不属于当前输入')
    return doc


def info(ctx,active):
    """页面不接收可编辑的坐标、模型、文件路径或科学判定。"""
    out=dict(state='waiting',historical=ctx['historical'],context_hash=ctx.get('context_hash',''),
             strategies=[],choices={},required_choices=[],rows=[],counts=dict.fromkeys(
             ('total','a','b','insufficient','quality','included','excluded','pairs'),0),
             review_hash='',can_freeze=False,reason_zh=ctx.get('reason_zh',''))
    if 'base' not in ctx:
        return out
    state=load(ctx)
    if not state:
        return dict(out,state='ready')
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
    choices=state.get('choices',{})
    view=policy.summarize(doc['rows'],doc['strategies'],doc['compound_count'],choices)
    rows=[{k:v for k,v in row.items() if k not in (
        'receptor','reference_check','ccd','environment','box','predicted_residues')} for row in view['rows']]
    rows.sort(key=lambda row:(row['symbol'],not row['eligible'],row['grade'] not in ('A','B'),row['rank'] or 0))
    if not view['counts']['included']:
        out.update(reason_zh='没有同时符合实验证据和质控要求的位点。本批未启动对接。')
    return dict(out,rows=rows,choices=choices,review_hash=fingerprint(doc),counts=view['counts'],
                required_choices=view['required_choices'],can_freeze=bool(view['counts']['pairs'] and (phase=='review' or (phase=='frozen' and not active))))


def request(ctx,body,submit):
    """先保存本轮完整选择再入队，审核表变更时拒绝冻结。"""
    require('base' in ctx and body.get('context_hash')==ctx['context_hash'],'输入已改变，请刷新')
    action=body.get('action')
    previous=load(ctx)
    require(previous.get('state')!='completed','本次口袋已冻结并使用')
    keys={'action','context_hash'} | ({'trial_id'} if 'key' in ctx else set())
    if action=='prepare':
        require(set(body)==keys|{'strategies'} and not previous.get('lock'),'冻结后不能切换策略')
        options=policy.strategies(body['strategies'])
        job=uuid4().hex[:16]
        folder=ctx['base']/job
        folder.mkdir(parents=True,exist_ok=False)
        state=dict(context_hash=ctx['context_hash'],job=job,strategies=options,state='running')
        state['request']=archive(ctx,folder,'request',dict(state,version=policy.VERSION,created=now()))
    else:
        require(action=='freeze' and set(body)==keys|{'choices','review_hash'} and (previous.get('state')=='review' or previous.get('lock')),
                '请先核查口袋')
        doc=review(ctx,previous)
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
        payload['site_resume']=uuid4().hex
    if 'key' in ctx:
        payload['key']=ctx['key']
    try:
        return submit(payload)
    except Exception:
        save(ctx,previous)
        raise

def prepare(ctx,state,tools,progress):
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
    if set(state['strategies'])-{'experimental'}:
        _configure_p2rank_java(progress)
    rows,objects=[],[]
    for i,item in enumerate(receptors):
        location=folder/str(i)
        target=item['target_id']
        pref=(joint.PREFERENCES if 'key' in ctx else ctx['preferences']).get(target)
        subset=dict(compounds=[],receptors=[item],source_identities={})
        name='source'+str(i+2)
        if 'key' in ctx and (home/(name+'.json')).exists():
            conn=joint.checkpoint(home,name,[subset,pref],None)
        else:
            conn=engine.connect(home,subset,location/'raw',progress,retry_requests=True,
                                backup_options=pref or {},backup_only=bool(pref))
        require(conn['receptors'][0]['target_id']==target,'来源对应的受体不同')
        found,proofs=site_screen.screen(home,location,tools,config,conn,state['strategies'],progress)
        objects.append(dict(connection=conn,proofs=proofs))
        rows.extend(found)
    counts=policy.summarize(rows,state['strategies'],len(compounds))['counts']
    files=[file_record(home,f,'pocket_evidence') for f in sorted(folder.rglob('*')) if f.is_file()]
    report=dict(version=policy.VERSION,request=state['request'],context_hash=ctx['context_hash'],input_key=scope,
                strategies=state['strategies'],rows=rows,objects=objects,compound_count=len(compounds),
                counts=counts,config=config,vina_sha256=sha256(engine._version(tools).read_bytes()).hexdigest(),
                files=files,created=now())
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
    data.update(site_policy=policy.VERSION,freeze=lock)
    latest=joint.inputs(settings,m['study_id'],ctx['run_id'],full=True)
    require(latest[0]==home and latest[-1]==a05,'试跑期间输入已改变')
    archive(ctx,ctx['base']/state['job'],'result',dict(data=data,digest=fingerprint(data)))
    return dict(run_id=ctx['run_id'],state='complete' if data['scored']==4 else 'partial')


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
    require(all(request[k]==state[k] for k in ('job','strategies','context_hash')),'策略指纹已改变')
    tools=settings.science_tools_root
    try:
        if payload['site_action']=='prepare':
            require('lock' not in state,'口袋已冻结')
            ref=prepare(ctx,state,tools,progress)
            require(context(settings,sid,tid).get('context_hash')==ctx['context_hash'] and load(ctx)==state,'输入已变更')
            save(ctx,dict(state,state='review',report=ref,message='请查看口袋审核表。'))
            return dict(run_id=ctx['run_id'],state='paused',message_zh='请查看口袋审核表。')
        require(payload['site_action']=='freeze' and 'lock' in state,'未冻结口袋')
        if tid:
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
        save(ctx,dict(state,state='completed',message='已按冻结位点执行。'))
        return result
    except Exception as exc:
        if load(ctx)==state:
            save(ctx,dict(state,state='failed',message='本次核查或计算未完成。'+str(exc)[:240]))
        raise
