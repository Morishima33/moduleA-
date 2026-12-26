"""已有分层结果只读。新层只调度尚无冻结口袋的蛋白。"""
from hashlib import sha256
from contracts import require,fingerprint
from storage import verified_file,read_json,write_json
from science_modules.a06 import layered,layer_runner,site_screen
from science_modules.a06.plan_scoring_inputs import ligand_record


def previous(ctx,state):
    home=ctx['home']
    prior=read_json(verified_file(home,state['previous']))
    lock=read_json(verified_file(home,prior['lock']))
    require(prior['state']=='completed' and prior['context_hash']==ctx['context_hash']
            and prior['strategies']==state['strategies'] and lock['version']==layered.VERSION
            and layered.MODES.index(prior['mode'])<=layered.MODES.index(state['mode']),
            '只能在原策略和相同输入下追加计算')
    return prior,lock


def extend(ctx,state,progress,tools):
    from . import site_review
    from science_modules.a06 import source_preparation as engine,system_preparation_sources as adapter
    home=ctx['home']
    prior,old=previous(ctx,state)
    packet=read_json(verified_file(home,prior['scores']))
    data=packet['data']
    require(packet['digest']==fingerprint(data) and data['lock']==prior['lock'],'原组合已改变')
    binary=verified_file(home,data['binary'])
    require(sha256(engine._version(tools).read_bytes()).hexdigest()==data['binary']['sha256'],'工具已改变')
    doc=site_review.review(ctx,state)
    items=[dict(target_id=r['target_id'],symbol=r['symbol']) for r in data['receptors']]
    config=adapter.configuration(ctx['plan'])
    key=ctx['key'] if 'key' in ctx else ctx['packet']['input_key']
    _,receptors=site_screen.verified(home,state['lock'],key,config,items,binary)
    frozen=read_json(verified_file(home,state['lock']))
    require(all(frozen['selected'].get(k)==v for k,v in old['selected'].items()),'禁止更换已评分位点')
    targets={r['target_id']:r for r in receptors}
    compounds={r['compound_id']:r for r in data['compounds']}
    planned=[]
    retained={}
    for i,row in enumerate(data['rows']):
        tid=row['target_id']
        rec=targets[tid]
        c=compounds[row['compound_id']]
        p=data['planned'][i]
        if tid in old['pockets']:
            original=old['pockets'][tid]
            require(dict(rec['accepted'],mode=original['mode'],limits=original['limits'])==original,'冻结结构有变')
            if row.get('audit'):
                # 核查原始盒和补算盒，包括从更早层继承的尝试。
                source=read_json(verified_file(home,data.get('origins',{}).get(tid,prior['lock'])))['pockets'][tid]
                require(dict(original,mode=source['mode'],limits=source['limits'])==source,'原始位点有变')
                check=layer_runner.verify(home,home/data['folders'][i],binary,data['config'],
                    dict(p,quality=rec['quality']),ligand_record(c),source,row,c)
                require(check==row,'原评分与构象复验不符')
            retained[i]=row
        else:
            p=dict(p,state='ready' if c['state']==rec['state']=='ready' else 'NA',
                   reason_zh='；'.join(x['reason_zh'] for x in (c,rec) if x['state']!='ready'))
            if 'quality' in p:
                p['quality']=rec['quality']
        planned.append(p)
    def active():
        require(site_review.load(ctx).get('lock')==state['lock'],'补算批次已变化')
        if 'w' in ctx:
            w=ctx['w']
            m=w.load(w_sid)
            require(not m.get('trashed') and m['current']==current,'补算时研究输入已变化')
    if 'w' in ctx:
        w_sid=home.name
        current=ctx['w'].load(w_sid)['current']
    folder=verified_file(home,state['lock']).parent
    origins={k:data.get('origins',{}).get(k,prior['lock']) for k in old['pockets']}
    rows=layer_runner.run(home,folder/'scores',data['compounds'],receptors,planned,data['config'],
                          binary,progress,active,retained=retained,origins=origins)
    stats=layered.statistics(rows,data['compounds'],receptors,doc['pathways'])
    write_json(folder/'supplement.json',dict(previous=state['previous'],lock=state['lock'],counts=stats,
               added=len(set(frozen['selected'])-set(old['selected']))),replace=True)
    return dict(run_id=ctx['run_id'],state='complete',message_zh='补算已另存，原批次报告保持不变。')
