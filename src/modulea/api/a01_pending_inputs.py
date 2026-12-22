"""A01 网页入口：上传入血证据和确认当前完整待核清单。"""
from collections import defaultdict
import hashlib

from contracts import require
from science_modules.a01.system_source_binding import PUBLICATION
from ..core import a01_formal_exclusions, blood_component_evidence
from ..core.a01_upload import keep_archived_entries, parse_blood_workbook
from .errors import ApiError, not_found


def _current(workflow, study_id):
    """读取当前结果的绑定，公开接口不接受来自客户端的文件路径。"""
    manifest = workflow.load(study_id)
    run_id = manifest['current'].get('A01')
    if run_id is None:
        raise not_found('当前 A01 结果')
    run = workflow.run(manifest, run_id)
    result = workflow.result(manifest, run_id)
    if not result:
        raise not_found('当前 A01 结果')
    return workflow, manifest, run, result


def pending(app, study_id):
    """只投影当前 A01 已登记的问题及原因。"""
    return _pending(app, app.kernel.read_workflow(), study_id)


def _pending(app, workflow, study_id):
    """将待核与已处理记录各取一次，写请求独立核对原归档。"""
    _, manifest, run, result = _current(workflow, study_id)
    summary = result['summary']
    rows = result['tables'].get('identity_decisions', [])
    pending_rows, decisions = [], []
    for row in rows:
        (pending_rows if row.get('decision') == '待核验' else decisions).append(row)
    enabled = (not manifest.get('trashed') and not app.tasks.active_for(study_id)
               and run['config'].get('version') == PUBLICATION
               and summary.get('analysis_purpose') == 'formal_research'
               and summary.get('完整性待核项数') == 0
               and bool(pending_rows) and len(pending_rows) == len(rows))
    return {'expected_a01': run['run_id'], 'expected_result_sha256': manifest['runs'][run['run_id']]['result_file']['sha256'],
            'can_exclude': bool(enabled), 'pending': pending_rows, 'decisions': decisions}


def upload(app, req, study_id):
    """按原始字节复用已确认的关联，首次导入保留完整待核原因。"""
    fields, files = req.multipart()
    auto = fields.pop('auto_chembl', '0')
    require(auto in ('0','1'), '请选择是否自动补查')
    require(set(fields) == {'expected_a01'} and set(files) == {'upload'}, '请选择用于当前 A01 的一份 Excel')
    source = files['upload']
    require(source['name'].lower().endswith('.xlsx'), '请选择 .xlsx 格式的入血成分表')
    workflow, manifest, run, result = _current(app.kernel.workflow(), study_id)
    rid = run['run_id']
    if fields['expected_a01'] != rid:
        raise ApiError(409, 'STALE_VERSION', 'A01 已更新，请刷新后重新选择文件')
    if manifest.get('trashed') or app.tasks.active_for(study_id):
        raise ApiError(409, 'GATE_BLOCKED', '当前研究只读或有后台任务，请稍后重试')
    raw = source['data']
    require(0 < len(raw) <= 4 * 1024 * 1024, '入血成分 Excel 不得超过 4 MiB')
    digest = hashlib.sha256(raw).hexdigest()
    sources = defaultdict(set)
    for row in result['tables'].get('component_sources', []):
        sources[row['source'], row['source_id']].add(row['compound_id'])
    entries = parse_blood_workbook(raw, sources)
    for ref in reversed(blood_component_evidence.references(workflow, manifest, rid)):
        saved = blood_component_evidence._record(workflow, manifest, ref)
        if saved['source_workbook']['sha256'] != digest:
            continue
        entries = keep_archived_entries(entries, saved['entries'])
        if entries is None:
            return {'message_zh': '同一原件已经归档，保留上次核验结果', 'revision_id': saved['revision_id']}
        break
    revision = blood_component_evidence.register(workflow, study_id, rid, raw, entries, allow_unresolved=True)
    response = {'message_zh': '已保存入血成分证据，核对结果见本页', 'revision_id': revision}
    if auto == '1':
        from .blood_stp import submit
        try:
            response.update(submit(app, study_id, revision=revision))
        except (ApiError, ValueError) as exc:
            response['message_zh'] = '证据已保存。自动补查未开始，' + str(exc)
    return response


def exclude_pending(app, req, study_id):
    """校对当前清单，交给科学进程再从实际原件重建并发布。"""
    body = req.json()
    decision = a01_formal_exclusions.validate_request(body)
    info = _pending(app, app.kernel.workflow(), study_id)
    if any(body.get(key) != info[key] for key in ('expected_a01', 'expected_result_sha256')):
        raise ApiError(409, 'STALE_VERSION', '当前 A01 已变更，请重新加载待核记录')
    if not info['can_exclude']:
        raise ApiError(409, 'GATE_BLOCKED', '当前无法保存整批排除，请检查待核记录和后台任务')
    require(decision['issue_keys'] == sorted(row['issue_key'] for row in info['pending'])
            and len(set(decision['issue_keys'])) == len(decision['issue_keys']),
            '排除清单必须与本批待核关系逐项一致')
    task, created = app.tasks.submit(study_id, 'a01_formal_exclusions', '', body)
    if not created:
        raise ApiError(409, 'GATE_BLOCKED', '请等待当前后台任务结束')
    return {'task': task, 'message_zh': app._task_message(task)}, 202
