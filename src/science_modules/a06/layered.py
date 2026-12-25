"""A06 分层协议。先冻结位点，再独立核验 Top-1，评分不参与分级。"""
from math import dist, isfinite
from contracts import require

VERSION = 'A06.layered_docking.1'
MODES = ('strict','standard','extended')


def rules(mode):
    require(mode in MODES, '请选择严格筛选、标准探索或扩展探索')
    return dict(version=VERSION, mode=mode, probability=.5, mean=80, minimum=70,
                pae=10, extended_pae=15, rmsd=2, contact=5, min_contacts=2,
                clash_fraction=.75, padding_step=1, max_expansions=int(mode != 'strict'))


def tier(probability, confidence, mode):
    limits=rules(mode)
    require(mode!='strict','严格筛选仅接受 A/B 位点')
    require(type(probability) in (float,int) and limits['probability']<=probability<=1,
            '纯预测概率须达到 50%')
    if confidence is None:
        return 'Q1'
    mean,low,pae=(confidence[k] for k in ('mean_plddt','min_plddt','max_bidirectional_pae_A'))
    require(all(type(v) in (int,float) and isfinite(v) for v in (mean,low,pae)) and
            limits['mean']<=mean<=100 and limits['minimum']<=low<=mean and pae>=0,'pLDDT 或 PAE 不合格')
    if pae<=limits['pae']:
        return 'Q1'
    require(mode=='extended' and pae<=limits['extended_pae'],'双向 PAE 超出所选范围')
    return 'Q2'


def prediction_gate(row, mode):
    try:
        require(row.get('pure') and row.get('grade')=='C' and row.get('rank',0)>0 and
                row.get('quality_ok') and row.get('spatial') and row.get('physical_site')
                and row.get('predicted_residues') and row.get('receptor'),row.get('issue') or '预测口袋未通过核查')
        conf=None
        if row['structure_source'].startswith('AlphaFold'):
            conf=dict(mean_plddt=row['mean_plddt'],min_plddt=row['min_plddt'],max_bidirectional_pae_A=row['max_pae'])
        require(tier(row['probability'],conf,mode)==row['structure_grade'],'结构等级不一致')
    except (ValueError,TypeError,KeyError) as exc:
        return str(exc)
    return ''


def freeze_site(row, mode):
    site=row['geometry']
    require(site['residues'] and row['physical_site'],'缺少位点几何依据')
    return dict(version=VERSION,limits=rules(mode),geometry=site,physical_site=row['physical_site'],
                uniprot=row['uniprot'],chains=row['chains'],structure_grade=row.get('structure_grade','Q1'),
                probability=row['probability'],rank=row['rank'],source=row['structure_source'],
                mode=mode,layer=('strict' if row['grade']!='C' else
                                  'extended' if row['structure_grade']=='Q2' else 'standard'))


def geometry(site, row, spec, cif, mapped):
    from .plan_quality_engine_v2 import environment_audit
    from .site_evidence import _heavy
    residues=site['residues'] or row['predicted_residues']
    keys={(r['chain'],str(r['sequence'])):r for r in residues}
    anchors=[]
    for key,r in sorted(keys.items()):
        res=mapped[key][0]
        coords=[list(atom.pos) for atom in _heavy(res)]
        require(coords and all(isfinite(x) for p in coords for x in p),'位点原子不完整')
        anchors.append(dict(id=':'.join(key),position=r['position'],atoms=coords))
    box=dict(row['box'],size=[v+2*rules('extended')['padding_step'] for v in row['box']['size']])
    extra=environment_audit(cif,spec,box)
    predicted=[]
    if row.get('grade') in ('A','B') and row.get('rank') and row['probability']>=.5:
        for r in row['predicted_residues']:
            key=(r['chain'],str(r['sequence']))
            coords=[list(atom.pos) for atom in _heavy(mapped[key][0])]
            require(coords and all(isfinite(x) for p in coords for x in p),'预测位点坐标缺失')
            predicted.append(dict(id=':'.join(key),position=r['position'],atoms=coords))
    return dict(residues=anchors,predicted=predicted,critical=site.get('critical_positions',[]),
                reference=[atom['xyz'] for atom in (site.get('ligand') or {}).get('atoms',[])],
                expansion_ok=extra['pocket_complete'] and extra['environment_resolved'])


def classify(site, points, clash=False):
    """区分已经冻结的物理位点与搜索框。只接收重原子。"""
    require(points and all(len(p)==3 and all(isfinite(x) for x in p) for p in points),'配体重原子坐标不完整')
    geom,limits=site['geometry'],site['limits']
    require(limits==rules(site['mode']),'分层参数已变化')
    atoms=[x for res in geom['residues'] for x in res['atoms']]
    center=[sum(col)/len(points) for col in zip(*points)]
    inside=all(min(col)<=v<=max(col) for col,v in zip(zip(*atoms),center))
    contacts=[r for r in geom['residues'] if any(dist(a,p)<=limits['contact'] for a in r['atoms'] for p in points)]
    distance=min((dist(x,p) for x in geom['reference'] for p in points),default=None)
    matched=len(contacts)>=limits['min_contacts']
    critical=set(geom['critical']) & {r['position'] for r in contacts}
    grade=site['grade']
    reason=''
    displaced=False
    for pocket in geom.get('others',[]):
        if (all(lo<=v<=hi for v,lo,hi in zip(center,pocket['low'],pocket['high']))
            and sum(any(dist(a,p)<=limits['contact'] for a in r for p in points)
                    for r in pocket['atoms'])>=2 and not inside):
            displaced=True
            break
    if displaced:
        reason='构象落入其他预测口袋，保留复核'
    elif clash:
        reason='配体和受体存在严重空间冲突'
    elif not contacts:
        reason='未接触冻结口袋'
    elif grade=='A' and (not matched or distance is None or distance>limits['contact']):
        reason='与实验参考配体的位置或共同接触不符'
    elif grade=='B' and (not critical or not matched):
        reason='实验功能位点接触不足'
    elif grade=='C' and not (inside and matched):
        if inside != matched:
            grade='C*'
            reason='仅接触一个残基' if inside else '中心超出残基范围'
        else:
            reason='中心及残基接触均未通过'
    if reason and grade!='C*':
        # 只接受评分前已通过双重核查的同一位置，不能借邻近口袋补救。
        if (grade in ('A','B') and not clash and not displaced and contacts and inside
                and geom.get('predicted') and site['mode']!='strict'):
            other=dict(geom,residues=geom['predicted'],predicted=[],critical=[],reference=[])
            audit=classify(dict(site,grade='C',layer='standard',geometry=other),points)
            if audit['included']:
                audit.update(site_grade=grade,reason=reason+'，按同位点独立预测复核。'+audit['reason'],
                             experimental_contacts=[r['id'] for r in contacts],reference_distance=distance)
                return audit
        grade='D'
    return dict(grade=grade,site_grade=site['grade'],structure_grade=site['structure_grade'],
                pose_grade={'D':'P3','C*':'P2'}.get(grade,'P1'),layer=site['layer'],
                contacts=[r['id'] for r in contacts],critical=sorted(critical),inside=inside,
                reference_distance=distance,reason=reason,included=grade in ('A','B','C','C*'))


def audit_pose(home, value, site):
    from storage import verified_file
    from docking_redocking import _poses
    if value['state']!='completed':
        return dict(grade='NA',site_grade=site['grade'],structure_grade=site['structure_grade'],
                    pose_grade='NA',reason=value['reason_zh'],included=False,layer=site['layer'])
    pose=_poses(verified_file(home,value['pose']).read_text('ascii'))[0]
    points=[[r[k] for k in 'xyz'] for r in pose['atoms'].values()
            if r['atom_type'] not in ('HD','H','HS') and not r['atom_type'].startswith('G')]
    protein=verified_file(home,site['receptor']).read_text('ascii')
    # 按范德华半径和的 75% 标记严重重原子冲突。
    radii={'C':1.70,'N':1.55,'O':1.52,'F':1.47,'P':1.80,'S':1.80,'Cl':1.75,'Br':1.85,
           'I':1.98,'Mg':1.73,'Ca':2.31,'Mn':2.05,'Fe':2.05,'Zn':2.10,'Si':2.10,'B':1.92}
    def radius(kind):
        el={'A':'C','NA':'N','NS':'N','OA':'O','OS':'O','SA':'S','HD':'H','HS':'H'}.get(kind,kind)
        return radii.get(el,radii.get(el[0],1.8))
    centers=[(p,radius(r['atom_type'])) for p,r in zip(points,[x for x in pose['atoms'].values()
             if x['atom_type'] not in ('HD','H','HS') and not x['atom_type'].startswith('G')])]
    clash=False
    for line in protein.splitlines():
        if not line.startswith(('ATOM  ','HETATM')):
            continue
        kind=line[77:].strip().split()[0]
        if kind.startswith('H'):
            continue
        xyz=[float(line[i:i+8]) for i in (30,38,46)]
        rad=radius(kind)
        if any(dist(xyz,p)<site['limits']['clash_fraction']*(rad+r) for p,r in centers):
            clash=True
            break
    return classify(site,points,clash)


def structure_status(row, mode):
    # 未得到可判定的质控数据时标待核，不从证据等级推断结构好坏。
    if row.get('quality_ok'):
        return row.get('structure_grade','Q1')
    env=row.get('environment') or {}
    if env.get('pocket_complete') is False or env.get('environment_resolved') is False:
        return 'Q3'
    metrics=[row.get(k) for k in ('mean_plddt','min_plddt','max_pae')]
    if all(type(v) in (float,int) for v in metrics):
        mean,low,pae=metrics
        ceiling=15 if mode=='extended' and row.get('pure') else 10
        if not (80<=mean<=100 and 70<=low<=mean and 0<=pae<=ceiling):
            return 'Q3'
    return '待核'


def ligand_identity(compound):
    identity=(compound.get('preparation') or {}).get('identity') or {}
    audit=compound.get('audit')
    return (identity.get('inchi_key') or (audit.get('inchi_key') if isinstance(audit,dict) else None)
            or compound.get('inchi_key') or compound.get('inchikey'))


def ligand_key(compound):
    from contracts import fingerprint
    key=ligand_identity(compound)
    return fingerprint([key,compound.get('cid'),compound.get('stereoisomer'),
                        (compound.get('sdf') or {}).get('sha256'),
                        None if key else compound['compound_id']])


def parent_id(compound):
    """有母体映射时合并其构型。仅凭相似名称或部分结构键不得合并。"""
    return (compound.get('parent_compound_id') or
            ligand_identity(compound) or compound['compound_id'])


def statistics(rows,compounds,receptors,pathways):
    """各层按母体、通路、阈值分别去重。原始分数恰等于阈值时不纳入。"""
    parents={c['compound_id']:parent_id(c) for c in compounds}
    symbols={r['target_id']:r['symbol'] for r in receptors}
    bank={}
    for r in rows:
        audit=r.get('audit',{})
        if r['score'] is None or not audit.get('included'):
            continue
        symbol=symbols[r['target_id']]
        parent=parents[r['compound_id']]
        if symbol not in bank:
            bank[symbol]=[set() for _ in range(6)]
        for i,grades in enumerate((('A','B'),('A','B','C'),('A','B','C','C*'))):
            if audit['grade'] in grades:
                for j,cut in enumerate((-6,-8)):
                    if r['score']<cut:
                        bank[symbol][i*2+j].add(parent)
    out=[]
    for term,genes in [('全部',set(symbols.values())),*pathways.items()]:
        selected=[bank[g] for g in set(genes) if g in bank]
        counts=[len(set().union(*(group[i] for group in selected))) for i in range(6)]
        out.append(dict(pathway=term,ab6=counts[0],ab8=counts[1],abc6=counts[2],abc8=counts[3],
                        all6=counts[4],all8=counts[5]))
    return out
