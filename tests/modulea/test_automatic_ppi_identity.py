"""系统 PPI 自动补查复用严谨判定，完全离线测试。"""
import hashlib
import json
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from contracts import ContractError, fingerprint
from science_modules.a04 import automatic_identity as automatic, plan_flow
from science_modules.analysis_protocol import compile_plan


class AutomaticPpiIdentityTests(TestCase):
    def test_resolves_unique_evidence_and_keeps_unsuccessful_queries_unresolved(self):
        raw = (b'hgnc_id\tsymbol\tprev_symbol\tuniprot_ids\tensembl_gene_id\n'
               b'HGNC:1\tAAA\t\tAAA1\t\nHGNC:2\tBBB\t\tBBB2\t\nHGNC:3\tCCC\t\tCCC3\t\n')
        genes = [{'target_id': f'HGNC:{i}', 'symbol': symbol} for i, symbol in enumerate(('AAA', 'BBB', 'CCC'), 1)]
        parent = {'study_id': 'isolated', 'run_id': 'intersection', 'summary': {},
                  'tables': {'intersection_targets': genes}}
        plan = {'plan_id': 'saved', 'study_id': 'isolated', 'plan': compile_plan({'mode': 'personalized'})}

        def response(method, parameters, rows):
            body = json.dumps(rows)
            return {'url': plan_flow.BASE + method, 'params': parameters, 'response_text': body,
                    'response_sha256': fingerprint(body), 'retrieved_at': 'test'}

        def initial(method, parameters, opener=None):
            rows = [{'queryIndex': 2, 'queryItem': 'CCC', 'ncbiTaxonId': 9606,
                     'preferredName': 'CCC', 'stringId': '9606.c'}]
            return response(method, parameters, rows)

        with patch.object(plan_flow, 'request', side_effect=initial):
            original = plan_flow.fetch(genes, plan['plan'])
        summary, tables = plan_flow.evaluate(genes, original, plan['plan'])
        summary['analysis_plan_id'] = plan['plan_id']

        def probe(method, parameters):
            if parameters['identifiers'] == 'AAA1':
                return response(method, parameters, [{'queryIndex': 0, 'queryItem': 'AAA1', 'ncbiTaxonId': 9606,
                                                      'preferredName': 'AAA', 'stringId': '9606.a'}])
            if method == 'network':
                self.assertEqual(parameters['required_score'], 900)
                return response(method, parameters, [{'stringId_A': '9606.a', 'stringId_B': '9606.c',
                                                      'score': .99, 'ncbiTaxonId': 9606}])
            raise ContractError('隔离测试超时')

        with (patch.object(automatic, '_snapshot', return_value=raw),
              patch('ppi_identity.SNAPSHOT', hashlib.sha256(raw).hexdigest()),
              patch.object(automatic, 'request', side_effect=probe)):
            merged, projected, bundle = automatic.compute(Path('.'), parent, summary, tables, original, plan)
            self.assertEqual(automatic.evaluate(Path('.'), parent, bundle, plan), (merged, projected))
            self.assertEqual(merged['合格边数'], 1)
            self.assertTrue(merged['handoff_blocked'])
            self.assertEqual([row['symbol'] for row in projected['identity_issues']], ['BBB'])
            self.assertEqual([row['symbol'] for row in projected['identity_adjustments']], ['AAA'])
            self.assertEqual(projected['ppi_exclusions'], [])
            self.assertEqual([row['query_state'] for row in bundle['responses']].count('query_failed'), 1)
            bundle['responses'][0]['response_text'] = '[]'
            with self.assertRaises(ContractError):
                automatic.evaluate(Path('.'), parent, bundle, plan)
