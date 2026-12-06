"""一次启动后的自动研究任务。按依赖接续，保留原计算记录和人工决定。"""
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from time import sleep
from urllib.error import URLError

from contracts import ContractError, fingerprint, require, safe_id
from storage import (file_record, new_id, now, read_json, verified_file,
                     wait_for_parallel_publication, write_json, write_lock)

VERSION = 'ModuleA.automatic_pipeline.1'
INDEX = 'analysis_plan_automatic_runs'
GRAPH = {
    'A00': (),
    'A01': ('A00',), 'A02': ('A00',),
    'A03': ('A01', 'A02'),
    'A04': ('A03',), 'A05': ('A03',), 'A03_SELECT': ('A03',),
    'A04_SELECTION': ('A04',), 'A06_INPUT': ('A03_SELECT', 'A04_SELECTION'),
    'A06_PREP': ('A06_INPUT',), 'A06_QUALIFY': ('A06_PREP',), 'A06': ('A06_QUALIFY',),
}
FINAL = {'complete', 'partial', 'failed', 'paused'}
ACCEPTED = {'complete', 'reused'}
RESULT_MODULE = {'A06_QUALIFY': 'A06_PREP'}


def _row(stage, state, reason, **details):
    return {'stage': stage, 'state': state, 'reason_zh': reason, **details}


def _temporary(error):
    """只对临时连接故障和服务端限流重试，其他失败保留原说明。"""
    while error is not None:
        code = getattr(error, 'code', None)
        if isinstance(error, (TimeoutError, ConnectionError, URLError)) and (
                code is None or code in (408, 429, 500, 502, 503, 504)):
            return True
        error = error.__cause__
    return False


def run_graph(graph, execute, record):
    """同时调度可运行分支。任一分支的失败只影响其依赖方。"""
    pending = dict(graph)
    done = {}
    running = {}

    def finish(row):
        done[row['stage']] = row
        record(row)

    def run(stage):
        with wait_for_parallel_publication():
            for attempt in range(2):
                try:
                    return execute(stage)
                except Exception as error:
                    if attempt or not _temporary(error):
                        return _row(stage, 'failed', str(error) or type(error).__name__)
                    sleep(1)

    with ThreadPoolExecutor(max_workers=2) as pool:
        while pending or running:
            for stage, parents in list(pending.items()):
                if not all(parent in done for parent in parents):
                    continue
                del pending[stage]
                unavailable = [parent for parent in parents if done[parent]['state'] not in ACCEPTED]
                if not unavailable:
                    running[pool.submit(run, stage)] = stage
                elif all(done[parent]['state'] == 'not_applicable' for parent in unavailable):
                    finish(_row(stage, 'not_applicable', '上游不适用：' + '、'.join(unavailable)))
                else:
                    finish(_row(stage, 'blocked', '缺少可用结果：' + '、'.join(unavailable)))
            if running:
                finished, _ = wait(running, return_when=FIRST_COMPLETED)
                for job in finished:
                    del running[job]
                    finish(job.result())
            else:
                require(not pending, '自动执行依赖未定义或存在循环')
    return done


def _folder(workflow, sid, run_id):
    safe_id(run_id, 'autorun')
    return workflow.location(sid) / 'decisions/analysis_plans/automatic_runs' / run_id


def _input(manifest):
    """同时绑定研究、保存的全套方案和明确写入的来源版本。"""
    keys = ('study_id', 'trashed', 'current', 'analysis_plan_records', 'reviews',
            'current_component_uploads', 'current_system_component_sources', 'current_source_staging',
            'analysis_plan_system_manual_source_records', 'current_analysis_plan_identity_exception')
    return fingerprint({key: manifest.get(key) for key in keys} |
                       {'current_files': {rid: manifest['runs'][rid] for rid in manifest['current'].values()}})


def external_sources(manifest):
    """固定需要用户提供的资料，后台绑定的公共查询另有自己的回执。"""
    return {key: manifest.get(key) for key in ('current_component_uploads', 'current_source_staging',
            'analysis_plan_system_manual_source_records', 'current_analysis_plan_identity_exception')}


def read_intent(workflow, manifest, ref):
    """原一次授权只从本研究索引读取，不能传入任意批次或路径。"""
    require(ref in manifest.get(INDEX, []), '本研究未登记全自动任务')
    value = read_json(verified_file(workflow.location(manifest['study_id']), ref))
    require(value['schema_version'] == VERSION and value['study_id'] == manifest['study_id']
            and _folder(workflow, value['study_id'], value['run_id']) / 'request.json'
            == workflow.location(value['study_id']) / ref['path'], '自动任务授权来源无效')
    return value


def _registered(workflow, manifest, run_id):
    path = (_folder(workflow, manifest['study_id'], run_id) / 'request.json').relative_to(
        workflow.location(manifest['study_id'])).as_posix()
    ref = next((item for item in manifest.get(INDEX, []) if item['path'] == path), None)
    return ref, read_intent(workflow, manifest, ref)


def _state(workflow, intent):
    folder = _folder(workflow, intent['study_id'], intent['run_id'])
    path = folder / 'progress.json'
    if not path.exists():
        return {'schema_version': VERSION, 'run_id': intent['run_id'], 'state': 'running', 'stages': {}}
    value = read_json(path)
    require(value['run_id'] == intent['run_id'] and value['schema_version'] == VERSION, '自动任务进度归属错误')
    return value


def _intake(workflow, manifest):
    a00 = manifest['current'].get('A00')
    return ((workflow.result(manifest, a00) or {}).get('summary') if a00 else None) or {}


def _label(intake):
    return ' 与 '.join(value for value in (intake.get('formula'), intake.get('disease')) if value)


def info(workflow, sid, *, stage=None):
    """读取轻量进度与登记，文件下载在专用入口核验归档。"""
    manifest = workflow.load(sid)
    intake = _intake(workflow, manifest)
    supported = (manifest.get('workflow_profile') == 'A00.preupload.2'
                 and intake.get('analysis_plan_profile') == 'ModuleA.analysis_plan.1')
    token = _input(manifest)
    refs = manifest.get(INDEX, [])
    intent = read_intent(workflow, manifest, refs[-1]) if refs else {}
    value = _state(workflow, intent) if refs else {}
    state = value.get('state', 'idle')
    selected_plan = (manifest.get('analysis_plan_records') or [None])[-1]
    stale = bool(state in FINAL and (value.get('finished_input') != token or intent.get('plan_file') != selected_plan))
    pending = (intent.get('expected_input_hash') if state == 'running' and not manifest.get('trashed')
               and token == intent.get('input_at_start', intent.get('expected_input_hash')) else None)
    startable = bool(supported and not manifest.get('trashed') and manifest.get('analysis_plan_records')
                     and (not refs or stale or state in ('paused', 'failed')))
    downloads = []
    if not stale and value.get('report'):
        for index, ref in enumerate(value['report']['files']):
            name = ref['path'].rsplit('/', 1)[-1]
            downloads.append({'label_zh': name.removesuffix('.docx'), 'name': name,
                              'url': f"/api/v1/studies/{sid}/analysis-plan/automatic-pipeline/reports/{value['run_id']}/files/{index}"})
    stages = [_row(key, 'pending', '等待后台执行') for key in (*GRAPH, 'A07')]
    if not stale:
        stages = [value.get('stages', {}).get(row['stage'], row) for row in stages]
        score_index = list(GRAPH).index('A06')
        score, qualified = stages[score_index], value.get('stages', {}).get('A06_QUALIFY', {})
        if (score['state'] == 'partial' and not score.get('run_id') and
                qualified.get('run_id') == manifest['current'].get('A06_PREP') and
                qualified.get('counts', {}).get('ready_pairs') == 0):
            stages[score_index] = dict(score, run_id=qualified['run_id'], module_id='A06_PREP')
    if stage == 'A06' and not stale:
        row = next(item for item in stages if item['stage'] == 'A06')
        stages[stages.index(row)] = _score_preview(workflow, manifest, value, row)
    elif stage in ('A03', 'A04', 'A05') and not stale:
        row = next(item for item in stages if item['stage'] == stage)
        stages[stages.index(row)] = _result_preview(workflow, manifest, row)
    message = ('资料或方案已更新，可以启动新一轮。' if stale else value.get('message_zh')
               or ('按当前登记和保存方案自动计算。' if supported else '此研究仍使用原入口。'))
    if manifest.get('trashed'):
        message = '研究已归档。恢复后可以启动计算。'
    elif supported and not manifest.get('analysis_plan_records'):
        message = '请在研究登记中先保存方案。'
    blockers = []
    if supported and not manifest['current'].get('A02') and not manifest.get('analysis_plan_system_manual_source_records'):
        blockers.append('还没有 GeneCards 和 OMIM 原件。可以先分析已有资料，补齐后再续算。')
    if refs and state in FINAL:
        token = fingerprint({'inputs': token, 'previous_run': value['run_id']})
    return {'supported': supported, 'study_label_zh': _label(intake), 'state': 'idle' if stale else state,
            'can_start': startable, 'expected_input_hash': token if startable else None,
            'message_zh': message, 'stages': stages, 'downloads': downloads, 'blockers': blockers,
            'run_id': value.get('run_id'), 'pending_input_hash': pending}


def _result_preview(workflow, manifest, row):
    """读取阶段绑定的归档结果，按原顺序提供少量记录。"""
    stage, rid = row['stage'], row.get('run_id')
    if not rid or manifest['current'].get(stage) != rid or row['state'] not in ('complete', 'reused', 'partial'):
        return row
    tables = (workflow.result(manifest, rid) or {}).get('tables', {})

    def table(title, columns, source, sample):
        return {'title_zh': title, 'columns': columns, 'total': len(source), 'rows': sample}

    if stage == 'A03':
        source = tables.get('intersection_targets', [])
        previews = [table('交集靶点', ['基因', '靶点编号'], source,
                          [[item.get('symbol'), item.get('target_id')] for item in source[:5]])]
    elif stage == 'A04':
        source = tables.get('round2', [])
        previews = [table('Degree 第二轮', ['基因', '靶点编号', '连接数'], source,
                          [[item.get('symbol'), item.get('target_id'), item.get('degree')] for item in source[:5]])]
    else:
        previews = []
        for label in ('BP', 'CC', 'MF', 'KEGG'):
            source = tables.get(f'{label.lower()}_plan_top', [])
            if source:
                previews.append(table(label, ['编号', '名称', '匹配数', '校正后 P 值'], source,
                                      [[item.get('ID'), item.get('description_zh') or item.get('Description'),
                                        item.get('Count'), item.get('p.adjust')] for item in source[:2]]))
    return dict(row, result_preview=[preview for preview in previews if preview['rows']])


def _score_preview(workflow, manifest, value, row):
    """首批单元格从本批已归档的表读取，完整矩阵及原件继续走专用核验。"""
    current = manifest['current']
    prep = current.get('A06_PREP')
    saved = value.get('stages', {})
    if not prep or saved.get('A06_QUALIFY', {}).get('run_id') != prep:
        return row
    home = workflow.location(manifest['study_id'])
    prep_run = workflow.run(manifest, prep)
    fixed = prep_run['inputs'].get('system_input_ref')
    if not fixed:
        return row
    scope = read_json(verified_file(home, fixed))['payload']
    score = row.get('run_id') if row.get('module_id') != 'A06_PREP' else None
    if score and current.get('A06') == score:
        pairs = workflow.result(manifest, score)['tables'].get('plan_scoring_pairs', [])
        module, rid = 'A06', score
    else:
        result = workflow.result(manifest, prep)
        if result['summary'].get('ready_pairs') != 0:
            return row
        pairs = result['tables'].get('planned_pairs', [])
        module, rid = 'A06_PREP', prep
    compounds = {item['compound_id']: item.get('name_zh') or item.get('name') or item['compound_id']
                 for item in scope['compounds']}
    receptors = {item['target_id']: item.get('symbol') or item['target_id'] for item in scope['receptors']}
    first = [{'compound': compounds.get(pair['compound_id'], pair['compound_id']),
              'receptor': receptors.get(pair['target_id'], pair['target_id']),
              'score': pair.get('score'), 'state_zh': pair.get('state_zh') or pair['state'],
              'reason_zh': pair.get('reason_zh') or ''} for pair in pairs[:20]]
    return dict(row, module_id=module, run_id=rid, preview={'total': len(pairs), 'rows': first})


def start(workflow, sid, expected_input_hash):
    """保存一次授权；双击同一输入返回相同任务编号。"""
    with wait_for_parallel_publication(), write_lock(workflow.root):
        manifest = workflow.load(sid)
        require(not manifest.get('trashed'), '回收站研究只读')
        refs = manifest.get(INDEX, [])
        if refs:
            last = read_intent(workflow, manifest, refs[-1])
            if last['expected_input_hash'] == expected_input_hash and _state(workflow, last)['state'] not in ('paused', 'failed'):
                return last
        status = info(workflow, sid)
        require(status['can_start'] and expected_input_hash == status['expected_input_hash'], '自动执行输入已改变，请刷新')
        plan = workflow._analysis_plan_records(manifest)[-1]
        require(plan['expected_a00'] == manifest['current'].get('A00'), '保存方案与当前登记不同')
        run_id = new_id('autorun')
        intent = {'schema_version': VERSION, 'study_id': sid, 'run_id': run_id,
                  'expected_input_hash': expected_input_hash, 'plan_id': plan['plan_id'],
                  'input_at_start': _input(manifest), 'external_sources': external_sources(manifest),
                  'plan_file': manifest['analysis_plan_records'][-1], 'a00': plan['expected_a00'],
                  'human_review_written': False, 'created_at': now()}
        path = _folder(workflow, sid, run_id) / 'request.json'
        write_json(path, intent)
        manifest.setdefault(INDEX, []).append(file_record(workflow.location(sid), path, 'automatic_pipeline_request'))
        workflow.save(manifest)
        return intent


def cancel(workflow, sid, run_id):
    """任务进程停下后，保留已完成阶段与下载，并记录用户暂停。"""
    _interrupt(workflow, sid, run_id, 'paused', '已暂停。已保存的结果可复用。')


def fail(workflow, sid, run_id, message):
    """启动器失败时将运行状态落盘，保留有效阶段并允许重新启动。"""
    _interrupt(workflow, sid, run_id, 'failed', message)


def _interrupt(workflow, sid, run_id, state, message):
    manifest = workflow.load(sid)
    _, intent = _registered(workflow, manifest, run_id)
    value = _state(workflow, intent)
    if value['state'] not in FINAL:
        value.update(state=state, message_zh=message, finished_input=_input(manifest))
        write_json(_folder(workflow, sid, run_id) / 'progress.json', value, replace=True)


def report_file(workflow, sid, run_id, index):
    """仅下载本研究已登记并逐字节核对的报告。"""
    from . import automatic_report

    manifest = workflow.load(sid)
    _, intent = _registered(workflow, manifest, run_id)
    record = _state(workflow, intent).get('report')
    require(record and type(index) is int and 0 <= index < len(record['files']), '未找到本批报告')
    checked = automatic_report.read(workflow, manifest, run_id, record)
    file = checked['files'][index]
    return verified_file(workflow.location(sid), file), file


def execute(workflow, sid, run_id, *, tools=None, progress=None):
    """按保存的授权调度科学模块并归档真实可用报告。"""
    from threading import Lock
    from . import automatic_report
    from .automatic_science import Stages

    manifest = workflow.load(sid)
    ref, intent = _registered(workflow, manifest, run_id)
    value = _state(workflow, intent)
    if value['state'] in FINAL:
        return value
    path = _folder(workflow, sid, run_id) / 'progress.json'
    existing = automatic_report.recover(workflow, manifest, run_id)
    if existing:
        state = existing['state']
        value['stages']['A07'] = _row('A07', 'complete', '主报告和简略版已保存')
        value.update(report=existing, state=state,
                     message_zh='报告可以下载。' if state == 'complete' else '部分结果可下载。缺项与影响见报告。',
                     finished_input=value.get('report_inputs', _input(manifest)))
        write_json(path, value, replace=True)
        return value
    lock = Lock()

    def record(row):
        with lock:
            value['stages'][row['stage']] = row
            write_json(path, value, replace=True)

    def begin(stage):
        record(_row(stage, 'running', '正在后台执行'))
        if progress:
            progress(stage)

    stages = Stages(workflow, intent, ref, tools=tools, progress=progress, begin=begin)
    done = run_graph(GRAPH, stages.run, record)
    state = 'complete' if all(row['state'] in (ACCEPTED | {'not_applicable'}) for row in done.values()) else 'partial'
    try:
        manifest = workflow.load(sid)
        report_inputs = _input(manifest)
        value['report_inputs'] = report_inputs
        begin('A07')
        snapshot = {'state': state, 'study_label_zh': _label(_intake(workflow, manifest)),
                    'plan_file': intent['plan_file'], 'stages': [done[stage] for stage in GRAPH]}
        value['report'] = automatic_report.publish(workflow, manifest, run_id, snapshot)
        record(_row('A07', 'complete', '主报告和简略版已保存'))
        value.update(state=state, message_zh='报告可以下载。' if state == 'complete' else '部分结果可下载。缺项与影响见报告。')
    except Exception as error:
        record(_row('A07', 'failed', str(error) or type(error).__name__))
        value.update(state='failed', message_zh='保存报告失败。已计算的结果可复用。')
    value['finished_input'] = report_inputs if value.get('report') else _input(workflow.load(sid))
    write_json(path, value, replace=True)
    return value
