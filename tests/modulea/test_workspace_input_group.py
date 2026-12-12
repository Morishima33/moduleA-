"""用隔离研究核对 A01–A03 同页读取、原状态和完整指纹保护。"""
import json
import os
import threading
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import urlopen

from modulea.api.server import create_server
from modulea.api.views import Views
from modulea.config import Settings
from modulea.core.http_read_evidence import HttpReadEvidence
from modulea.devtools.demo_data import build


class WorkspaceInputGroupTests(TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        data = root / 'data'
        self.study_id = build(data)
        self.home = data / 'studies' / self.study_id
        self.server, self.app = create_server(Settings(data_root=data, runtime_dir=root / 'runtime'), 0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.close)
        self.url = f'http://127.0.0.1:{self.server.server_address[1]}/api/v1/studies/{self.study_id}/workspace?'

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def read(self, query):
        with urlopen(self.url + query, timeout=30) as response:
            return json.load(response)

    def test_all_modules_match_their_individual_views_with_one_snapshot(self):
        manifest_path = self.home / 'manifest.json'
        before = manifest_path.read_bytes()
        originals = {module: self.read('module_id=' + module) for module in ('A01', 'A02', 'A03')}
        snapshots = []
        original_snapshot = Views._snapshot

        def snapshot(views, study_id):
            snapshots.append(study_id)
            return original_snapshot(views, study_id)

        with patch.object(Views, '_snapshot', snapshot), patch.object(
                Views, '_manifest', autospec=True, side_effect=Views._manifest) as manifest:
            group = self.read('module_id=A03&input_group=1')
        self.assertEqual(snapshots, [self.study_id])
        self.assertEqual(manifest.call_count, 1)
        self.assertEqual(group['study'], originals['A03']['study'])
        self.assertEqual(group['module'], originals['A03']['module'])
        self.assertEqual(set(group['input_modules']), set(originals))
        for module, value in originals.items():
            with self.subTest(module=module):
                self.assertEqual(group['input_modules'][module], {k: value[k] for k in ('module', 'module_error')})
        self.assertEqual(manifest_path.read_bytes(), before)
        self.assertEqual(self.app.tasks.list(self.study_id), [])

    def test_group_query_rejects_incompatible_scope(self):
        for query in ('input_group=1', 'module_id=A04&input_group=1',
                      'module_id=A03&input_group=1&run_id=anything',
                      'module_id=A03&input_group=1&include_rescue=1',
                      'module_id=A03&input_group=0', 'module_id=A03&input_group=1&input_group=1'):
            with self.subTest(query=query), self.assertRaises(HTTPError) as failure:
                self.read(query)
            self.assertEqual(failure.exception.code, 422)

    def test_byte_change_with_unchanged_mtime_blocks_the_entire_group(self):
        manifest = json.loads((self.home / 'manifest.json').read_bytes())
        run_file = manifest['runs'][manifest['current']['A02']]['run_file']
        target = self.home / run_file['path']
        original_finish = HttpReadEvidence.finish

        def finish(evidence):
            stat = target.stat()
            raw = target.read_bytes()
            target.write_bytes(raw[:-1] + bytes([raw[-1] ^ 1]))
            os.utime(target, ns=(stat.st_atime_ns, stat.st_mtime_ns))
            return original_finish(evidence)

        with patch.object(HttpReadEvidence, 'finish', finish), self.assertRaises(HTTPError) as failure:
            self.read('module_id=A03&input_group=1')
        self.assertEqual(failure.exception.code, 503)
        self.assertNotIn('input_modules', json.load(failure.exception))
