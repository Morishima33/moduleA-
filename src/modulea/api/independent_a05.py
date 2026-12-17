"""独立 A05 预上传、显式排队、结果及原始附件的工作台接口。"""
from contracts import ContractError
from .errors import ApiError, from_contract, not_found
from ..core import independent_a05 as model


def study(app, sid, *, writing=False):
    """沿用工作台研究存在性和回收站约束。"""
    manifest = app.kernel.read_workflow().load(sid)
    if writing and manifest.get('trashed'):
        raise ApiError(423, 'TRASHED_READONLY', '回收站中的研究仅供查看')
    return manifest


def info(app, req, sid):
    """返回执行条件和最近的独立任务，读取页面不启动分析。"""
    manifest = study(app, sid)
    blockers = model.source_status(app.settings)
    if manifest.get('trashed'):
        blockers.append('回收站中的研究仅供查看。')
    if app.tasks.active_for(sid):
        blockers.append('请等待本研究当前后台任务结束。')
    history = [task for task in app.tasks.list(sid) if task['kind'] == model.TASK_KIND]
    return dict(enabled=not blockers, blockers=blockers, tasks=history)


def preview(app, req, sid):
    """保留上传文件并列出实际工作表，尚未提交 R 计算。"""
    study(app, sid, writing=True)
    try:
        fields, files = req.multipart()
        if fields:
            raise ApiError(422, 'VALIDATION_FAILED', '预上传只接收一个 Excel 文件')
        original = files['upload']
        return model.upload_workbook(app.settings, sid, original['name'], original['data'])
    except ContractError as error:
        raise from_contract(str(error)) from error


def submit(app, req, sid):
    """接受一个明确输入并排队，科学计算和验证由后台执行。"""
    study(app, sid, writing=True)
    blockers = model.source_status(app.settings)
    if blockers:
        raise ApiError(409, 'GATE_BLOCKED', ' '.join(blockers))
    try:
        body = model.input_request(app.settings, sid, req.json())
    except ContractError as error:
        raise from_contract(str(error)) from error
    task, created = app.tasks.submit(sid, model.TASK_KIND, '独立 A05', body)
    if not created:
        raise ApiError(409, 'GATE_BLOCKED', '请等待本研究当前后台任务结束')
    return dict(task=task, message_zh='独立 A05 已提交，可在后台任务中查看进度。'), 202


def completed(app, sid, task_id):
    """附件只属于已成功发布的同研究同类任务。"""
    study(app, sid)
    task = app.tasks.get(task_id)
    if not task or task['study_id'] != sid or task['kind'] != model.TASK_KIND:
        raise not_found('本研究的独立 A05 任务')
    if task['state'] != 'succeeded':
        raise ApiError(409, 'GATE_BLOCKED', '独立 A05 任务尚无已完成的报告和图件')
    try:
        return model.get_result(app.settings, sid, task_id)
    except ContractError as error:
        raise ApiError(503, 'ARCHIVE_UNAVAILABLE', str(error)) from error


def result(app, req, sid, task_id):
    """由已核准任务作用域生成文件下载入口。"""
    _, value = completed(app, sid, task_id)
    revised = value.pop('translation_revision', {}).get('files', {})
    files = []
    for key, original in value['files'].items():
        ref = revised.get(key, original)
        route = key + '_v2' if key in revised else key
        files.append(dict(key=key, name=model.FILES[key][0], bytes=ref['bytes'],
                     download_url=f'/api/v1/studies/{sid}/analysis-plan/independent-a05/{task_id}/files/{route}'))
    return dict(value, files=files)


def download(app, req, sid, task_id, key):
    """返回本次实际校验过的同一份附件字节。"""
    folder, value = completed(app, sid, task_id)
    refs = value['files']
    if key.endswith('_v2'):
        refs = value.get('translation_revision', {}).get('files', {})
        key = key[:-3]
    if key not in model.FILES or key not in refs:
        raise not_found('独立 A05 附件')
    name, mime = model.FILES[key]
    try:
        return 'download', model.read_checked(folder, refs[key]), name, mime
    except ContractError as error:
        raise ApiError(503, 'ARCHIVE_UNAVAILABLE', str(error)) from error


def joint(app, req, sid, task_id, *, start=False, file=None):
    """独立试跑只绑定本研究成功的补充交集任务。"""
    import json
    from ..core import joint_trial as trial
    completed(app, sid, task_id)
    try:
        root, *_ = trial.inputs(app.settings, sid, task_id)
        result = trial.published(root)
        payload = dict(run_id=task_id, key=root.name)
        if start:
            if req.json() != {'key':root.name} or result:
                raise ApiError(409,'GATE_BLOCKED','试跑结果或上游已更新，请刷新')
            task, created = app.tasks.submit(sid, trial.KIND, '联合来源独立试跑', payload)
            if not created:
                raise ApiError(409,'GATE_BLOCKED','本研究有任务正在运行，请在后台任务中查看')
            return dict(task=task), 202
        if file is not None:
            if file not in trial.FILES or not result:
                raise not_found('试跑附件')
            name, mime = trial.FILES[file]
            return 'download', model.read_checked(root, result['files'][file]), name, mime
        if result:
            base = f'/api/v1/studies/{sid}/analysis-plan/independent-a05/{task_id}/joint-trial/files/'
            result = dict(result, files={name:base+name for name in trial.FILES})
        recent = None
        if not result:
            for task in app.tasks.list(sid):
                if task['kind']==trial.KIND and json.loads(app.tasks._raw(task['task_id'])['payload'])==payload:
                    recent = task
                    break
        return dict(key=root.name, task=recent, result=result)
    except ContractError as error:
        raise from_contract(str(error)) from error
