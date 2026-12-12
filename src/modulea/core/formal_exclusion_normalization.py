"""以已归档的正式 A01 排除结果衔接原 A02 标准化。"""
from copy import deepcopy
from types import FunctionType

from contracts import fingerprint, require
import normalization as legacy

from . import a01_formal_exclusions


def functions(workflow, sid, manifest, *, publishing):
    """仅替换双侧计算中的 A01 投影；原发布器依据同源且已批准条件仅发布 A02。"""
    rid = manifest['current']['A01']
    run = workflow.run(manifest, rid)
    base = workflow.result(manifest, rid)
    require(run['config'].get('version') == a01_formal_exclusions.VERSION and base is not None,
            '当前 A01 不是完整正式排除结果')

    def reject(*_):
        require(False, 'A01 排除协议不能回退旧候选校验')

    validate = a01_formal_exclusions.validator(workflow.root, reject)
    validate(run, base['summary'], base['tables'], base['anomalies'], base['outcome'])
    require('normalized_compound_targets' in base['tables'] and 'identity_issues' in base['tables'],
            '排除后的 A01 缺少标准化关系或身份清单')
    base_hash = fingerprint(base)

    def compute(current, mapper, module, *args, **kwargs):
        if module != 'A01':
            return legacy.compute(current, mapper, module, *args, **kwargs)
        latest = workflow.load(sid)
        require(latest['current'].get('A01') == rid and fingerprint(current) == base_hash,
                '标准化期间 A01 已改变，请重新生成预览')
        if publishing:
            require(workflow.approved(latest, rid), '请先复核通过 A01 排除后的三库结果')
        summary = base['summary']
        supplement = mapper.supplement.digest if mapper.supplement else ''
        require(summary.get('mapping_snapshot') == mapper.digest
                and summary.get('mapping_rule') == mapper.rule
                and summary.get('identity_evidence_snapshot', '') == supplement,
                'A01 与当前 HGNC 或补充证据版本不同，请按原方案重新发布 A01')
        return deepcopy((summary, base['tables'], base['anomalies']))

    namespace = dict(vars(legacy), compute=compute)
    preview = FunctionType(legacy.preview.__code__, namespace, 'preview')
    namespace['preview'] = preview
    publish = FunctionType(legacy.publish.__code__, namespace, 'publish', legacy.publish.__defaults__)
    return preview, publish
