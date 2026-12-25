"""已有单链实验结构上验证的 B 级功能位点，按规范序列向同一蛋白模型转移。"""
from contracts import require
from storage import verified_file,read_json
from . import site_evidence as evidence


def mapped_site(home,origin,site,record):
    """只允许明确的功能位点。拒绝把未通过重对接或缺少伙伴的复合物降级转移。"""
    require(site['eligible'] and site['grade']=='B' and site['critical_positions']
            and not site['ligand'],'仅转移独立实验功能位点')
    cif,mapped,residues,start,end,accession=verified_model(home,origin,record)
    return transfer(cif,mapped,residues,start,end,accession,site)


def verified_model(home,origin,record):
    import gemmi
    from math import isfinite
    spec=origin['spec']
    accession=record['primaryAccession']
    require(accession==spec['uniprot'] and record['organism']['taxonId']==9606,
            '预测结构与实验依据的蛋白不一致')
    for f in origin['files']:
        verified_file(home,f)
    cif=verified_file(home,origin['file']).read_text('utf8')
    block=gemmi.cif.read_string(cif).sole_block()
    structure=gemmi.make_structure_from_block(block)
    require(len(structure)==1 and len(structure[0])==1,'模型链不唯一')
    chain=structure[0][0]
    residues=[r for r in chain if r.entity_type==gemmi.EntityType.Polymer]
    start,end=spec['sequence_start'],spec['sequence_end']
    seq=''.join(gemmi.find_tabulated_residue(r.name).one_letter_code for r in residues)
    require(spec['chains']==[chain.name] and start>=1 and seq==record['sequence']['value'][start-1:end]
            and len(seq)==end-start+1 and len(chain)==len(seq),'模型序列或链与实验依据不一致')
    mapped={(chain.name,str(r.seqid)):(r,i) for i,r in enumerate(residues,start)}
    require(len(mapped)==len(seq),'模型残基编号重复')
    ca=[]
    for res in residues:
        atoms=[a for a in res if a.name=='CA']
        require(len(atoms)==1,'模型坐标缺失或不唯一')
        ca.append(atoms[0].b_iso)
    pae=next(f for f in origin['files'] if f['path'].endswith('/pae.json'))
    require(origin['confidence']==dict(plddt=ca,pae=read_json(verified_file(home,pae))[0]['predicted_aligned_error']),
            '模型置信度与原件不同')
    return cif,mapped,residues,start,end,accession


def transfer(cif,mapped,residues,start,end,accession,site):
    from math import isfinite
    require(accession==site['uniprot'],'转移位点蛋白身份不一致')
    residues_out=[]
    keys=[]
    for old in site['residues']:
        pos=old['position']
        require(start<=pos<=end,'实验残基超出模型范围')
        res=residues[pos-start]
        key=(chain.name,str(res.seqid))
        keys.append(key)
        atoms=evidence._heavy(res)
        require(res.name==old['name'] and atoms and all(not a.has_altloc() and
                all(isfinite(x) for x in a.pos) for a in atoms),'模型局部残基不一致')
        residues_out.append(dict(chain=chain.name,position=pos,name=res.name,
            sequence=key[1],xyz=list(next(a.pos for a in atoms if a.name=='CA'))))
    require(len(list(evidence._regions(keys,mapped)))==1,'实验定位在模型上不连续，需复核')
    moved=dict(site,residues=residues_out,center=evidence._center([r['xyz'] for r in residues_out]),
               sources=site['sources']+['https://alphafold.ebi.ac.uk/entry/'+accession])
    return cif,mapped,moved
