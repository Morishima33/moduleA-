"""A01 补充靶点与 A03 独立对照预览接口。"""
import csv
import io

from intersection_flow import venn_svg
from ..core import supplemental_targets as core
from .errors import ApiError, not_found


def info(app, req, sid):
    """只返回已登记的摘要，交集全表通过独立下载读取。"""
    workflow = app.kernel.workflow()
    value = core.context(workflow, workflow.load(sid))
    if value['latest']:
        receipt = value['latest']
        value['latest'] = _view(sid, receipt)
        value['latest']['a05_task'] = _completed_analysis(app, sid, receipt)
    return value


def _completed_analysis(app, sid, receipt):
    """同批结果可重新打开，其他版本和手工输入不关联。"""
    from contracts import ContractError, fingerprint
    from ..core import independent_a05 as model
    digest = fingerprint(receipt)
    for task in app.tasks.list(sid):
        if task['kind'] != model.TASK_KIND or task['state'] != 'succeeded' or task['study_id'] != sid:
            continue
        try:
            _, result = model.get_result(app.settings, sid, task['task_id'])
            source = result['input']
            if (source.get('mode') == 'supplement' and source.get('revision_id') == receipt['revision_id']
                    and source.get('preview_hash') == digest):
                return task['task_id']
        except (ContractError, OSError, ValueError, KeyError, TypeError):
            continue
    return None


def prepare(app, req, sid):
    """在当前来源绑定下另存扩展预览，正式 A01/A03 不作改动。"""
    if app.tasks.active_for(sid):
        raise ApiError(409, 'GATE_BLOCKED', '当前研究有后台任务，请完成后再生成补充预览')
    return _view(sid, core.preview(app.kernel.workflow(), sid, req.json()))


def download(app, req, sid, revision, kind):
    """图和表从同一已登记预览读取。"""
    workflow = app.kernel.workflow()
    result = core.context(workflow, workflow.load(sid))['latest']
    if not result or result['revision_id'] != revision:
        raise not_found('当前补充靶点预览')
    if kind == 'venn':
        values = result['extended']
        svg = venn_svg({'仅方剂靶点数': values['formula_only'], '交集靶点数': values['intersection'],
                        '仅疾病靶点数': values['disease_only']}, '方剂与补充靶点', '疾病')
        return ('download', svg.encode(), 'A03_supplement_venn.svg', 'image/svg+xml')
    if kind != 'csv':
        raise not_found('补充靶点预览附件')
    stream = io.StringIO(newline='')
    writer = csv.writer(stream)
    writer.writerow(('HGNC编号', '基因符号', '仅来自用户补充'))
    for row in result['intersection']:
        writer.writerow((row['target_id'], row['symbol'], '是' if row['supplement_only'] else '否'))
    return ('download', stream.getvalue().encode('utf-8-sig'), 'A03_supplement_intersection.csv', 'text/csv; charset=utf-8')


def _view(sid, receipt):
    """附件链接绑定具体预览编号，科学表和源版本不由前端拼接。"""
    data = {key: value for key, value in receipt.items() if key != 'intersection'}
    base = f"/api/v1/studies/{sid}/analysis-plan/supplemental-targets/{receipt['revision_id']}/"
    data.update(venn_url=base + 'venn', intersection_url=base + 'csv')
    return data
