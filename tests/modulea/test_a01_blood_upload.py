"""验证入血上传从实际工作簿追溯原行，并保留同名异构体等待核条目。"""
from io import BytesIO
from unittest import TestCase

from contracts import ContractError
from modulea.core.a01_upload import keep_archived_entries, parse_blood_workbook
from openpyxl import Workbook


class BloodUploadTests(TestCase):
    def workbook(self, rows):
        book = Workbook()
        sheet = book.active
        sheet.title = '药材-入血成分'
        for row in rows:
            sheet.append(row)
        stream = BytesIO()
        book.save(stream)
        return stream.getvalue()

    def test_dedup_keeps_source_rows_and_conflicting_identifiers_pending(self):
        data = self.workbook([
            ['药材', '入血成分', '文献来源', '归属依据备注', 'PubChem CID'],
            ['黄芪', '化合物A', '文献甲', '大鼠血浆', '123'],
            ['黄芪', '化合物A', '文献乙', '大鼠血浆', '234'],
            ['黄芪', '新化合物', '文献乙', None, '345'],
        ])
        rows = parse_blood_workbook(data, {})
        self.assertEqual(rows[0]['source_rows'], [2, 3])
        self.assertEqual(rows[0]['literature'], '文献甲；文献乙')
        self.assertEqual(rows[0]['pubchem_cids'], [])
        self.assertEqual(rows[1]['pubchem_cids'], ['345'])

    def test_inflated_dimension_is_ignored_but_extra_records_are_rejected(self):
        from zipfile import ZipFile
        raw = self.workbook([['入血成分', '文献来源'], ['A', 'B']])
        target = BytesIO()
        with ZipFile(BytesIO(raw)) as source, ZipFile(target, 'w') as output:
            for name in source.namelist():
                output.writestr(name, source.read(name).replace(b'A1:B2"', b'A1:B1048576"'))
        self.assertEqual(parse_blood_workbook(target.getvalue(), {})[0]['name'], 'A')
        with self.assertRaises(ContractError):
            parse_blood_workbook(self.workbook([['入血成分', '文献来源']] + [['A', 'B']] * 2001), {})

    def test_missing_columns_rejected(self):
        with self.assertRaises(ContractError):
            parse_blood_workbook(self.workbook([['无关字段'], ['xxx']]), {})

    def test_same_original_fills_only_previously_missing_rows(self):
        raw = self.workbook([
            ['药材', '入血成分', '文献来源'],
            ['黄芪', '原名称A', '文献甲'],
            ['白术', '未核实B', '文献乙'],
        ])
        incoming = parse_blood_workbook(raw, {})
        existing = dict(incoming[0], name='核实后的正式名称', pubchem_cids=['1'], status='candidate')
        merged = keep_archived_entries(incoming, [existing])
        self.assertEqual([row['name'] for row in merged], ['核实后的正式名称', '未核实B'])
        self.assertEqual(merged[0]['pubchem_cids'], ['1'])
        self.assertEqual(merged[1]['pubchem_cids'], [])
        self.assertIsNone(keep_archived_entries(incoming, merged))
