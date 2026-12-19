"""由同一候选的归档 mmCIF 和 UniProt 原件提取实验位点，不选择搜索盒或审批。"""

from collections import defaultdict
import math
import re

from contracts import fingerprint, require
from .reference_candidates import ADDITIVES

POLICY = "A06.site_evidence.1"
CONTACT_A = 5.0
DIFFERENCES = ("mutation", "conflict", "deletion", "insertion", "non_std_monomer")


def _rows(block, name):
    """统一字典字段大小写，保留缺失值，链和残基标识的大小写保持原样。"""
    data = block.get_mmcif_category("_" + name + ".")
    keys = [k.lower() for k in data]
    return [dict(zip(keys, values)) for values in zip(*data.values())]


def _one(items, message):
    """精确取一个，歧义不能按顺序取首个。"""
    require(len(items) == 1, message)
    return items[0]


def _mapping(block, chain, candidate, spec, record):
    """用作者链定位实体，用 label_seq_id 对齐规范序列，拒绝混合亚型和不等长片段。"""
    acc = spec["uniprot"]
    require(record.get("primaryAccession") == acc and record["organism"]["taxonId"] == 9606
            and "-" not in acc, "缺少一致的人源 UniProt 规范序列或亚型待核")
    identity = _one([i for i in candidate["identity"] if i["auth_chain"] == chain],
                    "作者链没有唯一的官方身份")
    require(identity["identity_check"] == "matched" and identity["uniprot"] == acc
            and identity["pdb_id"] == spec["pdb_id"], "候选与受体结构身份不符")
    diffs = identity["sequence_differences"]
    require(all(diffs.get("rcsb_" + k + "_count") == 0 for k in DIFFERENCES)
            and not identity.get("nonstandard_residues"), "官方序列差异记录缺失或存在差异")
    eid = str(identity["entity_id"])
    taxa = {row.get(key) for category, key in (
        ("entity_src_gen", "pdbx_gene_src_ncbi_taxonomy_id"),
        ("entity_src_nat", "pdbx_ncbi_taxonomy_id"),
        ("pdbx_entity_src_syn", "ncbi_taxonomy_id"),
    ) for row in _rows(block, category) if row["entity_id"] == eid}
    require(taxa == {"9606"}, "实验实体未唯一核实为人源蛋白")
    entity = _one([r for r in _rows(block, "entity") if r["id"] == eid], "蛋白实体缺失")
    require(entity["type"] == "polymer" and not entity.get("pdbx_mutation"), "蛋白实体含突变或类型不符")
    ref = _one([r for r in _rows(block, "struct_ref") if r["entity_id"] == eid],
               "目标实体参考序列不唯一")
    require(ref["db_name"] == "UNP" and ref["pdbx_db_accession"] == acc
            and not ref.get("pdbx_db_isoform"), "UniProt 或亚型冲突")
    seq = record["sequence"]["value"]
    index = {}
    for r in _rows(block, "struct_ref_seq"):
        if r["pdbx_strand_id"] != chain:
            continue
        require(r["ref_id"] == ref["id"] and r["pdbx_db_accession"] == acc,
                "所选链映射含其他实体或序列")
        start, end, first, last = [int(r[k]) for k in (
            "seq_align_beg", "seq_align_end", "db_align_beg", "db_align_end")]
        require(1 <= first <= last <= len(seq) and start >= 1 and end-start == last-first,
                "结构序列与 UniProt 片段不能无缺口对齐")
        for label in range(start, end+1):
            require(label not in index, "结构序列映射重复")
            index[label] = first + label-start
    require(index and len(set(index.values())) == len(index), "规范序列映射缺失或不唯一")
    for d in _rows(block, "struct_ref_seq_dif"):
        if d.get("pdbx_pdb_strand_id") == chain:
            require(str(d.get("details")).lower() in {
                "expression tag", "cloning artifact", "initiating methionine"
            } and not d.get("pdbx_seq_db_seq_num") and int(d["seq_num"]) not in index,
                    "结构原件声明序列差异或突变")
    return index, identity, entity.get("pdbx_description") or ""


def _context(block, spec, record, candidate, quality):
    """核实验来源并建立链与标准位置的双向索引，坐标编号可含插入码。"""
    import gemmi

    require(spec["source_type"] == "experimental" and block.find_value("_entry.id") == spec["pdb_id"],
            "结构编号或实验来源不符")
    require(all(candidate["spec"].get(k) == spec[k] for k in ("pdb_id", "chains", "uniprot")),
            "候选链、结构或蛋白身份不一致")
    structure = gemmi.make_structure_from_block(block)
    require(len(structure) == 1, "实验模型不唯一")
    # Gemmi 会为缺列填写默认占有率和温度因子，必须核实原件字段。
    raw = block.get_mmcif_category("_atom_site.")
    fields = ("occupancy", "B_iso_or_equiv", "Cartn_x", "Cartn_y", "Cartn_z")
    require(all(raw.get(k) and all(v and math.isfinite(float(v)) for v in raw[k]) for k in fields),
            "原件缺少实测坐标、占有率或温度因子")
    method = _one(_rows(block, "exptl"), "实验方法不唯一")["method"]
    quality.update(method=method, title=gemmi.cif.as_string(block.find_value("_struct.title") or ""))
    require(method == "X-RAY DIFFRACTION", "此实验方法的局部质量需人工核查")
    resolution = float(_one(_rows(block, "refine"), "缺少唯一分辨率")["ls_d_res_high"])
    require(math.isfinite(resolution) and resolution > 0, "实验分辨率无效")
    quality.update(resolution_A=resolution, mapping="atom_site.label_seq_id -> struct_ref_seq", chains={})
    protein, other, mapped = {}, [], {}
    for chain in spec["chains"]:
        index, identity, name = _mapping(block, chain, candidate, spec, record)
        quality["chains"][chain] = dict(taxon_id=9606, entity_id=identity["entity_id"],
                                        protein_name=name, isoform="canonical")
        for c in structure[0]:
            if c.name != chain:
                continue
            for res in c:
                if res.entity_type != gemmi.EntityType.Polymer:
                    continue
                pos = index.get(res.label_seq)
                key = (chain, str(res.seqid))
                require(res.entity_id == str(identity["entity_id"]) and res.subchain in identity["label_chains"]
                        and pos and key not in protein and (chain, pos) not in mapped,
                        "坐标残基未能唯一映射至所选实体及规范位置")
                aa = gemmi.find_tabulated_residue(res.name).one_letter_code
                require(aa.isupper() and aa == record["sequence"]["value"][pos-1], "实测残基与规范序列不符")
                mapped[chain, pos] = key
                protein[key] = (res, pos)
    require(protein, "未找到目标链坐标")
    for c in structure[0]:
        for res in c:
            if not res.is_water() and (c.name not in spec["chains"] or res.entity_type != gemmi.EntityType.Polymer):
                other.append((c.name, res))
    return protein, other, mapped


def _heavy(res):
    """保留所有实测重原子，局部存在替代构象时另行阻断。"""
    return [a for a in res if not a.element.is_hydrogen]


def _distance(left, right):
    """取原始坐标重原子的最小距离，先比较再显示舍入。"""
    return min((a.pos.dist(b.pos) for a in left for b in right), default=math.inf)


def _center(points):
    """中心只用于空间比较，搜索盒仍由既有流程计算。"""
    return [sum(axis)/len(axis) for axis in zip(*points)] or None


def _row(spec, quality, kind, identity, pmids=(), dois=()):
    """由来源身份生成稳定编号，实验论文编号和可点击来源分列保存。"""
    acc, pdb = spec["uniprot"], spec["pdb_id"]
    pmids = sorted({p for p in pmids if p and re.fullmatch(r"[1-9][0-9]*", p)})
    dois = sorted({d for d in dois if d and re.fullmatch(r"10\.\d{4,9}/\S+", d)})
    sources = ["https://www.rcsb.org/structure/" + pdb, "https://www.uniprot.org/uniprotkb/" + acc]
    sources.extend("https://pubmed.ncbi.nlm.nih.gov/" + p + "/" for p in pmids)
    sources.extend("https://doi.org/" + d for d in dois)
    names = {v["protein_name"] for v in quality.get("chains", {}).values()}
    key = [POLICY, pdb, acc, sorted(spec["chains"]), kind, identity]
    return dict(site_id=fingerprint(key), policy=POLICY, kind=kind, grade="C", eligible=False,
                review_required=True, reason_zh="", pdb_id=pdb, uniprot=acc, sources=sources,
                pmids=pmids, dois=dois, quality=dict(quality), protein_name="/".join(sorted(names)),
                ligand=None, ligand_name="", center=None, residues=[], critical_positions=[])


def _local(block, row, keys, protein, other, ligand=None):
    """逐残基核重原子、占有率、缺口、异常和组装。最终搜索盒的环境独立复核。"""
    q = row["quality"]
    keys = sorted(keys)
    group = [(key, protein[key][0]) for key in keys]
    selected = {res.subchain for _, res in group}
    if ligand:
        chain, res = ligand
        group.append(((chain, str(res.seqid)), res))
        selected.add(res.subchain)
    local = {k for k, _ in group}
    errors = []
    expected = defaultdict(set)
    for atom in _rows(block, "chem_comp_atom"):
        if atom["type_symbol"] not in ("H", "D"):
            expected[atom["comp_id"]].add(atom["atom_id"])
    for key, res in group:
        atoms = _heavy(res)
        names = {a.name for a in atoms}
        is_ligand = ligand and res is ligand[1]
        target = expected[res.name]
        if not is_ligand:
            target = target - {"OXT"}
        if (not target or not target <= names or len(names) != len(atoms)
                or names-target-({"OXT"} if not is_ligand else set())):
            errors.append(f"{key[0]}:{key[1]} 重原子缺失、重复或字典不完整")
        if not is_ligand:
            ca = next((a for a in atoms if a.name == "CA"), None)
            if ca is None:
                errors.append("缺少 Cα 坐标")
                continue
            row["residues"].append(dict(chain=key[0], sequence=key[1], name=res.name,
                                        position=protein[key][1], label_seq_id=res.label_seq,
                                        xyz=list(ca.pos)))
    atoms = [a for _, res in group for a in _heavy(res)]
    require(atoms and all(math.isfinite(v) for a in atoms for v in (*a.pos, a.occ, a.b_iso)),
            "局部坐标、占有率或温度因子无效")
    q.update(min_occupancy=min(a.occ for a in atoms), max_occupancy=max(a.occ for a in atoms),
             b_iso_range=[min(a.b_iso for a in atoms), max(a.b_iso for a in atoms)],
             altloc=any(a.has_altloc() for a in atoms), density_reviewed=False)
    if q["altloc"] or any(a.occ != 1 or a.b_iso <= 0 for a in atoms):
        errors.append("局部有替代构象、占有率异常或温度因子待核")
    q["missing_atoms"] = [r for r in _rows(block, "pdbx_unobs_or_zero_occ_atoms")
                          if (r["auth_asym_id"], r["auth_seq_id"] + (r.get("pdb_ins_code") or "")) in local]
    labels = {(k[0], res.label_seq) for k, res in group if res.label_seq}
    q["adjacent_gaps"] = [r for r in _rows(block, "pdbx_unobs_or_zero_occ_residues")
                          if any(c == r["auth_asym_id"] and (not r.get("label_seq_id")
                                 or abs(i-int(r["label_seq_id"])) <= 1) for c, i in labels)]
    if q["missing_atoms"] or q["adjacent_gaps"]:
        errors.append("局部有未解析原子或相邻缺残")
    q["outliers"] = [r for category in block.get_mmcif_category_names()
                     if category.startswith("_pdbx_validate_")
                     for r in _rows(block, category[1:-1]) if any(
                         (r.get("auth_asym_id"+s), str(r.get("auth_seq_id"+s)) +
                          (r.get("pdb_ins_code"+s) or "")) in local for s in ("", "_1", "_2"))]
    if q["outliers"]:
        errors.append("局部有结构验证异常")
    assemblies = {r["id"]: r.get("oligomeric_count") for r in _rows(block, "pdbx_struct_assembly")}
    q["assemblies"] = [r for r in _rows(block, "pdbx_struct_assembly_gen")
                       if selected & set(r["asym_id_list"].split(","))]
    if not q["assemblies"] or not all(
            selected <= set(r["asym_id_list"].split(",")) and r["oper_expression"] == "1"
            and assemblies.get(r["assembly_id"]) == "1" for r in q["assemblies"]):
        errors.append("需核对生物组装、对称操作或必要伙伴")
    q["environment"] = []
    basis = _heavy(ligand[1]) if ligand else atoms
    for chain, res in other:
        if ligand and res is ligand[1]:
            continue
        dist = _distance(_heavy(res), basis)
        if dist <= CONTACT_A:
            q["environment"].append(dict(name=res.name, chain=chain, sequence=str(res.seqid),
                                         distance_A=round(dist, 4)))
    if q["environment"]:
        errors.append("邻近金属、辅因子或伙伴组分的必要性待核")
    return errors

def _direct(block, spec, quality, protein, other):
    """作者指定研究对象、原始论文和实测接触各自核对。软件生成的 SITE 不证明生物学角色。"""
    articles = [r for r in _rows(block, "citation") if r["id"] == "primary"]
    names = {r["entity_id"]: r for r in _rows(block, "pdbx_entity_nonpoly")}
    for chain, res in other:
        code, num = res.name, str(res.seqid)
        info = names.get(res.entity_id)
        if not info or info["comp_id"] != code:
            continue
        atoms = _heavy(res)
        contacts = {k: dist for k, (rr, _) in protein.items()
                    if (dist := _distance(atoms, _heavy(rr))) <= CONTACT_A}
        if not contacts:
            continue
        row = _row(spec, quality, "experimental_structure", [chain, code, num, res.subchain],
                   [a.get("pdbx_database_id_pubmed") for a in articles],
                   [a.get("pdbx_database_id_doi") for a in articles])
        name = info.get("name") or ""
        row["ligand_name"] = name
        row["ligand"] = dict(code=code, chain=chain, sequence=num, name=name,
                             label_asym_id=res.subchain,
                             atoms=[dict(name=a.name, xyz=list(a.pos)) for a in atoms])
        row["center"] = _center([a.pos for a in atoms])
        row["sources"].append("https://www.rcsb.org/ligand/" + code)
        row["sources"].append("https://www.rcsb.org/ligand-validation/" + spec["pdb_id"] + "/" + code)
        row["quality"].update(contact_A=CONTACT_A, citation=articles)
        if (code in ADDITIVES or re.search(r"polyethylene|glycerol|buffer|ethylene glycol", name, re.I)
                or not any(a.element.name == "C" for a in atoms)):
            row.update(reason_zh="添加剂、糖组分或无机组分不作为小分子实验参考", review_required=False)
            yield row
            continue
        roles = [r for r in _rows(block, "pdbx_entity_instance_feature")
                 if r.get("comp_id") == code and r.get("asym_id") in (None, False, res.subchain)
                 and r.get("auth_asym_id") in (None, False, chain)
                 and r.get("auth_seq_num") in (None, False, str(res.seqid.num))]
        row["quality"]["ligand_roles"] = roles
        errors = []
        if not name or {r.get("feature_type") for r in roles} != {"SUBJECT OF INVESTIGATION"}:
            errors.append("作者未明确指定该实例为研究配体或角色冲突")
        if any(r.get("has_ligand_of_interest") == "N" for r in _rows(block, "pdbx_entry_details")):
            errors.append("条目声明未指定研究配体")
        if sum(r.name == code for _, r in other) > 1 and not any(
                r.get("asym_id") == res.subchain or
                (r.get("auth_asym_id") == chain and r.get("auth_seq_num") == num) for r in roles):
            errors.append("同一配体有多个实例，作者未明确具体链和编号")
        if len(articles) != 1 or not (row["pmids"] or row["dois"]):
            errors.append("缺少唯一原始结构论文的 PMID 或 DOI")
        if any(r.get("conn_type_id", "").startswith(("covale", "metalc", "modres", "disulf"))
               and any(r.get(p+"_label_asym_id") == res.subchain or
                       (r.get(p+"_label_comp_id") == code and r.get(p+"_auth_asym_id") == chain)
                       for p in ("ptnr1", "ptnr2")) for r in _rows(block, "struct_conn")):
            errors.append("配体有共价或金属连接")
        if len(contacts) < 2:
            errors.append("仅一个接触残基，不能确定结合区域")
        errors.extend(_local(block, row, contacts, protein, other, (chain, res)))
        for r in row["residues"]:
            r["distance_A"] = round(contacts[r["chain"], r["sequence"]], 4)
        if errors:
            row.update(reason_zh="。".join(errors))
        else:
            row.update(grade="A", eligible=True, review_required=False,
                       reason_zh="原始结构论文、作者指定配体及目标链实测接触一致")
        yield row


def _annotations(record):
    """保留同一配体及实例的逐点证据，实验代码必须直接挂在该条注释并有可追溯论文。"""
    papers = {}
    for ref in record.get("references", []):
        citation = ref.get("citation", {})
        if citation.get("citationType") != "journal article" or not citation.get("title"):
            continue
        for link in citation.get("citationCrossReferences", []):
            if link["database"] == "PubMed" and link["id"] == citation.get("id"):
                papers[link["id"]] = citation
    groups = defaultdict(list)
    for feature in record.get("features", []):
        kind = feature.get("type")
        if kind not in ("Binding site", "Active site"):
            continue
        loc = feature.get("location", {})
        start = loc.get("start", {})
        pos = start.get("value")
        exact = (start == loc.get("end") and start.get("modifier") == "EXACT"
                 and not loc.get("sequence") and type(pos) is int and pos > 0)
        ligand = feature.get("ligand", {})
        key = (kind, ligand.get("name", ""), ligand.get("id", ""), ligand.get("label", ""),
               feature.get("description", ""))
        ids = {e["id"] for e in feature.get("evidences", [])
               if e.get("source") == "PubMed" and e.get("evidenceCode") == "ECO:0000269"
               and e.get("id") in papers and re.fullmatch(r"[1-9][0-9]*", e["id"])}
        groups[key, bool(exact and ids)].append((pos if exact else None, ids, feature))
    for (key, supported), group in sorted(groups.items()):
        pmids = set.intersection(*(item[1] for item in group))
        yield key, supported, group, {i: papers[i] for i in sorted(pmids)}


def _regions(keys, protein):
    """在既有 5 Å 范围内找相连残基，分开的区域独立保留，不能合并成一个盒。"""
    pending = set(keys)
    while pending:
        stack = [min(pending)]
        pending.remove(stack[0])
        component = []
        while stack:
            head = stack.pop()
            component.append(head)
            left = _heavy(protein[head][0])
            for k in sorted(pending):
                if _distance(left, _heavy(protein[k][0])) <= CONTACT_A:
                    pending.remove(k)
                    stack.append(k)
        yield sorted(component)


def _indirect(block, spec, quality, record, protein, other, mapped):
    """B 独立取自 UniProt。证据单一或空间范围不清时保留实验级别，禁止自动送入对接。"""
    for key, supported, group, papers in _annotations(record):
        kind, name, identifier, label, description = key
        positions = sorted({p for p, _, _ in group if p is not None})
        for chain in sorted(spec["chains"]):
            row = _row(spec, quality, "uniprot_feature", [chain, key, positions, supported], papers,
                       [d["id"] for paper in papers.values() for d in paper["citationCrossReferences"]
                        if d["database"] == "DOI"])
            row["quality"].update(features=[item[2] for item in group], feature_type=kind,
                                  articles={i: p["title"] for i, p in papers.items()})
            row.update(ligand_name=name, critical_positions=positions)
            if not supported or record.get("entryType") != "UniProtKB reviewed (Swiss-Prot)":
                row.update(reason_zh="缺少规范序列精确单点、审校记录或实验 ECO:0000269 与原始论文",
                           review_required=False)
                yield row
                continue
            if not all((chain, pos) in mapped for pos in positions):
                row["reason_zh"] = "实验注释不能全部定位到该结构"
                yield row
                continue
            keys = [mapped[chain, p] for p in positions]
            errors = []
            if not papers:
                errors.append("位点注释没有共同的原始实验论文")
            if len(keys) < 2:
                errors.append("单点实验注释不足以界定结合区域")
            if kind == "Binding site" and (not name or not identifier):
                errors.append("未能唯一识别绑定的配体")
            if kind == "Active site" and not (name or description):
                errors.append("未指明催化角色")
            if re.search(r"[A-Z][a-z]?\(\d*[+-]\)|\b(?:ion|metal|water)\b", name, re.I):
                errors.append("金属或无机位点不能直接指定为小分子结合区域")
            regions = list(_regions(keys, protein))
            if len(regions) > 1:
                errors.append("多处实验证据未形成一个相连的空间区域")
            for region in regions:
                positions = sorted(protein[k][1] for k in region)
                item = dict(row, site_id=fingerprint([row["site_id"], positions]),
                            quality=dict(row["quality"]), critical_positions=positions, residues=[])
                item["quality"]["features"] = [f for p, _, f in group if p in positions]
                issues = errors + _local(block, item, region, protein, other)
                item["center"] = _center([r["xyz"] for r in item["residues"]])
                if papers and len(item["residues"]) == len(region):
                    item["grade"] = "B"
                if issues:
                    item["reason_zh"] = "。".join(issues)
                else:
                    item.update(eligible=True, review_required=False,
                                reason_zh="同一论文支持的多处实验单点注释已定位到同一区域")
                yield item


def extract(cif: str, spec: dict, record: dict, candidate: dict) -> list[dict]:
    """读取已由上游验签的原件。缺失和矛盾保留供核查，不从预测或失败的共晶推导 B。"""
    import gemmi

    quality = {}
    rows = []
    try:
        block = gemmi.cif.read_string(cif).sole_block()
        protein, other, mapped = _context(block, spec, record, candidate, quality)
        rows.extend(_direct(block, spec, quality, protein, other))
        rows.extend(_indirect(block, spec, quality, record, protein, other, mapped))
        # 只将可靠注释中确实落在该实验区域的关键位置用于覆盖判定。
        functional={p for item in rows if item['eligible'] and item['grade']=='B'
                    for p in item['critical_positions']}
        for item in rows:
            if item['grade']=='A':
                item['critical_positions']=sorted(functional & {r['position'] for r in item['residues']})
        require(len({r["site_id"] for r in rows}) == len(rows), "同一实验位点存在重复记录")
    except (ValueError, TypeError, KeyError, IndexError, RuntimeError, AttributeError) as exc:
        failure = _row(spec, quality, "source_review", [])
        failure["reason_zh"] = "实验位点来源或映射需复核。" + str(exc)
        return [failure]
    return rows
