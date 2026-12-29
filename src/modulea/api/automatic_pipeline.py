"""全自动分析工作台的只读阶段状态、一次明确启动和核验报告下载。"""
from hashlib import sha256
import re

from contracts import ContractError
from ..tasks.manager import AUTOMATIC_PIPELINE
from .errors import ApiError, from_contract


def info(app, req, sid):
    """状态刷新只读取归档和原后台任务索引，不恢复或创建任务。"""
    from ..core import automatic_pipeline as core

    workflow = app.kernel.read_workflow()
    stages = req.query.get('stage', [None])
    if len(stages) != 1 or stages[0] not in (None, 'A03', 'A04', 'A05', 'A06') or set(req.query) - {'stage'}:
        raise ApiError(422, 'VALIDATION_FAILED', '请选择一个阶段查看预览：A03、A04、A05 或 A06。')
    with workflow.handoff_read_cache():
        value = core.info(workflow, sid, stage=stages[0])
    pending_hash = value.pop('pending_input_hash', None)
    active = app.tasks.active_for(sid)
    if active:
        value.update(can_start=False, task_id=active['task_id'])
        if active['kind'] == AUTOMATIC_PIPELINE:
            value.update(state='running', message_zh='正在后台分析，可关闭网页。')
        else:
            value['message_zh'] = '本研究已有后台任务。'
    elif value['state'] in ('running', 'idle'):
        last = app.tasks.latest_automatic(sid)
        if last and last['run_id'] == value.get('run_id'):
            if last['state'] == 'cancelled':
                value.update(state='paused', message_zh='已停止自动运行。')
            elif last['state'] in ('failed', 'interrupted'):
                value.update(state='failed', message_zh=last['error_zh'] or '自动运行中断，请查看后台任务。')
        elif value['state'] == 'running' and pending_hash:
            value.update(state='idle', can_start=True, expected_input_hash=pending_hash,
                         message_zh='分析请求已保存，尚未提交后台。请重新点「开始分析」。')
    return value


def start(app, req, sid, *, body=None):
    """只接受当前输入指纹，阶段、资料范围及工具一律从服务器登记读取。"""
    from ..core import automatic_pipeline as core

    body = req.json() if body is None else body
    if (not isinstance(body, dict) or not {'expected_input_hash'} <= set(body) <= {'expected_input_hash','structure_priorities'}
            or not re.fullmatch('[0-9a-f]{64}', str(body['expected_input_hash']))):
        raise ApiError(422, 'VALIDATION_FAILED', '启动请求须提供当前研究输入指纹。')
    if app.tasks.active_for(sid):
        raise ApiError(409, 'GATE_BLOCKED', '本研究已有后台任务。')
    try:
        options={'structure_priorities':body['structure_priorities']} if 'structure_priorities' in body else {}
        intent = core.start(app.kernel.workflow(), sid, body['expected_input_hash'], **options)
    except ContractError as error:
        raise from_contract(str(error)) from error
    label = '补算 A06' if intent.get('retry_a06') else '自动分析'
    task, created = app.tasks.submit(sid, AUTOMATIC_PIPELINE, label, {'run_id': intent['run_id']})
    if not created:
        if task['kind'] == AUTOMATIC_PIPELINE and task['state'] not in ('queued', 'running'):
            return {'task': task, 'message_zh': '此自动分析已登记，可查看后台任务。'}, 200
        if task['kind'] != AUTOMATIC_PIPELINE:
            core.fail(app.kernel.workflow(), sid, intent['run_id'], '本研究已有后台任务，未开始自动分析。')
        raise ApiError(409, 'GATE_BLOCKED', '本研究已有后台任务。')
    return {'task': task, 'message_zh': '自动分析已提交后台。'}, 202


def report_file(app, req, sid, run_id, index):
    """只下载本研究已登记的两份 Word，核验 HTTP 实际发送的同一份字节。"""
    from ..core import automatic_pipeline as core

    if req.query:
        raise ApiError(422, 'VALIDATION_FAILED', '报告下载无额外参数。')
    if index not in ('0', '1'):
        raise ApiError(404, 'NOT_FOUND', '找不到已登记的报告。')
    try:
        path, record = core.report_file(app.kernel.read_workflow(), sid, run_id, int(index))
        raw = path.read_bytes()
        if len(raw) != record['bytes'] or sha256(raw).hexdigest() != record['sha256']:
            raise ContractError('报告读取期间发生变化。')
    except (FileNotFoundError, KeyError) as error:
        raise ApiError(404, 'NOT_FOUND', '找不到已登记的报告。') from error
    except ContractError as error:
        if str(error) in ('未找到本批报告', '本研究未登记全自动任务'):
            raise ApiError(404, 'NOT_FOUND', '找不到已登记的报告。') from error
        raise ApiError(503, 'ARCHIVE_UNAVAILABLE', '报告核验未通过。' + str(error), retryable=True) from error
    except (OSError, ValueError) as error:
        raise ApiError(503, 'ARCHIVE_UNAVAILABLE', '报告核验未通过。' + str(error), retryable=True) from error
    return 'verified_download', raw, path.name, 'application/vnd.openxmlformats-officedocument.wordprocessingml.document', False


def exploratory_file(app, req, sid, identifier, index):
    from ..core import automatic_exploratory

    inline=req.query=={'inline':['1']} and index in ('0','1')
    if req.query and not inline:
        raise ApiError(422, 'VALIDATION_FAILED', '只允许预览 PNG 图件。')
    try:
        path, record = automatic_exploratory.download(app.kernel.read_workflow(),sid,identifier,int(index))
        raw=path.read_bytes()
        if len(raw)!=record['bytes'] or sha256(raw).hexdigest()!=record['sha256']:
            raise ContractError('图件读取期间发生变化。')
    except (FileNotFoundError, KeyError) as error:
        raise ApiError(404, 'NOT_FOUND', '找不到探索补算图件。') from error
    except (OSError, ValueError) as error:
        raise ApiError(503, 'ARCHIVE_UNAVAILABLE', '探索图件核验未通过。', retryable=True) from error
    media='image/png' if path.suffix=='.png' else 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    return 'verified_download', raw, path.name, media, inline
