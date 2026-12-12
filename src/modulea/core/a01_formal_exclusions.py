"""登记正式研究中明确排除当前批次待核靶点关系的决定。"""
from pathlib import Path

from contracts import ContractError, check_result, fingerprint, require, safe_id
from storage import file_record, new_id, now, read_json, verified_file, write_json, write_lock

VERSION = 'A01.system_publication.3'
PROTOCOL = 'ModuleA.a01_formal_exclusions.1'
NOTICE = '本批明确排除清单内未核实的靶点关系。原始记录和待核原因保留。'


def apply_decision(values, keys):
    summary, tables, anomalies = values
    require(summary['analysis_purpose'] == 'formal_research' and summary['完整性待核项数'] == 0,
            '仅正式研究中已核齐三库原件的 A01 能登记此决定')
    issues = tables['identity_decisions']
    available = sorted(row['issue_key'] for row in issues)
    require(bool(available) and len(set(available)) == len(available)
            and sorted(keys) == available and all(row['decision'] == '待核验' for row in issues),
            '排除清单必须与本批待核关系逐项一致')
    output = dict(tables, identity_decisions=[dict(row, decision='本批排除') for row in issues])
    summary = dict(summary, component_source_profile=VERSION, handoff_blocked=False, candidate_only=False,
                   formal_exclusion_protocol=PROTOCOL, formal_exclusion_notice_zh=NOTICE,
                   **{'未决身份组数': 0, '明确暂不采用身份组数': len(issues),
                      '资料阶段': '本批已保存排除决定，待系统校验后交接'})
    return summary, output, [*anomalies, NOTICE]


def binding(home, run):
    from science_modules.a01 import system_source_binding

    inputs = run['inputs']
    receipt = read_json(verified_file(home, inputs['formal_exclusion_decision']))
    original = read_json(verified_file(home, receipt['source_run']))
    require(receipt['schema_version'] == PROTOCOL and receipt['study_id'] == run['study_id'] == original['study_id']
            and original['module_id'] == run['module_id'] == 'A01'
            and original['config']['version'] == system_source_binding.PUBLICATION
            and original['execution_protocol'] == run['execution_protocol'] == 'ModuleA.system_execution.1'
            and original['batch_file'] == run['batch_file']
            and original['parent_runs'] == run['parent_runs']
            and inputs == dict(original['inputs'], formal_exclusion_decision=inputs['formal_exclusion_decision'])
            and run['config'] == dict(original['config'], version=VERSION, formal_exclusion_protocol=PROTOCOL)
            and receipt['decision']['authority'] == 'explicit_user_exclusion'
            and receipt['decision']['confirmed'] is True and receipt['decision']['note'].strip(),
            'A01 排除决定与原批、方案或原件不一致')
    result = read_json(verified_file(home, receipt['source_result']))
    require(result['study_id'] == original['study_id'] and result['run_id'] == original['run_id']
            and result['artifact_id'] == original['artifact_id'] and result['outcome'] == 'success',
            'A01 排除决定绑定的原结果不一致')
    return original, result, receipt


def check_active(workflow, manifest, run):
    original, _, receipt = binding(workflow.location(manifest['study_id']), run)
    original_id = original['run_id']
    require(manifest['runs'].get(original_id) == {
        'run_file': receipt['source_run'], 'result_file': receipt['source_result'],
    }, 'A01 排除决定的原运行未归档')
    review = workflow.latest_review(manifest, original['artifact_id'])
    require(not review or review['decision'] == 'approved', '原 A01 已被明确暂存或退回')
    require(workflow._analysis_plan_records(manifest)[-1]['plan_id'] == original['inputs']['analysis_plan_id'],
            '原 A01 已切换方案，请重新核对排除决定')


def validator(root, fallback):
    """从三库原件复算本协议结果，其他版本沿原校验器。"""
    def check(run, summary, tables, anomalies, outcome):
        if run['config']['version'] != VERSION:
            return fallback(run, summary, tables, anomalies, outcome)

        home = Path(root) / 'studies' / run['study_id']
        original, result, receipt = binding(home, run)
        expected = _verified_values(home, original, result, receipt['decision'])
        require(outcome == 'success' and fingerprint((summary, tables, anomalies)) == fingerprint(expected),
                'A01 排除后的结果与原件复算不一致')
    return check


def _verified_values(home, original, result, decision):
    """落盘前预核原件与待排除清单，发表时由领域校验器独立重核。"""
    from science_modules.a01 import system_source_binding

    facts = system_source_binding.facts(home, original['inputs'])
    require(fingerprint(facts) == fingerprint((result['summary'], result['tables'], result['anomalies'])),
            '原 A01 标准化结果与原件复算不一致')
    return apply_decision(facts, decision['issue_keys'])


def validate_request(request):
    """HTTP 和 worker 共用已确认排除请求的字段检查。"""
    require(isinstance(request, dict) and set(request) == {
        'expected_a01', 'expected_result_sha256', 'issue_keys', 'note', 'confirmed',
    }, 'A01 排除请求字段不符')
    safe_id(request['expected_a01'], 'run')
    require(request['confirmed'] is True and isinstance(request['note'], str) and request['note'].strip()
            and isinstance(request['issue_keys'], list) and all(isinstance(key, str) for key in request['issue_keys']),
            '请提供用户已明确确认的 A01 排除清单及依据')
    return {'authority': 'explicit_user_exclusion', 'confirmed': True, 'note': request['note'].strip(),
            'issue_keys': sorted(request['issue_keys'])}


def _discard_unpublished(workflow, sid, home, manifest, previous, decision_path, tables):
    """只清理已确认没有登记的本次新文件，保留任何已发表或无法确认的资料。"""
    run_id = manifest['current'].get('A01')
    try:
        if run_id != previous:
            if run_id in workflow.load(sid)['runs']:
                return
            folder = home / 'runs' / 'A01' / safe_id(run_id, 'run')
            index = manifest['runs'].get(run_id, {}).get('run_file', {})
            if (index.get('path') != (folder / 'run.json').relative_to(home).as_posix()
                    or folder.resolve() != folder):
                return
            outputs = ['run.json', 'result.json', 'anomalies.json', 'execution.json']
            outputs.extend(name + ('.json' if isinstance(rows, dict) else '.csv') for name, rows in tables.items())
            for name in outputs:
                (folder / name).unlink(missing_ok=True)
            if folder.is_dir() and not any(folder.iterdir()):
                folder.rmdir()
        if decision_path.resolve() == decision_path:
            decision_path.unlink(missing_ok=True)
    except (ContractError, OSError):
        # 清理失败时保留可能有用的诊断，优先向调用方报告原始失败。
        return


def publish(workflow, sid, request):
    """在原研究锁内登记和发表一次用户明确请求，重试可回读已发表结果。"""
    from . import system_execution
    from science_modules.a01 import system_source_binding

    decision = validate_request(request)
    with write_lock(workflow.root):
        manifest = workflow.load(sid)
        require(not manifest.get('trashed'), '回收站研究只读')
        home = workflow.location(sid)
        previous = request['expected_a01']
        current = manifest['current'].get('A01')
        require(current, '当前 A01 已改变或不适用本次处理')
        run = workflow.run(manifest, current)
        if run['config']['version'] == VERSION:
            original, _, receipt = binding(home, run)
            require(original['run_id'] == previous and receipt['source_result']['sha256'] == request['expected_result_sha256']
                    and receipt['decision'] == decision and workflow.active(manifest, current),
                    '当前 A01 或已保存决定已改变')
            return workflow.result(manifest, current)
        require(current == previous and run['config']['version'] == system_source_binding.PUBLICATION
                and workflow.active(manifest, previous), '当前 A01 已改变或不适用本次处理')
        source = manifest['runs'][previous]
        require(source['result_file']['sha256'] == request['expected_result_sha256'], 'A01 结果指纹已改变')
        review = workflow.latest_review(manifest, run['artifact_id'])
        require(not review or review['decision'] == 'approved', '原 A01 已被明确暂存或退回')
        result = workflow.result(manifest, previous)
        require(result and result['outcome'] == 'success', '原 A01 结果尚未完整发表')
        values = _verified_values(home, run, result, decision)
        check_result(*values, 'success')
        path = home / 'decisions' / 'a01_formal_exclusions' / (new_id('formulaexclusion') + '.json')
        try:
            write_json(path, {'schema_version': PROTOCOL, 'study_id': sid, 'source_run': source['run_file'],
                              'source_result': source['result_file'], 'decision': decision, 'created_at': now()})
            reference = file_record(home, path, 'a01_formal_exclusion_decision')
            revised = system_execution.begin(
                workflow, manifest, 'A01', dict(run['inputs'], formal_exclusion_decision=reference),
                dict(run['config'], version=VERSION, formal_exclusion_protocol=PROTOCOL), decision['note'],
                run['batch_file'], run['parent_runs'])
            output = workflow._finish(manifest, revised['run_id'], *values, 'success',
                                      sources=[*result['sources'], reference])
            workflow.save(manifest)
        except Exception:
            _discard_unpublished(workflow, sid, home, manifest, previous, path, values[1])
            raise
        return output
