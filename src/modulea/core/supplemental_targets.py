"""在独立预览中对比已有交集与用户补充靶点，不生成虚构的方剂关系。"""
import re
from contracts import fingerprint, require

from hgnc import load_snapshot
from storage import file_record, new_id, read_json, verified_file, write_json, write_lock
from . import system_execution

ROOT_KEY = 'a03_supplemental_target_previews'


def compare(formula, disease, supplements):
    """根据当前 HGNC 集合计算两套数量，共用既有韦恩图字段。"""
    before = set(formula)
    after = before | {row['target_id'] for row in supplements}
    disease_ids = set(disease)
    def counts(ids):
        return {'formula': len(ids), 'disease': len(disease_ids), 'intersection': len(ids & disease_ids),
                'formula_only': len(ids - disease_ids), 'disease_only': len(disease_ids - ids)}
    return counts(before), counts(after), [dict(row, in_disease=row['target_id'] in disease_ids,
                                               already_in_formula=row['target_id'] in before) for row in supplements]


def binding(manifest):
    """绑定当前原运行、结果、人工决定和资料指针。"""
    current = {name: manifest['current'].get(name) for name in ('A00', 'A01', 'A02')}
    return {'current': current, 'runs': {name: manifest['runs'][rid] for name, rid in current.items() if rid},
            'reviews': manifest.get('reviews', []), 'trashed': bool(manifest.get('trashed')),
            'plan': manifest.get('analysis_plan_records', [])[-1:],
            'source_staging': manifest.get('current_source_staging'),
            'manual_disease': manifest.get('analysis_plan_system_manual_source_records', [])}


def _disease_result(workflow, manifest, formula, current):
    """优先复用标准化结果，否则按同一批次只读执行原核验预览。"""
    from .system_execution_science import a02

    sid = manifest['study_id']
    home = workflow.location(sid)
    existing = workflow.result(manifest, current['A02'])
    if existing and 'normalized_targets' in existing['tables']:
        summary, tables = existing['summary'], existing['tables']
    else:
        for ref in reversed(manifest.get(system_execution.BATCHES, [])):
            stub = read_json(verified_file(home, ref))
            if (stub.get('foundation_stage') in (None, 'A02') and stub['initial_binding']['current'].get('A02') == current['A02']
                    and stub['request']['expected_a00'] == current['A00']):
                batch, plan = system_execution.require_batch(workflow, manifest, ref)
                _, _, summary, tables, _, _ = a02(workflow, manifest, batch, plan, ref, review_preview=True)
                break
        else:
            require(False, '请先在 A02 获取资料并核验疾病靶点')
    require(all(formula['summary'].get(key) == summary.get(key)
                for key in ('mapping_snapshot', 'mapping_rule', 'identity_evidence_snapshot', 'namespace')),
            '两侧尚未使用相同的 HGNC 快照及规则')
    return summary, tables


def context(workflow, manifest):
    """不触发计算，返回最近一个目前仍对应原输入的独立预览。"""
    inputs = binding(manifest)
    token = fingerprint(inputs)
    last = None
    refs = manifest.get(ROOT_KEY, [])
    if refs:
        home = workflow.location(manifest['study_id'])
        row = read_json(verified_file(home, refs[-1]))
        if row['input_hash'] == token:
            for source in inputs['runs'].values():
                verified_file(home, source['run_file'])
                verified_file(home, source['result_file'])
            last = row
    return {'expected_input_hash': token, 'available': all(inputs['current'].values()) and not manifest.get('trashed'),
            'latest': last}


def _verified_formula(workflow, manifest):
    current = binding(manifest)['current']
    for rid in current.values():
        require(workflow.active(manifest, rid), '上游结果已失效，请刷新')
        review = workflow.latest_review(manifest, workflow.run(manifest, rid)['artifact_id'])
        require(not review or review['decision'] == 'approved', '上游存在暂存或退回的结果，请先处理')
    formula = workflow.result(manifest, current['A01'])
    require(formula and 'normalized_compound_targets' in formula['tables'], 'A01 尚未生成标准化靶点')
    mapping, _ = load_snapshot(workflow.root)
    require(mapping.digest == formula['summary']['mapping_snapshot'], '当前 HGNC 快照与 A01 归档不一致')
    return current, formula, mapping


def enrichment_receipt(settings, sid, revision_id, expected=None):
    """只从当前研究取已归档的扩展交集，任务不能传入自己的基因行。"""
    from .kernel import Kernel
    workflow = Kernel(settings).workflow()
    manifest = workflow.load(sid)
    data = context(workflow, manifest)
    row = data['latest']
    require(data['available'] and row and row.get('schema') == 'ModuleA.a03_supplemental_targets.1'
            and row.get('revision_id') == revision_id and (expected is None or fingerprint(row) == expected),
            '补充交集已变更，请重新打开 A03 预览')
    require(row.get('pending') == [], '请在 A01 核对补充靶点并重新预览')
    current = binding(manifest)['current']
    # 提交时只核对归档和当前指针。执行和发布前分别重建缓存，重新核实每个上游。
    if expected is not None:
        with workflow.handoff_read_cache():
            _verified_formula(workflow, manifest)
    require(row.get('runs') == current, '原运行已变化，请刷新补充交集')
    genes = row.get('intersection')
    require(isinstance(genes, list) and genes and len(genes) == row['extended']['intersection']
            and all(isinstance(g, dict) and isinstance(g.get('target_id'), str)
                    and re.fullmatch(r'HGNC:[0-9]+', g['target_id'])
                    and isinstance(g.get('symbol'), str) and g['symbol'].strip() for g in genes)
            and len({g['target_id'] for g in genes}) == len(genes), '补充交集为空或基因清单不完整，请重新预览')
    return row


def preview(workflow, sid, body):
    """接受显式靶点和出处，追加单独结果，不更新模块运行或科研复核。"""
    require(set(body) == {'expected_input_hash', 'identifiers', 'source'}, '补充靶点字段有误')
    require(isinstance(body['source'], str) and 0 < len(body['source'].strip()) <= 500,
            '请填写补充靶点的来源与工作表')
    identifiers = body['identifiers']
    require(isinstance(identifiers, list) and 0 < len(identifiers) <= 500
            and all(isinstance(value, str) and re.fullmatch(r'(?:HGNC:[0-9]+|[A-Za-z0-9_.-]{1,40})', value)
                    for value in identifiers), '每项须为 HGNC 编号或基因符号，最多 500 项')
    manifest = workflow.load(sid)
    data = context(workflow, manifest)
    require(data['expected_input_hash'] == body['expected_input_hash'], '两侧结果已更新，请刷新补充靶点入口')
    require(data['available'], '请先补齐 A00、A01 和 A02')
    current, formula, mapping = _verified_formula(workflow, manifest)
    _, disease = _disease_result(workflow, manifest, formula, current)
    unique, pending = {}, []
    for identifier in dict.fromkeys(identifiers):
        resolved = mapping.resolve('', identifier) if identifier.startswith('HGNC:') else mapping.resolve(identifier)
        if resolved['status'] == 'matched':
            unique.setdefault(resolved['target_id'], dict(resolved, input=identifier))
        else:
            pending.append({'input': identifier, 'status': resolved['status'], 'candidates': resolved['candidate_ids']})
    formula_ids = {row['target_id'] for row in formula['tables']['normalized_compound_targets']}
    disease_ids = {row['target_id']: row['symbol'] for row in disease['normalized_targets']}
    old, new, rows = compare(formula_ids, disease_ids, sorted(unique.values(), key=lambda row: row['target_id']))
    shown = sorted((formula_ids | unique.keys()) & disease_ids.keys())
    receipt = {'schema': 'ModuleA.a03_supplemental_targets.1', 'input_hash': data['expected_input_hash'],
               'source': body['source'].strip(), 'source_identifiers': identifiers, 'runs': current,
               'original': old, 'extended': new, 'rows': rows, 'pending': pending,
               'intersection': [{'target_id': key, 'symbol': disease_ids[key], 'supplement_only': key not in formula_ids} for key in shown]}
    previous = data['latest']
    if previous and all(previous[key] == val for key, val in receipt.items()):
        return previous
    with write_lock(workflow.root):
        now = workflow.load(sid)
        require(fingerprint(binding(now)) == data['expected_input_hash'], '上游已更新，请刷新重新计算预览')
        revision = new_id('supplementprec')
        home = workflow.location(sid)
        path = home / 'decisions' / 'a03_supplemental_target_previews' / (revision + '.json')
        receipt.update(revision_id=revision)
        write_json(path, receipt)
        now.setdefault(ROOT_KEY, []).append(file_record(home, path, 'supplemental_targets_preview'))
        workflow.save(now)
    return receipt
