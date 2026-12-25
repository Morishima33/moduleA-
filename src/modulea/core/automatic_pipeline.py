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
    import ssl
    seen = set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        if isinstance(error, ssl.SSLError) or isinstance(getattr(error, 'reason', None), ssl.SSLError):
            return False
        code = getattr(error, 'code', None)
        if isinstance(error, (TimeoutError, ConnectionError, URLError)) and (
                code is None or code in (408, 429, 500, 502, 503, 504)):
            return True
        if code is not None:
            return False
        error = error.__cause__ or (None if error.__suppress_context__ else error.__context__)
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
            for attempt in range(3):
                try:
                    return execute(stage)
                except Exception as error:
                    if attempt >= 2 or not _temporary(error):
                        return _row(stage, 'failed', str(error) or type(error).__name__)
                    delay = (2, 8)[attempt]
                    record(_row(stage, 'running', f'连接暂时中断，{delay} 秒后重试（{attempt + 1}/2）'))
                    sleep(delay)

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


def retry_objects(result):
    """只补临时来源失败，保留参数化、质控失败和永久缺失。"""
    return {(row['object_type'], row['object_id']) for row in result['tables'].get('source_diagnostics', [])
            if row.get('retryable') is True and row.get('failure_code') == 'request_failed'
            and row['object_type'] in ('compound', 'receptor')}


def retry_tool_objects(home, run, result):
    """已归档 P2Rank 启动路径失败可重做准备，结构或口袋不合格继续保留。"""
    candidates={row['target_id'] for row in result['tables'].get('receptor_preparation',[]) if row['state']=='NA'}
    if not candidates:
        return set()
    fact=read_json(verified_file(home,run['inputs']['source_preparation_fact']))
    retry=set()
    for row in fact['receptors']:
        if row['target_id'] not in candidates:continue
        for trace in row.get('attempts',[]):
            evidence=trace['evidence']
            if (str(evidence.get('error_zh') or '').startswith('[WinError 267] ') and
                evidence.get('pocket_complete') is True and evidence.get('environment_resolved') is True and
                evidence.get('receptor_ready') is False):
                retry.add(('receptor',row['target_id']))
                break
            if evidence.get('error_zh')!='P2Rank第1次运行失败':continue
            for ref in evidence['files']:
                if not ref['path'].endswith('/p2rank/repeat_1_execution.json'):continue
                log=read_json(verified_file(home,ref));error=log.get('stderr','').lower()
                if log.get('returncode')==1 and not log.get('stdout','').strip() and any(
                        phrase in error for phrase in ('找不到指定的路径','cannot find the path specified','ϵͳ�Ҳ���ָ����·����'.lower())):
                    retry.add(('receptor',row['target_id']))
    return retry


def _retry_preparation(workflow, manifest, value, *, allow_backups=False):
    """仅在同一方案的已归档 A06 缺少临时来源时开放补算。"""
    stages=value.get('stages',{});score=stages.get('A06',{});prep=stages.get('A06_QUALIFY',{}).get('run_id')
    if value.get('state')!='partial' or score.get('state')!='partial' or not prep or prep!=manifest['current'].get('A06_PREP'):
        return None
    run=workflow.run(manifest,prep)
    if run['config']['version']!='A06.system_qualification.3':return None
    review=workflow.latest_review(manifest,run['artifact_id'])
    if review and review['decision']!='approved':return None
    score_id=manifest['current'].get('A06')
    if score_id:
        if score_id!=score.get('run_id'):return None
        score_run=workflow.run(manifest,score_id);review=workflow.latest_review(manifest,score_run['artifact_id'])
        if score_run['config']['version']!='A06.system_scoring.3' or (review and review['decision']!='approved'):
            return None
    result=workflow.result(manifest,prep)
    if result and (retry_objects(result) or retry_tool_objects(workflow.location(manifest['study_id']),run,result)
                   or (allow_backups and any(row['state']=='NA' for row in result['tables'].get('receptor_preparation',[])))):
        return prep
    return None


def info(workflow, sid, *, stage=None):
    """读取轻量进度与登记，文件下载在专用入口核验归档。"""
    from science_modules.a06.official_structure_backups import VERSION as BACKUP_VERSION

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
    already_searched=intent.get('a06_backup',{}).get('version')==BACKUP_VERSION
    retry_prep = None if stale else _retry_preparation(workflow, manifest, value,allow_backups=not already_searched)
    failed_stages = [name for name, row in value.get('stages', {}).items()
                     if row.get('state') == 'failed'] if not stale and state == 'partial' else []
    startable = bool(supported and not manifest.get('trashed') and manifest.get('analysis_plan_records')
                     and (not refs or stale or failed_stages or retry_prep or state in ('paused', 'failed')))
    if (not stale and supported and not manifest.get('trashed') and state in ('complete','partial')
            and intent.get('pocket_policy')!='A06.experimental_sites.1' and value.get('stages',{}).get('A06_INPUT')):
        startable=True
    if not stale and state=='paused' and value.get('awaiting_sites'):
        startable=False
    downloads = []
    if not stale and value.get('report'):
        report_run=value['report'].get('run_id',value['run_id'])
        for index, ref in enumerate(value['report']['files']):
            name = ref['path'].rsplit('/', 1)[-1]
            label=name.removesuffix('.docx')+('（补算前）' if report_run!=value['run_id'] else '')
            downloads.append({'label_zh': label, 'name': name,
                              'url': f"/api/v1/studies/{sid}/analysis-plan/automatic-pipeline/reports/{report_run}/files/{index}"})
    stages = [_row(key, 'pending', '等待后台执行') for key in (*GRAPH, 'A07')]
    if not stale:
        stages = [value.get('stages', {}).get(row['stage'], row) for row in stages]
        score_index = list(GRAPH).index('A06')
        score, qualified = stages[score_index], value.get('stages', {}).get('A06_QUALIFY', {})
        if (score['state'] == 'partial' and not score.get('run_id') and
                qualified.get('run_id') == manifest['current'].get('A06_PREP') and
                qualified.get('counts', {}).get('ready_pairs') == 0):
            stages[score_index] = dict(score, run_id=qualified['run_id'], module_id='A06_PREP')
    supplement=None
    if not stale and state in ('partial','complete') and manifest.get('automatic_a06_exploratory_records'):
        from . import automatic_exploratory
        supplement=automatic_exploratory.current(workflow,manifest)
        if supplement:
            index=list(GRAPH).index('A06')
            stages[index]=automatic_exploratory.stage_row(supplement,stages[index],preview=stage=='A06')
            if stages[index]['state']=='complete':
                startable=bool(startable and not retry_prep)
                retry_prep=None
            if stages[index]['state']=='complete' and all(item['state'] in ACCEPTED|{'not_applicable','unchanged'}
                    for item in stages):
                state='complete'
    if stage == 'A06' and not stale and not supplement:
        row = next(item for item in stages if item['stage'] == 'A06')
        stages[stages.index(row)] = _score_preview(workflow, manifest, value, row)
    elif stage in ('A03', 'A04', 'A05') and not stale:
        row = next(item for item in stages if item['stage'] == stage)
        stages[stages.index(row)] = _result_preview(workflow, manifest, row)
    message = ('资料或方案已更新，可以启动新一轮。' if stale else value.get('message_zh')
               or ('按当前登记和保存方案自动计算。' if supported else '此研究仍使用原入口。'))
    if supplement:
        message='A06 探索补算及图件已归档。'
    if failed_stages and not retry_prep:
        message = '、'.join(failed_stages) + ' 未完成。点击“继续分析”重试，沿用已核实结果。'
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
            'run_id': value.get('run_id'), 'pending_input_hash': pending, 'retry_preparation': retry_prep}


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
    pocket_notes={};ready_compounds=set()
    qualification=prep_run['inputs'].get('qualification_fact')
    if qualification and any(pair['state']=='NA' for pair in pairs[:20]):
        facts=read_json(verified_file(home,qualification))
        ready_compounds={item['compound_id'] for item in facts['compounds'] if item['state']=='ready'}
        for receptor in facts['receptors']:
            attempts=receptor.get('attempts',[])
            if receptor['state']=='NA' and attempts and all(
                    item['evidence'].get('error_zh')=='P2Rank没有输出任何预测口袋' for item in attempts):
                structures='、'.join(item['candidate']['spec']['pdb_id'] for item in attempts)
                pocket_notes[receptor['target_id']]='P2Rank 未检出口袋（'+structures+'）'
    first = [{'compound': compounds.get(pair['compound_id'], pair['compound_id']),
              'receptor': receptors.get(pair['target_id'], pair['target_id']),
              'score': pair.get('score'), 'state_zh': pair.get('state_zh') or pair['state'],
              'reason_zh': (pocket_notes.get(pair['target_id']) if pair['compound_id'] in ready_compounds else None)
                           or pair.get('reason_zh') or ''}
             for pair in pairs[:20]]
    return dict(row, module_id=module, run_id=rid, preview={'total': len(pairs), 'rows': first})


def start(workflow, sid, expected_input_hash, *, structure_priorities=None):
    """保存一次授权；双击同一输入返回相同任务编号。"""
    from science_modules.a06.official_structure_backups import VERSION as BACKUP_VERSION, checked_preferences

    preferences=checked_preferences(structure_priorities if structure_priorities is not None else {})
    with wait_for_parallel_publication(), write_lock(workflow.root):
        manifest = workflow.load(sid)
        require(not manifest.get('trashed'), '回收站研究只读')
        refs = manifest.get(INDEX, [])
        if refs:
            last = read_intent(workflow, manifest, refs[-1])
            if last['expected_input_hash'] == expected_input_hash and _state(workflow, last)['state'] not in ('paused', 'failed'):
                require(last.get('a06_backup',{}).get('priorities',{})==preferences,'同一启动指纹的结构顺序已经登记')
                return last
        status = info(workflow, sid)
        require(status['can_start'] and expected_input_hash == status['expected_input_hash'], '自动执行输入已改变，请刷新')
        plan = workflow._analysis_plan_records(manifest)[-1]
        require(plan['expected_a00'] == manifest['current'].get('A00'), '保存方案与当前登记不同')
        run_id = new_id('autorun')
        prep=status.get('retry_preparation')
        allow_backups=not prep or not refs or last.get('a06_backup',{}).get('version')!=BACKUP_VERSION
        if preferences:
            require(prep and allow_backups,'只能给尚未补查的原缺项登记优先结构')
            source=workflow.result(manifest,prep)['tables']['receptor_preparation']
            require(set(preferences)<={row['target_id'] for row in source if row['state']=='NA'},
                    '只能为本批未通过的受体登记候选')
        intent = {'schema_version': VERSION, 'study_id': sid, 'run_id': run_id,
                  'expected_input_hash': expected_input_hash, 'plan_id': plan['plan_id'],
                  'input_at_start': _input(manifest), 'external_sources': external_sources(manifest),
                  'plan_file': manifest['analysis_plan_records'][-1], 'a00': plan['expected_a00'],
                  'official_request_retries': True,
                  'a06_exploratory': False,
                  'receptor_path_adapter': True,
                  'pocket_policy': 'A06.experimental_sites.1',
                  'a06_backup':{'version':BACKUP_VERSION,'include_missing':allow_backups,'priorities':preferences},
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


def _export_a06(workflow, sid, row):
    """仅导出当前真实评分，复用已有同批热图及矩阵校验。"""
    from . import system_exports_sources as exports

    manifest=workflow.load(sid);binding=exports.context(workflow,manifest)
    require(binding['module_id']=='A06' and binding['run_id']==row['run_id'],'对接图与后台评分不属于同一运行')
    request={'request_id':'sysexportreq_'+fingerprint(binding)[:32], 'expected_module':'A06',
             'expected_run_id':binding['run_id'],'expected_input_hash':fingerprint(binding),
             'author':'后台自动执行','note':'从同批真实评分生成热图及矩阵','confirmed':True}
    record=exports.execute(workflow,sid,request)
    labels={'heatmap_png':'下载对接热图（PNG）','full_heatmap_png':'下载完整热图（PNG）','xlsx':'下载对接矩阵（Excel）'}
    links=[]
    for kind,label in labels.items():
        index=record['files'].index(record['formats'][kind])
        links.append({'label_zh':label,'url':f"/api/v1/studies/{sid}/analysis-plan/system-exports/{record['export_id']}/files/{index}"})
    return links


def execute(workflow, sid, run_id, *, tools=None, progress=None, site_lock=None):
    """按保存的授权调度科学模块并归档真实可用报告。"""
    from threading import Lock
    from . import automatic_report
    from .automatic_science import Stages

    manifest = workflow.load(sid)
    ref, intent = _registered(workflow, manifest, run_id)
    value = _state(workflow, intent)
    if site_lock:
        require(value['state']=='paused' and value.get('awaiting_sites') and manifest[INDEX][-1]==ref,
                '本批未在等待口袋审核')
        intent=dict(intent,pocket_policy=dict(version=read_json(verified_file(workflow.location(sid),site_lock))['version'],lock=site_lock),
                    receptor_path_adapter=True,official_request_retries=True,a06_exploratory=False)
    elif value['state'] in FINAL:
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
    retry=intent.get('retry_a06')
    if site_lock:
        run_graph({'A06_PREP':(), 'A06_QUALIFY':('A06_PREP',), 'A06':('A06_QUALIFY',)},stages.run,record)
        done={stage:value['stages'][stage] for stage in GRAPH}
    elif retry:
        _,previous_intent=_registered(workflow,manifest,retry['previous_run'])
        prior=_state(workflow,previous_intent)['stages']
        for stage in GRAPH:
            if stage not in ('A06_PREP','A06_QUALIFY','A06'):
                record(prior[stage])
        run_graph({'A06_PREP':(), 'A06_QUALIFY':('A06_PREP',), 'A06':('A06_QUALIFY',)},stages.run,record)
        done={stage:value['stages'][stage] for stage in GRAPH}
    else:
        done = run_graph(GRAPH, stages.run, record)
        if (stages.plan['mode'] == 'personalized' and done['A03']['state'] == 'blocked'
                and '疾病基因存在关键身份未决' in done['A02']['reason_zh']):
            # 两侧任务终止后再整理同批证据。正式身份门仍失败，界面可定位明细。
            from . import a03_input_review
            try:
                prepared = a03_input_review.prepare(workflow, sid)
            except (ContractError, OSError, KeyError):
                prepared = False
            if prepared:
                done['A03'] = _row('A03', 'blocked', '请在 A03 查看仍需核验的疾病基因身份')
                record(done['A03'])
    if not site_lock and done['A06_INPUT']['state'] in ACCEPTED:
        value.update(state='paused',awaiting_sites=True,message_zh='请在 A06 选择策略，核查并冻结结合口袋。',
                     finished_input=_input(workflow.load(sid)))
        write_json(path,value,replace=True)
        return value
    if site_lock and done['A06']['state'] not in ACCEPTED | {'partial'}:
        value.update(state='paused',message_zh='对接未完成，请核查冻结批次并重试。',
                     finished_input=_input(workflow.load(sid)))
        write_json(path,value,replace=True)
        return value
    dock=done['A06']
    if intent.get('official_request_retries') and dock.get('counts',{}).get('scored_pairs',0)>0:
        try:
            if progress:progress('正在生成对接热图')
            dock=dict(dock,downloads=_export_a06(workflow,sid,dock))
        except Exception as error:
            dock=dict(dock,evidence=[*dock.get('evidence',[]),
                {'label_zh':'热图生成失败','text':str(error) or type(error).__name__}])
    if done['A06']!=dock:
        done['A06']=dock;record(dock)
    state = 'complete' if all(row['state'] in (ACCEPTED | {'not_applicable'}) for row in done.values()) else 'partial'
    if retry:
        earlier=_state(workflow,previous_intent)
        if earlier.get('report'):value['report']=earlier['report']
        reason='保留补算前的报告。补算结果见 A06。' if earlier.get('report') else '补算结果见 A06。'
        record(_row('A07','reused' if earlier.get('report') else 'unchanged',reason))
        message='A06 补算完成。' if dock['state'] in ACCEPTED else 'A06 已补算，未评分的组合和原因见本阶段。'
        value.update(state=state,message_zh=message,finished_input=_input(workflow.load(sid)))
        write_json(path,value,replace=True)
        return value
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
