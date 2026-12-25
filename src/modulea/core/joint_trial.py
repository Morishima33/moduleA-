"""从已核验的补充交集独立试跑，不写正式研究、批次或复核记录。"""
import json
from contracts import require, fingerprint, safe_id
from storage import file_record, read_json, verified_file, write_json, new_id

VERSION = 'ModuleA.joint_trial.1'
KIND = 'joint_trial'
# 已有共晶和预测口袋方案仅用于精确编号的来源优先级，仍重新核验结构和质控。
PREFERENCES = {'HGNC:11998': {'preferred': ['2OCJ_1:B', '9FZB_1']},
               'HGNC:11283': {'preferred': ['7NG7_1'], 'kinase_reference': True}}


def inputs(settings, sid, tid, *, full=False):
    from .independent_a05 import get_result
    from .kernel import Kernel
    from .supplemental_targets import enrichment_receipt
    from science_modules.analysis_protocol import checked_plan, compile_plan
    safe_id(sid, 'study')
    safe_id(tid, 'task')
    _, result = get_result(settings, sid, tid)
    src = result['input']
    require(src['mode'] == 'supplement' and src['issue_count'] == 0, '请选择已完成的补充交集富集结果')
    row = enrichment_receipt(settings, sid, src['revision_id'], src['preview_hash'] if full else None)
    require(fingerprint(row) == src['preview_hash'] and len(row['intersection']) == src['mapped_count'],
            '富集与补充交集不一致，请重新核对 A03')
    w = Kernel(settings).workflow()
    m = w.load(sid)
    record = w._analysis_plan_records(m)[-1]
    require(not m.get('trashed') and record['expected_a00'] == m['current']['A00']
            and all(m['current'].get(k)==v for k,v in row['runs'].items()), '研究已变更，请刷新')
    p = checked_plan(record['plan'])
    plan = compile_plan(dict(schema_version=p['schema_version'], mode=p['mode'],
                            parameters={**p['parameters'], 'a06.component_count': 2, 'a06.receptor_count': 2}))
    key = fingerprint([VERSION, sid, tid, src['preview_hash'], record['plan_id'], plan, PREFERENCES])
    root = settings.runtime_dir / 'joint_trials' / key
    if not root.exists():
        key = fingerprint([key, 'A06.pocket_selection.1'])
        root = root.parent / key
    return root, w, m, row, plan, result


def compounds(w, m, row, plan):
    from science_modules.plan_compounds import select
    from science_modules.a06.source_context import from_formula
    from intersection_flow import build
    aid = row['runs']['A01']
    f = w.result(m, aid)
    one = f['tables']
    # 只计算成分与交集的真实关系，补充药物靶点不能制造方剂成分边。
    data = dict(components=one['components'], memberships=one['herb_components'],
                compound_targets=one['normalized_compound_targets'],
                disease_targets=[dict(x, species=9606, source_ref=row['revision_id']) for x in row['intersection']],
                herbs=[r['herb'] for r in one['herb_summary']], namespace='HGNC',
                mapping_snapshot=f['summary']['mapping_snapshot'], analysis_purpose='workflow_test')
    _, summary, tables = build(data)
    require({r['target_id'] for r in tables['intersection_targets']} ==
            {r['target_id'] for r in row['intersection'] if not r['supplement_only']}, '方剂交集与原件不一致')
    chosen = select(summary, tables, plan)[1]['selected']
    require(len(chosen) == 2, '成分不足或有边界并列，不能截断原排序')
    return chosen, from_formula(w, m, aid, chosen)


def check_network(bundle, targets, base):
    """按原查询顺序核对 STRING 映射。已下载的网络不能换到另一批输入。"""
    mapping = bundle['mapping']
    require(bundle['string_version']=='12.0' and mapping['params']=={
        'identifiers':'\r'.join(x['symbol'] for x in targets), 'species':9606,
        'echo_query':1, 'caller_identity':'ModuleA'}, 'STRING 映射与交集不一致')
    for name, method in [('mapping','get_string_ids'),('network','network')]:
        part = bundle[name]
        require(part['url']==base+method and part['method']==method
                and fingerprint(part['response_text'])==part['response_sha256'], 'STRING 来源记录不符')
    ids = set()
    for row in json.loads(mapping['response_text']):
        index = int(row['queryIndex'])
        require(0<=index<len(targets),'STRING 返回了额外基因')
        if (int(row['ncbiTaxonId'])==9606 and row['preferredName']==targets[index]['symbol']
                and row['stringId'].startswith('9606.')):
            ids.add(row['stringId'])
    require(sorted(ids)==bundle['mapped_string_ids'], 'STRING 网络与本批核实的基因不一致')


def network(root, targets, plan):
    from science_modules.a04 import plan_flow, personalized_selection
    path = root / 'network.json'
    key = fingerprint([targets, plan])
    if not path.exists():
        bundle = plan_flow.fetch(targets, plan)
        write_json(path, dict(key=key, data=bundle, digest=fingerprint(bundle)))
    saved = read_json(path)
    bundle = saved['data']
    require(saved['key']==key and saved['digest']==fingerprint(bundle), 'STRING 原件已改变')
    check_network(bundle,targets,plan_flow.BASE)
    summary, tables = plan_flow.evaluate(targets, bundle, plan)
    selected = personalized_selection.select_receptors(tables['metrics'], plan)['selected']
    require(len(selected) == 2, '受体不足或有边界并列，不能截断原排序')
    return selected, summary, tables['identity_issues']


def checked_source(connection):
    """临时服务故障已在请求层重试。禁止将此类响应冻结成永久未命中。"""
    for row in connection['compounds']+connection['receptors']:
        if row.get('retryable') and row['state']!='connected':
            raise ConnectionError(row.get('reason_zh') or '官方来源暂不可用，请继续试跑')
    return connection


def checkpoint(root, name, binding, operation):
    path = root / (name + '.json')
    if not path.exists():
        folder = root / new_id('trial')
        folder.mkdir(parents=True)
        value = operation(folder)
        if name.startswith(('source','structure','control')):
            checked_source(value)
        refs = [file_record(root, p, 'trial_evidence') for p in sorted(folder.rglob('*')) if p.is_file()]
        data = dict(key=fingerprint(binding), value=value, files=refs)
        write_json(path, dict(data=data, digest=fingerprint(data)))
    record = read_json(path)
    data = record['data']
    require(fingerprint(data)==record['digest'] and fingerprint(binding)==data['key'], '试跑输入、工具或已存证据已改变')
    for ref in data['files']:
        verified_file(root, ref)
    return data['value']


def recover_structure(root, folder, item, identities, conn):
    """仅在名称未命中且本批 HERB 官方详情唯一给出结构时按完整键复验。"""
    from rdkit import Chem
    from science_modules.a06 import source_preparation as engine
    from science_modules.a06.compound_sources_v2 import normalized_name
    row = conn['compounds'][0]
    keys = []
    for ref in row.get('source_requests', []):
        event = read_json(verified_file(root, ref))
        if event['operation'] != 'herb_detail':
            continue
        table = read_json(verified_file(root, event['file']))['summary']
        fields = dict(zip(*table))
        require(fields['Ingredient id'] == event['identifier'] and
                normalized_name(fields['Ingredient name']) == normalized_name(item['name']), 'HERB 原编号或名称不符')
        smiles = fields.get('Molecule smile')
        if not smiles or smiles in ('NA', 'None') or '.' in smiles:
            continue
        mol = Chem.MolFromSmiles(smiles)
        if mol is None or any(str(k.specified) != 'Specified' for k in Chem.FindPotentialStereo(mol)):
            continue
        keys.append((event, Chem.MolToInchiKey(mol)))
    if len(keys)!=1 or not keys[0][1]:
        return conn
    event, key = keys[0]
    original = identities[item['compound_id']]
    if len(original)!=1 or original[0]['source']!='HERB' or original[0]['source_id']!=event['identifier']:
        return conn
    require(not original[0].get('inchikey'), '原件已有结构键，不能替代')
    derived = dict(original[0], inchikey=key, derived_from_herb_smiles=event['file'])
    packet = dict(compounds=[item], receptors=[], source_identities={item['compound_id']:[derived]})
    return engine.connect(root, packet, folder/'raw', lambda _: None, retry_requests=True)


def qualify(root, conn, value, config, binary, progress):
    from science_modules.a06 import system_quality, exploratory_preparation, official_structure_backups
    source = conn['receptors'][0]
    official_structure_backups.validate(root, source)
    if value['symbol'] == 'SRC' and value['target_id']=='HGNC:11283' and value['state']!='ready':
        from science_modules.a06 import source_preparation as engine
        def control(folder):
            return engine.connect(root, dict(compounds=[], receptors=[dict(symbol=value['symbol'],target_id=value['target_id'])]),
                                  folder/'raw', progress, retry_requests=True,
                                  backup_options={'preferred':['1Y57_1'], 'kinase_reference':True}, backup_only=True)
        extra = checkpoint(root, 'control_src', [source, '1Y57_1'], control)['receptors'][0]
        source = dict(source, candidates=source['candidates']+extra['candidates'])
        official_structure_backups.validate(root, source)
    attempts = value['attempts']
    if any('selection' in t['evidence'].get('predicted_pocket',{}) for t in attempts):
        attempts = sorted(attempts, key=lambda t: t['candidate']['spec']['pocket']!='reference')
    for trace in attempts:
        ev = trace['evidence']
        if 'P2Rank' in ev.get('error_zh','') and '运行失败' in ev['error_zh']:
            raise ValueError(ev['error_zh'] + '，请检查 Java 环境后继续')
        outcome = system_quality.assess(trace['candidate']['spec'],ev,source,config)
        if outcome['state']=='ready':
            return dict(value, quality=outcome['quality'], state='ready', reason_zh=outcome['reason_zh'], accepted=ev,
                        structure=trace['candidate']['spec']['pdb_id'])
    result = exploratory_preparation.reference_attempt(root,value,source,config,binary,progress)
    if result:
        ev, outcome, refs = result
        for ref in refs:
            verified_file(root,ref)
        return dict(value, quality=outcome['quality'], state='ready', reason_zh=outcome['reason_zh'], accepted=ev,
                    structure=outcome['structure_id'], control_files=refs)
    return value


def prepare(root, tools, plan, selected, receptors, identities, progress):
    from types import FunctionType
    from science_modules.a06 import source_preparation as engine, system_preparation_sources as adapter
    from .automatic_science import _configure_p2rank_java
    _configure_p2rank_java(progress)
    config = adapter.configuration(plan)
    binary = engine._version(tools)
    import hashlib
    tool_hash = hashlib.sha256(binary.read_bytes()).hexdigest()
    local = root/'vina.exe'
    if not local.exists():
        import shutil
        shutil.copyfile(binary,local)
    require(hashlib.sha256(local.read_bytes()).hexdigest()==tool_hash,'Vina 文件已改变')
    binary = local
    from science_modules.a06.pocket_selection import POLICY, replay
    marker = root/'pocket_policy.json'
    if not marker.exists() and not (root/'prepared_2.json').exists():
        write_json(marker, {'policy': POLICY})
    adaptive = marker.exists()
    if adaptive:
        require(read_json(marker)=={'policy':POLICY}, '口袋策略版本不一致')
    results = []
    for i, item in enumerate(selected + receptors):
        ligand = i < len(selected)
        packet = dict(compounds=[item] if ligand else [], receptors=[] if ligand else [item],
                      source_identities=identities if ligand else {})
        pref = PREFERENCES.get(item.get('target_id'))
        def connect(folder):
            return engine.connect(root, packet, folder/'raw', progress, retry_requests=True,
                                  backup_options=pref, backup_only=bool(pref))
        conn = checkpoint(root, 'source'+str(i), [packet, pref], connect)
        if ligand and conn['compounds'][0].get('failure_code')=='name_not_found':
            conn = checkpoint(root, 'structure'+str(i), [packet, conn],
                              lambda folder: recover_structure(root, folder, item, identities, conn))
        progress('准备 ' + (item.get('name') or item['symbol']))
        def compute(folder):
            binding = {'receptor_path_adapter': True}
            if adaptive and not ligand:
                binding['pocket_policy'] = POLICY
            attempt = adapter.receptor_attempt(binding, conn['files'])
            run = FunctionType(engine.prepare.__code__, dict(engine.prepare.__globals__, attempt=attempt))
            prepared = run(root, conn, folder, tools, progress, config)[0 if ligand else 1][0]
            if not ligand and any('运行失败' in r['evidence'].get('error_zh','') for r in prepared['attempts']):
                raise ValueError('结构准备程序运行失败，请检查后台日志后继续')
            return prepared
        name = 'prepared_' + str(i)
        binding = [conn, config, tool_hash]
        if adaptive and not ligand:
            binding.append(POLICY)
        value = checkpoint(root, name, binding, compute)
        if adaptive and not ligand:
            for trace in value['attempts']:
                if trace['evidence'].get('predicted_pocket'):
                    replay(root, trace, conn['files'], config['box_padding'])
        if ligand and value['state']=='ready':
            source = conn['compounds'][0]
            value = dict(value, cid=source['cid'], from_structure=bool(source['identity_resolution']['sources'][0].get('derived_from_herb_smiles')))
        if not ligand:
            value = qualify(root, conn, value, config, binary, progress)
        results.append(dict(item, **value))
        progress(str(value['state']) + ' ' + str(value.get('reason_zh','')))
    return results[:2], results[2:], config, binary


def score(root, compounds, receptors, config, binary, plan, progress, *, site_lock=None):
    if any(c['state']=='ready' for c in compounds) and any(r['state']=='ready' for r in receptors):
        require(site_lock and all(r.get('freeze')==site_lock for r in receptors),'评分前必须冻结结合口袋')
        frozen=read_json(verified_file(root,site_lock))
        require(frozen['version'] in ('A06.experimental_sites.1','A06.layered_docking.1'),'未核查口袋版本')
        for receptor in receptors:
            selected=frozen['pockets'].get(receptor['target_id'])
            require(selected==receptor.get('accepted') and (selected is not None)==(receptor['state']=='ready'),
                    '计分受体或搜索盒已变更')
        prefix='site_'+site_lock['sha256'][:16]+'_pair'
    from science_modules.a06 import plan_score_pair as pair
    from science_modules.a06.plan_scoring_inputs import ligand_record
    from .plan_scoring import configuration
    settings = configuration(dict(parameters=config['vina_parameters'], packet=dict(analysis_parameter_hash=plan['parameter_hash']),
                                  source=dict(config_hash=fingerprint(config))))
    if site_lock and read_json(verified_file(root,site_lock))['version']=='A06.layered_docking.1':
        from science_modules.a06 import layer_runner
        planned=[dict(compound='CID '+str(c['cid']) if c.get('from_structure') else c['name'],
                      receptor=r['symbol'],quality=r['quality'],score=None,
                      state='ready' if c['state']==r['state']=='ready' else 'NA',
                      compound_id=c['compound_id'],target_id=r['target_id'],
                      reason_zh='；'.join(x['reason_zh'] for x in (c,r) if x['state']!='ready'))
                 for c in compounds for r in receptors]
        folder=verified_file(root,site_lock).parent
        def active():
            require(read_json(root/'sites/current.json')['lock']==site_lock,'试跑口袋已改变')
        rows=layer_runner.run(root,folder/'scores',compounds,receptors,planned,settings,binary,progress,active)
        for row in rows:
            if 'audit' in row:
                row['reason_zh']=row['audit']['grade']+' '+row['reason_zh']
        return rows
    scores = []
    for c in compounds:
        for r in receptors:
            name = 'CID ' + str(c['cid']) if c.get('from_structure') else c['name']
            row = dict(compound=name, receptor=r['symbol'], quality=r['quality'], state='NA', score=None,
                       compound_id=c['compound_id'], target_id=r['target_id'], reason_zh='')
            scores.append(row)
            if c['state']!='ready' or r['state']!='ready':
                row['reason_zh'] = '；'.join(x['reason_zh'] for x in (c,r) if x['state']!='ready')
                continue
            action = '复核已有评分 ' if (root/(prefix+str(len(scores))+'.json')).exists() else '评分 '
            progress(action + name + ' / ' + r['symbol'])
            ligand = ligand_record(c)
            ev = r['accepted']
            args = [binary, ligand, ev['receptor'], ev['box'], settings]
            binding = [row, file_record(root, binary, 'vina'), *args[1:]]
            ref = checkpoint(root, prefix+str(len(scores)), binding,
                             lambda folder: pair.execute(root, folder/'score', *args))
            checked = pair.validate(root, ref, *args)
            row.update(state=checked['state'], score=checked['score'], reason_zh=checked['reason_zh'], execution=ref)
    return scores


FILES = {
    'report': ('A07_联合来源独立试跑.docx','application/vnd.openxmlformats-officedocument.wordprocessingml.document'),
    'heatmap': ('A06_试跑热图.png','image/png'),
    'matrix': ('A06_试跑评分.csv','text/csv'),
    'issues': ('A04_STRING未匹配.csv','text/csv'),
}


def reviewed_result(root):
    path=root/'sites/current.json'
    if not path.exists():
        return None
    state=read_json(path)
    while state.get('previous'):
        state=read_json(verified_file(root,state['previous']))
    if state.get('state')!='completed':
        return None
    folder=verified_file(root,state['lock']).parent
    rec=read_json(folder/'result.json')
    data=rec['data']
    require(rec['digest']==fingerprint(data) and data['key']==root.name and data['freeze']==state['lock'],
            '审核结果索引不一致')
    for ref in data['files'].values():
        verified_file(root,ref)
    return data


def published(root):
    path = root/'published.json'
    if not path.exists():
        return None
    rec = read_json(path)
    data = rec['data']
    require(rec['digest']==fingerprint(data) and data['key']==root.name and set(data['files'])==set(FILES),
            '独立试跑结果索引不一致')
    for ref in data['files'].values():
        verified_file(root,ref)
    return data


def exports(root, label, row, compounds, receptors, scores, summary, issues, a05):
    import csv
    from docx import Document
    from docx.shared import Cm
    from science_modules.a07.plan_document_style import configure, table
    from science_modules.a06.automatic_coverage_engine import draw_matrix
    folder = root/new_id('output')
    folder.mkdir()
    labels = [dict(c, name='CID '+str(c['cid'])) if c.get('from_structure') else c for c in compounds]
    draw_matrix(dict(compounds=labels,receptors=receptors,pairs=scores),folder)
    heat = folder/'A06_automatic_heatmap.png'
    matrix = folder/'matrix.csv'
    pending = folder/'issues.csv'
    report = folder/'report.docx'
    def sheet(path, headings, rows):
        with path.open('w',encoding='utf-8-sig',newline='') as file:
            writer=csv.writer(file)
            writer.writerow(headings)
            for values in rows:
                writer.writerow(["'"+x if isinstance(x,str) and x.startswith(('=','+','-','@')) else x for x in values])
    sheet(pending,['HGNC','输入基因','返回名称','未采用原因'],
          [[x['target_id'],x['symbol'],x['returned'],x['reason']] for x in issues])
    headings=['成分或结构','受体','评分 (kcal/mol)','质控','说明']
    rows=[[x['compound'],x['receptor'],x['score'] if x['score'] is not None else 'NA',x['quality'],x['reason_zh']]
          for x in scores]
    sheet(matrix,headings,rows)
    scored=sum(x['state']=='completed' for x in scores)
    notes=[f"STRING 未唯一匹配 {len(issues)} 项，受体排序仅使用已识别的网络。未改动正式复核。"]
    if any('audit' in r for r in scores):
        from science_modules.a06.layered import statistics
        stat=statistics(scores,compounds,receptors,{})[0]
        notes.append('独立成分（评分 < −6 / < −8 kcal/mol）：'
                     f"A/B {stat['ab6']}/{stat['ab8']}，含 C {stat['abc6']}/{stat['abc8']}，含 C* {stat['all6']}/{stat['all8']}。")
    from science_modules.a06.pocket_selection import describe
    if any('freeze' in receptor for receptor in receptors):
        notes.append('实验依据只支持位点定位，未证明本次成分与受体结合。各成分使用同一预先冻结的受体口袋。')
    for receptor in receptors:
        for trace in receptor.get('attempts', []):
            text = describe(trace['evidence'])
            if text:
                notes.append(f"{receptor['symbol']} {trace['candidate']['spec']['pdb_id']} 口袋筛选（预测概率）：{text}。")
    for c in compounds:
        if c.get('from_structure'):
            note=f"{c['name']} 按名称未命中。仅测试 HERB 结构式对应的 CID {c['cid']}"
            if c['cid']==5035:
                note+='（Raloxifene）'
            notes.append(note+'，不据此确认方剂成分身份。')
    doc=Document()
    title='联合来源分析 · 2×2 独立试跑'
    configure(doc,title)
    doc.add_paragraph(title,'Title')
    doc.add_paragraph(label+'。仅供技术核验，不用于正式研究结论。')
    doc.add_heading('交集与网络',1)
    doc.add_paragraph(f"方剂交集 {row['original']['intersection']:,} 个，联合来源交集 {len(row['intersection']):,} 个。"
                      f"补充来源为 {row['source']}。补充靶点未计为方剂成分关系。")
    doc.add_paragraph(f"STRING 12.0 置信度下限 {summary['required_score']}，已识别 {summary['已识别数']:,} 个，"
                      f"参与网络 {summary['参与节点数']:,} 个，合格边 {summary['合格边数']:,} 条。")
    doc.add_paragraph(notes[0])
    doc.add_heading('富集结果',1)
    table(doc,[dict(分类=g['group'],有效输入=g['effective_count'],检验条目=g['tested_count'],显著条目=g['significant_count'])
               for g in a05['groups']],['分类','有效输入','检验条目','显著条目'])
    doc.add_paragraph(f"复用本批独立富集。KEGG 汇报图去除 {a05['kegg']['excluded']} 条疾病通路，保留 "
                      f"{a05['kegg']['retained']} 条，原检验结果不变。")
    doc.add_page_break()
    doc.add_heading(f'分子对接 · 已评分 {scored}/4 组',1)
    for note in notes[1:]:
        doc.add_paragraph(note)
    for r in receptors:
        doc.add_paragraph(f"{r['symbol']} {r.get('structure','')}（{r['quality']}）  {r['reason_zh']}")
    table(doc,[dict(zip(headings,r)) for r in rows],headings)
    doc.add_picture(str(heat),width=Cm(16))
    doc.add_paragraph('AutoDock Vina 1.2.7 的 Top-1 评分仅用于探索。NA 表示未获得合格评分。')
    doc.save(report)
    require(len(Document(report).tables[-1].rows)==5,'报告评分表不完整')
    files={k:file_record(root,v,k) for k,v in dict(matrix=matrix,heatmap=heat,report=report,issues=pending).items()}
    return dict(key=root.name, scored=scored, pending=len(issues), notes=notes, files=files,
                pairs=[{k:r[k] for k in ('compound','receptor','score','reason_zh')} for r in scores])


def execute_trial(settings,sid,tid,key,progress):
    # 原入口仅复读既有归档。新试跑由 site_review 执行。
    root,*_=inputs(settings,sid,tid,full=True)
    require(root.name==key and published(root),'请先按新规则审核和冻结结合口袋')
    return dict(run_id=tid,state='complete' if published(root)['scored']==4 else 'partial')
