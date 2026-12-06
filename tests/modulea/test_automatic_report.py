"""自动双报告验证真实归档、缺项文案和下载完整性。"""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock

from docx import Document

from contracts import ContractError
from modulea.core import automatic_report
from storage import new_id, verified_file
from workflow import Workflow


class AutomaticReportTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.workflow = Workflow(directory.name)
        self.sid = self.workflow.create({
            'formula': '方剂甲', 'herbs': '药材甲', 'disease': '病例甲', 'disease_scope': '限本病',
            'operator': '隔离测试', 'species': 9606, 'analysis_purpose': 'workflow_test',
        }, kind='contract_test')
        self.manifest = self.workflow.load(self.sid)
        self.home = self.workflow.location(self.sid)
        self.run_id = new_id('autorun')
        self.snapshot = {
            'state': 'partial', 'study_label_zh': '方剂甲 与 病例甲',
            'stages': [
                {'stage': 'A00', 'state': 'reused', 'run_id': self.manifest['current']['A00'],
                 'reason_zh': '使用已保存的登记', 'counts': {}},
                {'stage': 'A02', 'state': 'failed', 'run_id': None, 'reason_zh': '疾病原件缺失', 'counts': {},
                 'evidence': [{'label_zh': '缺项', 'text': '缺少原始五库资料'}]},
                {'stage': 'A03', 'state': 'blocked', 'run_id': None, 'reason_zh': '等待 A02', 'counts': {}},
            ],
        }

    def test_partial_produces_both_files_and_reads_idempotently(self):
        manifest_before = (self.home / 'manifest.json').read_bytes()
        record = automatic_report.publish(self.workflow, self.manifest, self.run_id, self.snapshot)
        self.assertEqual(record['state'], 'partial')
        self.assertEqual(automatic_report.read(self.workflow, self.manifest, self.run_id, record), record)
        self.assertEqual(automatic_report.publish(self.workflow, self.manifest, self.run_id, self.snapshot), record)
        refs = record['files']
        self.assertEqual([Path(ref['path']).name for ref in refs], ['主报告.docx', '简略版.docx'])
        for ref in refs:
            document = Document(verified_file(self.home, ref))
            paragraphs = '\n'.join(row.text for row in document.paragraphs)
            table_content = '\n'.join(cell.text for table in document.tables for row in table.rows for cell in row.cells)
            self.assertIn('部分结果', paragraphs)
            self.assertIn('疾病原件缺失', table_content)
            self.assertIn('等待 A02', table_content)
            if ref['role'] == 'main_report':
                self.assertIn('缺少原始五库资料', table_content)
        self.assertEqual((self.home / 'manifest.json').read_bytes(), manifest_before)

    def test_rejects_mismatched_run_and_modified_reports(self):
        invalid = deepcopy(self.snapshot)
        invalid['stages'][0]['stage'] = 'A02'
        with self.assertRaises(ContractError):
            automatic_report.publish(self.workflow, self.manifest, self.run_id, invalid)
        record = automatic_report.publish(self.workflow, self.manifest, self.run_id, self.snapshot)
        with self.assertRaises(ContractError):
            automatic_report.read(self.workflow, self.manifest, new_id('autorun'), record)
        verified_file(self.home, record['files'][0]).write_bytes(b'tampered')
        with self.assertRaises(ContractError):
            automatic_report.read(self.workflow, self.manifest, self.run_id, record)

    def test_preparation_predecessor_must_match_current_qualification_record(self):
        original, qualified = new_id('run'), new_id('run')
        source_ref = {'path': 'original.json', 'sha256': 'original'}
        manifest = {'current': {'A06_PREP': qualified}, 'runs': {
            original: {'run_file': source_ref, 'result_file': {'path': 'original_result.json'}},
            qualified: {'result_file': {'path': 'qualification_result.json'}},
        }}
        workflow = Mock()
        run = workflow.run.return_value = {
            'module_id': 'A06_PREP', 'config': {'version': 'A06.system_qualification.3'},
            'inputs': {'source_preparation_run': source_ref},
        }
        self.assertEqual(automatic_report._effective_run(workflow, manifest, 'A06_PREP', original), qualified)
        with self.assertRaises(ContractError):
            automatic_report._effective_run(workflow, manifest, 'A06_QUALIFY', original)
        run['inputs']['source_preparation_run'] = dict(source_ref, sha256='replaced')
        with self.assertRaises(ContractError):
            automatic_report._effective_run(workflow, manifest, 'A06_PREP', original)
