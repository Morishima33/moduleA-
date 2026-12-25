"""A06 只用评分前证据，不接收候选成分的结合能。"""
from . import layered
from copy import deepcopy
from math import isfinite
from contracts import fingerprint, require

VERSION = 'A06.experimental_sites.1'
OPTIONS = ('experimental', 'priority', 'standard')


def strategies(values):
    """不填默认值，不接受额外路线。"""
    require(isinstance(values, list) and values and all(v in OPTIONS for v in values)
            and len(values) == len(set(values)), '请勾选至少一种结合口袋筛选策略。')
    return [v for v in OPTIONS if v in values]


def band(p):
    """根据原始概率分档。"""
    require(type(p) in (int, float) and isfinite(p) and 0 <= p <= 1, '预测概率缺失或无效')
    return 'priority' if p >= .5 else 'standard' if p >= .3 else ''


def overlap(site, predicted):
    """以规范序列去重，保留作者编号。"""
    region = {r['position']: r for r in site['residues']}
    keys = set(site.get('critical_positions', ()))
    seen = {r['position'] for r in predicted}
    common = sorted(region.keys() & seen)
    names = [f"{region[i]['chain']}:{region[i]['name']}{region[i]['sequence']} ({i})" for i in common]
    return dict(experimental=len(region), predicted=len(seen), common=names, count=len(common),
                coverage=len(common)/len(region) if region and predicted else None,
                ratio=len(common)/len(seen) if seen else None,
                critical=keys <= seen if keys and predicted else None)


def gate(row, options):
    """纯预测、模糊映射和结构未通过均不能用选择策略覆盖。"""
    if row['grade'] not in ('A', 'B') or not row['supported']:
        return row.get('issue') or '缺乏可定位的 A/B 级实验证据'
    if row.get('structure_source','').startswith('AlphaFold'):
        values=[row.get(k) for k in ('mean_plddt','min_plddt','max_pae')]
        if (not all(type(v) in (float,int) and isfinite(v) for v in values)
                or not 80<=values[0]<=100 or not 70<=values[1]<=values[0] or not 0<=values[2]<=10):
            return '预测结构局部置信度未通过'
    if not row['quality_ok']:
        return row.get('issue') or '结构质控未通过'
    if row['rank'] is not None:
        route = band(row['probability'])
        if not route:
            return '预测概率低于 30%'
        if row['strategy'] != route:
            return '预测分档与概率不符'
        hit = row['overlap']
        if (hit['count'] < 2 or not row['spatial'] or hit['critical'] is False
                or not hit['coverage'] or hit['coverage'] < .5):
            return '待复核，实验残基或空间证据不足'
    elif row['strategy'] != 'experimental' or not row.get('direct'):
        return '无法依据实验坐标直接确定结合区域'
    if row['strategy'] not in options:
        return '不在本次勾选范围内'
    return ''


def order(row):
    """同位点内证据、关键残基和局部质量优先。"""
    return (not row['direct'], row['grade'] != 'A', not row['overlap']['critical'],
            -(row['overlap']['coverage'] or int(row['direct'])), not row['spatial'],
            row['structure_source'].startswith('AlphaFold'), -(row['mean_plddt'] or 0),
            row.get('resolution') or float('inf'), -(row['probability'] or 0),
            row['rank'] or 0, row['structure_id'], row['id'])


def summarize(rows, options, compound_count, choices=None, *, mode=None):
    """同靶点先去重再选择。不同实验位点由研究者判断。"""
    options = strategies(options)
    rows = deepcopy(rows)
    choices = {} if choices is None else choices
    require(type(choices) is dict, '位点选择无效')
    groups, required, chosen = {}, [], {}
    accessions={}
    for r in rows:
        if r.get('uniprot') and (r['supported'] or (mode and r.get('pure') and r['quality_ok'])):
            require(accessions.setdefault(r['uniprot'],r['target_id'])==r['target_id'],
                    '同一 UniProt 匹配不同基因，请先核实蛋白身份')
    for row in rows:
        available = groups.setdefault(row['target_id'], {})
        error = layered.prediction_gate(row,mode) if mode and row.get('pure') else gate(row, options)
        row.update(eligible=False, included=False, reason_zh=error)
        if row['rank'] is not None and not row.get('pure'):
            hit=row['overlap']
            if (hit['count']<2 or not row['spatial'] or hit['critical'] is False
                    or (hit['coverage'] or 0)<.5):
                row['reference_grade']=row['grade']
                row['grade']='C' if hit['count']==0 and hit['predicted'] else 'insufficient'
                row['supported']=False
                row['reason_zh']='预测位置缺少实验支持，需复核。'+error
        if not error:
            available.setdefault(row['physical_site'], []).append(row)
    for target, group in groups.items():
        finalists = []
        for same in group.values():
            same.sort(key=lambda r: (r.get('pure',False),r.get('structure_grade','Q1'),order(r)))
            finalists.append(same[0])
            for r in same[1:]:
                r['reason_zh'] = '同一实验位点已保留更优的结构或路线'
        if mode and finalists:
            experimental=[r for r in finalists if not r.get('pure')]
            if experimental:
                finalists=experimental
            else:
                finalists.sort(key=lambda r:(r['structure_grade']!='Q1', -(r['mean_plddt'] or 0),
                    -r['probability'], r['rank'], r['id']))
                for other in finalists[1:]:
                    other.update(reason_zh='已优先选择质量或概率更高的预测口袋')
                finalists=finalists[:1]
        if not finalists:
            continue
        if len(finalists) > 1:
            required.append(target)
        selected = choices.get(target) if len(finalists) > 1 else finalists[0]['id']
        if selected is not None:
            require(selected in {r['id'] for r in finalists}, '只能选择本蛋白已通过核查的位点')
            chosen[target] = selected
        for r in finalists:
            r.update(eligible=True, included=r['id'] == selected,
                     reason_zh=('符合所选策略和质控' if selected == r['id'] else
                                '研究者选择了另一位点' if selected else '存在不同实验位点，请选择一个'))
    require(set(choices) <= set(required), '提交了非本次待选蛋白')
    a = {r['target_id'] for r in rows if r['grade']=='A'}
    b = {r['target_id'] for r in rows if r['grade']=='B'}
    available = sum(bool(g) for g in groups.values())
    return dict(rows=rows, required_choices=required, choices=choices, selected=chosen,
                can_freeze=bool(available and compound_count and len(chosen) == available),
                counts=dict(total=len(groups), a=len(a), b=len(b-a), insufficient=len(groups)-len(a | b),
                            quality=len({r['target_id'] for r in rows if r['quality_ok']}),
                            included=available, excluded=len(groups)-available, pairs=available*compound_count))


def seal(report, choices):
    """每个蛋白只绑定一份受体文件和搜索盒。"""
    mode=report.get('mode')
    if mode is not None:
        require(report['rules']==layered.rules(mode),'计算模式或参数已改变')
    require(report['version']==(layered.VERSION if mode else VERSION), '口袋审核版本已改变')
    summary = summarize(report['rows'], report['strategies'], report['compound_count'], choices,mode=mode)
    require(summary['can_freeze'] or (mode and summary['selected'] and report['compound_count']), '没有合格位点，或仍有位点需要选择')
    for row in summary['rows']:
        if row['included'] and row['grade']=='A':
            rmsd=row.get('rmsd')
            require(type(rmsd) in (int,float) and 0<=rmsd<=min(2.,report.get('config',{}).get('requested_rmsd_max_A',2.)),
                    '参考配体 Top-1 重对接未通过，不能冻结')
    return dict(version=report['version'], review_hash=fingerprint(report), strategies=report['strategies'],
                choices=choices, selected=summary['selected'],
                pockets={r['target_id']: dict(id=r['id'], box=r['box'], receptor=r['receptor'],
                    structure=r['structure_id'], grade=r['grade'], strategy=r['strategy'],
                    **(layered.freeze_site(r,mode) if mode else {}))
                    for r in summary['rows'] if r['included']})
