"""在个性化方案内补查现有 PPI，保留首次网络和人工复核。"""
from collections import Counter
import json
from pathlib import Path
from time import sleep

import ppi_identity
from contracts import ContractError, fingerprint, require
from modulea.core.identity_workflow import identity_snapshot
from storage import file_record, new_id, read_json, verified_file, write_json, write_lock
from . import plan_flow, plan_identity_network, source_io
from .identity_flow import scope_from_record

VERSION = 'A04.plan_network.3'
ORIGINAL = 'A04.plan_network.1'
VERSIONS = (ORIGINAL, VERSION)
SOURCE = 'A04.plan_identity_followup.1'
NOTICE = '按原方案置信度计算。稳定编号证据一致的采用；获准且全部编号查无结果的仅本次 PPI 暂不采用。A03 交集和 A05 输入保留。'
queries = ppi_identity.queries
params = ppi_identity.params
request = source_io.request
snapshot = identity_snapshot


def response_key(url, fields):
    return url, fingerprint(fields)


def cached_responses(home, manifest, base):
    """仅复用同一研究、同一原 A04 下已归档的成功查询。"""
    decisions = {value['decision_id'] for ref in manifest.get('identity_decisions', [])
                 if (value := read_json(verified_file(home, ref)))['a04_run'] == base}
    records = {}
    for ref in manifest.get('identity_evidence', []):
        record = read_json(verified_file(home, ref))
        if record.get('study_id') == manifest['study_id'] and record['decision_id'] in decisions:
            for response in record['responses']:
                records[response_key(response['url'], response['params'])] = response
    return records


def checked_response(response, method, fields):
    require(response['url'] == plan_flow.BASE + method and response['params'] == fields,
            'STRING响应与本次方案请求不一致')
    rows = json.loads(response['response_text'])
    require(isinstance(rows, list), 'STRING未返回完整记录列表')
    if 'response_sha256' in response:
        require(response['response_sha256'] == fingerprint(response['response_text']), 'STRING原文指纹不一致')
    return rows


def resolved_mapping(targets, mapping, issues, raw, authorization, look_up):
    """逐项使用现有的唯一身份规则，证据冲突留在待核表。"""
    adjusted, excluded, reasons = [], [], {}
    updates = {}
    existing = set(plan_identity_network.mapped_ids(targets, mapping))
    indices = {row['target_id']: index for index, row in enumerate(targets)}
    for issue in issues:
        gid = issue['target_id']
        scope = dict(authorization, check_ids=[gid], omit_ids=[gid] if gid in authorization['omit_ids'] else [])
        specs = queries(targets, raw, scope)
        if not specs:
            reasons[gid] = '官方快照没有可查询的稳定编号'
            continue
        probes = []
        for spec in specs:
            fields = params(spec['identifier'])
            response = look_up('get_string_ids', fields)
            require(bool(response.get('retrieved_at')), '补查原文缺少查询时间')
            checked_response(response, 'get_string_ids', fields)
            probes.append({'query': spec, 'source': response})
        evidence = {'authorization': scope, 'hgnc_sha256': ppi_identity.SNAPSHOT, 'queries': probes}
        try:
            corrected, matches, omissions = ppi_identity.resolve(targets, mapping, evidence, raw, scope)
        except ContractError as error:
            if str(error) != '名称与稳定编号相互冲突，须重新核对':
                raise
            reasons[gid] = str(error)
            continue
        if matches:
            index = indices[gid]
            updates[index] = next(row for row in corrected if int(row['queryIndex']) == index)
        adjusted.extend(matches)
        excluded.extend(omissions)
        if not matches and not omissions:
            reasons[gid] = '稳定编号未返回唯一且一致的身份'
    proteins = Counter(row['string_id'] for row in adjusted)
    retained = []
    for row in adjusted:
        gid, protein = row['target_id'], row['string_id']
        if protein in existing or proteins[protein] > 1:
            updates.pop(indices[gid])
            reasons[gid] = '该蛋白同时对应另一交集基因'
        else:
            retained.append(row)
    adopted = [row for row in mapping if int(row['queryIndex']) not in updates] + list(updates.values())
    return adopted, retained, excluded, reasons


def binding(w, sid, inputs):
    home = w.location(sid)
    base = read_json(verified_file(home, inputs['original_ppi_run']))
    old = read_json(verified_file(home, inputs['original_ppi_source']))
    result = read_json(verified_file(home, inputs['original_ppi_result']))
    parent = read_json(verified_file(home, inputs['parent_result']))
    plan = read_json(verified_file(home, inputs['analysis_plan_file']))
    require(base['config']['version'] == ORIGINAL and base['study_id'] == result['study_id'] == parent['study_id'] == plan['study_id'] == sid
            and base['run_id'] == result['run_id'] and base['parent_runs']['A03'] == parent['run_id']
            and base['inputs']['source_file'] == inputs['original_ppi_source']
            and base['inputs']['parent_result'] == inputs['parent_result']
            and base['inputs']['analysis_plan_file'] == inputs['analysis_plan_file']
            and plan['plan_id'] == inputs['analysis_plan_id'] and plan['expected_a00'] == inputs['bound_a00'],
            'PPI原网络或方案归属不一致')
    record = inputs.get('identity_authorization')
    if record:
        decision = read_json(verified_file(home, record))
        approved_run = decision['a04_run']
        if approved_run != base['run_id']:
            manifest = w.load(sid)
            revised = w.run(manifest, approved_run)
            require(revised['config']['version'] == VERSION
                    and revised['inputs']['original_ppi_run'] == inputs['original_ppi_run'], '身份决定属于另一版原始PPI')
    scope = (scope_from_record(w.root, sid, parent['run_id'], record) if record else
             {'study_id': sid, 'a03_run': parent['run_id'], 'decision': '自动查证，不登记人工决定', 'omit_ids': []})
    return parent, result, old, plan, scope


def evaluate(parent, prior, old, plan, scope, raw, look_up):
    targets = parent['tables']['intersection_targets']
    mapping = checked_response(old['mapping'], 'get_string_ids', {
        'identifiers': '\r'.join(row['symbol'] for row in targets), 'species': 9606,
        'echo_query': 1, 'caller_identity': 'ModuleA'})
    mapping, adjusted, excluded, reasons = resolved_mapping(targets, mapping, prior['tables']['identity_issues'], raw, scope, look_up)
    ids = plan_identity_network.mapped_ids(targets, mapping)
    fields = plan_identity_network.network_params(ids, plan['plan'])
    network = checked_response(look_up('network', fields), 'network', fields) if len(ids) > 1 else []
    summary, tables = plan_flow.calculate(targets, mapping, network, plan['plan'])
    omissions = {row['target_id'] for row in excluded}
    tables['identity_issues'] = [dict(row, reason=reasons[row['target_id']]) for row in tables['identity_issues']
                                 if row['target_id'] not in omissions]
    tables.update(identity_adjustments=adjusted, ppi_exclusions=excluded)
    summary.update(analysis_plan_id=plan['plan_id'], analysis_parameter_hash=plan['plan']['parameter_hash'],
                   analysis_purpose=parent['summary'].get('analysis_purpose'), STRING版本='12.0', 计算库版本=plan_flow.NETWORKX_VERSION,
                   原身份问题数=len(prior['tables']['identity_issues']), 稳定编号核实数=len(adjusted), 本次PPI暂不采用数=len(excluded),
                   身份待核验数=len(tables['identity_issues']), handoff_blocked=bool(tables['identity_issues']))
    return summary, tables


def run(w, sid, a03, a04, *, progress=lambda _: None):
    """从原件和既有确认继续；已有同范围结果优先复用，网络在写锁外处理。"""
    m = w.load(sid)
    require(not m.get('trashed') and m['current'].get('A03') == a03 and m['current'].get('A04') == a04
            and w.approved(m, a03) and w.active(m, a04), '交集、复核或现有PPI已改变')
    current = w.run(m, a04)
    result = w.result(m, a04)
    if current['config']['version'] not in VERSIONS or current.get('execution_protocol') or not result or not result['tables'].get('identity_issues'):
        return None
    review = w.latest_review(m, current['artifact_id'])
    require(not review or review['decision'] == 'approved', '当前PPI已暂存或退回')
    parent_review = w.latest_review(m, w.run(m, a03)['artifact_id'])
    home = w.location(sid)
    base_id = (read_json(verified_file(home, current['inputs']['original_ppi_run']))['run_id']
               if current['config']['version'] == VERSION else a04)
    decision, latest = w.identity_plan(m, a03)
    authorization = None
    if decision:
        decided_run = w.run(m, decision['a04_run'])
        if decided_run['run_id'] == base_id or (decided_run['config']['version'] == VERSION
                and decided_run['inputs']['original_ppi_run'] == m['runs'][base_id]['run_file']):
            authorization = latest
    if current['config']['version'] == VERSION and authorization == current['inputs'].get('identity_authorization'):
        return None
    original = w.run(m, base_id)
    inputs = {key: original['inputs'][key] for key in ('study_id', 'bound_a00', 'parent_result', 'analysis_plan_id',
                                                       'analysis_parameter_hash', 'analysis_plan_file')}
    inputs.update(original_ppi_run=m['runs'][base_id]['run_file'], original_ppi_result=m['runs'][base_id]['result_file'],
                  original_ppi_source=original['inputs']['source_file'])
    if authorization:
        inputs['identity_authorization'] = authorization
    parent, prior, old, plan, scope = binding(w, sid, inputs)
    require(w._analysis_plan_records(m)[-1]['plan_id'] == plan['plan_id'], '当前方案已更新')
    raw = snapshot(w.root, sid, ppi_identity.SNAPSHOT)
    from .plan_flow import _threshold
    cache = cached_responses(home, m, base_id)
    previous_source = (read_json(verified_file(home, current['inputs']['source_file']))
                       if current['config']['version'] == VERSION else None)
    if previous_source:
        cache.update((response_key(item['url'], item['params']), item) for item in previous_source['responses'])
    for method in ('mapping', 'network'):
        item = old[method]
        cache[response_key(item['url'], item['params'])] = item
    response_records = {}
    checkpoints = home / 'decisions/A04_identity/plan_followup_queries' / base_id

    def lookup(method, fields):
        key = response_key(plan_flow.BASE + method, fields)
        if key in response_records:
            return response_records[key]
        checkpoint = checkpoints / (key[1] + '.json')
        if key in cache:
            item = cache[key]
        elif checkpoint.is_file():
            item = read_json(checkpoint)
            require(item.get('response_sha256') == fingerprint(item['response_text']), 'STRING补查原文指纹不一致')
        else:
            sleep(1)
            try:
                item = request(method, fields)
            except ContractError as error:
                subject = fields['identifiers'] if method == 'get_string_ids' else 'PPI 网络'
                raise ContractError(f'{subject} 的 STRING 查询未完成，已成功的查询保留。') from error
            checked_response(item, method, fields)
            write_json(checkpoint, dict(item, response_sha256=fingerprint(item['response_text'])))
        checked_response(item, method, fields)
        response_records[key] = item
        return item

    progress('核对官方编号并复用本批已取得的证据')
    summary, tables = evaluate(parent, prior, old, plan, scope, raw, lookup)
    source = home / 'decisions/A04_identity' / (new_id('planppi') + '.json')
    write_json(source, {'schema_version': SOURCE, 'responses': list(response_records.values())})
    inputs['source_file'] = file_record(home, source, 'plan_ppi_identity_followup_source')
    config = dict(original['config'], version=VERSION)
    require(config['required_score'] == int(round(_threshold(plan['plan']) * 1000)), '原方案置信度不一致')
    with write_lock(w.root):
        current_manifest = w.load(sid)
        require(not current_manifest.get('trashed') and current_manifest['current'].get('A04') == a04
                and current_manifest['current'].get('A03') == a03 and w.approved(current_manifest, a03)
                and w.latest_review(current_manifest, current['artifact_id']) == review
                and w.latest_review(current_manifest, parent_review['artifact_id']) == parent_review
                and w.identity_plan(current_manifest, a03)[1] == latest
                and w._analysis_plan_records(current_manifest)[-1]['plan_id'] == plan['plan_id'],
                '补查期间结果、复核或方案已更新')
        new = w._begin(current_manifest, 'A04', inputs, config, NOTICE)
        result = w._finish(current_manifest, new['run_id'], summary, tables, [NOTICE],
                           'success' if summary['参与节点数'] else 'empty', sources=[value for value in inputs.values() if isinstance(value, dict)])
        w.save(current_manifest)
    return result


def validator(root, fallback):
    """从同批旧网络、固定身份原件和完整响应复算本协议结果。"""
    def check(run, summary, tables, anomalies, outcome):
        if run['config']['version'] != VERSION:
            return fallback(run, summary, tables, anomalies, outcome)
        from modulea.core.identity_workflow import IdentityWorkflow
        w = IdentityWorkflow(root)
        sid, inputs = run['study_id'], run['inputs']
        home = Path(root) / 'studies' / sid
        parent, prior, old, plan, scope = binding(w, sid, inputs)
        base = read_json(verified_file(home, inputs['original_ppi_run']))
        require(run['parent_runs']['A03'] == parent['run_id'] and run['config'] == dict(base['config'], version=VERSION),
                '身份补查不能改变原网络参数或交集')
        source = read_json(verified_file(home, inputs['source_file']))
        cache = {response_key(item['url'], item['params']): item for item in source['responses']}

        def lookup(method, fields):
            key = response_key(plan_flow.BASE + method, fields)
            require(key in cache, '补查来源缺对应官方响应')
            return cache[key]

        require(source['schema_version'] == SOURCE and len(cache) == len(source['responses']), '补查来源协议错误或有重复')
        expected = evaluate(parent, prior, old, plan, scope, snapshot(root, sid, ppi_identity.SNAPSHOT), lookup)
        require((summary, tables) == expected and anomalies == [NOTICE]
                and outcome == ('success' if summary['参与节点数'] else 'empty'), '补查结果与原件复算不一致')
    return check
