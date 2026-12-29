"""结合口袋审核接口，拒绝浏览器自报证据和坐标。"""
from threading import Lock
from contracts import ContractError,require
from .errors import from_contract
from .independent_a05 import completed,study
from ..core import site_review as model
from ..tasks.manager import AUTOMATIC_PIPELINE

_guard=Lock()


def route(app,req,sid,writing=False,*,body=None):
    study(app,sid,writing=writing)
    if body is None:
        body=req.json() if writing else {}
    try:
        require(type(body) is dict,'请求格式错误')
        tid=body.get('trial_id') if writing else req.query1('trial_id')
        if tid is not None:
            require(isinstance(tid,str) and tid,'请选择本研究的试跑')
            completed(app,sid,tid)
        ctx=model.context(app.settings,sid,tid)
        if not writing:
            if req.query1('report') is not None:
                from ..core.layer_report import download
                require('base' in ctx, '请先完成本研究的分层对接')
                return download(ctx, model.load(ctx), req.query1('job'), req.query1('report'))
            return model.info(ctx,app.tasks.active_for(sid))
        def submit(payload):
            kind=model.joint.KIND if tid else AUTOMATIC_PIPELINE
            label='审核结合口袋' if payload['site_action']=='prepare' else '按冻结口袋对接'
            task,created=app.tasks.submit(sid,kind,label,payload)
            require(created,'本研究有任务在运行，请稍后再试')
            return dict(task=task),202
        with _guard:
            if body.get('action') in ('pause','resume'):
                require(app.tasks.active_for(sid),'当前无运行任务')
                return model.control(ctx,body)
            require(not app.tasks.active_for(sid),'请等待本研究当前任务完成')
            return model.request(ctx,body,submit)
    except ContractError as error:
        raise from_contract(str(error)) from error
