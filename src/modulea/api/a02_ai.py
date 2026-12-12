"""A02 范围建议的只读资格和明确模型请求。"""
import re

from contracts import ContractError
from ..core import a02_ai as core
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
    return core.projection(_context(app, sid), core.configuration())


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
