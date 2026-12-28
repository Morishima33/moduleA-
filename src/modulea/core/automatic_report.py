"""读取自动流程实际归档，生成与批次状态绑定的双报告。"""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from contracts import MODULES, fingerprint, require, safe_id
from storage import file_record, read_json, verified_file, within, write_json

VERSION = 'ModuleA.automatic_report.1'
FILES = (('主报告.docx', 'main_report'), ('简略版.docx', 'brief_report'))
SETTLED = {'complete', 'reused', 'not_applicable'}
STATES = {
    'complete': '已完成', 'reused': '复用已归档结果', 'not_applicable': '不适用',
    'partial': '部分结果', 'failed': '失败', 'blocked': '缺少上游结果', 'pending': '尚未执行',
}
STAGE_TITLES = {
    **{module: label for module, (label, _) in MODULES.items()},
    'A03_SELECT': '对接成分选择', 'A04_SELECTION': '对接受体选择',
    'A06_INPUT': '固定对接输入', 'A06_PREP': '受体与配体准备',
    'A06_QUALIFY': '结构和口袋质控', 'A07': '报告',
}
SOURCE_MODULE = {'A04_SELECTION': 'A04', 'A06_INPUT': 'A06_PREP', 'A06_QUALIFY': 'A06_PREP'}
QUALIFICATION_VERSIONS = {
    'A06.system_qualification.1', 'A06.system_qualification.2', 'A06.system_qualification.3',
    'A06.system_qualification_paths.1',
}
DOCKING_LABELS = {
    'ready_pairs': '可评分组合', 'scored_pairs': '已评分组合', 'failed_pairs': '评分失败组合',
    'na_pairs': 'NA组合', 'strict_scored_pairs': '严格评分组合', 'exploratory_scored_pairs': '探索评分组合',
}


def _folder(workflow, manifest, run_id):
    """每个自动运行使用固定路径，历史报告保留。"""
    home = workflow.location(manifest['study_id'])
    safe_id(run_id, 'autorun')
    return home, within(home, f'decisions/analysis_plans/automatic_runs/{run_id}/reports')


def _effective_run(workflow, manifest, module, rid):
    """只接受当前结果，或由当前系统资格运行直接绑定的结构准备。"""
    current = manifest['current'].get(SOURCE_MODULE.get(module, module))
    if current == rid:
        return rid
    require(module == 'A06_PREP' and current and rid in manifest['runs'], '报告阶段已换版：' + module)
    qualified = workflow.run(manifest, current)
    source = manifest['runs'][rid]
    require(qualified['module_id'] == 'A06_PREP' and qualified['config']['version'] in QUALIFICATION_VERSIONS
            and qualified['inputs'].get('source_preparation_run') == source['run_file']
            and (not qualified['inputs'].get('source_preparation_result')
                 or qualified['inputs']['source_preparation_result'] == source['result_file'])
            and bool(manifest['runs'][current]['result_file']), '报告的结构准备未被本批资格运行绑定')
    return current


def _collect(workflow, manifest, snapshot):
    """核对研究、原方案及各成果归档，仅使用实际有记录的结果。"""
    from science_modules.analysis_protocol import checked_plan

    sid = manifest['study_id']
    home = workflow.location(sid)
    require(snapshot.get('state') in ('complete', 'partial') and snapshot.get('study_label_zh'),
            '报告必须绑定已经结束的自动分析')
    reference = snapshot.get('plan_file')
    plan = None
    if reference:
        require(reference in manifest.get('analysis_plan_records', []), '报告方案未在本研究登记')
        registered = read_json(verified_file(home, reference))
        require(registered['study_id'] == sid, '报告方案不属于当前研究')
        plan = checked_plan(registered['plan'])

    stages, sources, results = [], {}, {}
    indexed = snapshot.get('stages')
    require(isinstance(indexed, list) and indexed, '报告缺少实际阶段记录')
    for stage in indexed:
        module = stage.get('stage')
        require(module in STAGE_TITLES and module not in results, '报告包含未知或重复阶段')
        state = stage.get('state')
        reason = stage.get('reason_zh')
        require(state in STATES and isinstance(reason, str) and reason.strip(), '阶段缺少终态或原因')
        rid = stage.get('run_id')
        summary = {}
        results[module] = None
        if rid:
            safe_id(rid, 'run')
            source_module = SOURCE_MODULE.get(module, module)
            effective = _effective_run(workflow, manifest, module, rid)
            run = workflow.run(manifest, rid)
            result = workflow.result(manifest, rid)
            require(run['module_id'] == source_module and result and result['module_id'] == source_module,
                    '报告阶段与归档运行不一致：' + module)
            review = workflow.latest_review(manifest, run['artifact_id'])
            if state in SETTLED or state == 'partial':
                require(workflow.active(manifest, effective) and (not review or review['decision'] == 'approved'),
                        '报告阶段结果已失效或已有人工暂停：' + module)
                if effective != rid:
                    require(workflow.result(manifest, effective), '报告依据的结构资格没有有效结果')
                    sources[effective] = deepcopy(manifest['runs'][effective])
            summary = result['summary']
            if plan:
                require(summary.get('analysis_parameter_hash', plan['parameter_hash']) == plan['parameter_hash'],
                        '报告阶段与保存方案不一致：' + module)
            require(result['outcome'] not in ('failed', 'partial') or state not in SETTLED,
                    '不能把有缺项的归档阶段记为完成：' + module)
            if state in SETTLED or state == 'partial':
                results[module] = result
            elif module == 'A06' and result['outcome'] == 'failed' and not (review and review['decision'] != 'approved'):
                results[module] = result
            sources[rid] = deepcopy(manifest['runs'][rid])
        if snapshot['state'] == 'complete':
            require(state in SETTLED, '有缺项的报告必须标为部分结果')
        counts = {DOCKING_LABELS.get(key, key): value for key, value in summary.items()
                  if type(value) is int and (key.endswith('数') or key in DOCKING_LABELS)}
        if not counts and not rid:
            counts = {key: value for key, value in stage.get('counts', {}).items() if type(value) is int}
        stages.append({'阶段': f'{module} {STAGE_TITLES[module]}', '状态': STATES[state],
                       '关键数量': '、'.join(f'{key} {value}' for key, value in counts.items()),
                       '说明': reason, '运行编号': rid})
    return plan, stages, sources, results


def _details(document, home, results, scratch):
    """保留现有结果和缺失原因，图件始终来自本批可核验来源。"""
    from science_modules.a07.plan_document_style import table
    from science_modules.a07.plan_documents import figure
    from science_modules.a07.plan_figures_v2 import venn

    for module, result in results.items():
        if not result or module in SOURCE_MODULE:
            continue
        figures = [ref for ref in result.get('figures', []) if result['outcome'] != 'failed'
                   and Path(ref['path']).suffix.lower() in ('.jpg', '.jpeg', '.png')]
        if not figures and module == 'A03' and all(
                key in result['summary'] for key in ('仅方剂靶点数', '仅疾病靶点数', '交集靶点数')):
            with TemporaryDirectory(dir=scratch) as temporary:
                folder = Path(temporary)
                paths = venn(result['summary'], folder)
                document.add_heading('A03 交集示意图', 2)
                figure(document, folder, {'module': module, 'record': file_record(folder, paths['png'], 'figure'),
                                           'caption': '分区数量取自本批原交集结果，圆形面积仅作示意。'})
        elif figures:
            document.add_heading(f'{module} {STAGE_TITLES[module]}图件', 2)
            for ref in figures[:4]:
                figure(document, home, {'module': module, 'record': ref, 'caption': Path(ref['path']).stem})
            if len(figures) > 4:
                document.add_paragraph(f'本节展示原归档的前 4 幅图，其余 {len(figures) - 4} 幅图见该阶段原归档。')
        limits = result['summary'].get('identity_limitations_zh') or []
        for note in ([limits] if isinstance(limits, str) else limits):
            document.add_heading(f'{module} 身份范围与限制', 2)
            document.add_paragraph(note)
        if module in ('A03_SELECT', 'A04', 'A05'):
            for label, entries, columns in _preview_tables(module, result['tables']):
                if not entries:
                    continue
                document.add_heading(label, 2)
                table(document, entries, columns)
        if module == 'A06_PREP' and result['tables'].get('pocket_selection'):
            document.add_heading('A06 预测口袋筛选', 2)
            document.add_paragraph('每个结构最多比较前五个口袋。两次预测一致且通过结构和环境检查后，优先选有功能位点依据的口袋，再按预测概率和原排名选择。')
            table(document, result['tables']['pocket_selection'], ['受体','结构','预测口袋（概率）与筛选依据'])
        if module=='A06' and result['tables'].get('layered_docking'):
            from collections import Counter
            counts=Counter(r['grade'] for r in result['tables']['layered_docking'])
            document.add_heading('分子对接证据分层',2)
            document.add_paragraph('按组合计数。'+'，'.join(f'{g} {counts[g]}' for g in ('A','B','C','C*','D','NA')))
            document.add_paragraph('A/B 表示位点有实验依据。C 和 C* 仅用于探索。D 不纳入统计，NA 无有效构象。')
            counts_table=result['tables']['layered_counts']
            document.add_paragraph('独立成分数按母体去重，同一格依次列出评分严格小于 −6、−8 kcal/mol 的数量。')
            table(document,[{'范围':r['pathway'],'A/B':f"{r['ab6']} / {r['ab8']}",
                 '含 C':f"{r['abc6']} / {r['abc8']}",'含 C*':f"{r['all6']} / {r['all8']}"}
                 for r in counts_table[:1]],['范围','A/B','含 C','含 C*'])
            table(document,[{'成分':r['compound_id'],'受体':r['target_id'],'等级':r['grade'],
                    '原始评分':r['raw_score'] if r['raw_score'] is not None else 'NA','原因':r['reason_zh']}
                    for r in result['tables']['layered_docking']],['成分','受体','等级','原始评分','原因'])
        if module == 'A06' or (module == 'A06_PREP' and not results.get('A06')):
            pairs = result['tables'].get('plan_scoring_pairs' if module == 'A06' else 'planned_pairs', [])
            if pairs:
                document.add_heading('A06 评分与缺失原因' if module == 'A06' else 'A06 未评分组合与原因', 2)
                rows = [{'成分编号': item['compound_id'], '受体编号': item['target_id'],
                         'Vina评分（kcal/mol）': item['score'] if item['score'] is not None else 'NA',
                         '评分或缺失说明': item.get('reason_zh') or item.get('quality') or '未执行评分'}
                        for item in pairs]
                table(document, rows, ['成分编号', '受体编号', 'Vina评分（kcal/mol）', '评分或缺失说明'])


def _preview_tables(module, source):
    """保留表中的原排序和实际数值，只选报告所需字段。"""
    if module == 'A03_SELECT':
        rows = [{'成分编号': row.get('compound_id'), '名称': row.get('name_zh') or row.get('name'),
                 '交集靶点数': row.get('intersection_count')} for row in source.get('selected', [])]
        yield 'A03 对接成分名单', rows, ['成分编号', '名称', '交集靶点数']
    if module == 'A04':
        rows = [{'标准基因名': row.get('symbol'), '靶点编号': row.get('target_id'), 'Degree': row.get('degree')}
                for row in source.get('round2', [])[:10]]
        yield 'A04 Degree 第二轮前 10 条归档记录', rows, ['标准基因名', '靶点编号', 'Degree']
    if module == 'A05':
        for category in ('BP', 'CC', 'MF', 'KEGG'):
            rows = [{'编号': row.get('ID'), '原始名称': row.get('Description'), '匹配数': row.get('Count'),
                     '校正后P值': row.get('p.adjust')}
                    for row in source.get(f'{category.lower()}_plan_top', [])[:10]]
            yield f'A05 {category} 前 10 条归档展示记录', rows, ['编号', '原始名称', '匹配数', '校正后P值']


def _stage_evidence(snapshot):
    """报告保留可读的例外和缺项，逐对象完整清单在同批阶段记录。"""
    evidence = []
    for stage in snapshot['stages']:
        module = stage['stage']
        entries = []
        for item in stage.get('evidence') or []:
            label, detail = item.get('label_zh'), item.get('text')
            if label and isinstance(detail, str) and detail.strip() and label != '运行编号':
                entries.append((label, detail))
        entries = list(dict.fromkeys(entries))
        evidence.extend({'阶段': module, '类型': label, '说明': detail} for label, detail in entries[:40])
        if len(entries) > 40:
            evidence.append({'阶段': module, '类型': '其余记录',
                             '说明': f'另 {len(entries) - 40} 条见网页同批阶段记录。'})
    return evidence


def _render(home, target, run_id, snapshot, plan, stages, results):
    """生成主报告和简略版并实际回读文档包。"""
    from docx import Document
    from science_modules.a07.plan_document_style import configure, table
    from science_modules.analysis_protocol import FIELDS

    status = '部分结果' if snapshot['state'] == 'partial' else '适用阶段已完成'
    for index, (name, _) in enumerate(FILES):
        brief = index == 1
        document = Document()
        title = 'Module A 自动分析报告' + (' · 简略版' if brief else '')
        configure(document, title)
        document.add_paragraph(title, 'Title')
        document.add_paragraph(snapshot['study_label_zh'])
        document.add_paragraph(f'本批为{status}。' if snapshot['state'] == 'partial' else f'本批{status}。')
        document.add_paragraph(f'自动运行批次 {run_id}')
        intake = results.get('A00')
        if intake and intake['summary'].get('analysis_purpose') == 'workflow_test':
            document.add_paragraph('本研究登记为流程测试。')
        if snapshot['state'] == 'partial':
            document.add_paragraph('下表列出未完成的阶段、原因和受影响的下游。已完成的分析按本批实际归档整理。')
        document.add_paragraph('自动分析按已保存的规则执行。本报告仅记录技术结果，供独立复核。')
        document.add_heading('阶段结果', 1)
        columns = ['阶段', '状态', '关键数量', '说明']
        if not brief:
            columns.append('运行编号')
        table(document, stages, columns, font_size=8.5)
        if (results.get('A06') or {}).get('score_figures'):
            from docx.shared import Cm
            document.add_heading('对接评分（kcal/mol）', 2)
            for path in results['A06']['score_figures']:
                require(path.parent == target/'matrix', '分层图件与报告批次不一致')
                from docx.image.image import Image
                intrinsic=Image.from_file(str(path))
                shape = document.add_picture(str(path), width=Cm(min(16,2.54*intrinsic.px_width/intrinsic.horz_dpi)))
                if shape.height > Cm(18):
                    shape.width = int(shape.width*Cm(18)/shape.height)
                    shape.height = Cm(18)
            document.add_paragraph('灰色 NA 表示没有评分。D 级保留原始分数，不计入统计。')
        if plan:
            document.add_paragraph(f'方案指纹 {plan["parameter_hash"]}')
            if not brief:
                document.add_heading('保存的分析参数', 1)
                table(document, [{'参数': FIELDS[key]['label'], '设定': ('是' if value else '否')
                                  if isinstance(value, bool) else str(value),
                                  '单位': FIELDS[key].get('unit', '')} for key, value in plan['parameters'].items()],
                      ['参数', '设定', '单位'])
        if not brief:
            evidence = _stage_evidence(snapshot)
            if evidence:
                document.add_heading('阶段缺项与处理依据', 1)
                table(document, evidence, ['阶段', '类型', '说明'], [2, 3, 12])
            _details(document, home, results, target)
        document.save(target / name)
        verified = Document(target / name)
        require(any(status in paragraph.text for paragraph in verified.paragraphs) and verified.tables,
                '报告回读未找到实际阶段状态')


def publish(workflow, manifest, run_id, snapshot):
    """两份报告和回执一起发布，同一运行的相同内容可安全续取。"""
    home, folder = _folder(workflow, manifest, run_id)
    snapshot_hash = fingerprint(snapshot)
    if folder.exists():
        record = _published_record(home, folder)
        require(record['snapshot_sha256'] == snapshot_hash, '报告批次已归档不同状态，须生成新批次')
        return read(workflow, manifest, run_id, record)

    plan, stages, sources, results = _collect(workflow, manifest, snapshot)
    folder.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='report-', dir=folder.parent) as temporary:
        target = Path(temporary)
        _render(home, target, run_id, snapshot, plan, stages, results)
        papers = []
        for name, role in FILES:
            ref = file_record(target, target / name, role)
            ref['path'] = (folder / name).relative_to(home).as_posix()
            papers.append(ref)
        value = {'schema_version': VERSION, 'study_id': manifest['study_id'], 'run_id': run_id,
                 'state': snapshot['state'], 'snapshot_sha256': snapshot_hash, 'files': papers}
        write_json(target / 'receipt.json', {**value, 'snapshot': deepcopy(snapshot), 'sources': sources})
        try:
            target.rename(folder)
        except OSError:
            if not folder.exists():
                raise
    record = _published_record(home, folder)
    require(record['snapshot_sha256'] == snapshot_hash, '另一任务已发布不同的报告状态')
    return read(workflow, manifest, run_id, record)


def _published_record(home, folder):
    """从完整原子发布的目录获取内部回执。"""
    receipt = file_record(home, folder / 'receipt.json', 'automatic_report_receipt')
    value = read_json(verified_file(home, receipt))
    return {key: val for key, val in value.items() if key not in ('snapshot', 'sources')} | {'receipt': receipt}


def recover(workflow, manifest, run_id):
    """返回已经原子发布的双报告，供任务在更新进度前中断时接续。"""
    home, folder = _folder(workflow, manifest, run_id)
    if not (folder / 'receipt.json').is_file():
        return None
    return read(workflow, manifest, run_id, _published_record(home, folder))


def read(workflow, manifest, run_id, record):
    """核对回执、研究、固定位置和两份文档，历史批次按原指纹下载。"""
    home, folder = _folder(workflow, manifest, run_id)
    receipt = record.get('receipt') or {}
    require(receipt.get('path') == (folder / 'receipt.json').relative_to(home).as_posix()
            and receipt.get('role') == 'automatic_report_receipt', '报告回执位置不属于本研究批次')
    value = read_json(verified_file(home, receipt))
    public = {key: val for key, val in value.items() if key not in ('snapshot', 'sources')} | {'receipt': receipt}
    require(record == public and value.get('schema_version') == VERSION
            and value.get('study_id') == manifest['study_id'] and value.get('run_id') == run_id
            and value.get('state') == value['snapshot']['state']
            and value.get('snapshot_sha256') == fingerprint(value['snapshot']), '报告与批次记录不一致')
    require(len(value['files']) == len(FILES), '自动报告文件不完整')
    for ref, (name, role) in zip(value['files'], FILES):
        require(ref['path'] == (folder / name).relative_to(home).as_posix() and ref['role'] == role,
                '报告文件位置不属于本研究批次')
        verified_file(home, ref)
    if value['snapshot'].get('plan_file'):
        require(value['snapshot']['plan_file'] in manifest.get('analysis_plan_records', []), '原方案索引已改变')
        verified_file(home, value['snapshot']['plan_file'])
    for rid, sources in value['sources'].items():
        require(manifest['runs'].get(rid) == sources, '报告原结果索引已改变')
        for ref in sources.values():
            verified_file(home, ref)
    return public
