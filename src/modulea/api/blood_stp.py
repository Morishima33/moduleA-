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
    return panel(app, sid)


def panel(app, sid):
    from ..core import blood_chembl
    wf = app.kernel.read_workflow()
    manifest, _, info, _ = blood_stp._view(wf, sid)
    current = app.tasks.active_for(sid)
    return dict(info, chembl=blood_chembl.saved(wf, manifest, info),
                chembl_task=current if current and current['kind'] == blood_chembl.KIND else None)


def submit(app, sid, body=None, revision=None):
    from ..core import blood_chembl
    wf = app.kernel.read_workflow()
    manifest, _, info, _ = blood_stp._view(wf, sid)
    if revision is not None:
        require(revision == info['revision_id'], '入血证据已更新，请在入血成分区重新启动')
        body = {'binding':info['binding']}
    if body != {'binding':info['binding']}:
        raise ApiError(409, 'STALE_VERSION', '请刷新后核对当前入血清单')
    require(not blood_chembl.saved(wf, manifest, info), '本批已完成，无需重复计算')
    require(blood_chembl.candidates(info) or any(r['cid'] in info['missing_cids'] and not r['known']
                                                for r in info['rows']), '没有符合条件的入血成分')
    task, created = app.tasks.submit(sid, blood_chembl.KIND, '', body)
    if not created:
        raise ApiError(409, 'GATE_BLOCKED', '当前研究有后台任务，请稍后再试')
    return {'task':task, 'message_zh':app._task_message(task)}
