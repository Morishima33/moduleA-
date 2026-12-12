"""A02 范围建议的只读资格和明确模型请求。"""
import re

from contracts import ContractError
from ..core import a02_ai as core, a02_batch
from .errors import ApiError, from_contract


def _context(app, sid):
    """每次重新核对当前来源，避免模型返回期间发生的变更。"""
    workflow = app.kernel.read_workflow()
    try:
        with workflow.handoff_read_cache():
            return core.context(workflow, sid)
    except ContractError as error:
        raise from_contract(str(error)) from error


def info(app, req, sid):
    """显示当前资格和条目数量，加载页面不联网。"""
    if req.query:
        raise ApiError(422, 'VALIDATION_FAILED', '疾病范围建议不接受额外参数。')
    bound = _context(app, sid)
    config = core.configuration()
    view = core.projection(bound, config)
    if not bound:
        return view
    w = app.kernel.read_workflow()
    m = w.load(sid)
    record = a02_batch.latest(w, m)
    task = app.tasks.active_for(sid)
    if record:
        view.update(auto_state='complete', state='suggested', suggestions=record['suggestions'],
                    auto_reviewed_count=len(record['suggestions']), auto_excluded_count=record['excluded'],
                    pending_count=record['remaining'], message_zh='已按原件保存范围依据。争议条目请到 A03 确认。'
                    if record['remaining'] else '疾病范围已核验。')
    elif task and (task['kind'] == 'a02_scope_batch' or
                   '核验疾病范围' in (task.get('progress') or {}).get('step_zh', '')):
        view.update(auto_state='running', auto_reviewed_count=(task.get('progress') or {}).get('done', 0),
                    message_zh='后台正在分批核验疾病范围。')
    elif config and bound['pending_count'] and a02_batch.eligible(w, m):
        view.update(auto_state='idle', state='ready', message_zh='分批核对待核疾病名称、来源和编号。两轮一致且证据明确的无关条目会自动排除。')
    return view


def submit_batch(app, req, sid):
    body = req.json()
    if req.query or not isinstance(body, dict) or set(body) != {'expected_input_hash'}:
        raise ApiError(422, 'VALIDATION_FAILED', '请先读取当前范围')
    view = info(app, req, sid)
    if view.get('auto_state') != 'idle' or body['expected_input_hash'] != view['expected_input_hash']:
        raise ApiError(409, 'GATE_BLOCKED', '本批范围已变化或不可启动，请刷新')
    w = app.kernel.read_workflow()
    bound = core.context(w, sid, all_rows=True)
    current = _context(app, sid)
    if not bound or not current or current['expected_input_hash'] != body['expected_input_hash']:
        raise ApiError(409, 'STALE_VERSION', '请刷新当前范围')
    task, created = app.tasks.submit(sid, 'a02_scope_batch', '后台疾病范围核验',
                                     {'expected_input_hash': bound['expected_input_hash']})
    if not created:
        raise ApiError(409, 'GATE_BLOCKED', '已有后台任务，请等待完成')
    return {'task': task, 'message_zh': '已提交后台核验'}, 202


def suggest(app, req, sid):
    """以页面确认的输入指纹明确请求建议，科学归档与人工确认沿用原入口。"""
    body = req.json()
    if (req.query or not isinstance(body, dict) or set(body) != {'expected_input_hash'}
            or not isinstance(body['expected_input_hash'], str)
            or not re.fullmatch('[0-9a-f]{64}', body['expected_input_hash'])):
        raise ApiError(422, 'VALIDATION_FAILED', '疾病范围建议须提供当前输入指纹。')
    bound, config = _context(app, sid), core.configuration()
    if bound is None or body['expected_input_hash'] != bound['expected_input_hash']:
        raise ApiError(409, 'STALE_VERSION', '疾病范围资料已改变，请刷新后重新请求建议。')
    if not config or not bound['rows']:
        return core.projection(bound, config)
    diagnostics = {}
    suggestions = core.request_suggestions(config, bound, diagnostics)
    latest = _context(app, sid)
    if latest is None or latest['expected_input_hash'] != bound['expected_input_hash']:
        raise ApiError(409, 'STALE_VERSION', '疾病范围资料已改变，请刷新后重新请求建议。')
    response = core.projection(latest, config, result=suggestions)
    reason = diagnostics.get('reason_code')
    if reason in core.FAILURES:
        response.update(reason_code=reason, message_zh=core.FAILURES[reason] + '，可按原始资料继续核验。')
    return response
