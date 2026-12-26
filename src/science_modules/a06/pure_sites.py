"""只对没有可定位实验位点的受体补充独立预测。实验冲突、重对接失败不能借此放行。"""
from contracts import require, fingerprint
from storage import verified_file, read_json, file_record
from . import layered, site_evidence, site_transfer, site_screen
from .two_pass import confidence


def eligible(proofs):
    return not any(s['grade'] in ('A','B') or s.get('review_required') or s.get('kind')=='source_review'
                   for p in proofs for s in p['sites'])


def verified_accession(home,conn):
    """没有实验结构时仍须从本批 HGNC 原件唯一还原人源身份。"""
    from urllib.parse import quote
    target=conn['receptors'][0]
    url='https://rest.genenames.org/fetch/hgnc_id/'+quote(target['target_id'],safe='')
    values=set()
    for ref in conn['files']:
        if ref['role']!='automatic_source_request':
            continue
        req=read_json(verified_file(home,ref))
        if req.get('url')!=url or req.get('state')!='success':
            continue
        require(req['file'] in conn['files'],'HGNC 原件未绑定')
        hits=read_json(verified_file(home,req['file']))['response']['docs']
        require(len(hits)==1 and hits[0]['hgnc_id']==target['target_id'] and
                hits[0]['status']=='Approved' and hits[0].get('symbol')==target['symbol']
                and len(hits[0].get('uniprot_ids',[]))==1,'HGNC 或 UniProt 身份不唯一')
        values.add(hits[0]['uniprot_ids'][0])
    require(len(values)==1 and (target.get('uniprot') or next(iter(values))) in values,'未核实唯一蛋白')
    return next(iter(values))


def model_data(home, origin, target):
    ref=next(f for f in origin['files'] if f['path'].endswith('/uniprot.json'))
    record=read_json(verified_file(home,ref))
    require(record['primaryAccession']==target['uniprot'] and record['organism']['taxonId']==9606
            and any(g.get('geneName',{}).get('value')==target['symbol'] for g in record.get('genes',[])),
            '模型蛋白或基因不匹配')
    cif,mapped,*_=site_transfer.verified_model(home,origin,record)
    return cif,mapped,record


def prediction(home,target,spec,cif,mapped,record,proof,rank,raw,config,mode,origin=None,metrics=None):
    import gemmi
    from docking_top10_execute import _protein_pdb
    from docking_p2rank import _residue_keys
    from .plan_quality_engine_v2 import inside_box
    block=gemmi.cif.read_string(cif).sole_block()
    converted=verified_file(home,proof['converted'])
    require(converted.read_text('ascii')==gemmi.make_structure_from_block(block).make_pdb_string(),'结构转换不符')
    protein=_protein_pdb(converted,set(spec['chains']),spec.get('altloc'))
    require(raw and verified_file(home,proof['prediction']['input_pdb']).read_text('ascii')==protein,
            '两次预测不一致或输入不符')
    keys=_residue_keys(raw['residue_ids'])
    require(keys<=mapped.keys() and len(keys)>=2,'预测口袋残基映射不足')
    positions=sorted({mapped[k][1] for k in keys})
    site=dict(grade='C',kind='prediction',residues=[],center=None,critical_positions=[])
    row=site_screen.blank(target,spec,site)
    row.update(pure=True,rank=rank,probability=float(raw['probability']),strategy='predicted',
               structure_source='AlphaFold（纯预测）' if origin else row['structure_source'],
               physical_site=fingerprint([spec['uniprot'],spec['chains'],positions]),issue='')
    conf=None
    if origin:
        blockers=[f for f in record.get('features',[]) if f.get('type') in ('Binding site','Active site')
                  and any(f.get('location',{}).get('start',{}).get('value',0)<=p<=
                          f.get('location',{}).get('end',{}).get('value',0) for p in positions)]
        require(not blockers and not any(x.get('commentType')=='COFACTOR' for x in record.get('comments',[])),
                '模型功能位点或必要辅因子待核，不能按纯预测纳入')
        conf=confidence(dict(origin['confidence'],pocket_indices=[p-spec['sequence_start'] for p in positions]))
        row.update(mean_plddt=conf['mean_plddt'],min_plddt=conf['min_plddt'],max_pae=conf['max_bidirectional_pae_A'])
    else:
        other=[(c.name,r) for c in gemmi.make_structure_from_block(block)[0] for r in c
               if not r.is_water() and (r.entity_type!=gemmi.EntityType.Polymer or (c.name,str(r.seqid)) not in mapped)]
        errors=site_evidence._local(block,dict(quality={},residues=[]),keys,mapped,other)
        require(not errors,'；'.join(errors))
    if metrics is not None and conf is not None:
        metrics.update(mean_plddt=row['mean_plddt'],min_plddt=row['min_plddt'],max_pae=row['max_pae'])
    row['structure_grade']=layered.tier(row['probability'],conf,mode)
    local=site_screen.region(row,site,spec,protein,converted,cif,raw,mapped,config['box_padding'])
    row['spatial']=inside_box(row['box']['p2rank_reported_center'],row['box'])
    require(row['spatial'],'预测中心与口袋不符')
    row['geometry']=layered.geometry(site,row,local,cif,mapped)
    # 固定同结构上与当前残基集合分离的其他预测位置，供评分后识别位点偏移。
    from docking_p2rank import structure_method_from_cif
    method=structure_method_from_cif(block,spec['source_type'])
    others=[]
    for other_rank,other in site_screen.predictions(home,proof['prediction'],method):
        if not other or other_rank==rank:
            continue
        alternate=_residue_keys(other['residue_ids'])
        if alternate & keys or not alternate<=mapped.keys() or len(alternate)<2:
            continue
        sets=[[list(atom.pos) for atom in site_evidence._heavy(mapped[k][0])] for k in sorted(alternate)]
        axes=list(zip(*(point for res in sets for point in res)))
        if len(axes)==3:
            others.append(dict(low=list(map(min,axes)),high=list(map(max,axes)),atoms=sets))
    row['geometry']['others']=others
    row['sources']=['https://alphafold.ebi.ac.uk/entry/'+spec['uniprot'] if origin else
                    'https://www.rcsb.org/structure/'+spec['pdb_id']]
    return row,protein


def extend(home,folder,tools,config,conn,rows,proofs,mode,progress):
    import gemmi
    from docking_top10_execute import _write_text,_protein_pdb
    from docking_p2rank import predict_files,structure_method_from_cif
    from .coverage_sources import alphafold
    from .pocket_selection import annotation
    from .receptor_cli_paths import prepare
    target=conn['receptors'][0]
    if not eligible(proofs):
        return
    if not target.get('uniprot'):
        try:
            target=dict(target,uniprot=verified_accession(home,conn))
        except (ValueError,KeyError,TypeError):
            return
    def run(path,spec,cif,mapped,record,proof,i,origin=None):
        path.mkdir(parents=True,exist_ok=True)
        block=gemmi.cif.read_string(cif).sole_block()
        method=structure_method_from_cif(block,spec['source_type'])
        converted=_write_text(path/'converted.pdb',gemmi.make_structure_from_block(block).make_pdb_string(),'ascii')
        protein=_protein_pdb(converted,set(spec['chains']),spec.get('altloc'))
        pdb=_write_text(path/'protein.pdb',protein,'ascii')
        proof['converted']=file_record(home,converted,'site_conversion')
        proof['prediction']=predict_files(tools/'environments/p2rank_2.5',pdb,path/'prediction',home,method)
        for rank,raw in site_screen.predictions(home,proof['prediction'],method):
            metrics={}
            try:
                row,protein=prediction(home,target,spec,cif,mapped,record,proof,rank,raw,config,mode,origin,metrics)
                dest=path/str(rank)
                dest.mkdir()
                row['receptor']=file_record(home,prepare(tools,protein,row['box'],target['symbol'],dest),'receptor')
            except (ValueError,KeyError,RuntimeError,OSError,TypeError,IndexError) as exc:
                row=site_screen.blank(target,spec,{},str(exc))
                row.update(**metrics,pure=True,grade='C',rank=rank,probability=float(raw['probability']) if raw else None,
                           structure_source='AlphaFold（纯预测）' if origin else row['structure_source'])
            row.update(id=fingerprint([mode,target['target_id'],i,rank]),candidate_index=i)
            rows.append(row)
    def failed(exc):
        row=site_screen.blank(target,{}, {},'预测路线未通过。'+str(exc))
        rows.append(dict(row,id=fingerprint([target['target_id'],len(rows),str(exc)])))
    progress('补查独立预测口袋 '+target['symbol'])
    for i,candidate in enumerate(target.get('candidates',[])):
        try:
            spec=candidate['spec']
            record,_=annotation(home,conn['files'],spec['uniprot'])
            cif=verified_file(home,candidate['cif']).read_text('utf8')
            mapped=site_evidence._context(gemmi.cif.read_string(cif).sole_block(),spec,record,candidate,{})[0]
            run(folder/('p'+str(i)),spec,cif,mapped,record,proofs[i].setdefault('pure',{}),i)
        except (ValueError,KeyError,RuntimeError,OSError,IndexError,TypeError) as exc:
            failed(exc)
    if any(r.get('pure') and r.get('quality_ok') for r in rows):
        return
    try:
        archive=conn.get('model_archive')
        if archive:
            require(archive in conn['files'], '模型未绑定到本批来源')
            origin=read_json(verified_file(home,archive))
            require(all(f in conn['files'] for f in origin['files']), '模型原件未完整归档')
        else:
            origin=alphafold(home,target,folder/'model')
            archive=file_record(home,folder/'model/inspection.json','site_model')
        cif,mapped,record=model_data(home,origin,target)
        proof=dict(archive=archive,sites=[])
        proofs.append(proof)
        run(folder/'predict',origin['spec'],cif,mapped,record,proof,-1,origin)
    except (ValueError,KeyError,RuntimeError,OSError,IndexError,TypeError,StopIteration) as exc:
        failed(exc)


def replay(home,entry,row,config,mode):
    import gemmi
    from docking_p2rank import structure_method_from_cif
    from .pocket_selection import annotation
    conn=entry['connection']
    target=conn['receptors'][0]
    i=row['candidate_index']
    proof=entry['proofs'][i]
    require(eligible(entry['proofs']),'不能绕过实验位点核查')
    origin=None
    if i==-1:
        if not target.get('uniprot'):
            target=dict(target,uniprot=verified_accession(home,conn))
        origin=read_json(verified_file(home,proof['archive']))
        spec=origin['spec']
        cif,mapped,record=model_data(home,origin,target)
        candidate=dict(spec=spec,cif=origin['file'])
    else:
        candidate=target['candidates'][i]
        spec=candidate['spec']
        record,_=annotation(home,conn['files'],spec['uniprot'])
        cif=verified_file(home,candidate['cif']).read_text('utf8')
        mapped=site_evidence._context(gemmi.cif.read_string(cif).sole_block(),spec,record,candidate,{})[0]
        require(site_evidence.extract(cif,spec,record,candidate)==proof['sites'],'实验依据已变化')
        proof=proof['pure']
    method=structure_method_from_cif(gemmi.cif.read_string(cif).sole_block(),spec['source_type'])
    raw=dict(site_screen.predictions(home,proof['prediction'],method))[row['rank']]
    check,_=prediction(home,target,spec,cif,mapped,record,proof,row['rank'],raw,config,mode,origin)
    require(all(row[k]==v for k,v in check.items()),'独立口袋复验不符')
    verified_file(home,row['receptor'])
    return candidate
