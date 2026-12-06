"""A07 uses the archived results from a staged A03 review and staged docking."""
from functools import partial
from types import FunctionType

from contracts import require
from storage import read_json, verified_file

from . import plan_reports as original, plan_reports_v2 as presentation, plan_reports_v3 as archive
from science_modules.a07 import staged_report_facts as facts


VERSION = 'A07.plan_report.4'
CONFIG = {**presentation.CONFIG, 'version': VERSION, 'input_scope': facts.SCOPE}
REQUESTS = 'analysis_plan_report_staged_requests'
RECEIPTS = 'analysis_plan_report_staged_receipts'
FAILURES = 'analysis_plan_report_staged_failures'
FIELDS = original.FIELDS
binding = original.binding
scientific_binding = original.scientific_binding
output = original.output

_namespace = dict(vars(original), VERSION=VERSION, CONFIG=CONFIG, REQUESTS=REQUESTS,
                  RECEIPTS=RECEIPTS, FAILURES=FAILURES, archive_enrichment=presentation.archive_enrichment)


def _reuse(source):
    """Run the existing report mechanics with this protocol's own namespace."""
    function = FunctionType(source.__code__, _namespace, source.__name__, source.__defaults__, source.__closure__)
    function.__kwdefaults__ = source.__kwdefaults__
    _namespace[function.__name__] = function
    return function


read_receipt = _reuse(original.read_receipt)
info = _reuse(original.info)
_info_base = _reuse(original._info)
validate_request = _reuse(original.validate_request)
begin = _reuse(original.begin)
publish = _reuse(original.publish)
_archive_inputs = _reuse(archive.checked_inputs_archive)
is_active = _reuse(archive.is_active)
_publish_checked = _reuse(presentation.publish_checked)


def _info(workflow, sid):
    value = _info_base(workflow, sid)
    manifest = workflow.load(sid)
    a03_id = manifest['current'].get('A03')
    if not facts.supports(workflow, manifest):
        value['supported'] = False
        value['blockers'].append('尚无本批集中核验形成的交集。')
    elif (workflow.result(manifest, a03_id) or {}).get('summary', {}).get('交集靶点数'):
        home = workflow.location(sid)
        a03 = workflow.run(manifest, a03_id)
        parameters = read_json(verified_file(home, a03['inputs']['analysis_plan_file']))['plan']['parameters']
        required = ['A04', 'A03_SELECT', 'A06_PREP', 'A06']
        if facts.preparation_has_no_pairs(workflow, manifest):
            required.remove('A06_PREP')
        if parameters['a05.include_go'] or parameters['a05.include_kegg']:
            required.append('A05')
        for module in required:
            rid = manifest['current'].get(module)
            if rid and workflow.active(manifest, rid) and not workflow.approved(manifest, rid):
                value['blockers'].append('请在该阶段保存复核通过：' + module)
    value['enabled'] = not value['blockers']
    return value


def checked_inputs_archive(workflow, manifest, inputs):
    request, payload = _archive_inputs(workflow, manifest, inputs)
    require(payload.get('input_scope') == facts.SCOPE, '报告并非同批集中核验输入')
    return request, payload


def checked_inputs(workflow, manifest, inputs):
    request, payload = checked_inputs_archive(workflow, manifest, inputs)
    with workflow.handoff_read_cache():
        facts.validate(workflow, payload)
    return request, payload


def validate_result(root, run, summary, tables, anomalies, outcome):
    from .report_rescue_workflow import ReportRescueWorkflow
    from science_modules.a07.plan_report_flow_v2 import validate_checked_result

    validate_checked_result(ReportRescueWorkflow(root), run, summary, tables, anomalies, outcome,
                            CONFIG, checked_inputs, output)


def validator(root, fallback):
    def check(run, summary, tables, anomalies, outcome):
        if run.get('config', {}).get('version') == VERSION:
            return validate_result(root, run, summary, tables, anomalies, outcome)
        return fallback(run, summary, tables, anomalies, outcome)
    return check


def _publish(workflow, sid, body):
    from science_modules.a07 import plan_documents_v2 as documents, plan_figures_v2 as figures

    def build(w, study_id, *, source_evidence):
        with w.handoff_read_cache():
            return facts.build(w, study_id, source_evidence=source_evidence)

    def document(payload, destination, home, *, concise):
        plan = documents.check(payload)
        documents.validate_receipts(payload, home)
        return documents.render(payload, destination, home, plan, concise=concise)

    attach = partial(figures.attach, additional_implementation=(
        'science_modules/a07/staged_report_facts.py', 'modulea/core/staged_plan_report.py',
    ))
    return _publish_checked(workflow, sid, body, build, attach, document, documents.validate_document, validate_result)


_namespace.update(_info=_info, checked_inputs_archive=checked_inputs_archive,
                  checked_inputs=checked_inputs, _publish=_publish)
