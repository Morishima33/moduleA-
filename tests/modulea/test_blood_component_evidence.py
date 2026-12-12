"""A01 literature evidence stays bound to its source run and exact A01 records."""
import tempfile
import unittest
from pathlib import Path

from contracts import ContractError
from modulea.core import blood_component_evidence as evidence


class WorkflowFixture:
    def __init__(self, root):
        self.root = root
        self.manifest = {'study_id': 'study_' + 'a' * 32, 'current': {'A01': 'run_' + 'b' * 32}, 'reviews': []}
        self.run_id = self.manifest['current']['A01']
        self.manifest['runs'] = {self.run_id: {'result_file': {'sha256': 'a' * 64}}}

    def location(self, _sid):
        return self.root

    def load(self, _sid):
        return self.manifest

    def save(self, manifest):
        self.manifest = manifest

    def result(self, manifest, run_id):
        return {'run_id': run_id, 'tables': {'component_sources': [
            {'source': 'BATMAN', 'source_id': '123', 'compound_id': 'CHEM_123'},
        ]}}


class BloodEvidenceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.workflow = WorkflowFixture(Path(temp.name))
        self.sid = self.workflow.manifest['study_id']
        first = {'index': 1, 'name': '已有成分', 'source_rows': [2], 'literature': '论文表1', 'reason': '已有来源编号',
                 'archive_sources': [{'database': 'BATMAN', 'source_id': '123'}], 'pubchem_cids': [], 'links': []}
        added = dict(first, index=2, name='新增成分', source_rows=[3], archive_sources=[], pubchem_cids=['456'])
        self.records = [first, added]

    def test_archive_reads_links_without_writing_scientific_run_and_reuses_retries(self):
        current = dict(self.workflow.manifest['current'])
        a = evidence.register(self.workflow, self.sid, self.workflow.run_id, b'workbook', self.records)
        b = evidence.register(self.workflow, self.sid, self.workflow.run_id, b'workbook', self.records)
        self.assertEqual(a, b)
        result = evidence.context(self.workflow, self.workflow.manifest, self.workflow.run_id)
        self.assertEqual((result['linked_count'], result['added_count']), (1, 1))
        self.assertEqual(result['entries'][0]['archive_sources'][0]['compound_id'], 'CHEM_123')
        self.assertEqual(result['entries'][1]['archive_sources'], [])
        self.assertEqual(self.workflow.manifest['current'], current)
        self.assertEqual(self.workflow.manifest['reviews'], [])
        self.assertIsNone(evidence.context(self.workflow, self.workflow.manifest, 'run_' + 'c' * 32))

    def test_rejects_unregistered_source_and_detects_changed_original(self):
        bad = [dict(self.records[0], archive_sources=[{'database': 'HERB', 'source_id': '123'}])]
        with self.assertRaises(ContractError):
            evidence.register(self.workflow, self.sid, self.workflow.run_id, b'workbook', bad)
        evidence.register(self.workflow, self.sid, self.workflow.run_id, b'workbook', self.records)
        original = next(self.workflow.root.rglob('original.xlsx'))
        original.write_bytes(b'changed')
        with self.assertRaises(ContractError):
            evidence.context(self.workflow, self.workflow.manifest, self.workflow.run_id)
