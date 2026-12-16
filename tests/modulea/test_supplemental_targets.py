"""仅为扩展集合建立交集，不重复计算方剂基因或丢弃疾病记录。"""
from unittest import TestCase
from unittest.mock import Mock, patch
from contextlib import nullcontext
from tempfile import TemporaryDirectory
from pathlib import Path
from types import SimpleNamespace

from contracts import ContractError, fingerprint
from storage import file_record, write_json
from modulea.core import independent_a05 as analysis, supplemental_targets as supplements
from modulea.api.supplemental_targets import _completed_analysis
from modulea.core.supplemental_targets import compare


class SupplementalTargetsTests(TestCase):
    def test_reuses_existing_target_and_labels_new_disease_overlap(self):
        original, extended, rows = compare(
            {'HGNC:1', 'HGNC:2'}, {'HGNC:2', 'HGNC:3'},
            [{'target_id':'HGNC:2'}, {'target_id':'HGNC:3'}, {'target_id':'HGNC:4'}],
        )
        self.assertEqual((original['intersection'], extended['intersection']), (1,2))
        self.assertEqual((original['formula'], extended['formula']), (2,4))
        self.assertEqual([row['already_in_formula'] for row in rows], [True,False,False])
        self.assertEqual([row['in_disease'] for row in rows], [True,True,False])


class SupplementEnrichmentTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.settings = SimpleNamespace(data_root=self.home, runtime_dir=self.home)
        self.current = dict(A00='zero', A01='one', A02='two')
        self.manifest = dict(study_id='case', current=self.current, runs={})
        for rid in self.current.values():
            path = self.home / rid
            path.write_bytes(rid.encode())
            ref = file_record(self.home, path, 'source')
            self.manifest['runs'][rid] = dict(run_file=ref, result_file=ref)
        self.receipt = dict(schema='ModuleA.a03_supplemental_targets.1', revision_id='rev', runs=self.current,
                            input_hash=fingerprint(supplements.binding(self.manifest)), pending=[],
                            extended=dict(intersection=1), intersection=[dict(target_id='HGNC:1', symbol='ABC')])
        self.save()
        self.workflow = Mock()
        self.workflow.load.return_value = self.manifest
        self.workflow.handoff_read_cache.side_effect = nullcontext
        self.workflow.location.return_value = self.home
        self.workflow.active.return_value = True
        self.workflow.latest_review.return_value = None
        self.workflow.run.return_value = dict(artifact_id='artifact')
        self.workflow.result.return_value = dict(tables=dict(normalized_compound_targets=[]),
                                                 summary=dict(mapping_snapshot='map'))
        for target, value in [('modulea.core.kernel.Kernel.workflow', self.workflow),
                              ('modulea.core.supplemental_targets.load_snapshot', (SimpleNamespace(digest='map'), {}))]:
            override = patch(target, return_value=value)
            override.start()
            self.addCleanup(override.stop)

    def save(self):
        path = self.home / (fingerprint(self.receipt) + '.json')
        write_json(path, self.receipt)
        self.manifest[supplements.ROOT_KEY] = [file_record(self.home, path, 'preview')]

    def submit(self, **extra):
        return analysis.input_request(self.settings, 'case', dict(mode='supplement', revision_id='rev', **extra))

    def test_server_owns_input_and_pins_preview(self):
        for name in (analysis.SOURCE_INDEX, analysis.HGNC_META):
            path = self.home / name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(b'{}')
        job = self.submit()
        self.assertEqual(job['preview_hash'], fingerprint(self.receipt))
        self.assertNotIn('intersection', job)
        with self.assertRaises(ContractError):
            self.submit(intersection=['HGNC:123'])
        self.receipt['source'] = 'replacement'
        self.save()
        with self.assertRaises(ContractError):
            supplements.enrichment_receipt(self.settings, 'case', 'rev', job['preview_hash'])

    def test_source_damage_or_changed_review_is_blocked(self):
        self.workflow.latest_review.return_value = dict(decision='rejected')
        with self.assertRaises(ContractError):
            supplements.enrichment_receipt(self.settings, 'case', 'rev', fingerprint(self.receipt))
        self.workflow.latest_review.return_value = None
        self.manifest['reviews'] = ['later']
        with self.assertRaises(ContractError):
            self.submit()
        self.manifest['reviews'] = []
        (self.home / 'one').write_bytes(b'bad')
        with self.assertRaises(ContractError):
            self.submit()

    def test_stale_pending_empty_duplicate_or_wrong_count(self):
        genes = self.receipt['intersection']
        for change in (dict(revision_id='obsolete'), dict(pending=['unknown']), dict(intersection=[]),
                       dict(intersection=genes * 2, extended=dict(intersection=2)), dict(extended=dict(intersection=2))):
            with self.subTest(change=change):
                with patch.dict(self.receipt, change):
                    self.save()
                    with self.assertRaises(ContractError):
                        self.submit()

    def test_only_matching_finished_task_is_linked_and_attachment_is_checked(self):
        app = Mock(settings=self.settings)
        job = dict(task_id='task', study_id='case', kind=analysis.TASK_KIND, state='succeeded')
        app.tasks.list.return_value = [dict(job, study_id='other'), job]
        folder = analysis.scope(self.settings, 'case') / 'runs' / 'task'
        folder.mkdir(parents=True)
        path = folder / 'original.json'
        write_json(path, self.receipt)
        source = dict(mode='supplement', revision_id='rev', preview_hash=fingerprint(self.receipt),
                      sha256=file_record(folder, path, 'preview')['sha256'])
        write_json(folder / 'result.json', dict(task_id='task', protocol=analysis.VERSION,
                                               input=source, files=dict.fromkeys(analysis.FILES)))
        self.assertEqual(_completed_analysis(app, 'case', self.receipt), 'task')
        self.assertIsNone(_completed_analysis(app, 'case', dict(self.receipt, revision_id='other')))
        path.write_bytes(b'{}')
        with self.assertRaises(ContractError):
            analysis.get_result(self.settings, 'case', 'task')
