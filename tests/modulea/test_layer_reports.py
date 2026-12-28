"""真实写出、下载并复读 A07 两份分层报告；跨批、篡改和错误成绩必须拦截。"""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from contracts import fingerprint
from modulea.core import layer_report
from storage import file_record, write_json


class LayerReports(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = Path(temp.name)
        self.ctx = dict(home=home, base=home/'sites', context_hash='input', archive=True, w=object())

    def build(self, job, mode, prior=None):
        home = self.ctx['home']
        folder = self.ctx['base']/job
        folder.mkdir(parents=True)

        def save(name, obj):
            path = folder/name
            write_json(path, obj)
            return file_record(home, path, 'test')

        lock = save('freeze.json', dict(report='review', context_hash='input', pockets={}, selected={}))
        bin_ref = save('tool', {})
        data = dict(lock=lock, compounds=[dict(compound_id='c')], receptors=[dict(target_id='t', symbol='GENE')],
                    rows=[dict(compound_id='c', target_id='t', score=None, state='NA', reason_zh='无合格位点')],
                    binary=bin_ref)
        scores = save('scores.json', dict(data=data, digest=fingerprint(data)))
        state = dict(job=job, mode=mode, lock=lock, scores=scores, report='review', context_hash='input',
                     state='completed')
        if prior:
            state['previous'] = save('previous.json', prior)
        return state

    def publish(self, state):
        from unittest.mock import Mock
        self.ctx['w'] = Mock()
        with patch('modulea.core.automatic_pipeline._intake', return_value=dict(formula='示例方')):
            state['reports'] = layer_report.publish(self.ctx, state, {}, 'study')
        return state

    def test_chain_and_download(self):
        from io import BytesIO
        from docx import Document
        first = self.publish(self.build('one', 'strict'))
        second = self.publish(self.build('two', 'standard', first))
        third = self.publish(self.build('three', 'extended', second))
        self.assertEqual([r['mode'] for r in layer_report.available(self.ctx, third)],
                         ['extended', 'standard', 'strict'])
        for job in ('one', 'two', 'three'):
            for kind in ('main', 'brief'):
                tag, raw, name, mime = layer_report.download(self.ctx, third, job, kind)
                self.assertEqual(tag, 'download')
                self.assertTrue(name.endswith('.docx'))
                self.assertIn('wordprocessingml', mime)
                document = Document(BytesIO(raw))
                self.assertEqual(len(document.inline_shapes), 1)
                self.assertIn('灰色 NA', ' '.join(p.text for p in document.paragraphs))
                tables = document.tables
                self.assertIn('纳入 0/1 组', tables[0].rows[1].cells[2].text)
                if kind == 'main':
                    self.assertIn('无合格位点', tables[-1].rows[1].cells[-1].text)
        for job, kind in [('unknown', 'main'), ('two', '../scores.json')]:
            with self.assertRaises(ValueError):
                layer_report.download(self.ctx, third, job, kind)
        with self.assertRaises(ValueError):
            layer_report.available(dict(self.ctx, context_hash='changed'), third)
        (self.ctx['home']/first['reports']['main']['path']).write_bytes(b'changed')
        with self.assertRaises(ValueError):
            layer_report.download(self.ctx, third, 'one', 'main')
        (self.ctx['home']/second['scores']['path']).write_bytes(b'changed')
        with self.assertRaises(ValueError):
            layer_report.download(self.ctx, third, 'two', 'brief')

    def test_score_without_pose_audit(self):
        from storage import read_json
        state = self.build('one', 'strict')
        path = self.ctx['home']/state['scores']['path']
        data = read_json(path)['data']
        data['rows'][0].update(score=-8, state='completed')
        write_json(path, dict(data=data, digest=fingerprint(data)), replace=True)
        state['scores'] = file_record(self.ctx['home'], path, 'test')
        with self.assertRaisesRegex(ValueError, '未核验'):
            self.publish(state)
