"""入血成分补充层。只核对公开 CID，不代访 SwissTargetPrediction。"""
import csv
import hashlib
import io
import json
import re
from collections import defaultdict
from urllib.request import urlopen

from contracts import ContractError, fingerprint, require
from storage import file_record, new_id, now, read_json, verified_file, write_json, write_lock
from . import blood_component_evidence as blood

VERSION = 'A01.blood_stp.1'
INDEX = 'a01_blood_stp'
FIELDS = ('MolecularFormula,IsomericSMILES,InChIKey,DefinedAtomStereoCount,'
          'UndefinedAtomStereoCount,DefinedBondStereoCount,UndefinedBondStereoCount')


def properties(raw, expected):
    """原始响应须与本次查询的 CID 集合逐项一致。"""
    try:
        values = json.loads(raw)['PropertyTable']['Properties']
        found = {str(p['CID']): p for p in values}
    except (KeyError, TypeError, ValueError):
        raise ContractError('PubChem 结构响应格式异常，请稍后重试') from None
    require(set(found) == set(expected) and len(found) == len(values), 'PubChem 返回的编号缺失、重复或不符')
    return found


def fetch(cids):
    require(0 < len(cids) <= 40 and all(re.fullmatch(r'[1-9]\d{0,11}', cid) for cid in cids), 'PubChem 编号无效')
    url = 'https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/cid/' + ','.join(cids) + '/property/' + FIELDS + '/JSON'
    try:
        with urlopen(url, timeout=20) as response:
            raw = response.read(2 ** 20)
    except OSError:
        raise ContractError('PubChem 暂时无法访问，已核对的结构保留，请稍后重试') from None
    return raw, url


def _structure(p):
    key, smiles = p.get('InChIKey'), p.get('SMILES') or p.get('IsomericSMILES')
    if not (isinstance(key, str) and re.fullmatch('[A-Z]{14}-[A-Z]{10}-[A-Z]', key)
            and isinstance(smiles, str) and smiles and '.' not in smiles and '*' not in smiles
            and not re.search(r'\s', smiles)):
        return '缺完整结构键或单一结构'
    for kind in ('Atom', 'Bond'):
        count = p.get('Undefined' + kind + 'StereoCount')
        defined = p.get('Defined' + kind + 'StereoCount')
        if type(count) is not int or count != 0 or type(defined) is not int or defined < 0:
            return '立体构型未明确'
        if defined and not any(symbol in smiles for symbol in ('@' if kind == 'Atom' else '/\\')):
            return '结构式缺立体标记'
    return ''


def classify(entries, tables, props, checks, imports):
    """同 CID、同完整结构键或同一 A01 分组已有人源关系时不重复补查。"""
    genes, formulas, keys = defaultdict(set), defaultdict(set), defaultdict(set)
    for row in tables['normalized_compound_targets']:
        if str(row['species']) == '9606' and re.fullmatch(r'HGNC:\d+', row['target_id']):
            genes[row['compound_id']].add(row['target_id'])
    original = set().union(*genes.values())
    by_cid, by_key = defaultdict(set), defaultdict(set)
    for item in tables['component_sources']:
        if item.get('source') == 'BATMAN' and str(item.get('source_id', '')).isdigit():
            by_cid[str(item['source_id'])].add(item['compound_id'])
        if item.get('inchikey'):
            by_key[item['inchikey']].add(item['compound_id'])
        for field, target in [('formula', formulas), ('inchikey', keys)]:
            if item.get(field):
                target[item['compound_id']].add(item[field])
    rows, known, missing = [], defaultdict(set), set()
    for entry in entries:
        idx = entry['index']
        check = checks.get(str(idx), {})
        refs = {s['compound_id'] for s in entry['archive_sources']}
        cids = set(entry['pubchem_cids'])
        if check.get('cid'):
            cids.add(check['cid'])
        cid = next(iter(cids)) if len(cids) == 1 else ''
        p = props.get(cid)
        # 同一化学物可同时关联不同来源分组，不能只查文献原来链接的那一组。
        refs.update(by_cid[cid])
        if p and p.get('InChIKey'):
            refs.update(by_key[p['InChIKey']])
        reason = check.get('hold', '')
        if not reason:
            if entry['status'] == 'pending' or not cid:
                reason = '身份待核或缺唯一 CID'
            elif not p:
                reason = '待核对 PubChem 结构'
            else:
                reason = _structure(p)
                for field, target in [('MolecularFormula', formulas), ('InChIKey', keys)]:
                    values = set().union(*(target[ref] for ref in refs))
                    if values and values != {p.get(field)}:
                        reason = '与 A01 分子式或结构键不一致'
        group = p.get('InChIKey') if p and not reason else cid or 'row-' + str(idx)
        current = set(check.get('human', [])).union(*(genes[ref] for ref in refs))
        known[group].update(current)
        if cid:
            known['cid:' + cid].update(current)
        rows.append(dict(index=idx, name=entry['name'], cid=cid, group=group, reason=reason,
                         key=group if not reason else '', smiles=(p.get('SMILES') or p.get('IsomericSMILES')) if not reason else '',
                         source=check.get('source', ''), duplicate_of=None, prediction=None))
    seen, predicted, supplemented = {}, set(), 0
    for row in rows:
        key = row['key']
        row['known'] = len(known[row.pop('group')] | known['cid:' + row['cid']])
        row['state'] = 'known' if row['known'] else 'blocked'
        if row['reason'] == '待核对 PubChem 结构':
            missing.add(row['cid'])
        if not key:
            continue
        if key in seen:
            row['duplicate_of'] = seen[key]
            row['reason'] = '同一结构，见第 %s 项' % seen[key]
            row['state'] = 'blocked'
            continue
        seen[key] = row['index']
        if key in imports:
            row['state'] = 'imported'
            row['prediction'] = imports[key]
            targets = imports[key]['genes']
            predicted.update(targets)
            supplemented += int(bool(targets) and not row['known'])
        elif not row['known']:
            row['state'] = 'ready'
    return dict(rows=rows, original_gene_count=len(original), missing_cids=sorted(missing),
                predicted_genes=len(predicted) if imports else None,
                added_genes=len(predicted - original) if imports else None,
                supplemented_count=supplemented if imports else None)


def _hgnc(path):
    mapping = defaultdict(set)
    with path.open(encoding='utf-8-sig', newline='') as stream:
        for row in csv.DictReader(stream, delimiter='\t'):
            if row['status'] == 'Approved':
                for accession in (row['uniprot_ids'] or '').split('|'):
                    if accession.strip():
                        mapping[accession.strip()].add((row['hgnc_id'], row['symbol']))
    return mapping


def parse_csv(raw, row, mapping):
    """只统计唯一人源基因，零概率及无法唯一映射的原行另列。"""
    require(0 < len(raw) <= 2 * 1024 * 1024, '请选择 2 MiB 以内的原始 CSV')
    try:
        text = raw.decode('utf-8-sig')
        header = text.splitlines()[0]
        delimiter = max(',;\t', key=header.count)
        reader = csv.reader(io.StringIO(text), delimiter=delimiter, strict=True)
        fields = [v.strip().lower().rstrip('*').strip() for v in next(reader)]
        values = [line for line in reader if line]
    except (UnicodeError, IndexError, StopIteration, csv.Error):
        raise ContractError('请使用 STP 导出的 UTF-8 CSV') from None
    require(len(fields) == len(set(fields)) and {'target', 'common name', 'uniprot id', 'probability'} <= set(fields)
            and values, '请上传含 Target、Common name、Uniprot ID、Probability 的 STP 原始结果')
    genes, details, unresolved, zero = {}, [], 0, 0
    for line in values:
        require(len(line) == len(fields), 'CSV 列数不一致')
        item = dict(zip(fields, map(str.strip, line)))
        for field in ('species', 'organism', 'tax_id', 'taxid'):
            if field in item:
                require(item[field].lower() in ('homo sapiens', 'human', '9606'), '结果含非人源或未知物种')
        for field, key in [('cid', 'cid'), ('pubchem cid', 'cid'), ('inchikey', 'key'), ('smiles', 'smiles')]:
            require(field not in item or item[field] == row[key], 'CSV 查询结构与当前成分不符')
        try:
            prob = float(item['probability'])
        except ValueError:
            raise ContractError('预测概率须为 0 到 1 的数值') from None
        require(0 <= prob <= 1, '预测概率须为 0 到 1 的数值')
        acc, symbol = item['uniprot id'], item['common name']
        matches = mapping.get(acc, set())
        if prob == 0:
            zero += 1
            status = '概率为零'
        elif len(matches) != 1 or next(iter(matches))[1] != symbol:
            unresolved += 1
            status = '编号或基因名待核'
        else:
            status, _ = next(iter(matches))
            genes[status] = symbol
        details.append(dict(accession=acc, symbol=symbol, probability=prob, status=status))
    return dict(genes=genes, details=details, unresolved=unresolved, zero=zero)


def _view(wf, sid):
    manifest = wf.load(sid)
    rid = manifest['current'].get('A01')
    require(rid and not manifest.get('trashed'), '请打开当前 A01 结果')
    evidence = blood.context(wf, manifest, rid)
    require(evidence, '请先上传入血成分表')
    home = wf.location(sid)
    tables = wf.result(manifest, rid)['tables']
    require('normalized_compound_targets' in tables, '本版 A01 缺少标准化关系表')
    binding = fingerprint([VERSION, sid, rid, manifest['runs'][rid]['result_file'], evidence])
    refs = manifest.get(INDEX, {}).get(binding, [])
    props, checks, imports, used = {}, {}, {}, set()
    for ref in refs:
        saved = read_json(verified_file(home, ref))
        require(saved['binding'] == binding and saved['version'] == VERSION, 'STP 证据与本批不符')
        for original in saved['originals']:
            verified_file(home, original)
        if saved['kind'] == 'structures':
            for cid, p in saved['properties'].items():
                require(cid not in props, '重复的结构记录')
                props[cid] = p
            checks.update(saved['checks'])
        else:
            require(saved['kind'] == 'prediction' and saved['key'] not in imports, 'STP 结构结果重复')
            imports[saved['key']] = saved['prediction']
            used.add(saved['originals'][0]['sha256'])
    if imports:
        verified_file(home, wf.run(manifest, rid)['inputs']['mapping']['mapping_file'])
    view = classify(evidence['entries'], tables, props, checks, imports)
    require(sum(r['state'] == 'imported' for r in view['rows']) == len(imports), 'STP 结果与结构不一致')
    view.update(run_id=rid, revision_id=evidence['revision_id'], binding=fingerprint([binding, refs]))
    return manifest, binding, view, used


def view(wf, sid):
    return _view(wf, sid)[2]


def _append(wf, manifest, binding, data, originals):
    """仅追加补充证据，沿用工作流原子保存索引。"""
    sid = manifest['study_id']
    home = wf.location(sid)
    directory = home / 'decisions' / INDEX / new_id('stpevidence')
    directory.mkdir(parents=True)
    refs = []
    for role, raw in originals:
        path = directory / str(len(refs))
        path.write_bytes(raw)
        refs.append(file_record(home, path, role))
    path = directory / 'record.json'
    write_json(path, dict(data, binding=binding, version=VERSION, created_at=now(), originals=refs,
                          study_id=sid, run_id=manifest['current']['A01']))
    manifest.setdefault(INDEX, {}).setdefault(binding, []).append(file_record(home, path, 'stp_record'))
    wf.save(manifest)


def _current(wf, sid, expected):
    current = _view(wf, sid)
    require(current[2]['binding'] == expected, 'A01、入血证据或预测结果已更新，请刷新后重试')
    return current


def register_structures(wf, sid, expected, batches, *, checks=None, proof=None, mode='missing'):
    """受信归档可附既有来源证据。HTTP 接口只接收模式和版本，不接收自报结构。"""
    checks = checks or {}
    supplied, originals, urls = {}, [], []
    for cids, raw, url in batches:
        require(not set(cids).intersection(supplied), '重复查询的 CID')
        supplied.update(properties(raw, cids))
        originals.append(('pubchem', raw))
        urls.append(url)
    require(supplied and (not checks or proof), '缺少结构原件或核对依据')
    if proof:
        originals.append(('source_checks', proof))
    with write_lock(wf.root):
        manifest, binding, info, used = _current(wf, sid, expected)
        allowed = set(info['missing_cids'])
        if checks:
            require(not manifest.get(INDEX, {}).get(binding), '归档依据只可在首次建表时登记')
            rows = {str(r['index']): r for r in info['rows']}
            for idx, item in checks.items():
                require(idx in rows and item['source'] and item['cid'] in supplied
                        and rows[idx]['cid'] in ('', item['cid'])
                        and all(re.fullmatch(r'HGNC:\d+', g) for g in item.get('human', [])), '补充依据不匹配')
                allowed.add(item['cid'])
        require(set(supplied) <= allowed, '结构编号不在当前入血清单内')
        _append(wf, manifest, binding, dict(kind='structures', properties=supplied, checks=checks,
                                           urls=urls, mode=mode), originals)


def prepare(wf, sid, expected, mode):
    require(mode in ('missing', 'all'), '请选择核对范围')
    info = _current(wf, sid, expected)[2]
    cids = sorted({r['cid'] for r in info['rows'] if r['cid'] in info['missing_cids']
                   and (mode == 'all' or not r['known'])})[:40]
    require(cids, '当前范围没有需要补查的 CID')
    raw, url = fetch(cids)  # 网络访问在写锁之外，保存时再次比对版本。
    register_structures(wf, sid, expected, [(cids, raw, url)], mode=mode)


def import_result(wf, sid, expected, mode, key, confirmed, raw):
    require(confirmed == 'human_and_structure' and mode in ('missing', 'all'), '请核对查询结构和物种')
    with write_lock(wf.root):
        manifest, binding, info, used = _current(wf, sid, expected)
        matches = [r for r in info['rows'] if key and r['key'] == key and not r['duplicate_of']]
        require(len(matches) == 1 and (matches[0]['state'] == 'ready'
                                      or mode == 'all' and matches[0]['state'] == 'known'),
                '该成分不在所选范围或已导入')
        require(hashlib.sha256(raw).hexdigest() not in used, '同一原件已关联其他结构')
        mapping = wf.run(manifest, info['run_id'])['inputs']['mapping']['mapping_file']
        prediction = parse_csv(raw, matches[0], _hgnc(verified_file(wf.location(sid), mapping)))
        _append(wf, manifest, binding, dict(kind='prediction', key=key, mode=mode, confirmed=confirmed,
                                          mapping=mapping, prediction=prediction, query=matches[0],
                                          revision_id=info['revision_id']), [('stp_csv', raw)])
