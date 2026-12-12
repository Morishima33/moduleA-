"""独立 A05 的上传边界、身份核对、完整统计复算及报告筛选回归。"""
from copy import deepcopy
from importlib.util import find_spec
import io
from math import comb
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from contracts import ContractError
from modulea.core import independent_a05 as model
from modulea.api import independent_a05 as api
from modulea.api.errors import ApiError


HGNC = (
    'hgnc_id\tsymbol\tprev_symbol\talias_symbol\tensembl_gene_id\tuniprot_ids\tstatus\tentrez_id\n'
    'HGNC:1\tGENEA\t\tALIAS\tENSG00001\t\tApproved\t1\n'
    'HGNC:2\tGENEB\t\t\tENSG00002\t\tApproved\t2\n'
).encode()


class IndependentA05Test(unittest.TestCase):
    """使用虚构数据验证新入口和科学结果的关键边界。"""

    @unittest.skipUnless(find_spec('openpyxl'), '需要本机科学解释器的 openpyxl')
    def test_workbook_requires_explicit_sheet_and_archived_bytes(self):
        from openpyxl import Workbook

        workbook = Workbook()
        workbook.active.title = '另一个集合'
        workbook.active.append(('GENEB',))
        sheet = workbook.create_sheet('C ∩ F ✅️')
        for row in [('HGNC编号', '符号'), ('HGNC:1', 'GENEA'), ('HGNC:1', 'ALIAS'),
                    ('HGNC:2', 'GENEA'), ('HGNC:2', '=A1')]:
            sheet.append(row)
        stream = io.BytesIO()
        workbook.save(stream)
        raw = stream.getvalue()
        with TemporaryDirectory() as directory:
            settings = SimpleNamespace(runtime_dir=Path(directory))
            upload = model.upload_workbook(settings, 'study_fixture', '输入.xlsx', raw)
            self.assertEqual(upload['sheets'], ['另一个集合', 'C ∩ F ✅️'])
            folder = model.scope(settings, 'study_fixture') / 'uploads' / upload['upload_id']
            index = model.read_json(folder / 'upload.json')
            actual = model.read_checked(folder, index['file'])
            self.assertEqual(actual, raw)
            body = dict(sheet='C ∩ F ✅️', gene_column='B', id_column='A', header_row=1)
            targets, audit = model.map_genes(model.read_excel(actual, body), HGNC)
            self.assertEqual(targets, [{'target_id': 'HGNC:1', 'symbol': 'GENEA'}])
            self.assertEqual([row['line'] for row in audit], [2, 3, 4, 5])
            self.assertEqual([row['status'] for row in audit], ['matched', 'duplicate', 'ambiguous_or_conflicting', 'unmapped'])
            with self.assertRaisesRegex(ContractError, '所选工作表'):
                model.read_excel(actual, dict(body, sheet='其他文件的工作表'))
            (folder / 'original.xlsx').write_bytes(b'changed')
            with self.assertRaisesRegex(ContractError, '校验失败'):
                model.read_checked(folder, index['file'])

    def test_paste_normalizes_deduplicates_and_preserves_issues(self):
        rows = model.read_paste('GENEA, ALIAS\nHGNC:2；NONEXISTENT\n27')
        targets, evidence = model.map_genes(rows, HGNC)
        self.assertEqual([row['symbol'] for row in targets], ['GENEA', 'GENEB'])
        self.assertEqual([row['status'] for row in evidence], ['matched', 'duplicate', 'matched', 'unmapped', 'unmapped'])
        self.assertEqual([row['line'] for row in evidence], [1, 1, 2, 2, 3])

    @unittest.skipUnless(find_spec('openpyxl'), '需要本机科学解释器的 openpyxl')
    def test_excel_reads_distant_columns_once_and_preserves_sparse_row_numbers(self):
        from openpyxl import Workbook
        from openpyxl.worksheet._reader import WorkSheetParser

        workbook = Workbook()
        sheet = workbook.active
        sheet['XFD3'] = 'HGNC:1'
        sheet['A8'] = 'GENEB'
        sheet['B8'] = '=A8'
        sheet['XFD8'] = '=B8'
        stream = io.BytesIO()
        workbook.save(stream)
        raw = stream.getvalue()
        parsed = []
        original = WorkSheetParser.parse

        def counted(parser):
            parsed.append(parser)
            return original(parser)

        body = dict(sheet='Sheet', gene_column='A', id_column='XFD', header_row=1)
        with patch.object(WorkSheetParser, 'parse', counted), patch.object(model, 'workbook_sheets') as sheets:
            rows = model.read_excel(raw, body, uploaded_sheets=['Sheet'])
            sheets.assert_not_called()
        self.assertEqual(len(parsed), 1)
        self.assertEqual(rows[0], (3, '', 'HGNC:1', ''))
        self.assertEqual(rows[1][:3], (8, 'GENEB', '=B8'))
        self.assertIn('公式', rows[1][3])
        self.assertEqual(model.read_excel(raw, dict(body, id_column='')), [(8, 'GENEB', '', '')])

    def test_kegg_filter_after_bh_preserves_raw_statistics_and_ranks(self):
        rows = [
            {'ID': 'hsa00001', 'Description': 'Disease', 'p.adjust': .001},
            {'ID': 'hsa00002', 'Description': 'Unclassified', 'p.adjust': .002},
            {'ID': 'hsa00003', 'Description': 'Mechanism - Homo sapiens (human)', 'p.adjust': .003},
        ]
        tables = {group.lower() + '_significant': rows if group == 'KEGG' else [] for group in model.GROUPS}
        original = deepcopy(tables)
        catalog = {'source_url': 'https://www.kegg.jp/kegg/pathway.html', 'snapshot_date': '2026-10-19',
                   'pathways': {'00001': [{'category': 'Cellular Processes'}, {'category': 'Human Diseases'}],
                                '00003': [{'category': 'Cellular Processes'}]}}
        lexicon = {'hsa00003': {'english': 'Mechanism', 'zh': '机制', 'source': 'fixture'}}
        report, kegg, decisions = model.report_selection(tables, catalog, lexicon)
        self.assertEqual(tables, original)
        self.assertEqual([row['ID'] for row in report['KEGG']], ['hsa00003'])
        self.assertEqual((report['KEGG'][0]['rank'], report['KEGG'][0]['original_rank'],
                          report['KEGG'][0]['p.adjust'], report['KEGG'][0]['description_zh']), (1, 3, .003, '机制'))
        self.assertEqual((kegg['original'], kegg['excluded'], kegg['retained'], kegg['unresolved']), (3, 1, 1, 1))
        self.assertEqual(decisions['hsa00001']['decision'], 'exclude')

    @unittest.skipUnless(find_spec('openpyxl'), '需要本机科学解释器的 openpyxl')
    def test_excel_contains_all_original_significant_kegg_decisions(self):
        from openpyxl import load_workbook
        from modulea.core.independent_a05_artifacts import write_report

        raw = [
            {'ID': 'hsa00001', 'Description': 'Disease', 'pvalue': .0001, 'p.adjust': .001,
             'Count': 3, 'GeneRatio': '3/7', 'BgRatio': '3/50', 'qvalue': .001, 'gene_symbols': 'A/B/C', 'geneID': '1/2/3'},
            {'ID': 'hsa00002', 'Description': 'Unknown', 'pvalue': .0002, 'p.adjust': .002},
            {'ID': 'hsa00003', 'Description': 'Pathway', 'pvalue': .0003, 'p.adjust': .003},
        ]
        tables = {g.lower() + '_significant': raw if g == 'KEGG' else [] for g in model.GROUPS}
        catalog = {'source_url': 'fixture', 'snapshot_date': '2026-12-12',
                   'pathways': {'00001': [{'category': 'Cellular Processes'}],
                                '00003': [{'category': 'Human Diseases'}]}}
        reports, kegg, annotations = model.report_selection(tables, catalog, {})
        rows = [dict(model.translate(row, {}), english=model.english(row), classification=annotations[row['ID']])
                for row in raw]
        result = dict(kegg=kegg, groups=[], pending_translations=['hsa00001'],
                      input=dict(input_count=1, mapped_count=1, duplicate_count=0, issue_count=0))
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'output.xlsx'
            write_report(path, result, reports, [], rows)
            workbook = load_workbook(path, read_only=True)
            try:
                records = list(workbook['KEGG 显著性全表'].values)[1:]
                display_ids = [row[2] for row in list(workbook['KEGG 报告'].values)[1:]]
            finally:
                workbook.close()
        self.assertEqual(display_ids, ['hsa00001'])
        self.assertEqual([row[1] for row in records], [row['ID'] for row in raw])
        self.assertEqual([row[4:6] for row in records], [(r['pvalue'], r['p.adjust']) for r in raw])
        self.assertEqual([row[7] for row in records], ['报告保留', '分类待核（暂不展示）', '报告排除'])
        self.assertIn('Human Diseases', records[2][8])

    @unittest.skipUnless(find_spec('scipy') and find_spec('numpy'), '需要本机科学解释器的 SciPy')
    def test_independent_validation_rejects_modified_bh_and_missing_skipped_term(self):
        background = {str(i) for i in range(1, 21)}
        effective = {str(i) for i in range(1, 6)}
        hit = {'ID': 'eligible', 'Count': 5, 'GeneRatio': '5/5', 'BgRatio': '10/20',
               'geneID': '/'.join(sorted(effective)), 'pvalue': comb(10, 5) / comb(20, 5)}
        hit['p.adjust'] = hit['pvalue']
        annotations = [{'id': 'eligible', 'genes': sorted(str(i) for i in range(1, 11))},
                       {'id': 'skipped', 'genes': sorted(str(i) for i in range(11, 21))}]
        source = {'annotations': dict.fromkeys(model.GROUPS, annotations)}
        tables = {'identity_mapping': [{'entrez_id': gene} for gene in effective]}
        for group in model.GROUPS:
            g = group.lower()
            for key, genes in [('background', background), ('effective', effective), ('missing', set())]:
                tables[g + '_' + key] = [{'entrez_id': gene} for gene in genes]
            for key in ('all', 'significant', 'display'):
                tables[g + '_' + key] = [deepcopy(hit)]
            tables[g + '_skipped'] = [{'ID': 'skipped', 'Size': 10, 'Count': 0}]
        self.assertEqual([row['significant'] for row in model.verified_statistics(tables, source)], [1] * 4)
        bad = deepcopy(tables)
        bad['kegg_all'][0]['p.adjust'] = .01
        with self.assertRaisesRegex(ContractError, 'BH 校正'):
            model.verified_statistics(bad, source)
        bad = deepcopy(tables)
        bad['bp_skipped'] = []
        with self.assertRaisesRegex(ContractError, '未检验条目'):
            model.verified_statistics(bad, source)

    def test_result_never_exposes_different_study_or_unfinished_task(self):
        app = SimpleNamespace(kernel=SimpleNamespace(read_workflow=lambda: SimpleNamespace(load=lambda sid: {})),
                              tasks=SimpleNamespace(get=lambda tid: dict(study_id='study_x', kind=model.TASK_KIND,
                                                                         state='running')))
        with self.assertRaises(ApiError) as wrong:
            api.result(app, None, 'study_y', 'task_x')
        self.assertEqual(wrong.exception.status, 404)
        with self.assertRaises(ApiError) as pending:
            api.result(app, None, 'study_x', 'task_x')
        self.assertEqual(pending.exception.status, 409)
