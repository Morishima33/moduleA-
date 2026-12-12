"""按当前 A02 候选版本批量核验，自动处理和人工决定分开留痕。"""
from contracts import require
from storage import file_record, new_id, read_json, verified_file, write_json, write_lock
from disease import run_disease
from . import a02_ai as ai

INDEX = 'a02_scope_batch_records'
VERSIONS = {'A02.collect.2', 'A02.system_collection.1'}


def latest(w, m):
    rid = m['current'].get('A02')
    ref = m.get(INDEX, {}).get(rid)
    if not ref:
        return None
    record = read_json(verified_file(w.location(m['study_id']), ref))
    require(record['study_id'] == m['study_id'] and record['output'] == rid
            and record['a00'] == m['current']['A00'], '疾病范围核验凭据与当前版本不符')
    return record


def eligible(w, m):
    rid = m['current'].get('A02')
    if not rid or m.get('trashed'):
        return False
    run = w.run(m, rid)
    return (run['config']['version'] in VERSIONS and not w.latest_review(m, run['artifact_id'])
            and w.active(m, rid))


def review_all(bound, config, progress):
    """并行请求上限为三批，仍按原件顺序汇总，在同一线程报告进度。"""
    from concurrent.futures import ThreadPoolExecutor
    rows = bound['rows']
    chunks = [rows[i:i + ai.BATCH_ROWS] for i in range(0, len(rows), ai.BATCH_ROWS)]
    def review(chunk):
        return ai.batch_review(bound | {'rows': chunk}, config)
    result = []
    with ThreadPoolExecutor(max_workers=3) as pool:
        for batch in pool.map(review, chunks):
            result.extend(batch)
            if progress:
                progress(len(result), len(rows))
    return result


def execute(w, sid, *, expected=None, progress=None):
    config = ai.configuration()
    if not config and not expected:
        m = w.load(sid)
        return latest(w, m) if m.get(INDEX) else None
    require(config, '当前后台未读取到模型配置')
    m = w.load(sid)
    if not eligible(w, m):
        require(not expected, '当前版本不可自动修改，请刷新')
        return None
    previous = latest(w, m)
    if previous:
        require(not expected, '当前版本已有核验记录，请刷新')
        return previous
    rid = m['current']['A02']
    bound = ai.context(w, sid, all_rows=True)
    if expected:
        require(bound and bound['expected_input_hash'] == expected, '范围已变化，请刷新')
    if not bound:
        return None
    groups = w.result(m, rid)['tables']['scope_groups']
    pending = {r['scope_id']: r for r in groups if r['scope'] == 'pending'}
    if not pending:
        return None
    # context 只从候选中剔除已按 MeSH 正式编号或词表精确匹配的组。
    review_ids = {r['scope_id'] for r in bound['rows']}
    require(review_ids <= pending.keys(), '疾病条目与候选版本不一致')
    rows = review_all(bound, config, progress)
    require([r['scope_id'] for r in rows] == [r['scope_id'] for r in bound['rows']], '核验返回条目不完整')
    changes = {r['scope_id']: ('outside', r['reason_zh']) for r in rows if r['auto_exclude']}
    from .disease_scope import context
    info = context(w, m, w.result(m, rid), True)
    for item in info['items']:
        key = item['scope_id']
        if key in pending and key not in review_ids and item['direct_allowed']:
            changes[key] = ('direct', 'MeSH 正式编号或标准名称、同义词精确匹配')
    record = dict(protocol='A02.scope_batch.1', study_id=sid, a00=m['current']['A00'], source=rid, model=config.model,
                  binding=bound['expected_input_hash'], suggestions=rows,
                  excluded=sum(r['auto_exclude'] for r in rows), remaining=len(pending)-len(changes))
    def check(current):
        require(current['current'].get('A02') == rid and eligible(w, current)
                and not latest(w, current) and ai.context(w, sid, all_rows=True) == bound,
                '核验期间疾病来源或决定已变化，请刷新')
    def save(current):
        home = w.location(sid)
        record['output'] = current['current']['A02']
        path = home / 'decisions' / 'a02_scope_batch' / (new_id('scopebatch') + '.json')
        write_json(path, record)
        current.setdefault(INDEX, {})[record['output']] = file_record(home, path, 'a02_scope_batch')
    if changes:
        decisions = [dict(scope_id=k, scope=value, note=reason,
                          reviewer='系统 · AI 双轮排除' if value == 'outside' else '系统 · MeSH 核对')
                     for k,(value,reason) in changes.items()]
        if w.run(m, rid)['config']['version'] == 'A02.system_collection.1':
            from .system_disease_publication import amend_scope
            amend_scope(w, sid, rid, decisions, automatic=(check, save))
            return record
        run_disease(w, sid, record['a00'], rid, [], '后台疾病范围核验，未代签整体复核',
                    scope_change=decisions, automatic_scope=(check, save))
    else:
        with write_lock(w.root):
            current = w.load(sid)
            check(current)
            save(current)
            w.save(current)
    return record
