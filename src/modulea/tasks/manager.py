"""后台任务登记与调度。

任务状态：queued(排队) → running(运行中) → succeeded(完成) / failed(失败) / cancelled(已取消) / interrupted(已中断)。
规则（问题清单 Q13/Q14，用户同意按建议执行）：
- 同一研究同一时刻只运行一个写入型任务；重复提交返回已有任务，不重复执行。
- 取消会结束子进程；被取消或中断的运行不会被复用，旧文件全部保留。
- 启动失败记为 failed；丢失进程的 running 或过期 queued 记为 interrupted，不自动重跑，由用户点“重试”。
任务索引存在 <runtime_dir>/tasks.sqlite，它只是运行时信息；研究事实仍以 studies/ 下的归档为准。
"""

from __future__ import annotations

import json
import os
import signal
import sqlite3
import subprocess
import sys
import threading
import threading
import uuid
from contextlib import contextmanager
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path

from ..child_environment import child_environment
from ..config import LEGACY_SRC, Settings

ACTIVE = ("queued", "running")
def check_site_entry(kind,payload):
    """保留历史查询和下载，旧执行入口不得产生新的未审核评分。"""
    from contracts import require
    blocked={'a06_trial','a06_auto_run','a06_auto_start','a06_resume','a06_plan_scoring',
             'plan_system_receptor_path_scoring','plan_system_receptor_rescue','plan_system_receptor_rescue_v2',
             'plan_rescue_worker_io','plan_rescue_worker_io_v2'}
    require(kind not in blocked and not (kind=='native_a06' and (payload or {}).get('stage')=='score')
            and (kind!='joint_trial' or (payload or {}).get('site_job')),
            '请在 A06 或联合试跑中选择策略、审核并冻结结合口袋。')


AUTOMATIC_PIPELINE = "plan_automatic_pipeline"
KINDS = {"a02_scope_review": "保存疾病范围核验", "a02_sources_retry": "重试A02失败来源", "a06_trial": "15×15全覆盖结合能试算","a06_coverage_confirm":"留存已确认可用范围（不计算结合能）","a06_coverage":"扩大受体可用范围技术核查（不计算批量结合能）","a06_quality":"两遍结构准备与质控（不计算批量结合能）","a03_selection":"保存对接成分候选，等待复核","a06_plan":"确认并保存A06两遍方案","a06_candidates": "生成A06两梯队候选名单", "a05_display": "确认并生成A05展示图表", "a04_identity": "确认并应用A04身份补查方案", "continue": "自动推进到下一人工关口", "source_upload": "分库资料上传与校验", "a01_sources": "整理已上传三库资料", "a04_ppi": "计算A04双分支PPI"}


KINDS['a02_scope_batch'] = '分批核验疾病范围'
KINDS['plan_component_identity_probe'] = '按原精确编号补查官方身份凭据（不采用）'
KINDS['plan_historical_disease_sources'] = '按本研究明确历史版本例外整理五库候选（仅流程测试）'
KINDS['plan_a05_text_revision'] = '离线复算本批A05并修复中文原因，保留全部原统计'
KINDS['plan_ppi_identity_probe'] = '按本批获准清单补查原HGNC稳定编号（不采用身份）'
KINDS['plan_ppi_identity_revision'] = '完整补查后按原参数重取全网络并发布独立PPI版本'
KINDS['plan_system_exports'] = '从本批归档结果生成Excel、CSV及图表（不重算评分）'
KINDS['plan_display_revision'] = '另存本批图表与核译，不重算统计评分或生成Word'
KINDS['plan_rescue_presentation'] = '登记本批明确名称许可或另存双语图表，不改变评分或生成Word'
KINDS['plan_system_receptor_path_repair'] = '只补执行本批受体目录启动故障并核验资格'
KINDS['plan_system_receptor_path_scoring'] = '按修订后的同批真实资格执行原参数评分'
KINDS['plan_system_receptor_rescue'] = '按明确范围补救本批不可用受体并另存完整A06矩阵'
KINDS['plan_system_receptor_rescue_v2'] = '复用已核验官方原件补救剩余受体并保留既有评分'
KINDS['plan_rescue_worker_io'] = '使用明确有界I/O适配恢复原二版，保留登记成功对象'
KINDS['plan_rescue_worker_io_v2'] = '使用明确二版纯核查范围接续原运行，保留完整SHA与登记对象'
KINDS['native_a06'] = '按本机明确工具绑定执行原生A06，结果待独立科研复核'
KINDS["a05_pathway_maps"] = "生成KEGG排名首位命中图"
KINDS['a06_resume'] = '核验原件并续算明确授权的中断批次'
KINDS.update(a01_acquire="获取本研究三库原始资料", a01_resolve="保存A01完整性与身份例外处理", a02_mapping_preview="预览TTD与PharmGKB疾病候选（不改变A02）")
KINDS.update({"a06_display": "生成同批对接图表与矩阵", "a06_auto_connect": "连接本研究对接资料（不评分）", "a06_auto_run": "一次授权自动准备、质控、对接和出图"})
KINDS.update({"normalization_preview": "核查基因身份并生成标准化预览", "normalization_publish": "生成标准化结果，等待整体复核"})
KINDS.update({"a06_figure": "验证并保存对接结果图片", "a06_pair_packages": "整理所选对接出图包",
              "a06_pair_bundle": "汇集所选对接包下载"})
KINDS["a04_plan_selection"] = "保存A04方案受体选择，等待独立复核"
KINDS["a06_plan_input"] = "绑定已复核成分与受体，保存新版A06准备输入"
KINDS["a06_plan_preparation"] = "连接官方来源并准备新方案A06结构与配体（不评分）"
KINDS["a06_plan_pocket_review"] = "复验预测口袋决定并归档新准备版本（不评分）"
KINDS["a06_plan_reference_review"] = "复核明确共晶参考并追加证据（不评分）"
KINDS["a06_plan_reference_preparation"] = "将共晶参考证据绑定新版准备（不评分）"
KINDS["a06_plan_reference_qualification_v2"] = "复算共晶参考并生成新版准备（不评分）"
KINDS["a06_plan_reviewable_preparation"] = "复验同批资料并生成可人工整体复核准备（不评分）"
KINDS["a06_plan_scoring"] = "按已批准新方案准备执行Vina评分，结果待独立复核"
KINDS["a01_plan_acquire"] = "按本方案OB/DL获取A01三库原件（不发布）"
KINDS["a01_plan_publish"] = "按本方案整理三库及HGNC，结果待独立复核"
KINDS["a01_blood_chembl"] = "A01 入血成分实验查询与本地靶点预测"
KINDS["a01_formal_exclusions"] = "核验三库原件并保存 A01 本批明确排除决定"
KINDS["a05_plan_enrichment"] = "按本方案执行GO/KEGG富集，结果待独立复核"
KINDS["joint_trial"] = "联合来源分析 · 2×2 独立试跑"
KINDS["a05_independent"] = "独立上传基因并执行传统 GO/KEGG 富集"
KINDS['plan_stage'] = '按已确认方案执行A02/A03/A04阶段，结果待复核'
KINDS['a03_plan_selection'] = '按本方案生成成分名单，等待独立复核'
KINDS['a06_plan_preparation_ui'] = '明确执行本批新版结构与配体准备（不评分）'
KINDS['a05_plan_display'] = '准备A05分类核译或保存本批明确展示决定（不重算统计）'
KINDS['plan_system_validation'] = '真实复算本批科学证据并归档独立系统回执'
KINDS['plan_report'] = '按同批真实系统证据生成主报告与简略版'
KINDS['plan_system_pipeline'] = '按一次明确批次统一接续实际科学阶段和双报告'
KINDS[AUTOMATIC_PIPELINE] = '自动分析与报告'
KINDS['plan_a00_followup'] = '按已复核的 A00 准备资料并计算 A01、A02'
KINDS['plan_a03_followup'] = '按已复核的 A03 并行计算 A04、A05'
KINDS['plan_a03_input_review'] = '按集中核验决定复算并生成 A03 交集图表'
KINDS['plan_system_acquisition'] = '获取本方案三库原件并保留逐库恢复记录（不发布）'
KINDS['plan_system_source_binding'] = '复验三库原ZIP并绑定独立科学输入（不发布A01）'
KINDS['plan_system_disease_acquisition'] = '获取疾病五库原件并保留逐库恢复记录（不发布A02）'
KINDS['plan_system_disease_publication'] = '将完整疾病原件整理为可追溯候选（不批准或启动标准化）'
KINDS['plan_system_disease_manual_source'] = '校验并预上传GeneCards或OMIM原件（不批准登记或发布候选）'


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _pid_alive(pid: int | None) -> bool:
    """只读检测进程；Windows 上 os.kill(pid, 0) 会终止进程，禁止使用。"""
    if not pid or pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        kernel.WaitForSingleObject.restype = wintypes.DWORD
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        kernel.CloseHandle.restype = wintypes.BOOL
        handle = kernel.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE，无写权限。
        if not handle:
            return ctypes.get_last_error() == 5  # 拒绝访问不代表进程已退出。
        try:
            return kernel.WaitForSingleObject(handle, 0) != 0  # WAIT_OBJECT_0 表示已经退出。
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except PermissionError:
        return True
    except (OSError, ValueError):
        return False
    return True


KINDS["a06_auto_start"] = "一次确认连接、补齐并计算"


class TaskManager:
    def __init__(self, settings: Settings):
        self.settings = settings
        settings.runtime_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = settings.runtime_dir / "tasks.sqlite"
        self.log_dir = settings.runtime_dir / "task_logs"
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        with self._connect() as db:
            db.execute('BEGIN IMMEDIATE')  # 多个worker首次并发启动时串行迁移运行索引。
            db.execute(
                "CREATE TABLE IF NOT EXISTS tasks (task_id TEXT PRIMARY KEY, study_id TEXT, kind TEXT, state TEXT,"
                " pid INTEGER, requested_by TEXT, message_zh TEXT, error_zh TEXT, progress TEXT, log_path TEXT,"
                " created_at TEXT, started_at TEXT, finished_at TEXT)"
            )
            columns = {row[1] for row in db.execute("PRAGMA table_info(tasks)")}
            if "payload" not in columns:
                db.execute("ALTER TABLE tasks ADD COLUMN payload TEXT")
            if 'resource_owner_pid' not in columns:
                db.execute('ALTER TABLE tasks ADD COLUMN resource_owner_pid INTEGER')
            if 'process_identity' not in columns:
                db.execute('ALTER TABLE tasks ADD COLUMN process_identity TEXT')
            if 'requeued_at' not in columns:
                db.execute('ALTER TABLE tasks ADD COLUMN requeued_at TEXT')
        self.reconcile()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.db_path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:  # 正常提交、异常回滚；SQLite 自身的上下文并不关闭连接。
                yield db
        finally:
            db.close()

    # ---- 查询 ----
    def get(self, task_id: str) -> dict | None:
        with self._connect() as db:
            row = db.execute("SELECT * FROM tasks WHERE task_id=?", (task_id,)).fetchone()
        return self._public(row) if row else None

    def list(self, study_id: str | None = None, active_only: bool = False, limit: int = 100) -> list[dict]:
        sql, args = "SELECT * FROM tasks", []
        clauses = []
        if study_id:
            clauses.append("study_id=?")
            args.append(study_id)
        if active_only:
            clauses.append("state IN ('queued','running')")
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY created_at DESC LIMIT ?"
        args.append(limit)
        with self._connect() as db:
            rows = db.execute(sql, args).fetchall()
        return [self._public(r) for r in rows]

    def active_for(self, study_id: str) -> dict | None:
        tasks = self.list(study_id, active_only=True, limit=1)
        return tasks[0] if tasks else None

    def latest_automatic(self, study_id: str) -> dict | None:
        """获取工作台所需的最新自动任务状态和登记编号，不返回内部请求。"""
        with self._connect() as db:
            row = db.execute(
                "SELECT state,error_zh,payload FROM tasks WHERE study_id=? AND kind=? ORDER BY created_at DESC,task_id DESC LIMIT 1",
                (study_id, AUTOMATIC_PIPELINE),
            ).fetchone()
        if not row:
            return None
        return {'state': row['state'], 'error_zh': row['error_zh'],
                'run_id': json.loads(row['payload'] or '{}').get('run_id')}

    def recovery_source(self, task: dict) -> dict:
        """恢复只接受同请求真实中断的原计算任务，取消或失败不视为中断。"""
        request = json.loads(task['payload'])
        with self._connect() as db:
            rows = db.execute("SELECT task_id,kind,state,payload FROM tasks WHERE study_id=? AND kind IN ('a06_auto_start','a06_auto_run','a06_resume') ORDER BY created_at DESC", (task['study_id'],)).fetchall()
        matches = [r for r in rows if r['task_id'] != task.get('task_id') and json.loads(r['payload'] or '{}').get('request_id') == request['request_id']]
        source = next((r for r in matches if r['kind'] in ('a06_auto_start','a06_auto_run') and r['state'] == 'interrupted'), None)
        if source is None or (matches and matches[0]['state'] in ('cancelled','succeeded','running','queued')):
            raise ValueError('仅能在明确继续后恢复同请求的中断任务；取消、失败或其他研究不适用')
        return {'task_id':source['task_id'],'state':source['state']}

    def _public(self, row: sqlite3.Row) -> dict:
        data = dict(row)
        data["progress"] = json.loads(data["progress"]) if data.get("progress") else None
        data["kind_zh"] = KINDS.get(data["kind"], data["kind"])
        data["state_zh"] = {"queued": "已排队", "running": "正在计算", "succeeded": "已完成", "failed": "失败",
                            "cancelled": "已取消", "interrupted": "已中断"}.get(data["state"], data["state"])
        data.pop("payload", None)  # 私有上传输入不进入接口或日志。
        data.pop("pid", None)
        data.pop('resource_owner_pid',None)
        data.pop('process_identity',None)
        data.pop('requeued_at', None)
        data.pop("log_path", None)
        return data

    # ---- 状态维护 ----
    def reconcile(self) -> None:
        """恢复丢失进程的活动任务；启动阶段保留 30 秒宽限，不自动重跑。"""
        with self._lock:
            self.reconcile_unlocked()

    def claim(self, task_id: str, pid: int) -> bool:
        """由子进程原子认领排队任务；取消或已认领的任务不能重新开始。"""
        from .process_identity import identity
        process_identity=json.dumps(identity(pid))
        with self._connect() as db:
            changed = db.execute(
                "UPDATE tasks SET state='running', pid=?, started_at=?, process_identity=? WHERE task_id=? AND state='queued' AND (resource_owner_pid IS NULL OR resource_owner_pid=?)",
                (pid, _now(), process_identity, task_id,pid),
            ).rowcount
        return changed == 1

    def claim_resources(self,task_id,pid):
        """原子登记实际等待worker，兼容Windows虚拟环境解释器启动器与内部PID不同。"""
        from .process_identity import identity
        with self._connect() as db:
            return db.execute("UPDATE tasks SET pid=?,resource_owner_pid=?,process_identity=? WHERE task_id=? AND state='queued' AND resource_owner_pid IS NULL",
                (pid,pid,json.dumps(identity(pid)),task_id)).rowcount==1

    def finish(self, task_id: str, state: str, **fields) -> None:
        """终态只覆盖运行中任务，保留并发取消或中断的决定。"""
        fields = dict(fields, state=state, finished_at=_now())
        keys = ", ".join(f"{key}=?" for key in fields)
        with self._connect() as db:
            db.execute(f"UPDATE tasks SET {keys} WHERE task_id=? AND state='running'", (*fields.values(), task_id))

    def update(self, task_id: str, **fields) -> None:
        """后台子进程用来回写状态、进度和结果说明。"""
        if "progress" in fields and fields["progress"] is not None:
            fields["progress"] = json.dumps(fields["progress"], ensure_ascii=False)
        keys = ", ".join(f"{k}=?" for k in fields)
        with self._connect() as db:
            db.execute(f"UPDATE tasks SET {keys} WHERE task_id=?", (*fields.values(), task_id))

    # ---- 提交、取消、重试 ----
    def submit(self, study_id: str, kind: str, requested_by: str, payload: dict | None = None) -> tuple[dict, bool]:
        """提交任务。返回 (任务, 是否新建)。同一研究已有活动任务时返回该任务。"""
        if kind not in KINDS:
            raise ValueError("未知任务类型：" + kind)
        check_site_entry(kind,payload)
        encoded_payload = json.dumps(payload, ensure_ascii=False) if payload is not None else None
        with self._lock:
            self.reconcile_unlocked()
            task_id = "task_" + uuid.uuid4().hex
            log_path = self.log_dir / (task_id + ".log")
            with self._connect() as db:
                db.execute('BEGIN IMMEDIATE')
                existing = db.execute("SELECT * FROM tasks WHERE study_id=? AND state IN ('queued','running') ORDER BY created_at DESC LIMIT 1",
                                      (study_id,)).fetchone()
                if existing:
                    return self._public(existing), False
                if kind == AUTOMATIC_PIPELINE:
                    confirmed = db.execute(
                        "SELECT * FROM tasks WHERE study_id=? AND kind=? AND payload=? ORDER BY created_at DESC LIMIT 1",
                        (study_id, kind, encoded_payload),
                    ).fetchone()
                    if confirmed:
                        return self._public(confirmed), False
                db.execute("INSERT INTO tasks (task_id, study_id, kind, state, requested_by, log_path, created_at, payload) VALUES (?,?,?,?,?,?,?,?)",
                           (task_id, study_id, kind, "queued", requested_by, str(log_path), _now(), encoded_payload))
            self._start_queued(task_id, log_path)
        if kind == AUTOMATIC_PIPELINE:
            self.sync_automatic_failure(task_id)
        return self.get(task_id), True

    def _start_queued(self, task_id, log_path):
        """启动器失败只影响原排队行，不能覆盖并发认领或取消。"""
        try:
            self._spawn(task_id, log_path)
        except Exception as error:
            with self._connect() as db:
                db.execute("UPDATE tasks SET state='failed',finished_at=?,error_zh=? WHERE task_id=? AND state='queued' AND resource_owner_pid IS NULL",
                           (_now(), f'任务启动失败（{type(error).__name__}）：{error}；请检查科学工具与运行目录。', task_id))

    def resume_interrupted_automation(self) -> None:
        """服务启动时只接续最近已明确授权、确实失去进程且未取消的自动任务。"""
        from .process_tree import tree_alive

        started = []
        with self._lock:
            self.reconcile_unlocked()
            with self._connect() as db:
                rows = db.execute("""
                    SELECT task_id, pid, log_path, requeued_at FROM tasks AS old
                    WHERE kind IN (?, 'joint_trial') AND state='interrupted'
                    AND NOT EXISTS (
                        SELECT 1 FROM tasks AS other WHERE other.study_id=old.study_id
                        AND (other.state IN ('queued','running')
                        OR (other.kind=old.kind AND (other.created_at,other.task_id)>(old.created_at,old.task_id)))
                    )
                    """, (AUTOMATIC_PIPELINE,)).fetchall()
            if not rows:
                return
            trees = {}
            for path in self.settings.runtime_dir.glob('compute_slots/slot_*.json'):
                try:
                    value = json.loads(path.read_text('utf-8'))
                    trees.setdefault(value['task_id'], []).append(value['tree'])
                except (OSError, ValueError, TypeError, KeyError):
                    # 无法确认旧科学进程组已退出时不接续。
                    return
            for row in rows:
                try:
                    if _pid_alive(row['pid']) or any(tree_alive(tree) for tree in trees.get(row['task_id'], ())):
                        continue
                except (OSError, ValueError):
                    continue
                with self._connect() as db:
                    db.execute('BEGIN IMMEDIATE')
                    if row['requeued_at']:
                        # 第二次丢失进程时保留失败记录，避免服务在无用户操作时无限重启。
                        marked = db.execute("""
                            UPDATE tasks SET state='failed',error_zh=?
                            WHERE task_id=? AND state='interrupted' AND requeued_at=?
                        """, ('恢复后再次中断，请查看日志后重新开始。',row['task_id'],row['requeued_at'])).rowcount
                        if marked:
                            started.append(row['task_id'])
                        continue
                    changed = db.execute("""
                        UPDATE tasks AS old SET state='queued',pid=NULL,resource_owner_pid=NULL,process_identity=NULL,
                               started_at=NULL,finished_at=NULL,error_zh=NULL,
                               message_zh='正在从上次已保存的进度恢复。',requeued_at=?
                        WHERE task_id=? AND state='interrupted'
                        AND NOT EXISTS (
                            SELECT 1 FROM tasks AS other WHERE other.study_id=old.study_id
                            AND (other.state IN ('queued','running')
                            OR (other.kind=old.kind AND (other.created_at,other.task_id)>(old.created_at,old.task_id)))
                        )
                        """, (_now(), row['task_id'])).rowcount
                if changed:
                    self._start_queued(row['task_id'], Path(row['log_path']))
                    started.append(row['task_id'])
        for task_id in started:
            self.sync_automatic_failure(task_id)

    def sync_automatic_failure(self, task_id):
        """失败已落入任务索引后，同步授权状态，让失败任务可明确重新开始。"""
        task = self._raw(task_id)
        if not task or task['kind'] != AUTOMATIC_PIPELINE or task['state'] != 'failed':
            return
        if 'site_job' in json.loads(task['payload']):
            return
        from ..core.automatic_pipeline import fail
        from ..core.kernel import Kernel
        try:
            fail(Kernel(self.settings).workflow(), task['study_id'], json.loads(task['payload'])['run_id'],
                 task['error_zh'] or '自动分析启动失败。')
        except (OSError, ValueError, KeyError, TypeError) as error:
            print(f'任务失败已记录，研究进度同步失败：{error}', file=sys.stderr, flush=True)

    def reconcile_unlocked(self) -> None:
        with self._connect() as db:
            rows = db.execute("SELECT task_id, kind, state, pid, created_at, requeued_at FROM tasks WHERE state IN ('queued','running')").fetchall()
            for row in rows:
                if _pid_alive(row["pid"]):
                    continue
                if row["state"] == "queued":
                    try:
                        created = datetime.fromisoformat(row["requeued_at"] or row["created_at"])
                        if (datetime.now(timezone.utc) - created).total_seconds() < 30:
                            continue
                    except (TypeError, ValueError):
                        pass
                message = ("任务进程已退出，后台将检查能否继续。"
                           if row['kind'] in (AUTOMATIC_PIPELINE, 'joint_trial') else "任务进程已不存在；不会自动重跑，请确认后手动重试。")
                db.execute("UPDATE tasks SET state='interrupted', finished_at=?, error_zh=? WHERE task_id=? AND state=? AND pid IS ?",
                           (_now(), message, row["task_id"], row['state'], row['pid']))

    def _spawn(self, task_id: str, log_path: Path) -> None:
        """用配置的科学解释器启动子进程：python -m modulea task-run <task_id>。"""
        env = child_environment(os.environ)
        env['PYTHONIOENCODING'] = 'utf-8'  # 仅child副本；此变量可覆盖-X utf8的标准流编码。
        env["PYTHONPATH"] = str(LEGACY_SRC) + os.pathsep + env.get("PYTHONPATH", "")
        env["MODULEA_DATA_ROOT"] = str(self.settings.data_root)
        self.settings.validate_resources()
        env['MODULEA_COMPUTE_SLOTS'] = str(self.settings.compute_slots)
        env['MODULEA_COMPUTE_MIN_FREE_BYTES'] = str(self.settings.compute_min_free_bytes)
        if self.settings.science_rscript:
            env["MODULEA_RSCRIPT"] = str(self.settings.science_rscript)
        if self.settings.science_tools_root:
            env["MODULEA_SCIENCE_TOOLS_ROOT"] = str(self.settings.science_tools_root)
        if self.settings.science_repair_packages:
            env["MODULEA_SCIENCE_REPAIR_PACKAGES"] = str(self.settings.science_repair_packages)
        for key,name in (('tools_profile','MODULEA_TOOLS_PROFILE'),('font_regular','MODULEA_FONT_REGULAR'),
                         ('font_bold','MODULEA_FONT_BOLD'),('traditional_source_root','MODULEA_TRADITIONAL_SOURCE_ROOT')):
            if getattr(self.settings,key,None):env[name]=str(getattr(self.settings,key))
        # 日志接口按UTF8读取；显式解释器选项不受Windows默认代码页或父环境覆盖。
        command = [self.settings.science_python, "-X", "utf8", "-m", "modulea", "--runtime-dir", str(self.settings.runtime_dir), "task-run", task_id]
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        with open(log_path, "ab") as stream:
            process = subprocess.Popen(command, cwd=str(self.settings.project_root), env=env, stdout=stream, stderr=subprocess.STDOUT,
                                       creationflags=flags, start_new_session=(os.name != "nt"))
        # 保持已启动进程的句柄直到退出，仅等待回收；不改任务状态、不监控或重启任务。
        threading.Thread(target=process.wait,daemon=True,name='modulea-reap-'+task_id).start()
        # 启动器PID只在worker尚未认领时登记，不能覆盖真实worker/取消/运行态。
        from .process_identity import identity
        with self._connect() as db:
            db.execute("UPDATE tasks SET pid=?,process_identity=? WHERE task_id=? AND state='queued' AND resource_owner_pid IS NULL",
                       (process.pid,json.dumps(identity(process.pid)),task_id))

    def cancel(self, task_id: str) -> dict:
        """取消与同服务启动恢复互斥。"""
        with self._lock:
            return self._cancel(task_id)

    def _cancel(self, task_id):
        """结束本任务进程树后留存取消决定，避免服务恢复后再次开始。"""
        task = self._raw(task_id)
        if not task:
            raise KeyError(task_id)
        automatic = task['kind'] in (AUTOMATIC_PIPELINE, 'joint_trial')
        if task["state"] not in ACTIVE and not (automatic and task['state'] == 'interrupted'):
            return self.get(task_id)
        if _pid_alive(task["pid"]):
            from .process_identity import terminate_owned
            terminate_owned(task['pid'],json.loads(task.get('process_identity') or 'null'))
        if automatic:
            with self._connect() as db:
                changed = db.execute("""
                    UPDATE tasks SET state='cancelled',finished_at=?,error_zh=?
                    WHERE task_id=? AND state IN ('queued','running','interrupted') AND pid IS ?
                    """, (_now(), '用户取消；已核验的阶段结果保留。', task_id, task['pid'])).rowcount
            if not changed:
                return self.get(task_id)
            if task['kind']=='joint_trial' or 'site_job' in json.loads(task['payload'] or '{}'):
                return self.get(task_id)
            from ..core.automatic_pipeline import cancel
            from ..core.kernel import Kernel
            cancel(Kernel(self.settings).workflow(), task['study_id'], json.loads(task['payload'])['run_id'])
            return self.get(task_id)
        self.update(task_id, state="cancelled", finished_at=_now(), error_zh="用户取消；本次未完整提交的运行不可复用，原文件保留")
        if task["kind"] in ("a06_auto_run", "a06_auto_start", "a06_resume"):
            from ..core.kernel import Kernel
            payload = json.loads(task["payload"])
            Kernel(self.settings).workflow().fail_automatic(task["study_id"], payload["request_id"], "用户取消，已有原件和尝试保留")
        if task["kind"] == "a06_trial":
            from ..core.kernel import Kernel
            workflow = Kernel(self.settings).workflow()
            for record in workflow.load(task["study_id"]).get("docking_trial_records", []):
                if record.get("payload", {}).get("task_id") == task_id:
                    workflow.stop_trial(task["study_id"], record["trial_id"], "用户取消；本次未完整运行不可复用")
        return self.get(task_id)

    def retry(self, task_id: str, requested_by: str) -> tuple[dict, bool]:
        task = self._raw(task_id)
        if not task:
            raise KeyError(task_id)
        if task["state"] in ACTIVE:
            return self.get(task_id), False
        if task['kind'] == AUTOMATIC_PIPELINE:
            raise ValueError('请从本研究的自动分析入口重新核对当前输入后开始。')
        if task['kind'] in ('a06_auto_start','a06_auto_run','a06_resume') and task.get('payload'):
            request = json.loads(task['payload'])
            if request.get('policy_version') == 'A06.automatic.3' and task['state'] != 'cancelled':
                from ..core.kernel import Kernel
                from storage import read_json, verified_file
                workflow = Kernel(self.settings).workflow()
                manifest = workflow.load(task['study_id'])
                batch = workflow.automatic_record(manifest,request['request_id'])
                if batch and batch.get('state') == 'running' and batch.get('run_id') == manifest['current'].get('A06'):
                    # 重试恢复原授权，不能把首次expected_a06旧值当作新建一批的请求。
                    authorization = read_json(verified_file(workflow.location(task['study_id']),batch['authorization']))
                    payload = authorization['request']
                    self.recovery_source(dict(task,payload=json.dumps(payload)))
                    return self.submit(task['study_id'],'a06_resume',requested_by,payload)
        return self.submit(task["study_id"], task["kind"], requested_by, json.loads(task["payload"]) if task.get("payload") else None)

    def log(self, task_id: str, offset: int = 0, limit: int = 65536) -> dict:
        task = self._raw(task_id)
        if not task:
            raise KeyError(task_id)
        offset = max(0, offset)
        path = Path(task["log_path"])
        if not path.exists():
            return {"offset": offset, "next_offset": offset, "text": ""}
        with path.open("rb") as stream:
            stream.seek(max(0, offset))
            data = stream.read(limit)
        return {"offset": offset, "next_offset": offset + len(data), "text": data.decode("utf-8", errors="replace")}

    def _raw(self, task_id: str) -> dict | None:
        with self._connect() as db:
            row = db.execute("SELECT * FROM tasks WHERE task_id=?", (task_id,)).fetchone()
        return dict(row) if row else None
