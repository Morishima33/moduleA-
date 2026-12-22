"""入血补充层。测量与预测分列，原工作流的三库基因集不变。"""
import math
from collections import defaultdict

from contracts import fingerprint, require
from storage import file_record, new_id, now, read_json, verified_file, write_json, write_lock
from . import blood_stp

VERSION = 'A01.blood_chembl.1'
INDEX = 'a01_blood_chembl'
KIND = 'a01_blood_chembl'


def candidates(info):
    return [r for r in info['rows'] if r['state'] == 'ready' and r['key'] and r['smiles']
            and not r['known'] and r['duplicate_of'] is None]


def _id(info):
    return fingerprint([VERSION, info['run_id'], info['revision_id']])


def saved(wf, manifest, info):
    ref = manifest.get(INDEX, {}).get(_id(info))
    if not ref:
        return None
    home = wf.location(manifest['study_id'])
    record = read_json(verified_file(home, ref))
    require(record['version'] == VERSION and record['study_id'] == manifest['study_id']
            and record['run_id'] == info['run_id'] and record['revision_id'] == info['revision_id']
            and record['result'] == manifest['runs'][info['run_id']]['result_file'],
            'ChEMBL 证据与本批 A01 不符')
    for item in record['files']:
        verified_file(home, item)
    by_index = {r['index']:r for r in info['rows']}
    for row in record['summary']['rows']:
        require(by_index.get(row['index'], {}).get('key') == row['key'], '本批入血结构已变化')
    return record['summary']


def publish(wf, sid, info, summary, originals, details, mapping):
    """在写锁内重新核对输入，不将旧任务绑定到新上传的入血证据。"""
    with write_lock(wf.root):
        manifest, _, current, _ = blood_stp._current(wf, sid, info['binding'])
        require(not manifest.get(INDEX, {}).get(_id(info)), '本批已经保存 ChEMBL 结果')
        require([r['key'] for r in candidates(current)] == [r['key'] for r in summary['rows']], '查询清单已更新')
        home = wf.location(sid)
        verified_file(home, mapping)
        directory = home / 'decisions' / INDEX / new_id('chembl')
        directory.mkdir(parents=True)
        files = [mapping]
        for i, (url, raw) in enumerate(originals):
            path = directory / ('response_%04d.json' % i)
            path.write_bytes(raw)
            files.append(dict(file_record(home, path, 'chembl_response'), url=url))
        details_file = directory / 'calculation.json'
        write_json(details_file, details)
        files.append(file_record(home, details_file, 'chembl_scores'))
        record = directory / 'record.json'
        write_json(record, dict(version=VERSION, study_id=sid, run_id=info['run_id'], revision_id=info['revision_id'],
                                binding=info['binding'], result=manifest['runs'][info['run_id']]['result_file'],
                                created_at=now(), files=files, summary=summary))
        manifest.setdefault(INDEX, {})[_id(info)] = file_record(home, record, 'chembl_record')
        wf.save(manifest)


def target_genes(targets, hgnc):
    """只接受 ChEMBL 一个人类蛋白、一个 UniProt、一个已批准 HGNC 的映射。"""
    genes = {}
    for target, item in targets.items():
        components = item.get('target_components') or []
        if (str(item['tax_id']) != '9606' or item['target_type'] != 'SINGLE PROTEIN' or len(components) != 1
                or components[0].get('component_type') != 'PROTEIN'):
            continue
        accession = components[0].get('accession')
        matches = hgnc.get(accession, set())
        if len(matches) == 1:
            gid, symbol = next(iter(matches))
            genes[target] = dict(gene=gid, symbol=symbol, uniprot=accession, target=target)
    return genes


def measurements(activities, assays, genes, molecules):
    """仅记直接人源结合定量实测，保留弱活性数值，不据此宣称疗效。"""
    found = defaultdict(list)
    excluded = {}
    for a in activities:
        target = a['target_chembl_id']
        assay = assays[a['assay_chembl_id']]
        require(assay['target_chembl_id'] == target and a['molecule_chembl_id'] in molecules,
                '实验、靶点与分子编号不对应')
        reason = ''
        if (str(a['target_tax_id']) != '9606' or not a['assay_type'] == assay['assay_type'] == 'B'
                or assay['relationship_type'] != 'D' or assay['confidence_score'] != 9):
            reason = '非直接人源单蛋白结合实验'
        elif target not in genes:
            reason = '人类单蛋白或 HGNC 身份不唯一'
        elif (a.get('assay_variant_mutation') or a.get('assay_variant_accession')
              or a.get('potential_duplicate') != 0 or a.get('data_validity_comment') not in (None, 'Manually validated')):
            reason = '变体、潜在重复或数据质量待核'
        elif (a['standard_type'] not in ('Ki','Kd','IC50','EC50','XC50','AC50','Potency')
              or a['standard_relation'] != '=' or a['standard_units'] != 'nM' or a.get('pchembl_value') is None
              or str(a.get('activity_comment') or '').lower() in ('inactive','not active','not determined')):
            reason = '无合格 pChEMBL 定量记录'
        if reason:
            excluded[str(a['activity_id'])] = reason
            continue
        value = float(a['standard_value'])
        require(math.isfinite(value) and value > 0 and math.isfinite(float(a['pchembl_value'])), '活性数值异常')
        found[molecules[a['molecule_chembl_id']]].append(dict(
            genes[target], activity=a['activity_id'], assay=a['assay_chembl_id'], document=a.get('document_chembl_id'),
            measure=a['standard_type'], value=value, pchembl=float(a['pchembl_value'])))
    return found, excluded


def summarize(rows, found, scores, genes, original, db):
    exp, pred, result = set(), set(), []
    for row in rows:
        key = row['key']
        measured = found.get(key, [])
        require(bool(measured) != (key in scores), '实验和模型分流不完整')
        if measured:
            details = measured
            exp.update(v['gene'] for v in details)
        else:
            # 采用官方模型训练脚本的二分类边界，分数不解释为结合概率。
            details = [dict(genes[t], score=v) for t,v in scores[key].items() if v > 0.5 and t in genes]
            details.sort(key=lambda v:(-v['score'], v['gene']))
            pred.update(v['gene'] for v in details)
        unique = {v['gene'] for v in details}
        result.append(dict(index=row['index'], key=key, name=row['name'], cid=row['cid'],
                           source='experiment' if measured else 'prediction', count=len(unique),
                           added=len(unique-original), details=[dict(v, new=v['gene'] not in original) for v in details]))
    return dict(db=db, model='ChEMBL 36', original=len(original), rows=result,
                experimental_components=sum(r['source']=='experiment' for r in result),
                predicted_components=sum(r['source']=='prediction' and r['count']>0 for r in result),
                experimental=len(exp), predicted=len(pred), overlap=len(exp & pred), total=len(exp | pred),
                experimental_new=len(exp-original), prediction_only_new=len(pred-original-exp),
                added=len((exp | pred)-original), union=len(original | exp | pred))
