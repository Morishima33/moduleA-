"""分阶段研究报告的同批事实，保留集中核验及 PPI 补查的原范围。"""
from copy import deepcopy

from contracts import fingerprint, require
from storage import read_json, verified_file
from science_modules.analysis_protocol import checked_plan
from modulea.core import a03_input_review, system_validation as validation
from . import plan_facts_v2 as model, plan_payload_v2 as display

SCOPE = 'A07.staged_report_inputs.1'
enrichment_source = display.enrichment_source


def supports(w, m):
    """仅分派已登记的分阶段集中核验链，不改变旧报告协议。"""
    current = m['current']
    if not all(current.get(module) for module in ('A01', 'A02', 'A03')):
        return False
    a01, a02, a03 = (w.run(m, current[module]) for module in ('A01', 'A02', 'A03'))
    versions = (a01['config'].get('version'), a02['config'].get('version'), a03['config'].get('version'))
    ref = a01['inputs'].get('a03_input_review')
    return (versions == ('A01.a03_input_review.1', 'A02.a03_input_review.1', 'A03.plan_intersection.1')
            and bool(ref) and a02['inputs'].get('a03_input_review') == ref
            and ref in m.get('analysis_plan_a03_input_decisions', [])
            and a03['parent_runs'] == {'A01': current['A01'], 'A02': current['A02']})


def preparation_has_no_pairs(w, m):
    """已核验的参考准备全为 NA 时，保留原因并结束评分分支。"""
    from modulea.core.reference_preparation import qualification

    rid = m['current'].get('A06_PREP')
    if not rid or w.run(m, rid)['config'].get('version') != 'A06.plan_reference_preparation.2':
        return False
    result = w.result(m, rid)
    rows = (result or {}).get('tables', {}).get('planned_pairs')
    if rows is None or any(row.get('state') != 'NA' or row.get('score') is not None for row in rows):
        return False
    return qualification(w, m['study_id'])['qualified']


def build(w, sid, *, source_evidence=None):
    """按现行归档重建报告。缺分支仍标为等待，不重复统计或补齐分数。"""
    m = w.load(sid)
    require(supports(w, m), '报告须绑定同一份集中核验决定及其直接生成的交集')
    home, runs, results = w.location(sid), {}, {}

    def add(module):
        if module in results:
            return results[module]
        rid = m['current'].get(module)
        require(rid and w.active(m, rid), '报告同批来源失效或尚未生成：' + module)
        run, value = w.run(m, rid), w.result(m, rid)
        require(value and value['study_id'] == sid and run['module_id'] == value['module_id'] == module,
                '报告来源未归档或不属于本研究：' + module)
        for parent, parent_rid in run['parent_runs'].items():
            require(m['current'].get(parent) == parent_rid, '报告父运行已更换：' + parent)
            add(parent)
        runs[module], results[module] = run, value
        return value

    inter = add('A03')
    intake = deepcopy(add('A00')['summary'])
    ref = runs['A03']['inputs']['analysis_plan_file']
    record = read_json(verified_file(home, ref))
    plan = checked_plan(record['plan'])
    require(ref in m.get('analysis_plan_records', []) and record['study_id'] == sid
            and record['expected_a00'] == runs['A00']['run_id'] and record['plan_id'] == runs['A03']['inputs']['analysis_plan_id'],
            '报告与交集实际采用的方案不一致')

    def bound(module, versions):
        value = add(module)
        require(runs[module]['config']['version'] in versions and runs[module]['inputs']['analysis_plan_file'] == ref
                and value['summary']['analysis_parameter_hash'] == plan['parameter_hash'], '报告分支不属于本批方案：' + module)
        return value

    decision_ref = runs['A01']['inputs']['a03_input_review']
    decision = read_json(verified_file(home, decision_ref))
    scope = decision['preview']['binding']
    require(decision['version'] == a03_input_review.VERSION and decision['study_id'] == sid
            and decision['request']['confirmed'] is True and scope['plan_id'] == record['plan_id']
            and scope['current']['A00'] == runs['A00']['run_id'], '报告集中核验决定与本批登记或方案不同')
    for module in a03_input_review.MODULES:
        inputs = runs[module]['inputs']
        require(inputs['analysis_plan_id'] == record['plan_id']
                and inputs['science_input'] == decision['science_inputs'][module]
                and results[module]['summary']['analysis_parameter_hash'] == plan['parameter_hash'],
                '报告标准化集合与集中核验原输入不同：' + module)
    count = inter['summary']['交集靶点数']
    counts = {key: results[key]['summary']['标准化基因数'] for key in ('A01', 'A02')}
    require(all(type(number) is int and number >= 0 for number in (count, *counts.values())), '实际基因数量无效')
    branches, reasons = [], {}
    enrichment = docking = None
    fixed_packet = None

    def branch(name, state, reason):
        branches.append({'branch': name, 'state': state, 'reason_zh': reason})

    def state(value):
        if value['outcome'] == 'failed' or value['summary'].get('handoff_blocked'):
            return 'technical_blocked'
        return 'valid_empty' if value['outcome'] == 'empty' else 'completed'

    def archived(module):
        rid = m['current'].get(module)
        return bool(rid and m['runs'][rid]['result_file'])

    branch('两侧标准化与交集', 'completed' if count else 'valid_empty', f'本批同一 HGNC 口径下有 {count} 个交集基因。')
    if not count:
        for name in ('PPI网络', 'GO与KEGG富集', '分子对接'):
            branch(name, 'not_applicable', '本批交集为空，该分支不适用。')
        reasons = {'enrichment': '本批交集为空，未执行富集。', 'docking': '本批交集为空，没有对接对象或评分。'}
        require(source_evidence is None, '空交集不能混入富集来源')
    else:
        if archived('A04'):
            ppi = bound('A04', ('A04.plan_network.1', 'A04.plan_network.3'))
            branch('PPI网络', state(ppi), '引用同批原置信度和身份核对后的归档网络。')
        else:
            branch('PPI网络', 'waiting', '等待本批 PPI 归档。')
        if not (plan['parameters']['a05.include_go'] or plan['parameters']['a05.include_kegg']):
            require(source_evidence is None, '未执行富集的方案不能引用其他统计来源')
            reasons['enrichment'] = '本批方案未选择富集。'
            branch('GO与KEGG富集', 'not_applicable', reasons['enrichment'])
        elif archived('A05'):
            result = bound('A05', ('A05.plan_enrichment.1', 'A05.plan_enrichment.2'))
            enrichment = enrichment_source(home, source_evidence, result, plan, intake)
            branch('GO与KEGG富集', state(result), '引用原统计表及按稳定编号核验的同批展示范围。')
        else:
            reasons['enrichment'] = '等待本批富集归档。'
            branch('GO与KEGG富集', 'waiting', reasons['enrichment'])

        prep = m['current'].get('A06_PREP')
        score = m['current'].get('A06')
        scored = bool(score and w.run(m, score)['parent_runs'].get('A06_PREP') == prep)
        module = 'A06' if scored else 'A06_PREP'
        if archived(module) and (scored
                or w.run(m, prep)['config']['version'] == 'A06.plan_reviewable_preparation.1'
                or preparation_has_no_pairs(w, m)):
            if scored:
                require(w.run(m, score)['config']['version'] == 'A06.plan_scoring.1', '报告评分不属于分阶段同批协议')
            value = add(module)
            fixed_ref = display.input_reference(w, m, runs[module])
            require(fixed_ref in m.get('analysis_plan_a06_input_records', []), '报告固定对接输入未登记')
            fixed = read_json(verified_file(home, fixed_ref))
            packet = fixed['packet']
            require(fixed['study_id'] == sid and packet['plan_ref'] == ref and packet['analysis_parameter_hash'] == plan['parameter_hash']
                    and all(m['current'].get(key) == rid for key, rid in packet['runs'].items()), '对接固定范围与同批方案不同')
            fixed_packet = packet
            rows = 'pairs' if scored else 'planned_pairs'
            table = 'plan_scoring_pairs' if scored else 'planned_pairs'
            docking = model.docking({'study_id': sid, 'run_id': runs[module]['run_id'], 'compounds': packet['compounds'],
                                     'receptors': packet['receptors'], rows: value['tables'][table]},
                                    runs[module]['config'], preparation_only=not scored)
            branch('分子对接', docking['state'], docking['reason_zh'])
        else:
            reasons['docking'] = '等待本批准备复核及适用的实际评分归档。'
            branch('分子对接', 'waiting', reasons['docking'])

    completion = model.completion(branches)
    run_ids = {module: run['run_id'] for module, run in runs.items()}
    checked = [(ref, validation.read_receipt(w, m, ref)) for ref in m.get(validation.INDEX, [])]
    receipts = []
    for module, rid in run_ids.items():
        expected = validation.request(w, sid, rid)['expected_input_hash']
        matches = [(ref, value) for ref, value in checked if value['run_id'] == rid and value['input_hash'] == expected]
        if matches:
            source, value = matches[-1]
            receipts.append({'module': module, 'study_id': sid, 'authority_kind': 'system_validation', 'passed': value['passed'],
                             'source': source, 'scientific_status': value['scientific_status']})
    sources = []
    for module, title, table in (('A01', '方剂成分与靶点来源', 'source_coverage'), ('A02', '疾病靶点来源与筛选范围', 'source_summary')):
        source = results[module]
        names = sorted({row['database'] for row in source['tables'][table]})
        sources.append({'label': title, 'description': '、'.join(names) + '。本批按已保存的集中核验决定生成标准化集合。'})
        if source['summary'].get('identity_limitations_zh'):
            require(intake.get('analysis_purpose') == 'workflow_test', '身份例外不能转为正式研究结论')
            scopes = source['tables']['identity_exception_scope']
            sources.append({'label': module + ' 本批身份例外', 'description': ' '.join(source['summary']['identity_limitations_zh'])
                            + f' 本侧记录 {len(scopes)} 组暂不采用身份。'})
    disease_tables = results['A02']['tables']
    unknown = [row['database'] for row in disease_tables['source_summary'] if row.get('version') in (None, '', '-')]
    if unknown:
        sources.append({'label': '原件版本未记录', 'description': '、'.join(unknown) + ' 的导出原件未记录数据库版本。'})
    omim_pending = sum(row['database'] == 'OMIM' and row['scope'] == 'pending'
                       for row in disease_tables['scope_groups'])
    if omim_pending:
        sources.append({'label': 'OMIM 疾病范围', 'description':
                        f"{omim_pending} 组 OMIM 疾病条目尚未与{intake['disease']}本病范围精确匹配。"})
    if 'A04' in results:
        omitted = results['A04']['tables'].get('ppi_exclusions', [])
        if omitted:
            require(intake.get('analysis_purpose') == 'workflow_test', '本批 PPI 例外仅用于流程测试')
            examples = '、'.join(row['symbol']+'（'+row['target_id']+'）' for row in omitted)
            sources.append({'label': '本批PPI身份清单限制', 'description': f'本批仅在 PPI 中暂不采用 {len(omitted)} 项：{examples}。这些项仍保留在交集及富集输入中。'})
    text = f"方剂侧有 {counts['A01']} 个、疾病侧有 {counts['A02']} 个人类标准化基因，交集为 {count} 个。"
    conclusion = text + ('各适用分支的结果与缺失按实际记录。' if completion['all_applicable_finished'] else '仍有适用分支待完成。')
    payload = {'schema_version': display.VERSION, 'input_scope': SCOPE, 'study_id': sid, 'intake': intake,
               'plan': plan, 'plan_source': ref, 'run_ids': run_ids, 'counts': {'a01_genes': counts['A01'],
               'a02_genes': counts['A02'], 'intersection': count}, 'completion': completion, 'enrichment': enrichment,
               'docking': docking, 'branch_reasons': reasons, 'conclusion': conclusion, 'network_summary': [text, model.BOUNDARY],
               'sources': sources, 'research_leads': [], 'validation_records': receipts,
               'references': display.method_references(run_ids), 'source_evidence': deepcopy(source_evidence),
               'figure_source': None, 'figures': [], 'translation_audit': []}
    payload['network'] = display.network_facts(w, m, payload) if fixed_packet is None else fixed_network(
        w, m, home, run_ids, results['A04'], plan, fixed_packet)
    return payload


def fixed_network(w, m, home, runs, result, plan, packet):
    """绘图沿用本批实际复核的受体选择记录和 Degree 范围。"""
    from science_modules.a04.selection_flow import validate_selection
    from .plan_figures_v2 import network_scope

    reference = packet['a04_selection_ref']
    approval_ref = packet['a04_selection_review_ref']
    require(reference in m.get('analysis_plan_selection_records', [])
            and approval_ref in m.get('analysis_plan_selection_reviews', []), '受体选择及其复核未登记')
    record = read_json(verified_file(home, reference))
    approval = read_json(verified_file(home, approval_ref))
    rid = runs['A04']
    selection = record['selection']
    latest = next((row for row in reversed(w._analysis_plan_selection_reviews(m))
                   if row['selection_id'] == record['selection_id']), None)
    require(record['study_id'] == approval['study_id'] == m['study_id'] and record['expected_a04'] == rid
            and approval == latest and approval['decision'] == 'approved'
            and packet['receptors'] == selection['selected'], '固定对接受体与本批实际通过的名单不同')
    validate_selection(selection, rid, result['summary'], result['tables'], plan)
    return {'network_run_id': rid, 'selection_source': reference, 'selection': selection,
            'main': network_scope(result, selection), 'overview': network_scope(result, selection, overview=True)}


def validate(w, payload):
    """复核完整事实及图件索引，允许旧模板但不能借用旧批数据。"""
    from .plan_figures_v2 import validate as validate_figures

    sid = payload['study_id']
    base = build(w, sid, source_evidence=payload['source_evidence'])
    validate_figures(w.location(sid), payload, base)
    require(fingerprint(dict(payload, figure_source=None, figures=[])) == fingerprint(base), '报告归档事实与实际同批结果不一致')
    display.check_readability(payload)
