"""独立 A05 上传、传统富集、完整复算和运行归档。"""
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
from types import FunctionType
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

from contracts import ContractError, fingerprint, require
from hgnc import HgncMap
from storage import file_record, new_id, now, read_json, within, write_json
from science_modules.a05 import flow
from science_modules.a05 import screening
from science_modules.a05.display import LEXICON, english, translate
import enrichment_flow as traditional

from ..child_environment import child_environment

VERSION = 'A05.independent_traditional.1'
TASK_KIND = 'a05_independent'
GROUPS = ('BP', 'CC', 'MF', 'KEGG')
MAX_UPLOAD = 16 * 1024 * 1024
MAX_UNPACKED = 96 * 1024 * 1024
MAX_INPUT = 50000
MAX_SHEET_ROW = 100000
UPLOAD = re.compile(r'upload_[a-f0-9]{32}')
COLUMN = re.compile(r'[A-Za-z]{1,3}')
SHEET_NS = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
HGNC_FILE = 'references/hgnc_complete_set_20260913.tsv'
HGNC_META = 'references/hgnc_complete_set_20260913.json'
SOURCE_INDEX = 'environments/A05_sources.json'
FILES = {
    'report': ('GO_KEGG_富集报告.xlsx', 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'),
    'pdf_zh': ('GO_KEGG_富集图_中文.pdf', 'application/pdf'),
    'pdf_en': ('GO_KEGG_Enrichment_English.pdf', 'application/pdf'),
    'statistics': ('GO_KEGG_完整原统计.json', 'application/json; charset=utf-8'),
}

# 按 Gene Ontology 稳定编号和冻结注释英文原文核对的中文译名。
SUPPLEMENTAL_GO = {
    'GO:0008528': ('G protein-coupled peptide receptor activity', 'G 蛋白偶联肽受体活性'),
    'GO:0020037': ('heme binding', '血红素结合'),
    'GO:0046906': ('tetrapyrrole binding', '四吡咯结合'),
    'GO:0007584': ('response to nutrient', '对营养物质的响应'),
    'GO:0045177': ('apical part of cell', '细胞顶端区域'),
    'GO:0016324': ('apical plasma membrane', '顶端质膜'),
    'GO:0009925': ('basal plasma membrane', '基底质膜'),
    'GO:0004674': ('protein serine/threonine kinase activity', '蛋白质丝氨酸／苏氨酸激酶活性'),
    'GO:0106310': ('protein serine kinase activity', '蛋白质丝氨酸激酶活性'),
    'GO:0033218': ('amide binding', '酰胺结合'),
    'GO:0042562': ('hormone binding', '激素结合'),
    'GO:0004715': ('non-membrane spanning protein tyrosine kinase activity', '非跨膜蛋白质酪氨酸激酶活性'),
}


def scope(settings, sid):
    """使用当前研究下的独立运行区，避免写入科学研究包。"""
    return within(settings.runtime_dir, Path('independent_a05') / sid)


def source_root(settings):
    """本机有索引时使用原数据根，否则使用明确登记的只读来源根。"""
    if (settings.data_root / SOURCE_INDEX).is_file():
        return settings.data_root
    configured = getattr(settings, 'traditional_source_root', None) or os.environ.get('MODULEA_TRADITIONAL_SOURCE_ROOT')
    return Path(configured).expanduser() if configured else settings.data_root


def source_status(settings):
    """列出实际执行前所需的固定工具、注释和基因身份文件。"""
    blockers = []
    if not settings.science_rscript or not settings.science_rscript.is_file():
        blockers.append('本机缺少已配置的 Rscript。')
    if not (source_root(settings) / SOURCE_INDEX).is_file():
        blockers.append('本机缺少传统 A05 注释索引。')
    if not all((settings.data_root / name).is_file() for name in (HGNC_FILE, HGNC_META)):
        blockers.append('本机缺少固定 HGNC 基因身份快照。')
    return blockers


def read_checked(folder, reference):
    """直接验证将被解析或发送的原始字节。"""
    path = within(folder, reference['path'])
    try:
        data = path.read_bytes()
    except OSError as error:
        raise ContractError('归档文件缺失，校验失败') from error
    require(len(data) == reference['bytes'] and hashlib.sha256(data).hexdigest() == reference['sha256'],
            '归档文件校验失败，暂停使用')
    return data


def workbook_sheets(raw):
    """用标准库检查实际 OOXML 容器和工作表名单。"""
    require(0 < len(raw) <= MAX_UPLOAD, '请选择不超过 16 MiB 的 Excel 文件')
    try:
        with ZipFile(io.BytesIO(raw)) as archive:
            entries = archive.infolist()
            names = {item.filename for item in entries}
            require(len(entries) == len(names) and len(entries) <= 2048
                    and sum(item.file_size for item in entries) <= MAX_UNPACKED,
                    'Excel 展开后内容过大或包含重复部件')
            require({'xl/workbook.xml', '[Content_Types].xml'} <= names
                    and 'xl/vbaProject.bin' not in names, '请选择无宏的 .xlsx 工作簿')
            workbook = archive.getinfo('xl/workbook.xml')
            require(workbook.file_size < 1024 * 1024, 'Excel 工作表索引过大')
            xml = ElementTree.fromstring(archive.read(workbook))
            names = [node.attrib.get('name') for node in xml.findall(f'./{SHEET_NS}sheets/{SHEET_NS}sheet')]
    except (BadZipFile, RuntimeError, ElementTree.ParseError, OSError, ValueError) as error:
        raise ContractError('Excel 文件无法读取，请重新另存为 .xlsx 后上传') from error
    require(bool(names) and len(names) == len(set(names)) and all(names), 'Excel 工作表名称不完整或重复')
    return names


def upload_workbook(settings, sid, name, raw):
    """保留原上传字节并返回该工作簿的实际工作表。"""
    name = re.split(r'[/\\]', name)[-1]
    require(0 < len(name) <= 255 and name.lower().endswith('.xlsx'), '请选择 .xlsx 文件')
    sheets = workbook_sheets(raw)
    upload_id = new_id('upload')
    folder = scope(settings, sid) / 'uploads' / upload_id
    folder.mkdir(parents=True, exist_ok=False)
    path = folder / 'original.xlsx'
    with path.open('xb') as stream:
        stream.write(raw)
    index = dict(upload_id=upload_id, filename=name, sheets=sheets, file=file_record(folder, path, 'input'))
    write_json(folder / 'upload.json', index)
    return {key: index[key] for key in ('upload_id', 'filename', 'sheets')}


def column_number(value):
    """将 Excel 列字母转成真实列号，并拒绝超出工作簿范围的列。"""
    require(isinstance(value, str) and COLUMN.fullmatch(value), '请输入 Excel 列字母，例如 A 或 B')
    result = 0
    for letter in value.upper():
        result = result * 26 + ord(letter) - 64
    require(result <= 16384, 'Excel 列不能超过 XFD')
    return result


def input_request(settings, sid, body):
    """严格核对提交字段，并固定原输入和来源索引供后台重核。"""
    mode = body.get('mode')
    if mode == 'paste':
        require(set(body) == {'mode', 'text'} and isinstance(body['text'], str),
                '粘贴入口须提交基因列表')
        require(0 < len(body['text'].strip()) <= 200000, '请粘贴有效基因，文本长度上限为 200,000 字符')
    elif mode == 'supplement':
        from .supplemental_targets import enrichment_receipt
        require(set(body) == {'mode', 'revision_id'} and isinstance(body['revision_id'], str)
                and body['revision_id'].strip(), '请选择本研究的补充预览')
        receipt = enrichment_receipt(settings, sid, body['revision_id'])
        body = dict(body, preview_hash=fingerprint(receipt))
    else:
        fields = {'mode', 'upload_id', 'sheet', 'gene_column', 'id_column', 'header_row'}
        require(mode == 'excel' and set(body) == fields, 'Excel 入口须指定工作表与基因列')
        upload_id = body['upload_id']
        require(isinstance(upload_id, str) and UPLOAD.fullmatch(upload_id), '请先上传本研究的 Excel 文件')
        folder = scope(settings, sid) / 'uploads' / upload_id
        index = read_json(folder / 'upload.json')
        require(index['upload_id'] == upload_id and body['sheet'] in index['sheets'], '请从本次 Excel 选择工作表')
        column_number(body['gene_column'])
        if body['id_column'] != '':
            require(column_number(body['id_column']) != column_number(body['gene_column']), 'HGNC 核对列须与基因列不同')
        require(type(body['header_row']) is int and 0 <= body['header_row'] < MAX_SHEET_ROW,
                '表头行必须是非负整数，无表头填 0')
        body = dict(body, upload=index)
    roots = ((source_root(settings), SOURCE_INDEX), (settings.data_root, HGNC_META))
    return dict(body, source_files=[file_record(root, root / path, 'source_index') for root, path in roots],
                source_protocol=VERSION)


def read_excel(raw, body, *, uploaded_sheets=None):
    """读取明确选择的列，保留可定位的 Excel 原行号。"""
    from openpyxl import load_workbook
    from openpyxl.utils.exceptions import InvalidFileException
    from openpyxl.worksheet._reader import WorkSheetParser

    sheets = workbook_sheets(raw) if uploaded_sheets is None else uploaded_sheets
    require(body['sheet'] in sheets, '原文件中没有所选工作表')
    try:
        workbook = load_workbook(io.BytesIO(raw), read_only=True, data_only=False, keep_links=False)
        try:
            sheet = workbook[body['sheet']]
            gene_col = column_number(body['gene_column'])
            id_col = column_number(body['id_column']) if body['id_column'] else None
            start = body['header_row'] + 1
            rows = []

            # 复用项目科学环境 openpyxl 3.1.5 的只读解析器，避免为相距很远的两列生成空单元格。
            with sheet._get_source() as source:
                parser = WorkSheetParser(source, sheet._shared_strings, data_only=False,
                                         epoch=workbook.epoch, date_formats=workbook._date_formats,
                                         timedelta_formats=workbook._timedelta_formats)
                for row_number, cells in parser.parse():
                    require(row_number <= MAX_SHEET_ROW, 'Excel 工作表超出读取行数上限')
                    if row_number < start:
                        continue
                    by_column = {cell['column']: cell for cell in cells if cell['column'] in (gene_col, id_col)}
                    selected = (by_column.get(gene_col, {}), by_column.get(id_col, {}))
                    values = [str(cell['value']).strip() if cell.get('value') is not None else ''
                              for cell in selected]
                    if any(values):
                        formula = any(cell.get('data_type') == 'f' for cell in selected)
                        problem = '所选列含公式，请转为数值或文本后重传' if formula else ''
                        rows.append((row_number, *values, problem))
                        require(len(rows) <= MAX_INPUT, f'输入基因资料超出 {MAX_INPUT:,} 行')
            return rows
        finally:
            workbook.close()
    except (BadZipFile, InvalidFileException, OSError, ElementTree.ParseError, ValueError, KeyError) as error:
        raise ContractError('所选 Excel 工作表无法读取') from error


def read_paste(value):
    """分隔粘贴的基因符号或 HGNC 编号，并保留原文本行号。"""
    rows = [(number, token, '', '') for number, line in enumerate(value.splitlines(), 1)
            for token in re.split(r'[\s,;，；、]+', line) if token]
    require(len(rows) <= MAX_INPUT, f'输入基因资料超出 {MAX_INPUT:,} 项')
    return rows


def map_genes(rows, hgnc):
    """规范基因身份、保留歧义和重复记录，并对已确认身份去重。"""
    require(bool(rows), '所选基因列为空')
    mapper = HgncMap(hgnc)
    targets, audit = {}, []
    for line, gene, companion, problem in rows:
        if not problem and (companion and not re.fullmatch(r'HGNC:\d+', companion)):
            problem = 'HGNC 核对列需使用完整 HGNC 编号'
        if not problem and (len(gene) > 80 or not re.fullmatch(r'[A-Za-z0-9_:.@+\-]*', gene)):
            problem = '所选值不是有效的基因符号或 HGNC 编号'
        if not problem and gene.isdigit():
            problem = '纯数字标识无法确定身份，请使用基因符号或 HGNC 编号'
        if problem:
            audit.append(dict(line=line, input=gene, companion=companion, status='unmapped', reason=problem))
            continue
        is_id = bool(re.fullmatch(r'HGNC:\d+', gene))
        if is_id and companion and gene != companion:
            audit.append(dict(line=line, input=gene, companion=companion, status='ambiguous_or_conflicting',
                              reason='两列 HGNC 编号不一致'))
            continue
        identity = mapper.resolve('' if is_id else gene, gene if is_id else companion)
        hid = identity['target_id']
        row = dict(line=line, input=gene, companion=companion, target_id=hid, symbol=identity['symbol'],
                   status=identity['status'], candidates=identity['candidate_ids'])
        if hid in targets:
            row.update(status='duplicate', reason='与此前基因身份重复')
        elif hid:
            targets[hid] = dict(target_id=hid, symbol=identity['symbol'])
        else:
            row['reason'] = '基因身份未唯一确认' if identity['candidate_ids'] else '固定 HGNC 快照未查到此身份'
        audit.append(row)
    require(bool(targets), '没有可用的唯一 HGNC 基因身份，请检查基因列和编号')
    return list(targets.values()), audit


def run_r(settings, folder, mode, value):
    """实际执行冻结 R，只有正常退出且结果完整才可继续。"""
    script = flow.R_SOURCE
    source, output = folder / 'R_input.json', folder / 'R_output.json'
    write_json(source, value)
    env = child_environment(os.environ)
    if os.name == 'nt':
        # Windows R 4.4.1 使用可识别的 UTF-8 locale，供原脚本和中文目录读取。
        env.update(LC_ALL='English_United States.utf8', LANG='English_United States.utf8')
    process = subprocess.run([str(settings.science_rscript), '--vanilla', str(script), mode, source.name, output.name],
                             cwd=folder, env=env, capture_output=True, timeout=300)
    log = (process.stdout + process.stderr).decode('utf-8', errors='replace')
    (folder / 'R_log.txt').write_text(log, encoding='utf-8')
    write_json(folder / 'R_execution.json', dict(returncode=process.returncode, mode=mode,
                                                script_sha256=hashlib.sha256(script.read_bytes()).hexdigest()))
    require(process.returncode == 0 and output.is_file(),
            f'传统 A05 的 R 计算失败，退出码 {process.returncode}。' + log[-1200:])
    return read_json(output), log


def evaluate(settings, folder, targets, source, hgnc):
    """沿用原统计表生成函数，只绑定本次配置的 R 调用和目录。"""
    legacy = traditional.evaluate
    namespace = dict(vars(traditional), r_call=lambda root, mode, value: run_r(settings, root, mode, value))
    bound = FunctionType(legacy.__code__, namespace, legacy.__name__, legacy.__defaults__, legacy.__closure__)
    return bound(folder, targets, source, hgnc, 'independent_uploaded_gene_set')[:2]


def verified_statistics(tables, source):
    """独立复算完整检验族、命中、未检验、超几何 P 值和各族 BH。"""
    import numpy as np
    from scipy.stats import hypergeom

    mapped = {row['entrez_id'] for row in tables['identity_mapping']}
    validation = []
    for group in GROUPS:
        prefix = group.lower()
        terms = {row['id']: {row['genes']} if isinstance(row['genes'], str) else set(row['genes'])
                 for row in source['annotations'][group]}
        universe = set().union(*terms.values())
        effective = mapped & universe
        for table, genes in (('background', universe), ('effective', effective), ('missing', mapped - universe)):
            ids = [row['entrez_id'] for row in tables[f'{prefix}_{table}']]
            require(len(ids) == len(genes) and set(ids) == genes, f'{group} 注释背景或有效输入复算不一致')
        hits = {key: genes & effective for key, genes in terms.items()}
        eligible = {key for key, genes in terms.items() if 10 <= len(genes) <= 500 and hits[key]}
        tested = tables[prefix + '_all']
        skipped = tables[prefix + '_skipped']
        require(len(eligible) == len(tested) and eligible == {row['ID'] for row in tested},
                f'{group} 实际检验范围与原注释不一致')
        require(len(skipped) == len(terms) - len(eligible) and {row['ID'] for row in skipped} == set(terms) - eligible
                and all(row['Size'] == len(terms[row['ID']]) and row['Count'] == len(hits[row['ID']]) for row in skipped),
                f'{group} 未检验条目复算不一致')
        require(tested == sorted(tested, key=lambda row: (row['p.adjust'], row['ID'])),
                f'{group} 原始结果排序不一致')
        for row in tested:
            key = row['ID']
            count, size = len(hits[key]), len(terms[key])
            require(row['Count'] == count and row['GeneRatio'] == f'{count}/{len(effective)}'
                    and row['BgRatio'] == f'{size}/{len(universe)}' and set(row['geneID'].split('/')) == hits[key],
                    f'{group} 命中基因或分母复算不一致')
        p_diff = bh_diff = 0.0
        if tested:
            sizes = np.array([len(terms[row['ID']]) for row in tested])
            counts = np.array([row['Count'] for row in tested])
            p_values = hypergeom.sf(counts - 1, len(universe), sizes, len(effective))
            order = np.argsort(p_values, kind='stable')
            adjusted = np.empty_like(p_values)
            adjusted[order] = np.minimum(1, np.minimum.accumulate(
                (p_values[order] * len(p_values) / np.arange(1, len(p_values) + 1))[::-1])[::-1])
            original_p = [row['pvalue'] for row in tested]
            original_bh = [row['p.adjust'] for row in tested]
            require(np.allclose(original_p, p_values, rtol=1e-8, atol=1e-280)
                    and np.allclose(original_bh, adjusted, rtol=1e-8, atol=1e-280),
                    f'{group} 原始 P 值或 BH 校正独立复算不一致')
            p_diff = float(np.max(np.abs(p_values - original_p)))
            bh_diff = float(np.max(np.abs(adjusted - original_bh)))
        significant = [row for row in tested if row['p.adjust'] < 0.05]
        require(significant == tables[prefix + '_significant'] and
                significant[:20 if group == 'KEGG' else 10] == tables[prefix + '_display'],
                f'{group} 传统显著阈值或原显示范围不一致')
        validation.append(dict(group=group, tested=len(tested), significant=len(significant),
                               p_max_abs_error=p_diff, bh_max_abs_error=bh_diff))
    return validation


def report_selection(tables, catalog, lexicon):
    """按官方 Human Diseases 分类派生报告，完整原统计保持原样。"""
    reports = {}
    excluded, unresolved = [], []
    annotations = {}
    for group in GROUPS:
        values = []
        for index, row in enumerate(tables[group.lower() + '_significant'], 1):
            tid = row['ID']
            label = english(row)
            if group == 'KEGG':
                human_pathway_id = re.fullmatch(r'hsa\d{5}', tid)
                entries = catalog['pathways'].get(tid[3:]) if human_pathway_id else None
                if not entries:
                    reason = ('本次 KEGG 分类快照未收录该显著条目' if human_pathway_id
                              else '条目编号不符合 KEGG 人类通路编号格式')
                    unresolved.append(tid)
                    annotations[tid] = dict(decision='unclassified', source=catalog['source_url'], reason=reason)
                    continue
                categories = sorted({item['category'] for item in entries})
                decision = 'exclude' if 'Human Diseases' in categories else 'retain'
                reason = '官方分类含 Human Diseases' if decision == 'exclude' else '官方分类已核对且无 Human Diseases'
                annotations[tid] = dict(decision=decision, classes=entries, source=f'https://www.kegg.jp/entry/{tid}',
                                        reason=reason)
                if decision == 'exclude':
                    excluded.append(tid)
                    continue
            item = translate(row, lexicon)
            values.append(dict(item, rank=len(values) + 1, original_rank=index, english=label,
                               classification=annotations.get(tid)))
        reports[group] = values
    kegg = dict(original=len(tables['kegg_significant']), excluded=len(excluded), retained=len(reports['KEGG']),
                unresolved=len(unresolved), excluded_ids=excluded, unresolved_ids=unresolved,
                source_url=catalog['source_url'], snapshot_date=catalog['snapshot_date'])
    return reports, kegg, annotations


def execute(settings, sid, task_id, body, progress):
    """计算并验证一次明确上传任务，原始统计与报告分别归档。"""
    from .independent_a05_artifacts import write_pdfs, write_report

    require(body['source_protocol'] == VERSION, '独立 A05 请求版本不支持')
    folder = scope(settings, sid) / 'runs' / task_id
    folder.mkdir(parents=True, exist_ok=False)
    progress('解析所选基因并校验固定参考来源', 0)
    root = source_root(settings)
    source_ref = json.loads(read_checked(root, body['source_files'][0]))
    source_path = folder / 'annotation_source.json.gz'
    source_path.write_bytes(read_checked(root, source_ref))
    source = traditional.read_source(source_path)
    hgnc_meta = json.loads(read_checked(settings.data_root, body['source_files'][1]))
    hgnc = read_checked(settings.data_root, dict(hgnc_meta, path=HGNC_FILE))
    (folder / 'HGNC.tsv').write_bytes(hgnc)
    input_meta = {'mode': body['mode']}
    if body['mode'] == 'excel':
        index = body['upload']
        raw = read_checked(scope(settings, sid) / 'uploads' / index['upload_id'], index['file'])
        (folder / 'original.xlsx').write_bytes(raw)
        # 上传时已检查容器及工作表名单，以上已验证本次字节与上传归档相同。
        rows = read_excel(raw, body, uploaded_sheets=index['sheets'])
        input_meta.update(filename=index['filename'], sha256=index['file']['sha256'],
                          **{key: body[key] for key in ('sheet', 'gene_column', 'id_column', 'header_row')})
    elif body['mode'] == 'supplement':
        from .supplemental_targets import enrichment_receipt
        require(isinstance(body.get('preview_hash'), str) and re.fullmatch('[0-9a-f]{64}', body['preview_hash']),
                '补充交集指纹缺失，请重新提交')
        receipt = enrichment_receipt(settings, sid, body['revision_id'], body['preview_hash'])
        write_json(folder / 'original.json', receipt)
        rows = [(i, gene['symbol'], gene['target_id'], '') for i, gene in enumerate(receipt['intersection'], 1)]
        input_meta.update(filename='A03 补充交集（独立分析）', sheet=receipt['source'],
                          revision_id=body['revision_id'], preview_hash=body['preview_hash'],
                          sha256=hashlib.sha256((folder / 'original.json').read_bytes()).hexdigest())
    else:
        raw = body['text'].encode('utf-8')
        (folder / 'original.txt').write_bytes(raw)
        rows = read_paste(body['text'])
        input_meta['sha256'] = hashlib.sha256(raw).hexdigest()
    targets, audit = map_genes(rows, hgnc)
    if body['mode'] == 'supplement':
        require(len(targets) == len(rows) and all(row['status'] == 'matched' and row['target_id'] == row['companion']
                for row in audit), '补充交集与本次 HGNC 身份不一致，请核实 A01')
    write_json(folder / 'input_identity.json', audit)
    input_meta.update(input_count=len(rows), duplicate_count=sum(row['status'] == 'duplicate' for row in audit))
    progress('运行传统 GO/KEGG ORA 与四族 BH 校正', 1)
    summary, tables = evaluate(settings, folder, targets, source, hgnc)
    require(bool(tables['identity_mapping']), '没有能明确映射到 Entrez 的基因')
    mapped = {row['target_id']: row['entrez_id'] for row in tables['identity_mapping']}
    for row in audit:
        if row['status'] == 'matched':
            row['entrez_id'] = mapped.get(row['target_id'], '')
            if not row['entrez_id']:
                row.update(status='missing_entrez', reason='固定 HGNC 快照缺少一致的 Entrez 编号')
    input_meta['mapped_count'] = len(mapped)
    input_meta['issue_count'] = sum(row['status'] not in ('matched', 'duplicate') for row in audit)
    progress('独立复算全部检验条目、原始 P 值和 BH 校正', 2)
    validation = verified_statistics(tables, source)
    catalog_bytes, lexicon_bytes = screening.CATALOG.read_bytes(), LEXICON.read_bytes()
    catalog, lexicon = json.loads(catalog_bytes), json.loads(lexicon_bytes)
    for tid, (label, zh) in SUPPLEMENTAL_GO.items():
        lexicon.setdefault(tid, dict(english=label, zh=zh,
                                     source=f'https://amigo.geneontology.org/amigo/term/{tid}'))
    reports, kegg, classifications = report_selection(tables, catalog, lexicon)
    selected = {key: rows[:20 if key == 'KEGG' else 10] for key, rows in reports.items()}
    missing = [dict(id=row['ID'], english=row['english'], group=group)
               for group, rows in selected.items() for row in rows if row['translation_status'] != 'checked']
    pending = [row['id'] for row in missing]
    write_json(folder / 'display_sources.json', dict(catalog=catalog, lexicon=lexicon, classifications=classifications,
                                                    catalog_sha256=hashlib.sha256(catalog_bytes).hexdigest(),
                                                    lexicon_sha256=hashlib.sha256(lexicon_bytes).hexdigest(),
                                                    display_rows=selected))
    public = dict(protocol=VERSION, task_id=task_id, input=input_meta, groups=tables['group_summary'], kegg=kegg,
                  pending_translations=pending, pending_translation_terms=missing, kegg_full_report=True,
                  validation=validation, computed_at=now())
    progress('生成中文图、英文图与富集报告', 3)
    statistics = dict(config=traditional.CONFIG, summary=summary, tables=tables, validation=validation,
                      input=input_meta, input_audit=audit, classification=classifications, display_rows=selected,
                      metadata=source['metadata'], kegg_sources=source['kegg_sources'],
                      source_files=[source_ref, hgnc_meta])
    write_json(folder / FILES['statistics'][0], statistics)
    significant_kegg = [dict(translate(row, lexicon), english=english(row), classification=classifications[row['ID']])
                        for row in tables['kegg_significant']]
    write_report(folder / FILES['report'][0], public, reports, audit, significant_kegg)
    write_pdfs(folder, settings, FILES, public, selected)
    files = {key: file_record(folder, folder / name, key) for key, (name, _) in FILES.items()}
    if body['mode'] == 'supplement':
        enrichment_receipt(settings, sid, body['revision_id'], body['preview_hash'])
    write_json(folder / 'result.json', dict(public, files=files))
    progress('完整统计、报告与双语图已保存', 4)
    return public


def revise_translations(settings, sid, task_id):
    """仅处理原显著表与当前分类完全吻合的独立任务。只追加中文图、表，不运行 R。"""
    from .independent_a05_artifacts import write_pdfs, write_report
    folder, result = get_result(settings, sid, task_id)
    require(result.get('pending_translations') and not result.get('translation_revision'), '本批无需补译')
    stats = json.loads(read_checked(folder, result['files']['statistics']))
    tables = stats['tables']
    require(stats['input'] == result['input'] and tables['group_summary'] == result['groups'], '统计与输入不一致')
    lexicon = json.loads(LEXICON.read_bytes())
    for tid, (label, zh) in SUPPLEMENTAL_GO.items():
        lexicon.setdefault(tid, dict(english=label, zh=zh, source=f'https://amigo.geneontology.org/amigo/term/{tid}'))
    reports, kegg, classes = report_selection(tables, json.loads(screening.CATALOG.read_bytes()), lexicon)
    require(kegg == result['kegg'] and classes == stats['classification'], '原 KEGG 分类已变化，不能沿用')
    selected = {key: rows[:20 if key == 'KEGG' else 10] for key, rows in reports.items()}
    for key, rows in selected.items():
        require([row['ID'] for row in rows] == [row['ID'] for row in stats['display_rows'][key]]
                and all(row['translation_status'] == 'checked' for row in rows), '图示条目已变化或仍缺译')
    output = folder / new_id('translation')
    output.mkdir()
    revised = dict(result, pending_translations=[], pending_translation_terms=[])
    significant = [dict(translate(row, lexicon), english=english(row), classification=classes[row['ID']])
                   for row in tables['kegg_significant']]
    write_report(output / FILES['report'][0], revised, reports, stats['input_audit'], significant)
    write_pdfs(output, settings, FILES, revised, selected, only_chinese=True)
    refs = {key: file_record(folder, output / FILES[key][0], key) for key in ('report', 'pdf_zh')}
    write_json(folder / 'translations_v2.json', dict(base=fingerprint(result), files=refs, created_at=now(),
               entries={tid: lexicon[tid] for tid in result['pending_translations']}))


def get_result(settings, sid, task_id):
    """读取同研究任务的已完成独立结果索引。"""
    folder = scope(settings, sid) / 'runs' / task_id
    value = read_json(folder / 'result.json')
    require(value['protocol'] == VERSION and value['task_id'] == task_id and set(value['files']) == set(FILES),
            '独立 A05 结果索引校验失败')
    if value.get('input', {}).get('mode') == 'supplement':
        try:
            original = (folder / 'original.json').read_bytes()
        except OSError as exc:
            raise ContractError('补充交集原件无法读取') from exc
        require(hashlib.sha256(original).hexdigest() == value['input']['sha256']
                and fingerprint(json.loads(original)) == value['input']['preview_hash'], '补充交集归档校验失败')
    revision = folder / 'translations_v2.json'
    if revision.exists():
        record = read_json(within(folder, revision.name))
        require(record['base'] == fingerprint(value) and set(record['files']) == {'pdf_zh', 'report'}
                and set(record['entries']) == set(value['pending_translations']), '校译版本与原统计不符')
        value = dict(value, translation_revision=record, pending_translation_terms=[], pending_translations=[])
    return folder, value
