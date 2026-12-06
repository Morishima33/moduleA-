"""自动 PPI 只按官方稳定编号补查，未决留在原研究交集。"""
from copy import deepcopy
import csv
import io
from pathlib import Path

import ppi_identity
from contracts import ContractError, fingerprint, require
from modulea.core.identity_workflow import identity_snapshot
from storage import now, read_json, verified_file
from . import plan_flow, plan_identity, plan_identity_followup as followup, plan_identity_network
from .source_io import request

VERSION = 'A04.plan_network.4'
SOURCE = 'A04.automatic_identity.1'
NOTICE = 'PPI按原固定规则和本批实际系统依赖计算，不表示人工批准。'


def _snapshot(home, sid):
    """补查与历史核验使用同一版官方 HGNC。"""
    return identity_snapshot(home.parents[1], sid, ppi_identity.SNAPSHOT)


def _base(parent, original, plan_record):
    """按旧正式口径核对映射、阈值和原网络。"""
    require(plan_record['study_id'] == parent['study_id'], 'PPI补查方案与交集研究不同')
    targets = parent['tables']['intersection_targets']
    plan = plan_record['plan']
    params = {'identifiers': '\r'.join(row['symbol'] for row in targets), 'species': 9606,
              'echo_query': 1, 'caller_identity': 'ModuleA'}
    mapping = followup.checked_response(original['mapping'], 'get_string_ids', params)
    ids = plan_identity_network.mapped_ids(targets, mapping)
    followup.checked_response(original['network'], 'network', plan_identity_network.network_params(ids, plan))
    require(ids == original['mapped_string_ids'], 'PPI补查原始映射与网络范围不同')
    summary, tables = plan_flow.evaluate(targets, original, plan)
    summary['analysis_plan_id'] = plan_record['plan_id']
    return summary, tables, mapping


def _derive(parent, original, plan_record, raw, snapshot_error, lookup, base_data=None):
    """仅把证据齐全且相互一致的身份交给冻结的网络计算。"""
    base, old, mapping = base_data if base_data is not None else _base(parent, original, plan_record)
    plan = plan_record['plan']
    targets = parent['tables']['intersection_targets']
    issues = old['identity_issues']
    scope = {'study_id': parent['study_id'], 'a03_run': parent['run_id'],
             'decision': '按保存的自动流程查证', 'omit_ids': []}
    require(issues, '没有身份缺口，不生成自动补查版本')
    allowed, reasons, failed = [], {}, []
    records = {row['hgnc_id']: row['symbol'] for row in csv.DictReader(
        io.StringIO(raw.decode('utf-8-sig')), delimiter='\t')} if raw else {}
    for issue in issues:
        gid = issue['target_id']
        if snapshot_error:
            reasons[gid] = snapshot_error
            continue
        if records.get(gid) != issue['symbol']:
            reasons[gid] = '固定官方 HGNC 快照中未查到一致的身份'
            continue
        one = dict(scope, check_ids=[gid])
        specs = followup.queries(targets, raw, one)
        responses = [lookup('get_string_ids', followup.params(spec['identifier'])) for spec in specs]
        failures = [item for item in responses if item['query_state'] != 'succeeded']
        if failures:
            failed.extend({'target_id': gid, 'symbol': issue['symbol'], 'identifier': row['params']['identifiers'],
                           'reason': row['error_zh'], 'query_state': row['query_state']} for row in failures)
            reasons[gid] = '稳定编号查询未完整成功，保留原未决身份'
            continue
        plan_identity.checked_queries(targets, raw, one,
                                      [{'query': spec, 'source': item} for spec, item in zip(specs, responses)])
        allowed.append(issue)

    adopted, adjustments, exclusions, checked = followup.resolved_mapping(targets, mapping, allowed, raw, scope, lookup)
    require(not exclusions, '自动 PPI 不登记身份排除例外')
    reasons.update(checked)
    ids = plan_identity_network.mapped_ids(targets, adopted)
    fields = plan_identity_network.network_params(ids, plan)
    if ids == original['mapped_string_ids']:
        network = followup.checked_response(original['network'], 'network', fields)
    elif len(ids) < 2:
        network = []
    else:
        value = lookup('network', fields)
        if value['query_state'] != 'succeeded':
            failed.append({'target_id': '', 'symbol': '', 'identifier': 'PPI网络', 'reason': value['error_zh'],
                           'query_state': value['query_state']})
            for item in adjustments:
                reasons[item['target_id']] = '已核实身份，补充后网络获取失败，暂保留原网络'
            adopted, adjustments = mapping, []
            network = followup.checked_response(original['network'], 'network', original['network']['params'])
        else:
            network = followup.checked_response(value, 'network', fields)
    summary, tables = deepcopy((base, old)) if adopted == mapping else plan_flow.calculate(targets, adopted, network, plan)
    for item in tables['identity_issues']:
        item['reason'] = reasons.get(item['target_id'], item['reason'])
    tables.update(identity_adjustments=adjustments, ppi_exclusions=[], identity_probe_failures=failed)
    summary.update({key: base[key] for key in ('analysis_plan_id', 'analysis_parameter_hash', 'STRING版本', '计算库版本')})
    summary.update({'原身份问题数': len(issues), '稳定编号核实数': len(adjustments),
                    '本次PPI暂不采用数': 0,
                    '补查失败请求数': sum(item['query_state'] == 'query_failed' for item in failed),
                    '未发出补查请求数': sum(item['query_state'] == 'not_queried' for item in failed),
                    'analysis_purpose': parent['summary'].get('analysis_purpose'),
                    'handoff_blocked': bool(tables['identity_issues'])})
    return summary, tables


def compute(home, parent, summary, tables, original_source, plan_record, progress=None):
    """获取本批证据，最多有限重试，返回供调用者原子归档的完整来源包。"""
    home = Path(home)
    base_data = _base(parent, original_source, plan_record)
    base, old, _ = base_data
    require((summary, tables) == (base, old) and tables['identity_issues'], '自动补查初始结果与原网络不同')
    responses = {}
    consecutive = 0

    def lookup(method, parameters):
        nonlocal consecutive
        key = followup.response_key(plan_flow.BASE + method, parameters)
        if key in responses:
            return responses[key]
        value = {'url': key[0], 'params': deepcopy(parameters), 'retrieved_at': now(),
                 'query_state': 'not_queried', 'error_zh': '连续查询失败，本条未向数据库发出请求'}
        if consecutive < 2:
            value['query_state'] = 'query_failed'
            for _ in range(2):
                try:
                    raw_response = request(method, parameters)
                    followup.checked_response(raw_response, method, parameters)
                    value = dict(raw_response, query_state='succeeded',
                                 response_sha256=fingerprint(raw_response['response_text']))
                    break
                except (ContractError, OSError) as error:
                    value['error_zh'] = str(error)
            consecutive = consecutive + 1 if value['query_state'] == 'query_failed' else 0
        responses[key] = value
        return value

    snapshot_error = None
    raw = None
    try:
        raw = _snapshot(home, parent['study_id'])
    except ContractError as error:
        snapshot_error = str(error)
    if progress:
        progress('按官方稳定编号补查 STRING 身份')
    merged, projected = _derive(parent, original_source, plan_record, raw, snapshot_error, lookup, base_data)
    source = {'schema_version': SOURCE, 'study_id': parent['study_id'], 'parent_run_id': parent['run_id'],
              'hgnc_sha256': ppi_identity.SNAPSHOT if raw else None, 'snapshot_error': snapshot_error,
              'original': original_source, 'responses': list(responses.values())}
    return merged, projected, source


def evaluate(home, parent, source, plan_record):
    """只读完整归档证据回算自动补查，拒绝错位、篡改或多余响应。"""
    require(source['schema_version'] == SOURCE and source['study_id'] == parent['study_id']
            and source['parent_run_id'] == parent['run_id'], 'PPI自动补查与实际研究及交集不一致')
    snapshot_error = source.get('snapshot_error')
    require((snapshot_error and source['hgnc_sha256'] is None) or
            (not snapshot_error and source['hgnc_sha256'] == ppi_identity.SNAPSHOT), 'PPI自动补查官方快照不一致')
    raw = None if snapshot_error else _snapshot(Path(home), parent['study_id'])
    pending = {}
    for row in source['responses']:
        key = followup.response_key(row['url'], row['params'])
        require(key not in pending and row.get('retrieved_at') and
                ((row.get('query_state') == 'succeeded' and row['response_sha256'] == fingerprint(row['response_text']))
                 or (row.get('query_state') in ('query_failed', 'not_queried') and row.get('error_zh'))),
                'PPI补查请求状态或指纹无效')
        pending[key] = row
    used = set()

    def lookup(method, fields):
        key = followup.response_key(plan_flow.BASE + method, fields)
        require(key in pending, 'PPI补查缺本批官方查询记录')
        used.add(key)
        return pending[key]

    result = _derive(parent, source['original'], plan_record, raw, snapshot_error, lookup)
    require(used == set(pending), 'PPI补查包含多余查询')
    return result


def validator(root, fallback):
    """新版本复验自动补查，既有 PPI 运行交给原规范。"""
    def check(run, summary, tables, anomalies, outcome):
        if run['config'].get('version') != VERSION:
            return fallback(run, summary, tables, anomalies, outcome)
        sid, inputs = run['study_id'], run['inputs']
        home = Path(root) / 'studies' / sid
        parent, source, plan = (read_json(verified_file(home, inputs[key]))
                                for key in ('parent_result', 'source_file', 'analysis_plan_file'))
        contract = {'version': VERSION, 'string_version': '12.0',
                    'required_score': int(round(plan_flow._threshold(plan['plan']) * 1000)),
                    'network_type': 'functional', 'add_nodes': 0, 'analysis_plan_id': plan['plan_id'],
                    'analysis_parameter_hash': plan['plan']['parameter_hash']}
        require(parent['study_id'] == plan['study_id'] == inputs['study_id'] == sid
                and parent['module_id'] == 'A03' and run['parent_runs'] == {'A03': parent['run_id']}
                and inputs['analysis_plan_id'] == plan['plan_id'] and inputs['bound_a00'] == plan['expected_a00']
                and inputs['analysis_parameter_hash'] == contract['analysis_parameter_hash'] and run['config'] == contract,
                'PPI自动补查运行配置与实际交集或方案不同')
        require((summary, tables) == evaluate(home, parent, source, plan) and anomalies == [NOTICE]
                and outcome == ('success' if summary['参与节点数'] else 'empty'), 'PPI自动补查与归档证据不一致')
    return check
