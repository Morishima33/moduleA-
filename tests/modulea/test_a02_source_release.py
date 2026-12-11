import unittest

from contracts import ContractError
from science_modules.a02.source_release import release_note


class SourceReleaseTests(unittest.TestCase):
    def setUp(self):
        self.original = {'sha256': 'a' * 64, 'bytes': 500}
        self.source = {
            'database': 'OMIM', 'format': 'omim_xlsx_v2', 'version': '未知',
            'retrieved_at': '2026-12-11', 'query': 'Heart Failure',
        }

    def test_missing_release_keeps_original_metadata_and_snapshot(self):
        note = release_note(self.source, self.original)
        self.assertEqual(note['version'], '未知')
        self.assertEqual(note['source_sha256'], self.original['sha256'])
        self.assertEqual(note['retrieved_at'], '2026-12-11')
        self.assertEqual(note['query'], 'Heart Failure')
        self.assertEqual(self.source['version'], '未知')
        self.assertIsNotNone(release_note(self.source | {'database': 'GeneCards', 'format': 'genecards_csv'},
                                          self.original))

    def test_known_release_keeps_existing_output(self):
        self.assertIsNone(release_note(self.source | {'version': 'registered release'}, self.original))

    def test_unknown_public_release_and_untraceable_original_still_block(self):
        for row in (self.source | {'database': 'OTP', 'format': 'otp_json'},
                    self.source | {'retrieved_at': '未知'}, self.source | {'query': ''},
                    self.source | {'source_status': 'query_failed'}, self.source | {'format': 'source_failure'}):
            with self.subTest(row=row), self.assertRaises(ContractError):
                release_note(row, self.original)
        with self.assertRaises(ContractError):
            release_note(self.source, self.original | {'sha256': ''})
