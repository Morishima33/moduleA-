"""逐层另存 A07 专项报告。下载只能沿当前研究的前序批次链回查。"""
from tempfile import mkdtemp
from pathlib import Path
from contracts import require, fingerprint
from storage import file_record, read_json, verified_file
from science_modules.a06 import layered

MODES = {'strict': '严格筛选', 'standard': '标准探索', 'extended': '扩展探索'}


def _history(ctx, state):
    seen = set()
    while state:
        require(state['job'] not in seen and state['context_hash'] == ctx['context_hash'], '分层历史不属于当前研究')
        seen.add(state['job'])
        if state.get('reports'):
            require(state['state'] == 'completed' and state['reports']['scores'] == state['scores'],
                    '报告与评分批次不同')
            yield state
        if not state.get('previous'):
            break
        state = read_json(verified_file(ctx['home'], state['previous']))


def available(ctx, state):
    return [dict(job=s['job'], mode=s['mode'], summary=s['reports']['summary']) for s in _history(ctx, state)]


def download(ctx, state, job, kind):
    require(kind in ('main', 'brief'), '请选择主报告或简略版')
    entry = next((v for v in _history(ctx, state) if v['job'] == job), None)
    require(entry is not None, '该报告不属于本次分析')
    home = ctx['home']
    packet = read_json(verified_file(home, entry['scores']))
    require(packet['digest'] == fingerprint(packet['data']) and packet['data']['lock'] == entry['lock'],
            '本层评分或冻结记录已改变')
    lock = read_json(verified_file(home, entry['lock']))
    require(lock['context_hash'] == ctx['context_hash'] and lock['report'] == entry['report'],
            '报告与口袋审核表不同')
    path = verified_file(home, entry['reports'][kind])
    name = '主报告.docx' if kind == 'main' else '简略版.docx'
    require(path.parent.parent == ctx['base']/job and path.name == name, '报告路径与批次不符')
    return ('download', path.read_bytes(), 'A07_' + MODES[entry['mode']] + '_' + path.name,
            'application/vnd.openxmlformats-officedocument.wordprocessingml.document')


def publish(ctx, state, doc, sid):
    from . import automatic_pipeline as auto, automatic_report
    from science_modules.a06 import layer_runner
    from science_modules.a06.plan_scoring_inputs import ligand_record

    home = ctx['home']
    packet = read_json(verified_file(home, state['scores']))
    data = packet['data']
    require(packet['digest'] == fingerprint(data) and data['lock'] == state['lock'], '对接归档不符')
    frozen = read_json(verified_file(home, state['lock']))
    require(frozen['report'] == state['report'] and frozen['context_hash'] == ctx['context_hash'],
            '审核表或冻结范围改变')
    compounds = {c['compound_id']: c for c in data['compounds']}
    targets = {r['target_id']: r for r in data['receptors']}
    pairs = {(r['compound_id'], r['target_id']) for r in data['rows']}
    require(len(pairs) == len(data['rows']) == len(compounds)*len(targets), '分层组合不全或重复')
    binary = verified_file(home, data['binary'])
    details = []
    for i, row in enumerate(data['rows']):
        tid = row['target_id']
        c, r = compounds[row['compound_id']], targets[tid]
        audit = row.get('audit', {})
        if audit:
            origin = data.get('origins', {}).get(tid, state['lock'])
            site = read_json(verified_file(home, origin))['pockets'][tid]
            require(dict(frozen['pockets'][tid], mode=site['mode'], limits=site['limits']) == site,
                    '原始口袋与当前口袋不同')
            checked = layer_runner.verify(home, home/data['folders'][i], binary, data['config'],
                dict(data['planned'][i], quality=r['quality']), ligand_record(c), site, row, c)
            require(checked == row, '对接评分与实际构象不符')
        else:
            require(row['state'] == 'NA' and row['score'] is None, '未核验的评分不能进入报告')
        details.append(dict(compound_id=c.get('name') or row['compound_id'], target_id=r['symbol'],
            grade=audit.get('grade', 'NA'), raw_score=audit.get('raw_score'), reason_zh=row['reason_zh']))
    counts = layered.statistics(data['rows'], data['compounds'], data['receptors'], doc.get('pathways', {}))
    result = dict(outcome='success', summary={}, tables=dict(layered_docking=details, layered_counts=counts))
    w = ctx['w'] if 'w' in ctx else ctx['data'][0]
    label = auto._label(auto._intake(w, w.load(sid)))
    accepted = sum(r['score'] is not None for r in data['rows'])
    n = len(frozen['selected'])
    added = n - len(data.get('origins', {}))
    summary = f'受体 {n}/{len(targets)}，本层新增 {added} 个，纳入 {accepted}/{len(details)} 组'
    mode = MODES[state['mode']]
    scope = '历史输入独立试跑，A04 第二轮子集' if ctx.get('archive') else (
        '联合来源独立试跑' if 'key' in ctx else '本批固定输入')
    stages = [dict(阶段='A06', 状态=mode, 关键数量=summary, 说明=scope+'。只统计评分前冻结的同一口袋。', 运行编号=state['job'])]
    snapshot = dict(state='complete' if accepted == len(details) else 'partial',
                    study_label_zh=label+' · 分层对接专项 · '+mode, stages=[dict(stage='A06')])
    folder = Path(mkdtemp(prefix='A07_', dir=ctx['base']/state['job']))
    # 按已核验的原始分绘图，D 级标在格内，不改变实际纳入计数。
    from science_modules.a06.protein_heatmap import pages, annotated_targets
    display_rows = [dict(row,score=row.get('audit',{}).get('raw_score', row['score']),
                         display_grade=row.get('audit',{}).get('grade')) for row in data['rows']]
    packet = dict(compounds=data['compounds'], receptors=annotated_targets(data['receptors'],doc.get('rows',[])),
                  pairs=display_rows)
    result['score_figures'] = [paths['png'] for paths, _ in pages(packet, folder/'matrix', rows=20)]
    automatic_report._render(home, folder, state['job'], snapshot, None, stages, {'A06': result})
    refs = {k: file_record(home, folder/name, role)
            for k, (name, role) in zip(('main', 'brief'), automatic_report.FILES)}
    return dict(refs, scores=state['scores'], summary=summary)
