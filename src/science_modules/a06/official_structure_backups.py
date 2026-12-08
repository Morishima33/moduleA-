"""自动分析补查公开实验结构。候选顺序独立登记，准备和评分使用冻结规则。"""
from copy import deepcopy
import json
import re
from urllib.parse import quote

from contracts import require
from storage import verified_file

VERSION = 'A06.official_structure_backups.2'
ENTITY = re.compile(r'[0-9A-Z]{4}_[1-9][0-9]*')
PREFERENCE = re.compile(ENTITY.pattern+r'(?::[A-Za-z0-9])?')
PAGE_SIZE, MAX_PAGES, MAX_CANDIDATES = 30, 3, 4


def checked_preferences(value):
    """仅接收明确的官方编号和查找范围，顺序属于本次签名输入。"""
    require(isinstance(value, dict) and len(value) <= 25, '结构补查范围无效')
    for target, options in value.items():
        require(isinstance(target, str) and re.fullmatch(r'HGNC:[0-9]+', target)
                and isinstance(options, dict) and options and set(options) <= {'preferred','exclude','kinase_reference'},
                '只接受HGNC编号、官方结构顺序和激酶共晶查找范围')
        require(type(options.get('kinase_reference', False)) is bool, '激酶共晶范围无效')
        for key, limit, pattern in (('preferred', MAX_CANDIDATES, PREFERENCE),
                                   ('exclude', 40, re.compile(r'[0-9A-Z]{4}'))):
            ids = options.get(key, [])
            require(isinstance(ids, list) and len(ids) <= limit
                    and all(isinstance(pdb, str) and pattern.fullmatch(pdb) for pdb in ids)
                    and len(ids) == len(set(ids)), '结构编号格式错误、重复或超出补查范围')
        require(not ({p.split('_')[0] for p in options.get('preferred', [])} & set(options.get('exclude', []))),
                '同一结构不能同时优先和排除')
    return deepcopy(value)


def _hits(uniprot, fetch):
    """官方过滤只压缩候选，正式五项差异和坐标仍在本地核对。"""
    def terminal(name, operator, value):
        return {'type':'terminal','service':'text','parameters':{'attribute':name,'operator':operator,'value':value}}

    nodes = [terminal('rcsb_polymer_entity_container_identifiers.reference_sequence_identifiers.database_accession',
                      'exact_match', uniprot), terminal('entity_poly.rcsb_mutation_count', 'equals', 0)]
    seen, start = set(), 0
    for _ in range(MAX_PAGES):
        query={'query':{'type':'group','logical_operator':'and','nodes':nodes},'return_type':'polymer_entity',
               'request_options':{'paginate':{'start':start,'rows':PAGE_SIZE},
                                  'sort':[{'sort_by':'rcsb_entry_info.resolution_combined','direction':'asc'}]}}
        value,_=fetch.get('https://search.rcsb.org/rcsbsearch/v2/query?json='+quote(json.dumps(query),safe=''))
        rows=value.get('result_set',[])
        total=value.get('total_count',0)
        require(type(total) is int and total >= start and (rows or start == total),'RCSB分页响应不完整')
        for row in rows:
            key=row['identifier']
            require(ENTITY.fullmatch(key) and key not in seen,'RCSB分页结构编号重复或异常')
            seen.add(key)
            yield key
        start+=len(rows)
        if start >= total:
            return


def _kinase_domain(official):
    """只接受官方标注唯一的蛋白激酶结构域。"""
    domains=[row['location'] for row in official.get('features',[]) if row['type']=='Domain'
             and row['description'].casefold()=='protein kinase']
    if len(domains)!=1:
        return None
    return (domains[0]['start']['value'],domains[0]['end']['value'])


def _structure(fetch, key, uniprot, minimum_length, author_chain=None, used_chains=()):
    """沿用原人类稳定身份、零差异、作者链与替代构象规则。"""
    from docking_audit import receptor_identity
    from docking_receptor import inspect_structure
    from .automatic_sources import conformer

    pdb,eid=key.split('_')
    entity,entity_ref=fetch.get(f'https://data.rcsb.org/rest/v1/core/polymer_entity/{pdb}/{eid}')
    require(entity.get('entity_poly',{}).get('rcsb_sample_sequence_length',0)>=minimum_length,
            '蛋白只覆盖短片段，不纳入本次结构域候选')
    raw=entity.get('rcsb_polymer_entity_container_identifiers',{}).get('auth_asym_ids',[])
    chains=sorted(c for c in raw if re.fullmatch(r'[A-Za-z0-9]',c) and c not in used_chains
                  and (author_chain is None or c==author_chain))
    require(chains,'该实体没有尚未尝试、且适用于准备工具的作者链')
    chain=chains[0]
    identity=receptor_identity(entity,uniprot,chain)
    require(identity['pdb_id']==pdb and str(identity['entity_id'])==eid
            and all(n==0 for n in identity['sequence_differences'].values()),'结构实体身份不同或含序列差异')
    _,ref=fetch.get(f'https://files.rcsb.org/download/{pdb}.cif','cif')
    cif=verified_file(fetch.root,ref).read_text('utf8')
    inspection=inspect_structure(cif,pdb,[chain])
    alt,choice=conformer(inspection)
    return dict(spec={'source_type':'experimental','pdb_id':pdb,'chains':[chain],
                      'uniprot':uniprot,'pocket':'p2rank','altloc':alt},
                identity=[identity],cif=ref,conformer=choice,inspection=inspection,
                backup_basis={'entity':entity_ref,'entity_id':key}),cif


def _same_domain_reference(home,row,candidate,cif,domain):
    """用实测配体坐标与UniProt映射确认唯一的非共价激酶域候选。"""
    import gemmi
    from docking_audit import receptor_geometry
    from .coverage_geometry import canonical_map
    from .reference_candidates import discover

    spec=candidate['spec']
    mapping=canonical_map(gemmi.cif.read_string(cif).sole_block(),spec)
    choices=[]
    connection={'receptors':[dict(row,candidates=[candidate])]}
    for item in discover(home,connection):
        if not item['selectable']:
            continue
        geometry=receptor_geometry(cif,item['component_id'],item['reference_chain'],item['reference_sequence'])
        contacting=[mapping.get((r['auth_chain'],r['auth_sequence'])) for r in geometry['neighbor_residues']
                    if r['auth_chain'] in spec['chains'] and r['het_flag']=='A' and r['minimum_distance_angstrom']<=5]
        if contacting and all(n is not None and domain[0]<=n<=domain[1] for n in contacting):
            choices.append(item)
    require(len(choices)==1,'未能确认唯一与官方激酶域接触的非共价参考配体')
    return choices[0]


def _reference(fetch,row,candidate,cif,official_ref,domain):
    """CCD重原子齐全后才送原共晶准备和重对接，候选不直接取得评分资格。"""
    from .reference_prepare import complete_reference
    choice=_same_domain_reference(fetch.root,row,candidate,cif,domain)
    code=choice['component_id']
    _,ccd=fetch.get(f'https://files.rcsb.org/ligands/download/{code}.cif','cif')
    candidate['spec'].update(pocket='reference',reference_code=code,reference_chain=choice['reference_chain'],
                             reference_sequence=choice['reference_sequence'])
    candidate['backup_basis'].update(uniprot=official_ref,domain=list(domain),ccd=ccd)
    return complete_reference(fetch.root,candidate,verified_file(fetch.root,ccd).read_text('utf8'))


def connect(row,fetch,progress,options,*,previous=None,skip=()):
    """先按已登记顺序核查，再在有限官方窗口寻找独立备选。"""
    result=deepcopy(previous or dict(row,state='NA',candidates=[]))
    candidates=result['candidates']
    previous_count=len(candidates)
    attempted=set(skip)|{(c['spec']['pdb_id'],c['spec']['chains'][0]) for c in candidates}
    excluded=set(options.get('exclude',[]))
    rejected=[]
    try:
        hgnc,_=fetch.get('https://rest.genenames.org/fetch/hgnc_id/'+quote(row['target_id'],safe=''))
        docs=hgnc.get('response',{}).get('docs',[])
        require(len(docs)==1 and docs[0].get('hgnc_id')==row['target_id'] and docs[0].get('status')=='Approved',
                'HGNC身份未唯一核实')
        ids=docs[0].get('uniprot_ids',[])
        require(len(ids)==1 and (not candidates or result.get('uniprot')==ids[0]),'原UniProt身份非唯一或发生变化')
        uniprot=ids[0]
        official,official_ref=fetch.get('https://rest.uniprot.org/uniprotkb/'+uniprot+'.json')
        require(official['primaryAccession']==uniprot and official['organism']['taxonId']==9606,'官方人类UniProt身份不符')
        domain=_kinase_domain(official)
        require(domain or not options.get('kinase_reference'),'没有唯一的官方蛋白激酶域')
        preferred=options.get('preferred',[])
        keys=preferred or _hits(uniprot,fetch)
        minimum_length=min(150,len(official['sequence']['value']))
        for preference in keys:
            key,_,chain=preference.partition(':')
            pdb=key.split('_')[0]
            if pdb in excluded or (pdb,chain) in attempted:continue
            used_chains={c for code,c in attempted if code==pdb}
            if chain:attempted.add((pdb,chain))
            try:
                progress('核查备选结构：'+row['symbol']+' / '+pdb+(' '+chain+' 链' if chain else ''))
                candidate,cif=_structure(fetch,key,uniprot,minimum_length,chain or None,used_chains)
                attempted.add((pdb,candidate['spec']['chains'][0]))
                if domain:
                    candidate=_reference(fetch,row,candidate,cif,official_ref,domain)
                candidates.append(candidate)
                if len(candidates)-previous_count>=MAX_CANDIDATES:break
            except (OSError,ValueError,KeyError,TypeError) as error:
                rejected.append({'id':preference,'reason_zh':str(error)})
        if candidates:result.update(state='connected',identity_matched=True,uniprot=uniprot)
    except (OSError,ValueError,KeyError,TypeError) as error:
        rejected.append({'reason_zh':str(error)})
    result['backup_search']={'version':VERSION,'rejected':rejected,'new_candidates':len(candidates)-previous_count}
    if not candidates:
        result['reason_zh']='官方补查未找到可准备的独立结构。各候选原因已归档。'
    return result


def validate(home,row):
    """发布前重核共晶来源、官方域范围和原CCD重原子；其它质控仍由原校验器执行。"""
    from storage import read_json
    from docking_audit import receptor_identity
    from .reference_prepare import complete_reference

    for candidate in row.get('candidates',[]):
        basis=candidate.get('backup_basis')
        if not basis:continue
        spec=candidate['spec']
        entity=read_json(verified_file(home,basis['entity']))
        ident=receptor_identity(entity,spec['uniprot'],spec['chains'][0])
        require([ident]==candidate['identity'] and all(n==0 for n in ident['sequence_differences'].values())
                and basis['entity_id']==spec['pdb_id']+'_'+str(ident['entity_id']),
                '备选结构官方实体或序列证据不同')
        if 'ccd' not in basis:continue
        official=read_json(verified_file(home,basis['uniprot']))
        domain=_kinase_domain(official)
        require(domain and list(domain)==basis['domain'] and official['primaryAccession']==spec['uniprot']
                and official['organism']['taxonId']==9606,'共晶候选的官方激酶域证据不同')
        clear=deepcopy(candidate)
        clear['spec']={key:value for key,value in spec.items() if not key.startswith('reference_')}
        clear['spec']['pocket']='p2rank'
        choice=_same_domain_reference(home,row,clear,verified_file(home,candidate['cif']).read_text('utf8'),domain)
        require((choice['component_id'],choice['reference_chain'],choice['reference_sequence'])==
                (spec['reference_code'],spec['reference_chain'],spec['reference_sequence']),
                '原共晶位点与准备候选不同')
        verified=complete_reference(home,candidate,verified_file(home,basis['ccd']).read_text('utf8'))
        require(verified['reference_audit']==candidate['reference_audit'],'原共晶重原子校验不符')
