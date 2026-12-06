"""从已登记的个性化研究推导网页下一步，计算交给现有任务。"""
from contracts import ContractError, fingerprint
from storage import new_id
from science_modules.plan_stages_contract import context

from .errors import ApiError, from_contract


def next_step(w, sid, settings, active_task):
    """依据本研究的实际运行和复核，给出一个当前可执行动作。"""
    from ..core import system_execution

    m, intake, draft = context(w, sid)
    current = m['current']
    if not draft or draft['plan']['mode'] != 'personalized':
        return None
    a03 = w.run(m, current['A03']) if current.get('A03') else None
    staged_a03 = bool(a03 and a03['config'].get('version') == 'A03.plan_intersection.1'
                      and not a03.get('execution_protocol') and not a03.get('batch_file'))
    # 早期失败的统一批次不接管后来已经归档的分阶段交集。
    if not staged_a03 and any(not system_execution.read_batch(w, m, ref)[0].get('foundation_stage')
                              for ref in m.get(system_execution.BATCHES, [])):
        return None
    if not a03:
        disease_result = w.result(m, current['A02']) if current.get('A02') else None
        if '标准化基因数' not in (disease_result or {}).get('summary', {}):
            return None

    def step(kind, module, title, detail, task=None, payload=None, prefix=None):
        action = {'kind': kind, 'module_id': module, 'title_zh': title, 'detail_zh': detail}
        token = fingerprint({'study_id': sid, 'plan_id': draft['plan_id'], 'runs': current,
                             'reviews': m['reviews'], 'action': action, 'task': task, 'payload': payload})
        action['expected_input_hash'] = token
        return action, task, payload, prefix

    def review(module):
        return step('review', module, f'复核 {module}', '请打开此阶段，核对当前结果并保存复核决定。')

    def effective(module):
        rid = current.get(module)
        return bool(rid and m['runs'][rid].get('result_file') and w.active(m, rid)
                    and w.result(m, rid)['outcome'] != 'failed')

    def approved(module):
        return bool(current.get(module) and w.approved(m, current[module]))

    def approval_payload(module):
        rid = current[module]
        decision = w.latest_review(m, w.run(m, rid)['artifact_id'])
        return {'run_id': rid, 'review_id': decision['review_id'], 'plan_id': draft['plan_id']}

    def compute(module, title, detail, task, payload, prefix=None):
        return step('task', module, title, detail, task, payload, prefix)

    def report():
        from ..core import report_registry

        if effective('A07'):
            return step('review', 'A07', '查看已归档报告', '报告已保存，可打开查看、下载及复核。')
        status = report_registry.current(w, m).info(w, sid)
        if not status['enabled']:
            return step('waiting', 'A07', '报告暂不能生成', '。'.join(status['blockers']) or status['message_zh'])
        payload = {key: status[key] for key in ('expected_report_run_id', 'expected_input_hash')}
        return compute('A07', '生成本批报告', '后台将复用同批已归档结果。', 'plan_report',
                       dict(payload, confirmed=True), 'planreportreq')

    if m.get('trashed'):
        return step('waiting', 'A00', '研究已归档为只读', '请在研究列表恢复后继续。')
    if active_task:
        value = step('busy', None, '后台正在处理', '可查看当前任务进度。')
        value[0]['task_id'] = active_task['task_id']
        return value
    if not approved('A00'):
        return review('A00')
    if not effective('A03'):
        if not effective('A01') or not effective('A02'):
            return compute('A00', '继续计算 A01、A02', '复用已有效的结果，并尝试补齐另一侧。',
                           'plan_a00_followup', approval_payload('A00'))
        return step('review', 'A03', '核对并生成交集', '在 A03 集中处理尚待决定的两侧资料，再生成交集。')
    if a03['config'].get('version') != 'A03.plan_intersection.1' or a03['inputs'].get('analysis_plan_id') != draft['plan_id']:
        return step('waiting', 'A00', '当前交集与保存方案不同', '请核对现行方案和此前的交集版本。')
    if not approved('A03'):
        return review('A03')
    if not w.result(m, current['A03'])['summary']['交集靶点数']:
        return report()

    params = draft['plan']['parameters']
    a04 = w.result(m, current['A04']) if effective('A04') else None
    ppi_run = w.run(m, current['A04']) if a04 else None
    needs_ppi = not a04 or (a04['summary'].get('handoff_blocked')
                            and ppi_run['config'].get('version') == 'A04.plan_network.1' and not ppi_run.get('execution_protocol'))
    a05_requested = params['a05.include_go'] or params['a05.include_kegg']
    if needs_ppi or not effective('A03_SELECT') or (a05_requested and not effective('A05')):
        return compute('A03', '继续计算交集后的就绪步骤', '后台会复用已完成结果，只处理仍缺的网络、富集或成分名单。',
                       'plan_a03_followup', approval_payload('A03'))
    if not approved('A04'):
        if a04['summary'].get('handoff_blocked'):
            return step('review', 'A04', '查看待核基因', '打开 A04，查看仍待核对的基因和证据。')
        return review('A04')
    if not approved('A03_SELECT'):
        return review('A03_SELECT')

    from ..core import plan_selection_ui, plan_preparation_ui

    selection = plan_selection_ui.info(w, sid)
    chosen = selection['selection']
    ids = {key: selection[key] for key in ('expected_a00', 'expected_a04', 'expected_plan_id')}
    if not chosen:
        state = selection['operations']['selection']
        if not state['enabled']:
            return step('waiting', 'A04', '先核对网络和方案', '。'.join(state['blockers']))
        return compute('A04', '生成受体名单', '按已通过的网络及其方案生成待复核名单。', 'a04_plan_selection', ids, 'planreq')
    if not selection['selection_review'] or selection['selection_review']['decision'] != 'approved':
        return step('review', 'A06_PREP', '复核受体名单', '请在对接准备页核对受体名单并保存复核。')
    if not selection['current_input']:
        state = selection['operations']['input']
        if not state['enabled']:
            return step('waiting', 'A06_PREP', '先核对对接输入', '。'.join(state['blockers']))
        payload = ids | {key: selection[key] for key in ('expected_a03', 'expected_a03_select')}
        payload.update(expected_selection_id=chosen['selection_id'], expected_selection_review_id=selection['selection_review']['review_id'])
        return compute('A06_PREP', '保存本批对接输入', '后台会固定已经复核的成分和受体名单。', 'a06_plan_input', payload, 'planreq')

    preparation = plan_preparation_ui.info(w, sid)
    if preparation['enabled']:
        if settings.science_tools_root is None or not settings.science_tools_root.is_dir():
            return step('waiting', 'A06_PREP', '本机科学工具待配置', '需要配置本机结构准备工具目录。')
        payload = {'expected_input_hash': preparation['input_hash'], 'expected_input_id': preparation['expected_input_id'],
                   'expected_preparation_run_id': preparation['expected_preparation_run_id'], 'confirmed': True}
        return compute('A06_PREP', '开始结构与配体准备', '按已复核范围准备结构和配体，失败保留原因。',
                       'a06_plan_preparation_ui', payload, 'planprep')
    prep_version = (preparation.get('current') or {}).get('version')
    if prep_version in ('A06.plan_preparation.2', 'A06.plan_preparation.3'):
        from ..core import reference_preparation

        reference = reference_preparation.info_v2(w, sid)
        if not reference['enabled']:
            return step('review', 'A06_PREP', '核对共晶参考', '打开对接准备页，在「共晶参考证据核查」保存本批选择。')
        payload = {key: reference[key] for key in ('expected_input_id', 'expected_preparation_run_id')}
        payload.update(expected_review_id=reference['reviews'][-1]['review_id'], confirmed=True)
        return compute('A06_PREP', '核验参考准备', '使用已保存的共晶参考证据，复用本批结构和配体。',
                       'a06_plan_reference_qualification_v2', payload, 'refprep')
    if prep_version == 'A06.plan_reference_preparation.2':
        ready = w.analysis_plan_a06_reviewable_info(sid)
        if ready['enabled']:
            payload = {'expected_preparation_run_id': ready['current_run_id'],
                       'expected_input_id': ready['expected_input_id'], 'confirmed': True}
            return compute('A06_PREP', '复验准备证据', '后台核验已保存的准备资料，完成后可复核。',
                           'a06_plan_reviewable_preparation', payload, 'reviewprep')
        from science_modules.a07 import staged_report_facts

        if staged_report_facts.supports(w, m) and staged_report_facts.preparation_has_no_pairs(w, m):
            return report()
        return step('waiting', 'A06_PREP', '准备暂不能复核', ready['reason_zh'])
    if not approved('A06_PREP'):
        if prep_version != 'A06.plan_reviewable_preparation.1':
            return step('waiting', 'A06_PREP', '准备暂不能复核', '请在对接准备页查看当前版本和具体原因。')
        return step('review', 'A06_PREP', '核对准备证据', '确认位点、参考配体和异常项后，完成准备复核。')
    if effective('A06') and w.result(m, current['A06'])['outcome'] == 'success':
        if not approved('A06'):
            return review('A06')
        if a05_requested and not approved('A05'):
            return review('A05')
        return report()

    from .plan_scoring_view import execution_blocker

    scoring = w.analysis_plan_a06_scoring_info(sid)
    reason = execution_blocker(settings, active_task) if scoring['enabled'] else scoring['reason_zh']
    if reason:
        return step('waiting', 'A06', '评分暂不能开始', reason)
    payload = {key: scoring[key] for key in ('expected_preparation_run_id', 'expected_preparation_review_id', 'expected_input_id')}
    payload.update(expected_a06_run_id=scoring['current_run_id'], confirmed=True)
    return compute('A06', '开始对接评分', '使用已通过的准备结果，按保存的参数评分。', 'a06_plan_scoring', payload, 'scoreq')


def resume(app, req, sid):
    """只执行服务器重新确认的当前动作，保留原任务预检及科学复核。"""
    body = req.json()
    if not isinstance(body, dict) or set(body) != {'expected_input_hash'} or not isinstance(body['expected_input_hash'], str):
        raise ApiError(422, 'VALIDATION_FAILED', '续做只接受当前动作指纹。')
    w = app.kernel.workflow()
    try:
        with w.handoff_read_cache():
            candidate = next_step(w, sid, app.settings, app.tasks.active_for(sid))
    except ContractError as error:
        raise from_contract(str(error)) from error
    if not candidate or candidate[0]['expected_input_hash'] != body['expected_input_hash']:
        raise ApiError(409, 'STALE_VERSION', '研究状态已改变，请刷新后继续。')
    action, kind, payload, prefix = candidate
    if kind is None:
        raise ApiError(409, 'GATE_BLOCKED', action['detail_zh'])
    if prefix:
        operator_field = {
            'a06_plan_scoring': 'operator',
            'a06_plan_reference_qualification_v2': 'reviewer',
            'a06_plan_reviewable_preparation': 'reviewer',
        }.get(kind, 'author')
        payload.update(request_id=new_id(prefix), note='按网页明确续做，使用本研究已保存的方案与复核结果。')
        payload[operator_field] = '计算工作台'
    if kind == 'plan_report':
        from ..core.report_registry import queued_payload

        try:
            payload = queued_payload(w, sid, payload)
        except ContractError as error:
            raise from_contract(str(error)) from error
    task, created = app.tasks.submit(sid, kind, '计算工作台', payload)
    if not created:
        raise ApiError(409, 'GATE_BLOCKED', '当前研究已有后台任务，请查看进度。')
    return {'task': task, 'message_zh': app._task_message(task)}, 202
