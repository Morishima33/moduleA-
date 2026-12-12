"""HTTP独立有界JSON缓存：复用现有全SHA读取，结束立即释放，不改冻结worker。"""
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
import marshal
from pathlib import Path
from types import FunctionType, ModuleType, SimpleNamespace
import zlib

from contracts import ContractError, require
from . import read_evidence as original
from .bounded_evidence import BoundedEvidence
from .checkpoint_json_read import CheckpointReadEvidence
from . import plan_reports_v3, system_pipeline
from .rescue_result_read import load_rescue_result, bound_batch

VERSION='ModuleA.http_bounded_read.1'
JSON_CACHE_BYTES=64*1024*1024


def _utf8_loads(raw):
    """HTTP沿原ReadEvidence显式UTF-8解码；不自动接受UTF-16/32或带BOM的JSON。"""
    return json.loads(raw.decode('utf-8'))


def _pack_cache(value):
    """只压缩大型 A06 补救事实包，使其能进入现有有界请求缓存。"""
    raw = marshal.dumps(value)
    if (JSON_CACHE_BYTES < len(raw) <= 128 * 1024 * 1024 and isinstance(value, dict)
            and value.get('schema_version') in ('A06.system_rescue.1', 'A06.system_rescue.2')):
        return b'Z' + zlib.compress(raw, level=1)
    return b'M' + raw


def _unpack_cache(raw):
    """只解包同一请求内生成的缓存，每次返回独立容器。"""
    return marshal.loads(zlib.decompress(raw[1:]) if raw[:1] == b'Z' else memoryview(raw)[1:])


# 复用有界读取原code，私有namespace使用严格UTF-8及有界编码；冻结模块globals保持原样。
_read_json=BoundedEvidence.read_json
_utf8_read_json=FunctionType(_read_json.__code__,dict(_read_json.__globals__,
    json=SimpleNamespace(loads=_utf8_loads),marshal=SimpleNamespace(dumps=_pack_cache,loads=_unpack_cache)),
    _read_json.__name__,_read_json.__defaults__,_read_json.__closure__)


class HttpReadVersionChanged(ContractError):
    """本次只读请求期间研究登记字节发生变化。"""


class HttpReadEvidence(CheckpointReadEvidence):
    """保留原HTTP白名单、继承与CP批读，只替换已经验证的内容缓存策略。"""
    def __init__(self,*args,cache_bytes=JSON_CACHE_BYTES,**kwargs):
        require(type(cache_bytes) is int and cache_bytes>=0,'HTTP读取缓存预算无效')
        super().__init__(*args,**kwargs)
        self.cache_limit=cache_bytes;self.cache=OrderedDict()
        self.cache_size=self.cache_peak=0
        self.stats.update(json_parses=0,json_cache_hits=0)

    def _allowed_functions(self):
        """共享只读加载器也加入本请求代理，保持原件首尾SHA，不扩冻结worker白名单。"""
        from .rescue_presentations import _context
        from ..api.system_pipeline import _status
        from ..api.current_pipeline import next_step
        from .analysis_plans import AnalysisPlanWorkflow
        from . import system_execution
        from ..api.views import Views
        from .a03_input_review import current, snapshot
        functions=super()._allowed_functions()
        functions.update((_status, next_step, current, snapshot, Views._last_action,
                          AnalysisPlanWorkflow._analysis_plan_records, system_execution.info,
                          system_pipeline.info, system_pipeline.read_record,
                          system_pipeline.required_inputs, system_pipeline.batch_for))
        functions.update((load_rescue_result, bound_batch, _context, plan_reports_v3.is_active,
                          plan_reports_v3.checked_inputs_archive, plan_reports_v3.binding,
                          plan_reports_v3.scientific_binding))
        return functions

    def _value(self, value):
        """让已绑定的 Workflow 进入同请求 A07 核验，原模块保持原样。"""
        if isinstance(value, ModuleType) and (value is plan_reports_v3 or value is system_pipeline):
            if value not in self.modules:
                self.modules[value] = original._BoundModule(value, self)
            return self.modules[value]
        return super()._value(value)

    def _import(self, name, globals=None, locals=None, fromlist=(), level=0):
        """仅给三版报告原归档核验复用本次已验证原件，退出仍重新核全SHA。"""
        if (level == 1 and name == 'read_archive' and fromlist == ('ReadArchive',)
                and globals and globals.get('__name__') == plan_reports_v3.__name__
                and self._owned()):
            return SimpleNamespace(ReadArchive=lambda: self.reader)
        return super()._import(name, globals, locals, fromlist, level)

    # 原有界实现逐件核完整SHA，解析字节另与原登记比对；不长期保留JSON原文。
    _capture=BoundedEvidence._capture
    read_json=_utf8_read_json

    def verify_all(self, root, records):
        """HTTP首验按组派工，组内每件仍走原完整文件核验。"""
        home = self._home(root)
        if home is None:
            return super().verify_all(root, records)
        pending = {}
        for record in records:
            key = self._key(home, record)
            if key in self.proofs or key in pending:
                self.stats['duplicate_references'] += 1
            else:
                pending[key] = record
        rows = list(pending.values())
        if len(rows) < 32:
            for record in rows:
                self._capture(home, record)
            return

        def capture_batch(batch):
            """组内保持原指纹和异常，等待线程结果后才继续。"""
            for record in batch:
                self._capture(home, record)

        chunk = min(32, max(1, len(rows) // 32))
        batches = (rows[i:i + chunk] for i in range(0, len(rows), chunk))
        with ThreadPoolExecutor(max_workers=8, thread_name_prefix='request-evidence') as pool:
            for _ in pool.map(capture_batch, batches):
                pass

    def _verify_manifest_version(self):
        """保留原登记字节检查，供列表精确识别可重新读取的冲突。"""
        if self.manifest.read_bytes() != self.manifest_bytes:
            raise HttpReadVersionChanged('读取期间研究登记已改变，请刷新')

    def finish(self):
        """HTTP响应退出时按目录分批调度，仍逐件完整核验并复查登记。"""
        if not self.enabled:
            return
        require(self._owned(), '读取证据范围已退出或线程不同')
        self._anchors()
        self._verify_manifest_version()
        groups = {}
        for home, record, _ in self.proofs.values():
            groups.setdefault(home, []).append(record)
        for home, records in groups.items():
            self.raw_reader.verify_all(home, records)
            self.stats['exit_sha_checks'] += len(records)
            self.stats['exit_bytes_hashed'] += sum(record['bytes'] for record in records)
        self._anchors()
        self._verify_manifest_version()
        self.stats['manifest_checks'] += 2

    def close(self):
        """成功、业务错误和退出核验失败都清缓存；保留计数供外部自检。"""
        BoundedEvidence.close(self)
        for name in ('method_wrappers','partial_wrappers'):
            getattr(self,name,{}).clear()


@contextmanager
def json_evidence_scope(data_root,study_id,*,cache_bytes=JSON_CACHE_BYTES):
    """HTTP响应前原finish全SHA保持；独立请求不共享证明或内容。"""
    root=Path(data_root).resolve();prior=original.current_evidence(root)
    if prior is not None and prior.study_id==study_id:
        yield prior
        return
    evidence=HttpReadEvidence(root,study_id,logical_root=Path(data_root).absolute(),cache_bytes=cache_bytes)
    token=original._current.set(evidence)
    try:
        yield evidence
        evidence.finish()
    finally:
        evidence.close()
        original._current.reset(token)
