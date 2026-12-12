"""将用户上传的入血证据表整理成来源可追溯的 A01 候选。"""
from collections import defaultdict
from io import BytesIO
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile, ZipFile

from contracts import ContractError, require


def parse_blood_workbook(raw, known_sources):
    """按确切源编号关联，同名但结构不明的条目保留待核，原始工作表不改写。"""
    from openpyxl import load_workbook

    require(0 < len(raw) <= 4 * 1024 * 1024, '入血成分 Excel 不得超过 4 MiB')
    try:
        with ZipFile(BytesIO(raw)) as archive:
            members = archive.infolist()
            require(len(members) <= 150 and sum(item.file_size for item in members) <= 24 * 1024 * 1024,
                    'Excel 解压后超出允许大小')
    except BadZipFile:
        require(False, '请选择有效的 .xlsx 入血成分表')
    try:
        book = load_workbook(BytesIO(raw), read_only=True, data_only=True, keep_links=False)
    except (ValueError, OSError, KeyError, BadZipFile, ParseError):
        require(False, '入血成分 Excel 无法读取')
    try:
        sheet = book['药材-入血成分'] if '药材-入血成分' in book.sheetnames else book.active
        require(sheet is not None and (sheet.max_column or 0) <= 64,
                '入血成分表最多 2000 条记录、64 列')
        # 部分导出器把整张空白区域也计入维度。读取实际行且不截断第 2001 条。
        sheet.reset_dimensions()
        rows = sheet.iter_rows(max_col=64, values_only=True)
        keys = [_text(value) for value in next(rows, ())]
        require(keys.count('入血成分') == keys.count('文献来源') == 1, '入血成分表第一行须包含「入血成分」和「文献来源」')
        groups = defaultdict(list)
        for number, values in enumerate(rows, 2):
            require(number <= 2001, '入血成分表最多 2000 条记录、64 列')
            row = {field: _text(value) for field, value in zip(keys, values) if field}
            name = row['入血成分']
            if not name and not row['文献来源']:
                continue
            require(name and row['文献来源'], 'Excel 第 ' + str(number) + ' 行缺少成分或文献来源')
            groups[name].append((number, row))
    except (IndexError, BadZipFile, ParseError) as error:
        raise ContractError('入血成分 Excel 行数据无法读取') from error
    finally:
        book.close()
    require(groups, '没有读取到入血证据记录')
    entries = []
    for index, (name, items) in enumerate(groups.items(), 1):
        candidates = set()
        refs = set()
        note = []
        rejected_ref = False
        for _, row in items:
            cid = row.get('PubChem CID', '')
            if cid:
                require(cid.isascii() and cid.isdigit() and int(cid) > 0, 'PubChem CID 应为正整数')
                candidates.add(cid)
            db, identifier = row.get('来源库', ''), row.get('来源编号', '')
            if db or identifier:
                matched = known_sources.get((db, identifier), set())
                if len(matched) == 1:
                    refs.add((db, identifier))
                else:
                    rejected_ref = True
            snippet = ' · '.join(row.get(field, '') for field in ('药材', '原型或代谢', '归属依据备注') if row.get(field))
            if snippet and snippet not in note:
                note.append(snippet)
        joined = {compound for key in refs for compound in known_sources[key]}
        conflict = len(candidates) > 1 or len(joined) > 1 or rejected_ref
        if conflict:
            note.append('来源编号不一致或无法唯一核实，保留待核')
        elif not refs and not candidates:
            note.append('缺少可唯一核实的结构或来源编号，保留待核')
        entries.append({
            'index': index, 'name': name, 'source_rows': [number for number, _ in items],
            'literature': '；'.join(dict.fromkeys(row['文献来源'] for _, row in items)),
            'reason': '；'.join(note) or '按本研究原始来源编号核对',
            'archive_sources': [{'database': db, 'source_id': identifier} for db, identifier in sorted(refs)] if not conflict else [],
            'pubchem_cids': sorted(candidates) if not conflict else [], 'links': [],
        })
    return entries


def _text(value):
    """限制单元格长度，原始值仍保存在随附的工作簿。"""
    text = str(value if value is not None else '').strip()
    require(len(text) <= 4000, '入血成分表含超过 4000 字的单元格')
    return text


def keep_archived_entries(incoming, archived):
    """同一原表补录未登记的条目，已核关联与候选沿用原证据。"""
    from .blood_component_evidence import FIELDS

    covered_rows = {number for row in archived for number in row['source_rows']}
    existing_names = {row['name'] for row in archived}
    pending = [row for row in incoming if row['name'] not in existing_names
               and covered_rows.isdisjoint(row['source_rows'])]
    if not pending:
        return None
    next_index = max((row['index'] for row in archived), default=0)
    existing = [{key: row[key] for key in FIELDS} for row in archived]
    return existing + [dict(row, index=next_index + i) for i, row in enumerate(pending, 1)]
