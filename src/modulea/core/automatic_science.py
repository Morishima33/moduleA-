"""把自动任务接到已有的科学工作流，复用同研究同方案已归档结果。"""
from threading import Lock

from contracts import fingerprint, require
from storage import read_json, verified_file
from . import system_execution as execution
from .automatic_pipeline import _row, external_sources, read_intent

PLANNED_VERSIONS = {
    'A03': ('A03.plan_intersection.1',),
    'A03_SELECT': ('A03.plan_selection.1',),
    'A04': ('A04.plan_network.1', 'A04.plan_network.2', 'A04.plan_network.3', 'A04.plan_network.4'),
    'A05': ('A05.plan_enrichment.1', 'A05.plan_enrichment.2'),
}


def bound_parent(workflow, manifest, batch, module, rid):
    """系统选择只能采用启动时固定的已归档父运行，不能从历史中另挑结果。"""
    intent = read_intent(workflow, manifest, batch['automation_file'])
    initial = batch['initial_binding']
    require(intent['plan_file'] == batch['plan_file'] and intent['a00'] == manifest['current'].get('A00'),
            '已归档结果的自动批次授权无效')
    if initial['current'].get(module) != rid or initial['run_files'].get(rid) != manifest['runs'].get(rid):
        return False
    return _suitable(workflow, manifest, module, rid, intent)


def _suitable(workflow, manifest, module, rid, intent):
    run = workflow.run(manifest, rid)
    review = workflow.latest_review(manifest, run['artifact_id'])
    require(not review or review['decision'] == 'approved', module + '已有明确暂存或退回')
    if run['module_id'] != module or not workflow.active(manifest, rid):
        return False
    if module == 'A00':
        return rid == intent['a00']
    inputs = run['inputs']
    if inputs.get('analysis_plan_id') != intent['plan_id']:
        return False
    if module in PLANNED_VERSIONS and run['config']['version'] not in PLANNED_VERSIONS[module]:
        return False
    return not inputs.get('analysis_plan_file') or inputs['analysis_plan_file'] == intent['plan_file']


def _counts(summary):
    keys = ('标准化基因数', '交集靶点数', '合格边数', '参与节点数', '身份待核验数', '本次PPI暂不采用数',
            'BP显著条目数', 'CC显著条目数', 'MF显著条目数', 'KEGG显著条目数',
            'pair_count', 'ready_pairs', 'scored_pairs', 'failed_pairs', 'na_pairs', 'NA_pairs')
    return {key: summary[key] for key in keys if type(summary.get(key)) is int}


def _prime_rcsb_trust(progress):
    """Windows 可补齐服务器缺发的中间证书，科学请求仍用 Python 原 TLS 校验。"""
    import os
    from pathlib import Path
    import ssl
    import subprocess
    import sys
    from urllib.error import URLError
    from urllib.request import Request, urlopen

    if sys.platform != 'win32':
        return
    system_root = os.environ.get('SystemRoot')
    if not system_root:
        return
    native = Path(system_root) / 'System32' / 'curl.exe'
    if not native.is_file():
        return
    for url in ('https://search.rcsb.org/rcsbsearch/v2/query', 'https://data.rcsb.org/', 'https://files.rcsb.org/',
                'https://rest.genenames.org/', 'https://rest.uniprot.org/'):
        try:
            with urlopen(Request(url, method='HEAD'), timeout=8):
                pass
        except URLError as error:
            if isinstance(error.reason, ssl.SSLCertVerificationError):
                progress('正在核对 RCSB 的 HTTPS 证书链')
                try:
                    subprocess.run([str(native), '--head', '--silent', '--max-time', '12', '--proto', '=https', url],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15, check=False)
                except (OSError, subprocess.TimeoutExpired):
                    pass


def _configure_p2rank_java(progress):
    """Windows 固定 P2Rank 脚本需读取当前子进程的 JAVA_HOME。"""
    import os
    import sys
    if sys.platform!='win32':return
    from contracts import ContractError
    from science_modules.a06.system_rescue_runtime import _java_home
    try:
        os.environ['JAVA_HOME']=str(_java_home())
    except ContractError as error:
        progress('无法定位 P2Rank 的 Java：'+str(error))
    else:
        progress('已核对 P2Rank 的 Java 路径')


class Stages:
    """从同一份授权创建或接回批次，阶段内继续使用原准备和评分检查点。"""
    def __init__(self, workflow, intent, ref, *, tools, progress, begin):
        self.workflow = workflow
        self.intent = intent
        self.ref = ref
        self.sid = intent['study_id']
        self.home = workflow.location(self.sid)
        self.plan = read_json(verified_file(self.home, intent['plan_file']))['plan']
        self.tools = tools
        self.progress = progress or (lambda _: None)
        self.begin = begin
        self.batch_lock = Lock()
        self.validation_lock = Lock()
        self.batch = None

    def _workflow(self):
        return type(self.workflow)(self.workflow.root, validators=self.workflow.validators)

    def _guard(self, workflow):
        manifest = workflow.load(self.sid)
        require(not manifest.get('trashed') and manifest['current'].get('A00') == self.intent['a00']
                and self.intent['plan_file'] in manifest.get('analysis_plan_records', []), '登记已改变或研究为只读')
        require('external_sources' not in self.intent or self.intent['external_sources'] == external_sources(manifest),
                '原始资料已更新，请按新资料启动后续计算')
        require(_suitable(workflow, manifest, 'A00', self.intent['a00'], self.intent), '原登记已失效')
        return manifest

    def _batch(self, workflow):
        with self.batch_lock:
            if self.batch:
                return self.batch
            manifest = self._guard(workflow)
            prep = manifest['current'].get('A06_PREP')
            prep_batch = workflow.run(manifest, prep).get('batch_file') if prep else None
            for batch_ref in reversed(manifest.get(execution.BATCHES, [])):
                header = read_json(verified_file(self.home, batch_ref))
                adopt = (prep_batch == batch_ref and header.get('automation_file')
                         and header['plan_file'] == self.intent['plan_file'] and workflow.active(manifest, prep))
                if (header.get('automation_file') == self.ref or adopt) and not header.get('foundation_stage'):
                    batch, _ = execution.require_batch(workflow, manifest, batch_ref)
                    self.batch = dict(batch, file=batch_ref)
                    return self.batch
            status = execution.info(workflow, self.sid)
            require(status['expected_plan_id'] == self.intent['plan_id'], '原方案已有更新，按原批无法新建下游绑定')
            fields = {key: status[key] for key in ('expected_a00', 'expected_plan_id', 'expected_input_hash')}
            self.batch = execution.start(
                workflow, self.sid,
                dict(fields, request_id='systembatchreq_' + fingerprint(self.ref)[:32], confirmed=True,
                     author='后台自动执行', note='沿本研究已保存的参数和原始证据自动计算'),
                preparation_protocol='A06.system_preparation.3', enrichment_protocol='A05.plan_enrichment.2',
                report_protocol='A07.plan_report.2', automation_file=self.ref)
            return self.batch

    def _result(self, workflow, stage, rid, reused=False):
        manifest = self._guard(workflow)
        result = workflow.result(manifest, rid)
        require(result is not None, '阶段未归档完整结果')
        run = workflow.run(manifest, rid)
        review = workflow.latest_review(manifest, run['artifact_id'])
        require(not review or review['decision'] == 'approved', stage + '已有明确暂存或退回')
        require(workflow.active(manifest, rid), '阶段结果、校验或上游已失效')
        summary = result['summary']
        evidence = [{'label_zh': '运行编号', 'text': rid}]
        for detail in summary.get('identity_limitations_zh') or []:
            evidence.append({'label_zh': '适用限制', 'text': str(detail)})
        missing = [_item_reason(row) for key in ('ppi_exclusions', 'identity_issues', 'identity_probe_failures', 'plan_scoring_pairs')
                   for row in result['tables'].get(key, []) if key != 'plan_scoring_pairs' or row.get('state') != 'completed']
        evidence.extend({'label_zh': '缺项', 'text': reason} for reason in missing if reason)
        details = {'run_id': rid, 'counts': _counts(summary), 'evidence': evidence}
        if stage == 'A03' and not summary['交集靶点数']:
            return _row(stage, 'not_applicable', '已核对的交集为零', **details)
        if stage == 'A03_SELECT' and not result['tables']['selected']:
            return _row(stage, 'not_applicable', '本方案没有可用成分', **details)
        if result['outcome'] == 'failed' or (summary.get('handoff_blocked') and stage not in ('A06_PREP', 'A06_QUALIFY')):
            return _row(stage, 'partial', '已有结果仍有关键资料、身份或质控缺项', **details)
        if stage == 'A06' and missing:
            return _row(stage, 'partial', '部分组合缺少有效评分。原 NA 与失败原因保留。', **details)
        return _row(stage, 'reused' if reused else 'complete',
                    '已复用本批归档结果' if reused else '已归档', **details)

    def _foundation(self, workflow, stage):
        from ..tasks.a00_followup import execute_parallel

        def authorize(candidate):
            return self._guard(candidate), {'basis': '按已登记的一次自动执行授权接续',
                                            'reviewer': '后台自动执行', 'automation_file': self.ref}

        message = execute_parallel(self._workflow, self.sid,
                         {'run_id': self.intent['a00'], 'plan_id': self.intent['plan_id'],
                          'authorization_id': self.intent['run_id']},
                         progress=self.progress, authorize=authorize, only=stage)
        if stage == 'A02' and message and message.startswith('请在 A03 一次确认'):
            return _row(stage, 'blocked', message)
        return self._result(workflow, stage, self._guard(workflow)['current'][stage])

    def _reuse(self, workflow, manifest, stage):
        rid = manifest['current'].get(stage)
        if not rid or not manifest['runs'][rid].get('result_file'):
            return None
        run = workflow.run(manifest, rid)
        workflow.result(manifest, rid)
        if stage == 'A02' and run['config']['version'] in ('A02.collect.2', 'A02.system_collection.1', 'A02.historical_collection.1'):
            return None
        if not _suitable(workflow, manifest, stage, rid, self.intent):
            return None
        return self._result(workflow, stage, rid, reused=True)

    def _score(self, workflow, manifest, batch):
        prep = manifest['current']['A06_PREP']
        qualified = workflow.result(manifest, prep)
        if not qualified['summary']['ready_pairs']:
            return _row('A06', 'partial', '准备后无可评分组合，逐项原因见准备阶段',
                        counts=_counts(qualified['summary']))
        current = manifest['current'].get('A06')
        if current:
            archived = self._reuse(workflow, manifest, 'A06')
            if archived:
                return archived
            run = workflow.run(manifest, current)
            same = run.get('batch_file') == batch['file'] and run['parent_runs'].get('A06_PREP') == prep
            request = read_json(verified_file(self.home, run['inputs']['scoring_request']))['request'] if same else None
        else:
            request = None
        if request is None:
            request = {'batch_id': batch['batch_id'], 'expected_preparation_run_id': prep, 'expected_scoring_run_id': current}
        result = workflow.score_analysis_plan_system_preparation(self.sid, request, tools=self.tools, progress=self.progress)
        return self._result(workflow, 'A06', result['run_id'])

    def _preparation_binding(self, workflow, manifest, run):
        from .system_preparation_checkpoints_v2 import read_session
        if run['config']['version']=='A06.system_qualification.3':
            run=read_json(verified_file(self.home,run['inputs']['source_preparation_run']))
        return read_session(workflow,manifest,run['inputs']['preparation_session'])['binding']

    def _backup_after_qualification(self,workflow,manifest,run,batch):
        """原资格仍缺受体时，在当前后台任务内补查一次，再决定哪些组合可评分。"""
        policy=self.intent.get('a06_backup')
        if not (self.tools and policy and policy['include_missing']) or self.intent.get('retry_a06'):
            return None
        if run['config']['version']!='A06.system_qualification.3':
            return None
        qualified=workflow.result(manifest,run['run_id'])
        if not any(row['state']=='NA' for row in qualified['tables']['receptor_preparation']):
            return None
        if self._preparation_binding(workflow,manifest,run).get('backup_search'):
            return None
        self.progress('原质控后仍有受体缺项，自动补查官方备选')
        _prime_rcsb_trust(self.progress)
        _configure_p2rank_java(self.progress)
        request={'batch_id':batch['batch_id'],'stage':'A06_PREP','expected_current_run_id':run['run_id'],
                 'retry_from':run['run_id'],'official_request_retries':True,'backup_search':policy}
        if self.intent.get('receptor_path_adapter'):
            request['receptor_path_adapter']=True
            if self.intent.get('pocket_policy'):
                request['pocket_policy']=self.intent['pocket_policy']
        preparation=workflow.execute_analysis_plan_system_stage(self.sid,request,tools=self.tools,progress=self.progress)
        return workflow.qualify_analysis_plan_system_preparation(self.sid,{
            'batch_id':batch['batch_id'],'expected_preparation_run_id':preparation['run_id']})['run_id']

    def run(self, stage):
        self.begin(stage)
        workflow = self._workflow()
        if stage == 'A05' and not any(self.plan['parameters'][key] for key in ('a05.include_go', 'a05.include_kegg')):
            return _row(stage, 'not_applicable', '方案未选择 GO 或 KEGG')
        retry=self.intent.get('retry_a06')
        with workflow.handoff_read_cache():
            manifest = self._guard(workflow)
            if retry and stage=='A06_PREP' and manifest['current'].get(stage)!=retry['preparation_run']:
                current=workflow.run(manifest,manifest['current'][stage])
                binding=self._preparation_binding(workflow,manifest,current)
                require(binding.get('retry_from')==retry['preparation_run'] and
                        binding.get('backup_search')==self.intent.get('a06_backup') and
                        binding.get('pocket_policy')==self.intent.get('pocket_policy') and
                        binding.get('receptor_path_adapter')==self.intent.get('receptor_path_adapter'),
                        '已有其他结构准备，停止补算')
                return self._result(workflow,stage,current['run_id'],reused=True)
            if stage in ('A00', 'A01', 'A02', 'A03', 'A03_SELECT', 'A04', 'A05', 'A06_PREP') and not retry:
                reused = self._reuse(workflow, manifest, stage)
                if reused:
                    return reused
        if stage in ('A01', 'A02'):
            return self._foundation(workflow, stage)
        batch = self._batch(workflow)
        if stage in ('A04', 'A05', 'A03_SELECT', 'A04_SELECTION'):
            # 同一交集分叉前只补一份真实回执，避免平行发布相互替换回执。
            with self.validation_lock:
                execution.ensure_parents(workflow, self.sid, {'A03': manifest['current']['A03']})
        if stage in ('A04_SELECTION', 'A06_INPUT'):
            result = workflow.execute_analysis_plan_system_decision(
                self.sid, {'batch_id': batch['batch_id'], 'stage': stage, 'expected_decision_id': None})
            packet = result['payload']
            count = len(packet.get('selected', [])) if stage == 'A04_SELECTION' else packet['pair_count']
            return _row(stage, 'complete' if count else 'not_applicable',
                        '按本批固定规则生成' if count else '没有可进入后续的对象',
                        counts={'受体数' if stage == 'A04_SELECTION' else '组合数': count},
                        evidence=[{'label_zh': '系统决定', 'text': result['decision_id']}])
        if stage == 'A06_QUALIFY':
            prep = manifest['current']['A06_PREP']
            current = workflow.run(manifest, prep)
            reused=current['config']['version'].startswith('A06.system_qualification.')
            if reused:
                require(current.get('batch_file') == batch['file'], '准备资格属于其他批次')
            else:
                result = workflow.qualify_analysis_plan_system_preparation(
                    self.sid, {'batch_id': batch['batch_id'], 'expected_preparation_run_id': prep})
                manifest=self._guard(workflow)
                current=workflow.run(manifest,result['run_id'])
            backup=self._backup_after_qualification(workflow,manifest,current,batch)
            return self._result(workflow,stage,backup or current['run_id'],reused=reused and not backup)
        elif stage == 'A06':
            return self._score(workflow, manifest, batch)
        else:
            request={'batch_id':batch['batch_id'],'stage':stage,'expected_current_run_id':manifest['current'].get(stage)}
            if stage == 'A06_PREP' and self.tools:
                _prime_rcsb_trust(self.progress)
                if self.intent.get('official_request_retries'):
                    _configure_p2rank_java(self.progress)
                    request['official_request_retries']=True
                    if self.intent.get('receptor_path_adapter'):
                        request['receptor_path_adapter']=True
                        if self.intent.get('pocket_policy'):
                            request['pocket_policy']=self.intent['pocket_policy']
                    if retry and self.intent.get('a06_backup'):
                        request['backup_search']=self.intent['a06_backup']
                if retry:
                    request['retry_from']=retry['preparation_run']
            result = workflow.execute_analysis_plan_system_stage(
                self.sid, request,
                tools=self.tools, progress=self.progress)
        return self._result(workflow, stage, result['run_id'])


def _item_reason(row):
    label = (row.get('symbol') or row.get('raw_symbol') or row.get('identifier')
             or row.get('compound_id') or row.get('target_id'))
    reason = row.get('reason_zh') or row.get('reason') or row.get('decision') or row.get('state_zh')
    return ' · '.join(str(item) for item in (label, reason) if item)
