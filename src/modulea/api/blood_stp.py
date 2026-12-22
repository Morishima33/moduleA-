"""仅接受服务端已筛选的入血结构，网页不可提交预测靶点列表。"""
from contracts import require
from ..core import blood_stp
from .errors import ApiError


def update(app, req, sid):
    if app.tasks.active_for(sid):
        raise ApiError(409, 'GATE_BLOCKED', '请等待当前研究任务结束')
    wf = app.kernel.workflow()
    if req.handler.headers.get_content_type() == 'multipart/form-data':
        fields, files = req.multipart()
        require(set(fields) == {'binding', 'key', 'mode', 'confirmed'} and set(files) == {'upload'}
                and files['upload']['name'].lower().endswith('.csv'), '请选择单个成分的 STP 原始 CSV')
        blood_stp.import_result(wf, sid, fields['binding'], fields['mode'], fields['key'],
                                fields['confirmed'], files['upload']['data'])
    else:
        body = req.json()
        require(set(body) == {'binding', 'mode'}, '只需提交核对范围和当前版本')
        blood_stp.prepare(wf, sid, body['binding'], body['mode'])
    return blood_stp.view(app.kernel.read_workflow(), sid)
