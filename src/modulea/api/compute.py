"""本机计算客户端。只复用已登记的分析操作，不授予网页会话令牌。"""
import hashlib
import hmac
import re

from contracts import require, safe_id
from storage import read_json, verified_file
from .errors import ApiError
from . import plan_creation_view

PREFIX = '/api/v1/compute/'
VERSION = 'modulea.compute.1'


def scope(req):
    value = req.handler.headers.get('X-ModuleA-Scope', '')
    if not re.fullmatch('[0-9a-f]{64}', value):
        raise ApiError(403, 'INVALID_SCOPE', '缺少本机计算会话标识')
    return value


def token(app, req):
    # 独立命名空间，重启后失效。作用域用来隔离研究，不是 Windows 身份证明。
    return hmac.digest(app.token.encode(), (VERSION + ':' + scope(req)).encode(), 'sha256').hex()


def session(app, req):
    return {'version': VERSION, 'token': token(app, req)}


def creation_id(key, check):
    safe_id(check, 'creationcheck')
    return 'plancreate_' + hashlib.sha256((VERSION + ':' + key + ':' + check).encode()).hexdigest()[:32]


def create(app, req):
    body = req.json()
    require(set(body) == {'preflight_id', 'expected_input_hash', 'confirmed'}, '请使用本次建档预检结果')
    body['request_id'] = creation_id(scope(req), body['preflight_id'])
    value = plan_creation_view.invoke(app.plan_creation.create, body)
    return {k: v for k, v in value.items() if k != 'directory'}, 201 if value['created'] else 200


def authorize(app, req, sid):
    safe_id(sid, 'study')
    workflow = app.kernel.read_workflow()
    manifest = workflow.load(sid)
    ref = manifest.get('initial_analysis_plan')
    if ref and not manifest.get('trashed'):
        initial = read_json(verified_file(workflow.location(sid), ref))
        saved = workflow.result(manifest, initial['expected_a00'])['summary']
        check = saved.get('creation_preflight', {}).get('preflight_id')
        if (check and initial['study_id'] == sid and
                saved.get('creation_request_id') == creation_id(scope(req), check)):
            return
    raise ApiError(403, 'READ_ONLY_STUDY', '此研究只供查看。请用创建它的对话操作或另建研究。')


def submit(app, req, sid, action):
    if req.query:
        raise ApiError(422, 'INVALID_REQUEST', '计算入口不接受额外查询参数')
    authorize(app, req, sid)
    if action == 'source':
        from .system_disease_manual_sources import upload
        return upload(app, req, sid, new_only=True)
    if action == 'start':
        body = req.json()
        require(set(body) == {'expected_input_hash'}, '启动只接受本次输入指纹')
        from .automatic_pipeline import start
        return start(app, req, sid, body=body)
    if action == 'pockets':
        body = req.json()
        require(body.get('action') in ('prepare','freeze') and 'trial_id' not in body,
                '只支持本研究口袋核查与冻结')
        from .site_review import route
        return route(app, req, sid, True, body=body)
    raise ApiError(404, 'NOT_FOUND', '不支持的计算操作')


def routes(app):
    return [
        ('GET', PREFIX+'session', lambda req: session(app, req)),
        ('POST', PREFIX+'preflight', lambda req: plan_creation_view.preflight(app, req)),
        ('POST', PREFIX+'create', lambda req: create(app, req)),
        ('POST', PREFIX+'(study_[0-9a-f]{32})/(source|start|pockets)',
         lambda req, sid, action: submit(app, req, sid, action)),
    ]
