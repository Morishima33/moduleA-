"""使用隔离模型响应核验后台范围分批和自动排除。"""
import unittest
from unittest.mock import Mock, call, patch

from modulea.core import a02_ai as core


def _row(index, term):
    return {'scope_id': f'group-{index}', 'database': 'PharmGKB', 'disease_term': term,
            'disease_id': f'X{index}', 'source_url': '/source'}


def _bound(rows):
    return {'rows': rows, 'identity': {'mesh_id': 'D001249', 'preferred_term': 'Asthma',
                                       'entry_terms': ['Bronchial Asthma']}}


class A02BatchReviewTest(unittest.TestCase):
    def test_all_rows_context_keeps_ineligible_pending_groups_but_not_saved_decisions(self):
        rows = [_row(index, f'Condition {index}') for index in range(core.MAX_ROWS + 1)]
        rows.extend([_row(25, 'x' * 301), _row(26, 'Already resolved')])
        decisions = [row | {'raw_scope': 'pending', 'effective_scope': 'pending',
                            'action': 'deferred', 'authority_kind': 'system_validation'} for row in rows]
        decisions[-1].update(action='include', effective_scope='direct')
        workflow = Mock()
        workflow.load.return_value = {'current': {'A00': 'a00', 'A02': 'a02'}}
        workflow._analysis_plan_records.return_value = [{'expected_a00': 'a00', 'plan_id': 'p',
                                                          'plan': {'mode': 'personalized'}}]
        workflow.result.side_effect = lambda manifest, run: ({'summary': {}} if run == 'a00' else {
            'tables': {'scope_system_decisions': decisions}, 'sources': []})
        with patch.object(core, 'validate_mesh_identity', return_value=_bound([])['identity']):
            manual = core.context(workflow, 'study')
            background = core.context(workflow, 'study', all_rows=True)
        self.assertEqual(len(manual['rows']), core.MAX_ROWS)
        self.assertEqual(len(background['rows']), background['pending_count'])
        self.assertEqual(background['rule_verified_count'], 1)
        self.assertEqual(background['rows'][-1]['disease_term'], 'x' * 301)
        self.assertNotEqual(manual['expected_input_hash'], background['expected_input_hash'])

    def test_two_blind_passes_preserve_order_and_disputed_candidates(self):
        rows = [_row(index, f'Condition {index}') for index in range(core.BATCH_ROWS + 2)]
        rows[2]['disease_term'] = 'Severe Asthma'
        rows[3]['disease_term'] = 'Asthma and Rhinitis'
        rows[4]['disease_term'] = ''
        rows[5]['source_url'] = None
        rows[7]['disease_term'] = 'x' * 301
        rows[8]['disease_id'] = 'D001249'
        calls = []

        def request(config, bound, diagnostics, *, prompt, timeout, completion_tokens):
            sent = bound['rows']
            self.assertGreater(len(sent), 0)
            self.assertLessEqual(len(sent), core.BATCH_ROWS)
            self.assertEqual(timeout, core.BATCH_TIMEOUT_SECONDS)
            self.assertEqual(completion_tokens, core.BATCH_COMPLETION_TOKENS)
            self.assertTrue(all('suggestion' not in row for row in sent))
            calls.append((prompt, [row['scope_id'] for row in sent]))
            returned = []
            for row in sent:
                suggestion = 'outside'
                evidence = f"「{row['disease_term']}」涉及消化道细菌感染，「Asthma」涉及慢性气道炎症与气流受限。"
                if row['scope_id'] == 'group-1' and prompt == core.VERIFY_PROMPT:
                    suggestion, evidence = 'subtype', '可能为同类疾病的亚型。'
                if row['scope_id'] == 'group-6':
                    evidence = f"{row['disease_term']} 与 Asthma 不同疾病，不属于本病范围。"
                returned.append(row | {'suggestion': suggestion, 'reason_zh': evidence,
                                       'label_zh': core.LABELS[suggestion]})
            return returned

        callback = Mock()
        with patch.object(core, 'request_suggestions', side_effect=request):
            results = core.batch_review(_bound(rows), object(), progress=callback)
        self.assertEqual([row['scope_id'] for row in results], [row['scope_id'] for row in rows])
        self.assertEqual([prompt for prompt, _ in calls], [core.BATCH_PROMPT, core.VERIFY_PROMPT] * 2)
        self.assertTrue(results[0]['auto_exclude'])
        self.assertIn('独立复核', results[0]['reason_zh'])
        self.assertTrue(results[-1]['auto_exclude'])
        self.assertTrue(all(row['suggestion'] == 'pending' and not row['auto_exclude'] for row in results[1:9]))
        self.assertIn('可能为同类疾病的亚型', results[1]['reason_zh'])
        self.assertEqual(callback.call_args_list, [call(core.BATCH_ROWS, len(rows)), call(len(rows), len(rows))])

    def test_provider_failure_and_missing_configuration_keep_all_rows(self):
        rows = [_row(1, 'Appendicitis'), _row(2, '')]
        with patch.object(core, 'request_suggestions', return_value=[]) as request:
            disabled = core.batch_review(_bound(rows), None)
            request.assert_not_called()
            failed = core.batch_review(_bound(rows), object())
            request.assert_called_once()
        self.assertTrue(all(row['suggestion'] == 'pending' and not row['auto_exclude'] for row in disabled + failed))
        self.assertIn('未配置', disabled[0]['reason_zh'])
        self.assertIn('未返回可用建议', failed[0]['reason_zh'])

class A02AutomaticEntryTest(unittest.TestCase):
    def test_personalized_parallel_branch_stops_only_for_disputes(self):
        from modulea.tasks import a00_followup as follow
        from modulea.core import a02_batch
        manifest = {'current': {'A02': 'a02'}}
        w = Mock()
        w.run.return_value = {'config': {'version': 'A02.system_collection.1'}}
        with patch.object(follow.execution, 'ensure_parents'), patch.object(
                a02_batch, 'execute', return_value={'remaining': 4}) as check:
            text = follow.execute_parallel(lambda: w, 'study', {'run_id':'a00','plan_id':'p'},
                                           progress=Mock(), authorize=lambda _: (manifest, {}), only='A02')
        self.assertIn('A03', text)
        check.assert_called_once()
        w.execute_analysis_plan_system_stage.assert_not_called()

    def test_reading_completed_batch_does_not_resubmit(self):
        from modulea.core import a02_batch
        w = Mock()
        receipt = {'remaining': 7}
        with patch.object(a02_batch, 'eligible', return_value=True), patch.object(
                a02_batch, 'latest', return_value=receipt), patch.object(
                core, 'configuration', return_value=object()), patch.object(core, 'request_suggestions') as send:
            self.assertEqual(a02_batch.execute(w, 'study'), receipt)
            send.assert_not_called()

    def test_full_input_order_and_progress_across_batches(self):
        from modulea.core import a02_batch
        rows = [_row(i, str(i)) for i in range(34)]
        progress = Mock()
        with patch.object(core, 'batch_review', side_effect=lambda bound, cfg: bound['rows']):
            result = a02_batch.review_all(_bound(rows), object(), progress)
        self.assertEqual(result, rows)
        progress.assert_called_with(34, 34)
