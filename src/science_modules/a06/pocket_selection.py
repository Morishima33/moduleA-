"""A06 系统预测口袋。只在同一结构两次预测内比较，评分前固定。"""
import math
import re
from collections import Counter
from contracts import require
from storage import read_json, verified_file
from docking_p2rank import _pdb_atoms, _prediction_rows, _residue_keys

POLICY = 'A06.pocket_selection.1'
FIELDS = ('rank', 'score', 'probability', 'center_x', 'center_y', 'center_z', 'residue_ids')


def annotation(root, files, accession):
    """只读本受体请求已绑定的 UniProt 人类记录。未查到注释不构成反向证据。"""
    url = f'https://rest.uniprot.org/uniprotkb/{accession}.json'
    for ref in files:
        if ref['role'] != 'automatic_source_request':
            continue
        request = read_json(verified_file(root, ref))
        if request.get('url') != url or request.get('state') != 'success':
            continue
        raw = request['file']
        require(raw in files, 'UniProt 注释不属于本次来源')
        record = read_json(verified_file(root, raw))
        require(record['primaryAccession'] == accession and record['organism']['taxonId'] == 9606,
                'UniProt 注释与本受体不符')
        return record, raw
    return {}, None


def sites(cif, spec, record):
    """仅采纳编号可明确映射、残基与规范序列一致的单点功能注释。"""
    if not record:
        return {}
    import gemmi
    block = gemmi.cif.read_string(cif).sole_block()
    seq = record['sequence']['value']
    features = {}
    for feature in record.get('features', []):
        loc = feature.get('location', {})
        start = loc.get('start', {})
        if (feature['type'] in ('Active site', 'Binding site') and start == loc.get('end')
                and start.get('modifier') == 'EXACT' and not loc.get('sequence')):
            features[start['value']] = feature['type']
    mapped = {}
    for chain, acc, begin, end, first, last in block.find('_struct_ref_seq.', [
            'pdbx_strand_id', 'pdbx_db_accession', 'seq_align_beg', 'seq_align_end',
            'db_align_beg', 'db_align_end']):
        if chain not in spec['chains'] or acc != spec['uniprot']:
            continue
        if not all(v.isdigit() for v in (begin, end, first, last)):
            continue
        if int(end)-int(begin) != int(last)-int(first):
            continue
        for pos in range(int(begin), int(end)+1):
            mapped.setdefault((chain, pos), set()).add(int(first)+pos-int(begin))
    hits = {}
    for model in gemmi.make_structure_from_block(block):
        for chain in model:
            for residue in chain:
                ids = mapped.get((chain.name, residue.label_seq), set())
                if len(ids) != 1:
                    continue
                pos = next(iter(ids))
                if (pos in features and 1 <= pos <= len(seq)
                        and gemmi.find_tabulated_residue(residue.name).one_letter_code == seq[pos-1]):
                    hits[(chain.name, str(residue.seqid))] = f'{features[pos]} {pos}'
    return hits


def choose(tables, protein, cif, spec, padding, known):
    from .plan_quality_engine_v2 import prediction_box, environment_audit
    require(len(tables) == 2 and all(tables), '预测缺少两次独立记录')
    coords = {(a['chain'], a['residue']) for a in _pdb_atoms(protein)}
    counts = [Counter(int(r['rank']) for r in rows) for rows in tables]
    ranks = sorted(set(counts[0]) | set(counts[1]))
    require(ranks[0] >= 1, '口袋排名无效')
    audit = {'policy': POLICY, 'selected_rank': None, 'candidates': []}
    accepted = []
    for rank in ranks:
        if rank > 5:
            break
        entry = {'rank': rank}
        audit['candidates'].append(entry)
        try:
            require(all(c[rank] == 1 for c in counts), '预测缺失或同一排名重复')
            pair = [next(r for r in rows if int(r['rank']) == rank) for rows in tables]
            row = {k: pair[0][k] for k in FIELDS}
            require(all(row[k] == pair[1][k] for k in FIELDS), '两次预测不一致')
            probability = float(row['probability'])
            require(0 <= probability <= 1 and math.isfinite(float(row['score'])), '预测值无效')
            entry['probability'] = probability
            keys = _residue_keys(row['residue_ids'])
            require(len(keys) == len(re.split(r'[\s,;]+', row['residue_ids'].strip()))
                    and keys <= coords and all(k[0] in spec['chains'] for k in keys), '残基或链无法完整定位')
            entry['sites'] = [f'{c}:{n} {known[c,n]}' for c,n in sorted(keys & known.keys())]
            box = prediction_box(protein, row, padding)
            env = environment_audit(cif, spec, box, keys)
            entry['environment'] = env
            reasons = []
            if env['pocket_complete'] is not True:
                reasons.append('缺原子或邻近未观测残基')
            if env['environment_resolved'] is not True:
                reasons.append('口袋环境未解决')
            if reasons:
                entry['reason_zh'] = '、'.join(reasons)
                continue
            accepted.append((not entry['sites'], -probability, rank, row, entry))
        except (ValueError, TypeError, KeyError) as exc:
            entry['reason_zh'] = str(exc)
    if not accepted:
        return None, audit
    accepted.sort(key=lambda item: item[:3])
    missing, prob, rank, row, entry = accepted[0]
    audit['selected_rank'] = rank
    entry['reason_zh'] = '入选，有功能位点依据' if not missing else '入选，按预测概率及原排名'
    for other, p, _, _, item in accepted[1:]:
        item['reason_zh'] = ('功能位点依据较少' if other != missing else
                             '预测概率较低' if p != prob else '同概率，原排名靠后')
    return row, audit


def select(root, refs, protein, cif, spec, padding, files):
    paths = [verified_file(root, ref) for ref in refs if ref['role'] == 'p2rank_prediction']
    require(len(paths) == len(set(paths)) == 2, '需要两份独立预测原件')
    record, raw = annotation(root, files, spec['uniprot'])
    row, audit = choose([_prediction_rows(p) for p in paths], protein, cif, spec, padding,
                        sites(cif, spec, record))
    audit['annotation'] = raw
    return row, audit


def check(pocket, predicted):
    audit = predicted['selection']
    rank = pocket['rank']
    row = pocket['runs'][0]
    approved = [item for item in audit['candidates'] if item['rank'] == rank]
    require(len(approved) == 1 and approved[0]['environment']['pocket_complete'] is True
            and approved[0]['environment']['environment_resolved'] is True
            and approved[0]['probability'] == float(row['probability']), '口袋质控或概率与筛选依据不符')
    require(audit['policy'] == POLICY and type(rank) is int and 1 <= rank <= 5
            and rank == audit['selected_rank'] == predicted['selected_pocket_rank'] == int(row['rank'])
            and predicted['repeat_consistent'] is True and predicted['probability'] == float(row['probability'])
            and predicted['score'] == float(row['score'])
            and pocket['mapped_indices'] == sorted(row['residue_ids'].split()), '口袋选择与原预测不符')


def replay(root, trace, files, padding):
    from .plan_quality_engine_v2 import prediction_box
    from .two_pass import pocket_key
    ev, candidate = trace['evidence'], trace['candidate']
    spec = candidate['spec']
    pred = ev['predicted_pocket']
    protein = verified_file(root, pred['input_pdb']).read_text('ascii')
    cif = verified_file(root, candidate['cif']).read_text('utf-8')
    row, audit = select(root, pred['files'], protein, cif, spec, padding, files)
    require(pred['selection'] == audit, '口袋筛选记录与原件不符')
    if row is None:
        require(not ev.get('receptor_ready') and not ev.get('pocket') and not ev.get('box')
                and pred['selected_pocket_rank'] is None, '未通过质控的口袋不能用于评分')
        return
    pocket = ev['pocket']
    check(pocket, pred)
    env = next(item['environment'] for item in audit['candidates'] if item['rank'] == pocket['rank'])
    require(pocket['runs'] == [row, row] and pocket['pocket_key'] == pocket_key(spec, pocket)
            and ev['box'] == pred['box'] == prediction_box(protein, row, padding)
            and ev['environment_audit'] == env and ev['pocket_complete'] == env['pocket_complete']
            and ev['environment_resolved'] == env['environment_resolved'], '入选口袋、环境或搜索盒不符')


def describe(ev):
    audit = ev.get('predicted_pocket', {}).get('selection')
    if not audit:
        return ''
    descriptions = []
    for item in audit['candidates']:
        text = f"{item['rank']}号"
        if 'probability' in item:
            text += f"（{item['probability']:.3f}）"
        text += item['reason_zh']
        if item.get('sites'):
            text += ' [' + ', '.join(item['sites']) + ']'
        descriptions.append(text)
    return '、'.join(descriptions)
