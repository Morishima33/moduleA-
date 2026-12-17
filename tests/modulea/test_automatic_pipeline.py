"""自动流程的独立分支、缺项和原证据复用回归。"""
import unittest
import ssl
from threading import Barrier
from urllib.error import URLError
from urllib.error import HTTPError
from urllib.request import Request
from unittest.mock import Mock, patch

from modulea.core import automatic_pipeline as automatic


class AutomationTests(unittest.TestCase):
    def test_official_backup_preferences_are_ordered_ids_only(self):
        from contracts import ContractError
        from science_modules.a06.official_structure_backups import checked_preferences

        approved = {'HGNC:11998': {'preferred': ['2OCJ_1', '9FZB_1']},
                    'HGNC:11283': {'kinase_reference': True, 'exclude': ['7NG7', '1Y57']}}
        self.assertEqual(checked_preferences(approved), approved)
        self.assertEqual(checked_preferences({'HGNC:1':{'preferred':['2OCJ_1:B']}}),
                         {'HGNC:1':{'preferred':['2OCJ_1:B']}})
        for bad in ({'HGNC:1': {'preferred': ['https://example.org']}},
                    {'HGNC:1': {'preferred': ['2OCJ_1', '2OCJ_1']}},
                    {'HGNC:1': {'preferred': ['2OCJ_1'], 'rmsd': 3}},
                    {'HGNC:1': {'kinase_reference': 'true'}}):
            with self.assertRaises(ContractError):
                checked_preferences(bad)

    def test_new_run_only_searches_backups_after_a_receptor_fails_qualification(self):
        from modulea.core.automatic_science import Stages
        from science_modules.a06.official_structure_backups import VERSION

        stages=Stages.__new__(Stages)
        policy={'version':VERSION,'include_missing':True,'priorities':{}}
        stages.intent={'a06_backup':policy}
        stages.sid='study'
        stages.tools='tools'
        stages.progress=Mock()
        stages._preparation_binding=Mock(return_value={})
        workflow=Mock()
        workflow.result.return_value={'tables':{'receptor_preparation':[
            {'target_id':'HGNC:1','state':'ready'},{'target_id':'HGNC:2','state':'NA'}]}}
        workflow.execute_analysis_plan_system_stage.return_value={'run_id':'new-prep'}
        workflow.qualify_analysis_plan_system_preparation.return_value={'run_id':'new-qualification'}
        manifest={'current':{'A06_PREP':'original-qualification'}}
        current={'config':{'version':'A06.system_qualification.3'},'run_id':'original-qualification'}
        with (patch('modulea.core.automatic_science._prime_rcsb_trust'),
              patch('modulea.core.automatic_science._configure_p2rank_java')):
            self.assertEqual(stages._backup_after_qualification(workflow,manifest,current,{'batch_id':'batch'}),
                             'new-qualification')
        request=workflow.execute_analysis_plan_system_stage.call_args.args[1]
        self.assertEqual(request['retry_from'],'original-qualification')
        self.assertEqual(request['backup_search'],policy)
        stages._preparation_binding.return_value={'backup_search':policy}
        workflow.execute_analysis_plan_system_stage.reset_mock()
        self.assertIsNone(stages._backup_after_qualification(workflow,manifest,current,{'batch_id':'batch'}))
        stages._preparation_binding.return_value={}
        workflow.result.return_value={'tables':{'receptor_preparation':[{'target_id':'HGNC:1','state':'ready'}]}}
        self.assertIsNone(stages._backup_after_qualification(workflow,manifest,current,{'batch_id':'batch'}))
        workflow.execute_analysis_plan_system_stage.assert_not_called()

    def test_explicit_official_candidates_keep_order_and_failure_evidence(self):
        from science_modules.a06 import official_structure_backups as backups

        row={'target_id':'HGNC:1','symbol':'Example'}
        fetch=Mock()
        fetch.get.side_effect=[
            ({'response':{'docs':[{'hgnc_id':'HGNC:1','status':'Approved','uniprot_ids':['P01234']}]}},{}),
            ({'primaryAccession':'P01234','organism':{'taxonId':9606},'sequence':{'value':'X'*180}},{}),
        ]
        candidate={'spec':{'pdb_id':'9FZB','chains':['A']}}
        with (patch.object(backups,'_structure',side_effect=[ValueError('结构证据不完整'),(candidate,'mmCIF')]) as inspect,
              patch.object(backups,'_hits') as search):
            result=backups.connect(row,fetch,Mock(),{'preferred':['2OCJ_1','9FZB_1']})
        self.assertEqual([entry.args[1] for entry in inspect.call_args_list],['2OCJ_1','9FZB_1'])
        search.assert_not_called()
        self.assertEqual(result['candidates'],[candidate])
        self.assertEqual(result['backup_search']['rejected'],[{'id':'2OCJ_1','reason_zh':'结构证据不完整'}])
        # A chain's recorded failure does not forbid an independent author chain of the same entity.
        fetch.get.side_effect=[
            ({'response':{'docs':[{'hgnc_id':'HGNC:1','status':'Approved','uniprot_ids':['P01234']}]}},{}),
            ({'primaryAccession':'P01234','organism':{'taxonId':9606},'sequence':{'value':'X'*180}},{}),
        ]
        alternate={'spec':{'pdb_id':'2OCJ','chains':['B']}}
        with patch.object(backups,'_structure',return_value=(alternate,'mmCIF')) as inspect:
            result=backups.connect(row,fetch,Mock(),{'preferred':['2OCJ_1:B']},skip={('2OCJ','A')})
        inspect.assert_called_once_with(fetch,'2OCJ_1','P01234',150,'B',{'A'})
        self.assertEqual(result['candidates'],[alternate])

    def test_automatic_receptor_paths_use_the_existing_same_file_adapter_only_when_bound(self):
        from science_modules.a06 import receptor_cli_paths, source_preparation, system_preparation_sources

        original=system_preparation_sources.receptor_attempt({})
        adapted=system_preparation_sources.receptor_attempt({'receptor_path_adapter':True})
        self.assertIs(original,source_preparation.attempt)
        self.assertIs(adapted.__globals__['_prepare_receptor_cli'],receptor_cli_paths.prepare)
        self.assertIs(adapted.__code__,original.__code__)
        self.assertIs(adapted.__globals__['environment_audit'],original.__globals__['environment_audit'])
        self.assertIn('tool_process_paths.py',system_preparation_sources.implementation_names({'receptor_path_adapter':True}))

    def test_directory_error_is_retried_only_if_the_original_pocket_and_environment_passed(self):
        good={'error_zh':'[WinError 267] 目录名称无效。','pocket_complete':True,'environment_resolved':True,
              'receptor_ready':False}
        rows=[{'target_id':target,'attempts':[{'evidence':evidence}]} for target,evidence in
              [('R1',good),('R2',dict(good,environment_resolved=False))]]
        run={'inputs':{'source_preparation_fact':{'path':'fact'}}}
        result={'tables':{'receptor_preparation':[{'target_id':row['target_id'],'state':'NA'} for row in rows]}}
        with (patch.object(automatic,'verified_file',return_value='fact'),
              patch.object(automatic,'read_json',return_value={'receptors':rows})):
            self.assertEqual(automatic.retry_tool_objects('home',run,result),{('receptor','R1')})

    def test_structure_request_retries_temporary_failure_but_not_404(self):
        from science_modules.a06 import official_structure_requests as official

        request = Request('https://files.rcsb.org/download/4hhb.cif')
        download = Mock(side_effect=[URLError(TimeoutError()), 'response'])
        with patch.object(official, 'sleep') as delay:
            self.assertEqual(official.retry(request, download), 'response')
            self.assertEqual(download.call_count, 2)
            self.assertEqual(delay.call_count, 1)
        missing = HTTPError(request.full_url, 404, 'not found', {}, None)
        download = Mock(side_effect=missing)
        with self.assertRaises(HTTPError):
            official.retry(request, download)
        download.assert_called_once()

    def test_only_transient_missing_source_objects_are_reopened(self):
        result = {'tables': {'source_diagnostics': [
            {'object_type': 'receptor', 'object_id': 'R1', 'retryable': True, 'failure_code': 'request_failed'},
            {'object_type': 'receptor', 'object_id': 'R2', 'retryable': False, 'failure_code': 'quality_not_passed'},
            {'object_type': 'compound', 'object_id': 'C1', 'retryable': False, 'failure_code': 'source_3d_unavailable'},
        ]}}
        self.assertEqual(automatic.retry_objects(result), {('receptor', 'R1')})

    def test_partial_qualification_only_reopens_its_current_source_failures(self):
        workflow = Mock()
        workflow.run.return_value = {'config': {'version': 'A06.system_qualification.3'}, 'artifact_id': 'q'}
        workflow.latest_review.return_value = None
        workflow.result.return_value = {'tables': {'source_diagnostics': [
            {'object_type': 'receptor', 'object_id': 'R1', 'retryable': True, 'failure_code': 'request_failed'},
        ]}}
        value = {'state': 'partial', 'stages': {'A06': {'state': 'partial'}, 'A06_QUALIFY': {'run_id': 'prep'}}}
        self.assertEqual(automatic._retry_preparation(workflow, {'current': {'A06_PREP': 'prep'}}, value), 'prep')
        self.assertIsNone(automatic._retry_preparation(workflow, {'current': {'A06_PREP': 'later'}}, value))
        workflow.latest_review.return_value = {'decision': 'rejected'}
        self.assertIsNone(automatic._retry_preparation(workflow, {'current': {'A06_PREP': 'prep'}}, value))

    def test_retryable_p2rank_launch_error_requires_the_original_execution_log(self):
        ref={'path':'example/p2rank/repeat_1_execution.json'}
        fact={'receptors':[{'target_id':'R1','attempts':[{'evidence':{
            'error_zh':'P2Rank第1次运行失败','files':[ref],
        }}]}]}
        result={'tables':{'receptor_preparation':[{'target_id':'R1','state':'NA'}]}}
        run={'inputs':{'source_preparation_fact':{'path':'fact'}}}
        launch={'returncode':1,'stderr':'ϵͳ�Ҳ���ָ����·����','stdout':''}
        with (patch.object(automatic,'verified_file',side_effect=lambda home, item: item['path']),
              patch.object(automatic,'read_json',side_effect=[fact,launch])):
            self.assertEqual(automatic.retry_tool_objects('home',run,result),{('receptor','R1')})
        with (patch.object(automatic,'verified_file',side_effect=lambda home, item: item['path']),
              patch.object(automatic,'read_json',side_effect=[fact,dict(launch,stderr='no cavities found')])):
            self.assertEqual(automatic.retry_tool_objects('home',run,result),set())

    def test_retained_score_cannot_be_swapped_with_a_fresh_execution(self):
        from contracts import ContractError
        from science_modules.a06 import system_scoring_sources as science

        planned = {'compound_id': 'C', 'target_id': 'R', 'state': 'ready', 'score': None, 'reason_zh': ''}
        retained = dict(planned, state='completed', score=-4, quality='严格', execution={'path': 'original'})
        data = {'planned_pairs': [planned], 'compounds': [{'compound_id': 'C'}],
                'receptors': [{'target_id': 'R', 'quality': '严格'}], 'config': {}}
        with (patch.object(science,'retained_pairs',return_value={1:retained}),
              patch.object(science,'receptor_evidence',return_value={'receptor': {}, 'box': {}}),
              patch.object(science,'ligand_record'), patch.object(science,'validate_retained',return_value=retained) as validate,
              patch.object(science,'validate_pair') as evaluate):
            self.assertEqual(science.expected_rows(None,data,[retained],None,'new'),[retained])
            with self.assertRaises(ContractError):
                science.expected_rows(None,data,[dict(retained,execution={'path':'fresh'})],None,'new')
            validate.assert_called_once()
            evaluate.assert_not_called()

    def test_automatic_figures_link_to_registered_files_of_the_scored_run(self):
        from contracts import ContractError
        from modulea.core import system_exports_sources as exports

        binding = {'module_id': 'A06', 'run_id': 'scored'}
        files = [{'path': name} for name in ('matrix.xlsx', 'full.png', 'focus.png')]
        registration = {'export_id': 'exported', 'files': files,
                        'formats': dict(zip(('xlsx', 'full_heatmap_png', 'heatmap_png'), files))}
        workflow = Mock()
        with (patch.object(exports,'context',return_value=binding),
              patch.object(exports,'execute',return_value=registration) as publish):
            links = automatic._export_a06(workflow,'study',{'run_id':'scored'})
            self.assertEqual([row['url'].rsplit('/',1)[1] for row in links],['2','1','0'])
            self.assertEqual(publish.call_args.args[2]['expected_run_id'],'scored')
            with self.assertRaises(ContractError):
                automatic._export_a06(workflow,'study',{'run_id':'older'})
            publish.assert_called_once()

    def test_rcsb_native_probe_keeps_tls_verification_enabled(self):
        from modulea.core.automatic_science import _prime_rcsb_trust

        with (patch('sys.platform', 'win32'), patch.dict('os.environ', {'SystemRoot': 'C:/Windows'}),
              patch('pathlib.Path.is_file', return_value=True),
              patch('urllib.request.urlopen', side_effect=[
                  URLError(ssl.SSLCertVerificationError(1, 'issuer certificate')), *[URLError('ordinary failure')]*4]),
              patch('subprocess.run') as native):
            _prime_rcsb_trust(Mock())
        native.assert_called_once()
        command = native.call_args.args[0]
        self.assertIn('--head', command)
        self.assertIn('=https', command)
        self.assertNotIn('--insecure', command)
        self.assertEqual(command[-1], 'https://search.rcsb.org/rcsbsearch/v2/query')

    def test_two_ready_stages_run_in_parallel(self):
        gate = Barrier(2)
        rows = []

        def execute(stage):
            gate.wait(timeout=1)
            return {'stage': stage, 'state': 'complete', 'reason_zh': '完成'}

        automatic.run_graph({'A01': (), 'A02': ()}, execute, rows.append)
        self.assertEqual({row['state'] for row in rows}, {'complete'})

    def test_scoring_preview_limits_rows_and_keeps_zero_and_na(self):
        result = {'tables': {'plan_scoring_pairs': [
            {'compound_id': 'C', 'target_id': 'R', 'state': 'completed', 'score': 0},
            {'compound_id': 'C', 'target_id': 'R', 'state': 'NA', 'score': None, 'reason_zh': '缺少结构'},
        ] * 12}}
        workflow = Mock()
        workflow.run.return_value = {'inputs': {'system_input_ref': {'path': 'input'}}}
        workflow.result.return_value = result
        manifest = {'current': {'A06': 'score', 'A06_PREP': 'prep'}, 'study_id': 'isolated'}
        state = {'stages': {'A06_QUALIFY': {'run_id': 'prep'}}}
        scope = {'payload': {'compounds': [{'compound_id': 'C', 'name': '成分'}],
                             'receptors': [{'target_id': 'R', 'symbol': '受体'}]}}
        with patch.object(automatic, 'verified_file'), patch.object(automatic, 'read_json', return_value=scope):
            value = automatic._score_preview(workflow, manifest, state, {'run_id': 'score'})
        self.assertEqual(value['preview']['total'], 24)
        self.assertEqual(len(value['preview']['rows']), 20)
        self.assertEqual(value['preview']['rows'][0]['score'], 0)
        self.assertIsNone(value['preview']['rows'][1]['score'])
        self.assertEqual(value['preview']['rows'][1]['reason_zh'], '缺少结构')

    def test_automatic_docking_preview_shows_archived_no_pocket_reason(self):
        workflow=Mock()
        workflow.run.return_value={'inputs':{'system_input_ref':{'path':'input'},'qualification_fact':{'path':'fact'}}}
        workflow.result.return_value={'summary':{'ready_pairs':0},'tables':{'planned_pairs':[
            {'compound_id':'C','target_id':'R','state':'NA','score':None,'reason_zh':'口袋质控未通过'},
        ]}}
        manifest={'current':{'A06_PREP':'prep'},'study_id':'study'}
        value={'stages':{'A06_QUALIFY':{'run_id':'prep'}}}
        scope={'payload':{'compounds':[],'receptors':[]}}
        fact={'compounds':[{'compound_id':'C','state':'ready'}],'receptors':[{'target_id':'R','state':'NA','attempts':[
            {'candidate':{'spec':{'pdb_id':'1O43'}},'evidence':{'error_zh':'P2Rank没有输出任何预测口袋'}},
        ]}]}
        with patch.object(automatic,'verified_file'), patch.object(automatic,'read_json',side_effect=[scope,fact]):
            row=automatic._score_preview(workflow,manifest,value,{})['preview']['rows'][0]
        self.assertEqual(row['reason_zh'],'P2Rank 未检出口袋（1O43）')
        self.assertIsNone(row['score'])

    def test_independent_branch_advances_while_other_branch_fails(self):
        def execute(stage):
            if stage == 'A05':
                raise ValueError('富集工具缺失')
            return {'stage': stage, 'state': 'complete', 'reason_zh': '验证通过'}

        seen = {}
        automatic.run_graph({'A04': (), 'A05': (), 'A06': ('A04',), 'A07': ('A05',)},
                            execute, lambda row: seen.update({row['stage']: row}))
        self.assertEqual(seen['A06']['state'], 'complete')
        self.assertEqual(seen['A05']['state'], 'failed')
        self.assertIn('富集工具缺失', seen['A05']['reason_zh'])
        self.assertEqual(seen['A07']['state'], 'blocked')

    def test_result_preview_is_bounded_and_only_reads_the_current_run(self):
        workflow = Mock()
        manifest = {'current': {'A04': 'current'}}
        row = {'stage': 'A04', 'state': 'complete', 'run_id': 'previous'}
        self.assertEqual(automatic._result_preview(workflow, manifest, row), row)
        workflow.result.assert_not_called()
        workflow.result.return_value = {'tables': {
            'round2': [{'symbol': f'G{i}', 'target_id': str(i), 'degree': 40 - i} for i in range(12)],
            'round1': [{'symbol': 'Other'}],
        }}
        row['run_id'] = 'current'
        preview, = automatic._result_preview(workflow, manifest, row)['result_preview']
        workflow.result.assert_called_once_with(manifest, 'current')
        self.assertEqual(preview['total'], 12)
        self.assertEqual(len(preview['rows']), 5)
        self.assertEqual(preview['rows'][0], ['G0', '0', 40])

    def test_wrapped_connection_recovers_without_restarting_healthy_branch(self):
        events, attempts = [], []
        def step(stage):
            attempts.append(stage)
            if stage == 'A04' and attempts.count('A04') < 3:
                try:
                    raise URLError('temporary')
                except URLError:
                    raise ValueError('STRING 请求失败')
            return automatic._row(stage, 'complete', 'ok')
        with patch.object(automatic, 'sleep') as delay:
            got = automatic.run_graph({'A04': (), 'A05': (), 'next': ('A04',)}, step, events.append)
        self.assertEqual(got['next']['state'], 'complete')
        self.assertEqual(attempts.count('A05'), 1)
        self.assertEqual(delay.call_count, 2)
        self.assertFalse(automatic._temporary(HTTPError('url', 404, 'missing', {}, None)))
        self.assertFalse(automatic._temporary(URLError(ssl.SSLError('TLS'))))
        self.assertFalse(automatic._temporary(ValueError('身份无法核实')))

    def test_empty_intersection_marks_dependent_steps_inapplicable(self):
        seen = {}
        automatic.run_graph({'A03': (), 'A04': ('A03',), 'A06': ('A04',)},
                            lambda stage: {'stage': stage, 'state': 'not_applicable', 'reason_zh': '交集为空'},
                            lambda row: seen.update({row['stage']: row}))
        self.assertEqual(seen['A06']['state'], 'not_applicable')
