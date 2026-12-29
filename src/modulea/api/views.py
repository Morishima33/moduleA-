"""视图组装：把科学内核的状态和已归档结果，整理为前端直接使用的 JSON。

所有状态都来自 Workflow.view()（唯一状态来源）；这里只做读取、翻译和排版，不做科学计算。
字段说明见 src/modulea/api/AGENTS.md（前端接口契约）。
"""

from __future__ import annotations

import mimetypes
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from contracts import fingerprint, require

from ..core import modules as registry
from ..core.component_identity_evidence import supports_run as supports_component_identity_tools
from ..core.read_archive import SnapshotFlight
from ..core.read_evidence import read_call
from ..core.study_creation import PROJECT_FOLDERS
from ..core.source_catalog import source_intro
from ..core.disease_scope import context as scope_context
from ..core.disease_navigation import context as disease_navigation
from ..core.normalization_bridge import context as normalization_context
from ..core.source_uploads import context as upload_context
from ..core.kernel import ContractError, Kernel, read_json, verified_file
from ..core.identity_workflow import plan_view
from ..core.enrichment_workflow import display_context
from ..core.docking_workflow import candidate_context
from ..core.two_pass_workflow import selection_context, preparation_context
from ..core.docking_review import review_context
from ..core.status import LABELS, map_state, unavailable
from ..presenters import present
from ..tasks.manager import TaskManager
from .errors import ApiError, from_contract, not_found
from .module_navigation import context as operation_navigation
from .input_audit import context as input_audit_context

# 当前KEGG范围未确认或未应用时，专属展示不发送旧图和排名；原归档仍可追溯。
def hide_pending_kegg(special, info):
    if info and not info["kegg_ready"]:
        special.get("enrichment_graphs",{}).pop("kegg",None)
        for key in ("kegg_p_top10","kegg_count_top10"):
            special.get("enrichment_display_tables",{}).pop(key,None)


# 来源规则确认已独立归档后，当前页不再显示旧的“来源未定”提示。
def apply_candidate_context(parts,info):
    if not info or not info.get("data"):
        return
    parts["focus"]=[r for r in parts["focus"] if r["title_zh"]!="对接候选来源待确认"]
    dual=parts["special"].get("ppi_dual")
    if dual:
        dual["network_note_zh"]=dual["network_note_zh"].replace("对接候选另行确认。","对接候选按已归档A/B两梯队使用；结构质控另行核查。")

PREUPLOAD_PROFILES = ("A00.preupload.1", "A00.preupload.2")
PURPOSE_BANNERS = {
    "workflow_test": "流程测试：本研究结果不作为正式研究结论",
}
NEXT_PRIORITY = ["review", "returned", "waiting", "failed", "hold", "incomplete", "stale", "ready"]
NEXT_TEXT = {
    "review": "请复核 {m}",
    "returned": "{m} 已退回，请按意见修改",
    "waiting": "{m} 待核验。请打开模块查看待办。",
    "failed": "{m} 计算失败。请查看原因后重试。",
    "hold": "{m} 暂存待定，请完成复核。",
    "incomplete": "{m} 结果未保存完整。请查看后台任务。",
    "stale": "{m} 已失效，需要用新的上游重新生成",
    "ready": "{m} 已具备计算条件。",
}
INLINE_TYPES = {".svg": "image/svg+xml", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}


# A06_PREP“下一步”与准备页操作顺序共用同一判断：是否已有绑定本轮名单的资料连接。
def has_current_connection(workflow, manifest) -> bool:
    """只读判断；依据与准备页 automatic_docking.connection 相同，不创建连接或授权计算。"""
    from contracts import fingerprint
    try:
        _, bound = workflow.automatic_binding(manifest["study_id"], manifest=manifest)
        return workflow.current_automatic_connection(manifest, fingerprint(bound)) is not None
    except (ValueError, KeyError):
        # 绑定读取失败时准备页同样显示为未连接，这里保持一致。
        return False


# 待办直接说明Workflow给出的等待原因；等待事项不冒充后台正在计算。
def inbox_text(module_id: str, state: dict) -> str:
    title = f"{module_id} {registry.SPECS[module_id].title_zh}"
    if state["code"] == "waiting" and state.get("reason_zh"):
        return f"{title}：{state['reason_zh']}"
    return NEXT_TEXT.get(state["code"], "{m}").format(m=title)


class Views:
    def __init__(self, kernel: Kernel, tasks: TaskManager):
        self.kernel = kernel
        self.tasks = tasks
        self._snapshot_flight = SnapshotFlight()
        self._cards_flight = SnapshotFlight()
        self._result_flight = SnapshotFlight()

    # ------------------------------------------------------------------ 基础读取
    def _snapshot(self, study_id: str):
        """读取一项研究的完整状态；归档核验失败时返回 (None, 错误说明)。"""
        workflow = self.kernel.display_workflow()
        try:
            # 同版本的并发页面请求共用一次完整核验；读取完成后不跨请求缓存。
            info = (workflow.location(study_id) / "manifest.json").stat()
            key = (study_id, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
            from ..core.read_evidence import current_evidence
            # 显式证据范围必须自己收集来源；不能在另一请求退出复验前借其快照。
            snapshot = workflow.view(study_id) if current_evidence(self.kernel.settings.data_root) else self._snapshot_flight.run(key, lambda: workflow.view(study_id))
            # 此Workflow只属于本次只读请求；复用已完整指纹核验的不可变归档。
            # 下一次请求由Kernel新建实例，写入口仍重新读取版本与文件。
            evidence=current_evidence(self.kernel.settings.data_root)
            verified_cache=getattr(workflow,'_request_view_cache',None) if evidence and getattr(workflow,'_request_view_cache_scope',None) is evidence else None
            workflow._view_cache = verified_cache if verified_cache is not None else {
                "runs": {m["run"]["run_id"]: m["run"] for m in snapshot["modules"] if m["run"]},
                "results": {m["result"]["run_id"]: m["result"] for m in snapshot["modules"] if m["result"]},
                "reviews": {m["result"]["artifact_id"]: m["review"] for m in snapshot["modules"] if m["result"]},
                "active": {}, "approved": {},
            }
            return workflow, snapshot, None
        except ContractError as error:
            return workflow, None, str(error)
        except FileNotFoundError:
            raise not_found("研究 " + study_id)

    def _manifest(self, study_id: str) -> dict:
        try:
            return self.kernel.read_workflow().load(study_id)
        except (ContractError, FileNotFoundError):
            raise not_found("研究 " + study_id)

    def _intake(self, study_id: str, manifest: dict) -> dict:
        """读取当前登记原文（用于研究卡片；归档未就绪时也能显示名称）。"""
        run_id = manifest.get("current", {}).get("A00")
        path = self.kernel.settings.studies_dir / study_id / "intake" / f"{run_id}.json"
        try:
            return read_json(path)
        except Exception:
            return {}

    @staticmethod
    def _purpose(view: dict | None, intake: dict | None = None) -> dict | None:
        """研究用途：优先取各模块结果中传播的标记；归档未就绪时回退到登记原文。"""
        values = []
        for item in (view or {}).get("modules", []):
            summary = (item.get("result") or {}).get("summary") or {}
            values.append(summary.get("analysis_purpose") or summary.get("分析用途"))
        values.append((intake or {}).get("analysis_purpose"))
        value = next((v for v in values if v), None)
        if not value:
            return None
        return {"analysis_purpose": value, "banner_zh": PURPOSE_BANNERS.get(value, "研究用途：" + str(value)),
                "severity": "info" if value == "formal_research" else "warning"}

    def _states(self, study_id: str, view: dict | None, error: str | None, trashed: bool = False) -> dict[str, dict]:
        active = self.tasks.active_for(study_id)
        states = {}
        for module_id in registry.ORDER:
            if view is None:
                states[module_id] = unavailable(error or "归档未就绪").as_dict()
                continue
            raw = next(m for m in view["modules"] if m["module_id"] == module_id)
            states[module_id] = map_state(module_id, raw, task_active=bool(active)).as_dict()
            if trashed:
                states[module_id]["can_review"] = False
                states[module_id]["reason_zh"] = "研究在回收站中，只读；恢复后才能复核或运行"
        return states

    # ------------------------------------------------------------------ 首页与研究
    def study_openings(self) -> list[dict]:
        """首页目录逐项核对登记，不等待各研究的分析原件。"""
        from ..core.http_read_evidence import HttpReadVersionChanged, json_evidence_scope

        def opening(manifest):
            study_id = manifest['study_id']
            try:
                with json_evidence_scope(self.kernel.settings.data_root, study_id):
                    info = self.study_opening(study_id)['study']
            except HttpReadVersionChanged:
                return None
            except ContractError:
                info = self._study_info(study_id, self._manifest(study_id), intake={})
            return None if info['trashed'] else info

        manifests = self.kernel.read_workflow().studies()
        if len(manifests) < 2:
            items = list(map(opening, manifests))
        else:
            with ThreadPoolExecutor(max_workers=3) as pool:
                items = list(pool.map(opening, manifests))
        return sorted(filter(None, items), key=lambda info: info['updated_at'] or '', reverse=True)

    def card_with_inbox(self, study_id):
        """单项完整核验一次，状态和待办使用同一次取证。"""
        manifest = self._manifest(study_id)
        if manifest.get("trashed"):
            raise not_found("研究 " + study_id)
        card, = self._build_cards([manifest])
        if card["study"]["trashed"]:
            raise not_found("研究 " + study_id)
        return {"card": card, "inbox": self._card_items([card])}

    def study_cards(self, trashed: bool = False) -> list[dict]:
        cards = self._card_batch(trashed)
        for card in cards:
            card.pop("_states", None)
        cards.sort(key=lambda c: c["study"]["updated_at"] or "", reverse=True)
        return cards

    def _card_batch(self, trashed: bool = False) -> list[dict]:
        """首页与待办同时读取同一版本时共用组装，完成即清除，不缓存旧状态。"""
        manifests = self.kernel.read_workflow().studies(trashed=trashed)
        active = [self.tasks.active_for(m["study_id"]) for m in manifests]
        key = (trashed, fingerprint(manifests), fingerprint(active))
        return self._cards_flight.run(key, lambda: self._build_cards(manifests))

    def _build_cards(self, manifests):
        """独立研究最多三项并行只读，map保持原顺序；不触发后台科学计算。"""
        from ..core.http_read_evidence import HttpReadVersionChanged, json_evidence_scope

        def read_once(study_id):
            with json_evidence_scope(self.kernel.settings.data_root, study_id) as evidence:
                return evidence.call(self.study_card, study_id, with_states=True)

        def read(manifest):
            study_id = manifest['study_id']
            try:
                return read_once(study_id)
            except HttpReadVersionChanged:
                # 只重读冲突的研究一次，另开证据范围，原件损坏和持续冲突仍报错。
                card = read_once(study_id)
                if card['study']['trashed'] != bool(manifest.get('trashed')):
                    raise HttpReadVersionChanged('读取期间研究登记已改变，请刷新')
                return card

        if len(manifests) < 2:
            return [read(m) for m in manifests]
        with ThreadPoolExecutor(max_workers=min(3, len(manifests))) as pool:
            return list(pool.map(read, manifests))

    def study_card(self, study_id: str, with_states: bool = False) -> dict:
        workflow, view, error = self._snapshot(study_id)
        manifest = self._manifest(study_id)  # 真实索引（含回收站标记）
        states = self._states(study_id, view, error, bool(manifest.get("trashed")))
        approved = sum(1 for s in states.values() if s["code"] in ("approved", "published"))
        next_step = self._scope_next_step(workflow, manifest, states)
        card = {
            "study": self._study_info(study_id, manifest),
            "purpose": self._purpose(view, self._intake(study_id, manifest)),
            "archive_ok": view is not None,
            "archive_error_zh": error,
            "progress": {"approved": approved, "completed": approved + sum(s["code"] == "scope_confirmed" for s in states.values()), "scope_confirmed": sum(s["code"] == "scope_confirmed" for s in states.values()), "total": len(states),
                         "segments": [{"module_id": m, "code": states[m]["code"], "label_zh": states[m]["label_zh"]} for m in registry.ORDER]},
            "next_step": next_step,
            "todo_count": sum(1 for s in states.values() if s["code"] in ("review", "hold", "returned", "waiting", "failed")),
            "active_task": self.tasks.active_for(study_id),
        }
        if with_states:
            card["_states"] = states
        return card

    def _study_info(self, study_id: str, manifest: dict, *, intake: dict | None = None) -> dict:
        if intake is None:
            intake = self._intake(study_id, manifest)
        herbs = intake.get("herbs")
        if isinstance(herbs, str):
            herbs = [h for h in herbs.replace("，", "、").replace(",", "、").split("、") if h]
        return {
            "study_id": study_id,
            "formula_zh": intake.get("formula"),
            "herbs_zh": herbs or [],
            "disease": {"name_zh": intake.get("disease"), "mesh_term": intake.get("mesh_term"), "mesh_ui": intake.get("mesh_id")},
            "title_zh": " · ".join(x for x in (intake.get("formula"), intake.get("disease")) if x) or study_id,
            "kind": manifest.get("kind"),
            "workflow_profile": manifest.get("workflow_profile"),
            "has_analysis_plan": intake.get("analysis_plan_profile") == "ModuleA.analysis_plan.1",
            "trashed": bool(manifest.get("trashed", False)),
            "created_at": manifest.get("created_at"),
            "updated_at": manifest.get("updated_at"),
        }

    @staticmethod
    def _next_step(states: dict[str, dict]) -> dict | None:
        for code in NEXT_PRIORITY:
            for module_id in registry.ORDER:
                if states[module_id]["code"] == code:
                    return {"module_id": module_id, "code": code, "text_zh": inbox_text(module_id, states[module_id])}
        if all(s["code"] in ("approved", "published", "scope_confirmed", "prepared") for s in states.values()):
            return {"module_id": None, "code": "done", "text_zh": "本批流程已完成；准备范围按扩展试算核查。" if any(s["code"] == "scope_confirmed" for s in states.values()) else "全部模块已通过，研究完成。"}
        return None

    def _scope_next_step(self, workflow, manifest, states):
        """导航指向扩展范围核查，不改变原批次的科研状态或批准。"""
        fallback = self._next_step(states)
        active_task = self.tasks.active_for(manifest['study_id'])
        a01 = manifest['current'].get('A01')
        collected = bool(a01 and workflow.run(manifest, a01).get('config', {}).get('version') == 'A01.multisource.collect.1')
        if not manifest.get('trashed') and collected and not active_task and states.get('A01', {}).get('handoff_blocked'):
            return {'module_id':'A01','code':'waiting','text_zh':'请在A01核对三库完整性与身份例外；当前已确认的疾病侧结果保持。'}
        if active_task and active_task.get('kind') == 'a06_resume':
            return {'module_id':'A06','code':'running','text_zh':'正在核验原件并续算未完成区域；已有评分保留，无需重新连接或确认。'}
        if manifest.get('trashed') or (active_task and active_task.get('kind') not in ('a06_auto_connect', 'a06_auto_start')):
            return fallback
        if not all(states.get(m, {}).get('code') == 'approved' for m in ('A03', 'A03_SELECT', 'A04')):
            return fallback
        a06 = manifest['current'].get('A06')
        if a06 and workflow.run(manifest, a06).get('config', {}).get('schema_version') not in ('A06.automatic.1', 'A06.automatic.2', 'A06.automatic.3'):
            return fallback
        if not a06 and manifest['current'].get('A06_PREP'):
            return fallback
        from ..core.extended_scope import context as scope_context
        scope = scope_context(workflow, manifest)
        if not scope['ready']:
            return {'module_id': 'A03_SELECT', 'code': 'waiting', 'text_zh': '先核对完整扩展名单：' + scope['reason_zh']}
        if a06 and not workflow.active(manifest, a06):
            if active_task:
                # 连续任务已获一次确认，不能再提示用户去连接或确认。
                text = ('本轮已确认，后台正在连续补齐资料并计算，可在准备页查看进度' if active_task.get('kind') == 'a06_auto_start'
                        else '本轮对接资料正在连接，可在准备页查看后台进度')
            elif has_current_connection(workflow, manifest):
                # 与A06_PREP操作顺序同一口径：已有本轮连接时下一步是核定范围并确认，不再提示连接。
                text = '本轮资料已连接，请在A06_PREP核定范围并一次确认计算；旧批次保留'
            else:
                text = '新名单已复核，请在A06_PREP连接本轮资料并确认计算；旧批次保留'
            return {'module_id': 'A06_PREP', 'code': 'running' if active_task else 'ready', 'text_zh': text}
        return fallback

    @staticmethod
    def _navigation(trial_preparation=False) -> list[dict]:
        """按登记的模块分组整理导航文字，状态由完整研究视图补充。"""
        groups = []
        for group in registry.GROUP_ORDER:
            items = [{"module_id": module_id,
                      "title_zh": "本批对接准备" if module_id == "A06_PREP" and trial_preparation else registry.SPECS[module_id].title_zh,
                      "sub": registry.SPECS[module_id].sub}
                     for module_id in registry.ORDER if registry.SPECS[module_id].group_zh == group]
            if items:
                groups.append({"group_zh": group, "modules": items})
        return groups

    def study_opening(self, study_id: str) -> dict:
        """登记信息和模块目录不需要读取分析结果、复核或附件。"""
        manifest = self._manifest(study_id)
        run_id = manifest.get("current", {}).get("A00")
        intake = {}
        if run_id:
            run = self.kernel.read_workflow().run(manifest, run_id)
            require(run.get("module_id") == "A00", "研究登记运行的模块不一致")
            intake = run["inputs"]
        return {"study": self._study_info(study_id, manifest, intake=intake), "nav": self._navigation()}

    def study(self, study_id: str) -> dict:
        workflow, view, error = self._snapshot(study_id)
        manifest = self._manifest(study_id)  # 真实索引（含回收站标记）
        states = self._states(study_id, view, error, bool(manifest.get("trashed")))
        nav = self._navigation(bool(view and view.get("trial_preparation")))
        for group in nav:
            for module in group["modules"]:
                state = states[module["module_id"]]
                module.update(code=state["code"], label_zh=state["label_zh"])
        approved = sum(1 for s in states.values() if s["code"] in ("approved", "published"))
        return {
            "study": self._study_info(study_id, manifest),
            "purpose": self._purpose(view, self._intake(study_id, manifest)),
            "archive_ok": view is not None,
            "archive_error_zh": error,
            "progress": {"approved": approved, "completed": approved + sum(s["code"] == "scope_confirmed" for s in states.values()), "scope_confirmed": sum(s["code"] == "scope_confirmed" for s in states.values()), "total": len(states)},
            "nav": nav,
            "next_step": self._scope_next_step(workflow, manifest, states),
            "inbox": [{"module_id": m, "code": states[m]["code"], "label_zh": states[m]["label_zh"],
                       "text_zh": inbox_text(m, states[m])}
                      for m in registry.ORDER if states[m]["code"] in ("review", "hold", "returned", "waiting", "failed")],
            "active_tasks": self.tasks.list(study_id, active_only=True),
            "storage": {"directory": str(workflow.location(study_id)), "folders": [dict(row) for row in PROJECT_FOLDERS]},
            "management": {"expected_action_id": read_call(self._last_action, workflow, study_id, manifest)},
        }

    def _last_action(self, workflow, study_id: str, manifest: dict) -> str | None:
        events = manifest.get("management_events") or []
        if not events:
            return None
        try:
            return read_json(verified_file(workflow.location(study_id), events[-1]))["action_id"]
        except Exception:
            return None

    def inbox(self) -> list[dict]:
        return self._card_items(self._card_batch(trashed=False))

    @staticmethod
    def _card_items(cards):
        items = []
        for card in cards:
            states = card.pop("_states")
            for m in registry.ORDER:
                if states[m]["code"] in ("review", "hold", "returned", "waiting", "failed"):
                    items.append({"study_id": card["study"]["study_id"], "study_title_zh": card["study"]["title_zh"], "module_id": m,
                                  "code": states[m]["code"], "label_zh": states[m]["label_zh"],
                                  "text_zh": inbox_text(m, states[m])})
        return items

    # ------------------------------------------------------------------ 模块视图
    def module(self, study_id: str, module_id: str, run_id: str | None = None) -> dict:
        if module_id not in registry.SPECS:
            raise not_found("模块 " + module_id)
        workflow, view, error = self._snapshot(study_id)
        if view is None:
            raise ApiError(503, "ARCHIVE_UNAVAILABLE", "研究归档未通过指纹核验，暂不能显示：" + str(error), retryable=True)
        manifest = view["manifest"]
        real = self._manifest(study_id)
        states = self._states(study_id, view, error, bool(real.get("trashed")))
        raw = next(m for m in view["modules"] if m["module_id"] == module_id)
        spec = registry.SPECS[module_id]

        # 查看历史版本：只读，不提供复核
        historical = bool(run_id and (run_id != manifest["current"].get(module_id) or (module_id == "A06_PREP" and view.get("trial_preparation"))))
        if run_id and module_id == "A06" and (raw.get("run") or {}).get("config", {}).get("schema_version") in ("A06.automatic.1", "A06.automatic.2", "A06.automatic.3"):
            # 显式查看归档版本始终只读，即使该版本仍是当前批次。
            historical = True
        preparation_page = module_id == "A06_PREP" and not historical and bool(view.get("trial_preparation"))
        if historical:
            if run_id not in manifest["runs"] or workflow.run(manifest, run_id)["module_id"] != module_id:
                raise not_found("运行 " + run_id)
            run = workflow.run(manifest, run_id)
            result = workflow.result(manifest, run_id)
            review = workflow.latest_review(manifest, result["artifact_id"]) if result else None
        else:
            run, result, review = raw["run"], raw["result"], raw["review"]

        rescue_result = bool(run and run.get('config', {}).get('version') in
                             ('A06.system_rescue.1', 'A06.system_rescue.2'))
        native_result = bool(run and run.get('config', {}).get('version')=='A06.platform_execution.1')
        state = dict(states[module_id])
        system_execution_result=bool(run and run.get('execution_protocol')=='ModuleA.system_execution.1' and not historical)
        # 当前系统A04只展示归档和独立复核，不构建最终会隐藏的旧人工操作表单。
        system_a04 = system_execution_result and module_id == 'A04'
        from ..presenters.system_docking import VERSIONS as SYSTEM_STRUCTURE_VERSIONS
        system_structure_current=bool(not historical and run and
                                      (run.get('config',{}).get('version') in SYSTEM_STRUCTURE_VERSIONS or rescue_result))
        historical_source_result=bool(run and run['config'].get('version') in ('A02.historical_collection.1','A02.system_normalization.4','A02.system_normalization.5'))
        normalization_info = normalization_context(workflow, real, result, self.kernel.settings, bool(self.tasks.active_for(study_id))) if module_id == "A02" and not historical and not historical_source_result else None
        preview_ready = bool(normalization_info and normalization_info["preview"])
        if preview_ready and state["handoff_blocked"] and state["code"] == "waiting":
            state["reason_zh"] = "身份预览已完成，尚未生成待复核结果。请核对身份例外，在“确认身份处理”区填写依据并点击“确认处理并生成待复核结果”，完成后再整体复核。"
        results = {m["module_id"]: m["result"] for m in view["modules"] if m.get("result")}
        ctx = {"workflow_profile": manifest.get("workflow_profile"), "state_code": state["code"], "results": results, "study_id": study_id, "normalization_preview_ready": preview_ready,
               "execution_protocol": (run or {}).get("execution_protocol")}
        parts = present(module_id, result, ctx) if result and not preparation_page and not rescue_result else {"kpis": [], "flow": [], "flow_note_zh": "", "focus": [], "params": [], "table": None, "special": {}}
        publication = parts['special'].get('system_component_publication')
        if publication is not None:
            publication['identity_tools_available'] = not historical and supports_component_identity_tools(run)
        if module_id == "A06" and result and result.get("summary", {}).get("science_version") in ("A06.automatic.1", "A06.automatic.2", "A06.automatic.3"):
            from ..presenters.automatic_docking import present as present_automatic
            parts = present_automatic(result)

        history = self.runs(study_id, module_id, workflow=workflow, manifest=manifest)
        auto_result = bool(result and result.get("summary", {}).get("science_version") in ("A06.automatic.1", "A06.automatic.2", "A06.automatic.3"))
        files = [] if auto_result else self._files(run, result)
        self._link_report_files(parts, files, result)
        dual = parts.get("special", {}).get("ppi_dual")
        network = ((result or {}).get("tables") or {}).get("degree_network")
        if dual and network:
            network = network[0]
            record = {k: network["png_" + k] for k in ("path", "bytes", "sha256")}
            key = next((f["key"] for f in files if f["path"] == record["path"] and f["sha256"] == record["sha256"]), None)
            if key:
                dual["network"] = {"url": f"/api/v1/studies/{study_id}/files/{key}?inline=1", "caption_zh": network["caption_zh"]}
        # A05图片只链接本运行索引中的指纹文件，历史不会借用当前新图。
        display_figures = ((result or {}).get("tables") or {}).get("display_figures") or []
        if display_figures:
            parts["special"]["enrichment_graphs"] = {}
            for row in display_figures:
                key = next((f["key"] for f in files if f["path"] == row["png_path"] and f["sha256"] == row["png_sha256"]),None)
                if key:
                    parts["special"]["enrichment_graphs"][row["group"]] = {"url":f"/api/v1/studies/{study_id}/files/{key}?inline=1","caption_zh":"GO三类各前八；中英文名称，柱长与深浅表示Count。" if row["group"]=="go" else "KEGG统计显著性前十五；横轴RichFactor，面积Count，颜色为−log10(BH校正后P值)。"}
        enrichment_info = display_context(workflow, real, run, result, historical, bool(self.tasks.active_for(study_id))) if module_id == "A05" else None
        hide_pending_kegg(parts["special"],enrichment_info)
        candidates_info = candidate_context(workflow,real,historical,bool(self.tasks.active_for(study_id))) if module_id in ("A04","A06_PREP","A06") and not preparation_page and not system_a04 and not system_structure_current else None
        if module_id == "A04":
            apply_candidate_context(parts,candidates_info)
        a03_id = real.get("current", {}).get("A03", "")
        ppi_enabled = bool(module_id == "A04" and not system_a04 and a03_id and not historical and not real.get("trashed") and workflow.active(real, a03_id) and workflow.approved(real, a03_id) and not self.tasks.active_for(study_id))
        plan_ppi = module_id == 'A04' and a03_id and workflow.run(real, a03_id)['config'].get('version') == 'A03.plan_intersection.1'
        if run:
            parts["params"] = parts["params"] + self._config_params(run, parts["params"])
        coverage_info = workflow.coverage_info(real, bool(self.tasks.active_for(study_id))) if module_id == "A06_PREP" and not historical and not preparation_page and not system_structure_current else None
        reference_qualification = None
        scoring_readiness = None
        review_packet = None
        review_gate = None
        if module_id == "A06_PREP" and not historical and not preparation_page and not system_structure_current:
            try:
                reference_qualification = workflow.analysis_plan_a06_reference_qualification(study_id)
                scoring_readiness = workflow.analysis_plan_a06_scoring_readiness(study_id)
                review_packet = workflow.analysis_plan_a06_review_packet(study_id)
                review_gate = workflow.analysis_plan_a06_review_gate(study_id)
            except ContractError:
                reference_qualification = None
                scoring_readiness = None
                review_packet = None
                review_gate = None
        handoff = None
        handoff_id = real.get("current", {}).get("A06")
        if module_id in ("A06_PREP", "A06") and handoff_id and not historical and not preparation_page:
            handoff_run = workflow.run(real, handoff_id)
            if handoff_run.get("config", {}).get("schema_version") == "A06.trial.handoff.1":
                trial_review = read_json(verified_file(workflow.location(study_id), handoff_run["inputs"]["trial_review"]))
                handoff = {"run_id": handoff_id, "active": workflow.active(real, handoff_id),
                           "trial_id": handoff_run["inputs"]["trial_id"],
                           "review_url": f"#/studies/{study_id}/A06",
                           "note_zh": "本批225组合已接入A06扩展结果复核。原严格准备及失败记录保留；通过仅允许扩展筛查与报告使用。",
                           "reviewer": trial_review["reviewer"], "note": trial_review["note"]}
        trial_info = __import__("modulea.api.trial_view", fromlist=["trial_info"]).trial_info(workflow,real,bool(self.tasks.active_for(study_id))) if module_id in ("A06_PREP","A06") and not historical and not preparation_page and not system_structure_current else None
        if trial_info and handoff and handoff["active"]:
            trial_info["note_zh"] = "本批225组合已接入A06扩展结果复核；既有严格结果及批准留存。请使用顶部正式复核入口，无需重复保存试算核查。"
        response = {
            "ranked_pathway_maps": workflow.ranked_map_context(real, run["run_id"], historical,
                bool(self.tasks.active_for(study_id))) if module_id == "A05" and run and result else None,
            "docking_artifacts": workflow.docking_artifact_context(real, run["run_id"], historical,
                                     bool(self.tasks.active_for(study_id))) if module_id == "A06" and run and not rescue_result else None,
            "module": {"module_id": module_id, "title_zh": spec.title_zh, "group_zh": spec.group_zh, "purpose_zh": source_intro(module_id, real, result) + ("STRING人类功能关联网络；两分支独立两轮；Degree图展示第二轮候选，Degree表展示第一轮前十，BC＋CC表展示第二轮前十五。" if module_id == "A04" and result and result.get("summary", {}).get("selection_version") == "A04.dual.3" else ("STRING人类功能关联网络；Degree与BC＋CC两分支独立进行两轮筛选，Degree图表显示第一轮前十，BC＋CC表显示第二轮前十五。" if module_id == "A04" and result and result.get("summary", {}).get("selection_version") == "A04.dual.2" else ("STRING人类功能关联网络；双分支独立两轮，显示第二轮排名。" if module_id == "A04" and result and result.get("summary", {}).get("selection_version") == "A04.dual.1" else spec.purpose_zh))),
                       "sub": spec.sub, "depends_on": list(run["parent_runs"]) if module_id == "A06" and run and run.get("config", {}).get("schema_version") in ("A06.trial.handoff.1", "A06.automatic.1", "A06.automatic.2", "A06.automatic.3") else list(spec.depends_on)},
            "state": state if not historical else {**state, "code": "history", "label_zh": "历史版本（只读）", "can_review": False},
            "purpose": self._purpose(view),
            "run": self._run_info(workflow, manifest, run, result, history) if run else None,
            "outcome": (result or {}).get("outcome"),
            **parts,
            "review": self._review_info(workflow, real, module_id, state, result, review, historical),
            "downstream": {"note_zh": registry.downstream_note(module_id),
                           "modules": [{"module_id": m, "title_zh": registry.SPECS[m].title_zh, "code": states[m]["code"], "label_zh": states[m]["label_zh"]}
                                       for m in registry.dependents(module_id)]},
            "trace": self._trace(study_id, run, result, review),
            "files": files,
            "tables": self._table_index(result),
            "history": history,
            "tasks": self.tasks.list(study_id, active_only=True),
            "historical": historical,
            "ppi_run": {"enabled": ppi_enabled, "disabled_reason_zh": "" if ppi_enabled else "请先通过当前A03，并等待本研究活动任务结束；历史及回收站只读。", "expected_a03": a03_id, "expected_a04": real.get("current", {}).get("A04", "")} if module_id == "A04" and not historical and not plan_ppi else None,
            "identity_plan": plan_view(workflow, real, run, result, ppi_enabled and bool(run) and workflow.active(real, run["run_id"]), historical) if module_id == "A04" and not system_a04 else None,
            "enrichment_display": enrichment_info,
            "docking_candidates": candidates_info,
            "docking_review": review_context(workflow,real,historical) if module_id in ("A03_SELECT","A06_PREP","A06") and not preparation_page else None,
            "compound_selection": selection_context(workflow,real,historical,bool(self.tasks.active_for(study_id))) if module_id=="A03_SELECT" else None,
            "docking_trial": trial_info,
            "docking_coverage": coverage_info,
            "reference_qualification": reference_qualification,
            "scoring_readiness": scoring_readiness,
            "review_packet": review_packet,
            "review_gate": review_gate,
            "reviewable_preparation": workflow.analysis_plan_a06_reviewable_info(study_id) if module_id == 'A06_PREP' and not historical and not preparation_page else None,
            "plan_scoring": workflow.analysis_plan_a06_scoring_info(study_id) if module_id in ('A06_PREP', 'A06') and not historical and not preparation_page else None,
            "trial_handoff": handoff,
            "docking_preparation": preparation_context(workflow,real,historical,bool(self.tasks.active_for(study_id))) if module_id=="A06_PREP" and not coverage_info and not preparation_page else None,
            "source_uploads": upload_context(workflow, real, module_id, result, historical, bool(self.tasks.active_for(study_id))) if not historical and not historical_source_result else None,
            "disease_scope": scope_context(workflow, real, result, not real.get("trashed") and bool(run) and workflow.active(real, run["run_id"]) and not bool(self.tasks.active_for(study_id)), "历史/失效/回收站或后台任务进行中，当前不可提交") if module_id == "A02" and not historical and not historical_source_result else None,
            "normalization": normalization_info,
            "disease_workflow": disease_navigation(workflow, real, result, normalization_info, state) if module_id == "A02" and not historical and not historical_source_result else None,
        }
        if module_id == 'A01' and run:
            from ..core.blood_component_evidence import context as blood_evidence_context
            response['blood_component_evidence'] = blood_evidence_context(workflow, real, run['run_id'])
        preparation = view.get("trial_preparation") if module_id == "A06_PREP" and not historical else None
        if preparation:
            from .trial_preparation_view import present_context
            response["trial_preparation"] = present_context(study_id, preparation)
            response["module"].update(title_zh="本批对接准备", purpose_zh="沿用本批已确认的结构、位点与准备证据；扩展用途与严格质控分别记录。")
            response["review"].update(can_review=False, allowed_decisions=[], already_approved=False)
            response["review"]["continue"]["available"] = False
            response["downstream"] = {"note_zh": "准备关联只用于本批资料核查，已确认A06及A07报告保持。", "modules": []}
            for key in ("docking_trial", "docking_coverage", "docking_preparation", "docking_candidates", "docking_review", "trial_handoff"):
                response[key] = None
        response["automatic_docking"] = None
        from ..core.plan_creation import is_plan_created, context as creation_context
        from ..core.plan_a05 import is_current as has_new_a05
        if not historical and (is_plan_created(workflow, real) or has_new_a05(workflow,real)):
            response['review']['continue'].update(available=False, note_zh='新方案计算从对应模块或统一执行与续做入口接续；此处仅保存人工复核决定。')
        response['creation_plan'] = creation_context(workflow, study_id) if module_id == 'A00' and not historical else None
        response['plan_a01'] = None
        response['plan_stages'] = None
        response['plan_system_validations'] = None
        response['plan_reports'] = None
        # 回收站展示实例忽略trash，仅普通研究的当前JSON可共享原同请求核验缓存。
        from ..core.read_evidence import current_evidence
        shared_read_workflow=workflow if not real.get('trashed') and current_evidence(self.kernel.settings.data_root) else None
        response['display_revision'] = None
        if module_id in ('A03','A04','A05','A06','A07') and not historical and not rescue_result:
            from .display_revisions import info as display_revision_info
            value=display_revision_info(self,None,study_id,workflow=shared_read_workflow)
            if not value.get('current') and module_id in ('A03','A04','A05'):
                from .module_display_read import project
                value['module_current']=project(workflow,real,module_id)
            if value['supported'] or value.get('module_current'):response['display_revision']=value
        if module_id=='A07' and not historical:
            from .plan_reports import info as plan_report_info
            value=plan_report_info(self,None,study_id,workflow=shared_read_workflow)
            if value['supported']:response['plan_reports']=value
        if module_id in ('A00','A07') and not historical:
            from .system_validation import info as system_validation_info
            value=system_validation_info(self,None,study_id,workflow=shared_read_workflow)
            if value['supported']:response['plan_system_validations']=value
        response['plan_compounds'] = None
        response['plan_selection_ui'] = None
        response['plan_preparation_ui'] = None
        response['reference_workflow_supported']=not system_structure_current
        if module_id=='A06_PREP' and not historical and not system_structure_current:
            from .plan_preparation_ui import info as preparation_ui_info
            value=preparation_ui_info(self,None,study_id)
            if value['supported']:response['plan_preparation_ui']=value
        if module_id in ('A04','A06_PREP') and not historical and not system_a04 and not system_structure_current:
            from .plan_selection_ui import info as selection_ui_info
            value=selection_ui_info(self,None,study_id)
            if value['supported']:
                response['plan_selection_ui']=value
                if module_id=='A06_PREP':
                    response['review']['continue'].update(available=False,note_zh='新方案固定输入须从新版准备入口继续，不运行旧固定流程。')
                    for key in ('docking_preparation','docking_review','docking_candidates','docking_trial','docking_coverage'):
                        response[key]=None
        if module_id=='A03_SELECT' and not historical:
            from .plan_compounds_view import info as compounds_info
            value=compounds_info(self,None,study_id,workflow=shared_read_workflow)
            if value['supported']:
                response['plan_compounds']=value
                response['compound_selection']=None
                response['docking_review']=None
                response['review']['continue'].update(available=False,note_zh='请仅保存名单的独立复核决定；本方案下游从对应新版入口明确执行。')
        if module_id in ('A00','A02','A03','A04') and not historical and not system_execution_result:
            from science_modules.plan_stages_contract import info as stages_info
            value=stages_info(workflow,study_id)
            if value['supported']:
                response['review']['continue'].update(available=False,note_zh='请仅保存本阶段复核决定，再到本方案阶段入口明确执行已就绪的下一步。')
                if (module_id=='A03' and value['plan_mode']=='personalized' and run
                        and run['inputs'].get('analysis_plan_id')==value['expected_plan_id']
                        and is_plan_created(workflow,real)):
                    response['review']['continue']['note_zh']='通过 A03 后，系统会并行启动 A04 和 A05。'
                    response['review']['parallel_after_approval']=True
                if self.tasks.active_for(study_id):
                    for stage in value['stages']:
                        stage['enabled']=False;stage['blockers'].append('请等待当前研究后台任务结束')
                response['plan_stages']=value
                if response.get('ppi_run'):
                    response['ppi_run'].update(enabled=False,disabled_reason_zh='请使用新方案阶段入口，不调用旧固定阈值PPI')
        response['plan_a05'] = None
        response['plan_a05_display'] = None
        if module_id == 'A05' and not historical:
            from .plan_a05_display import info as a05_display_info
            display=a05_display_info(self,None,study_id,workflow=shared_read_workflow)
            if display['supported']:response['plan_a05_display']=display
            from ..core.plan_a05 import info as a05_info
            from .plan_a05_view import execution_blocker as a05_blocker
            value = a05_info(workflow, study_id)
            if value['supported'] and not system_execution_result:
                reason = a05_blocker(self.kernel.settings, self.tasks.active_for(study_id))
                if reason:
                    value['enabled'] = False
                    value['blockers'].append(reason)
                response['plan_a05'] = value
        if module_id == 'A01' and not historical:
            from ..core.plan_a01 import info as a01_info
            value = a01_info(workflow, study_id)
            if value['supported']:
                if self.tasks.active_for(study_id):
                    for action in ('acquire', 'publish'):
                        value[action + '_enabled'] = False
                        value[action + '_blockers'].append('请等待当前研究后台任务结束')
                response['plan_a01'] = value
        if response.get('plan_scoring') and response['plan_scoring']['enabled']:
            from .plan_scoring_view import execution_blocker
            reason = execution_blocker(self.kernel.settings, self.tasks.active_for(study_id))
            if reason:
                response['plan_scoring'].update(enabled=False, execution_available=False, blockers=[reason], reason_zh=reason)
                if response.get('scoring_readiness'):
                    response['scoring_readiness'].update(scoring_allowed=False, execution_available=False, blockers=[reason], reason_zh=reason)
        if response.get('reviewable_preparation') and self.tasks.active_for(study_id):
            response['reviewable_preparation'].update(enabled=False, reason_zh='请等待当前研究后台任务结束')
        plan_preparation = bool(module_id == "A06_PREP" and run and
            run.get("config", {}).get("version") in ("A06.plan_preparation.1", "A06.plan_preparation.2",
                "A06.plan_preparation.3", "A06.plan_reference_preparation.1",
                "A06.plan_reference_preparation.2", "A06.plan_reviewable_preparation.1",
                "A06.platform_preparation.1", "A06.platform_qualified_preparation.1"))
        plan_result = bool(run and run.get('config', {}).get('version') in ('A06.plan_scoring.1','A06.platform_execution.1'))
        from ..presenters.system_docking import VERSIONS as SYSTEM_STRUCTURE_VERSIONS
        system_structure=bool(run and run.get('config',{}).get('version') in SYSTEM_STRUCTURE_VERSIONS)
        if plan_preparation and run['config'].get('version') == 'A06.plan_reviewable_preparation.1':
            response['review']['continue'].update(available=False, note_zh='人工决定单独保存；请在新版评分区明确确认执行，不接续旧计算协议。')
        if plan_result:
            response['review']['continue'].update(available=False, note_zh='本版评分独立保存复核决定；新报告协议尚未接通，不调用旧报告。')
        if run and run.get('config',{}).get('version') in ('A06.platform_preparation.1','A06.platform_qualified_preparation.1'):
            response['review']['continue'].update(available=False,note_zh='原生准备与评分分别明确提交，整体人工复核不会自动启动计算。')
        if module_id in ("A06_PREP", "A06") and not historical and not preparation and not handoff and not plan_preparation and not plan_result and not system_structure and not rescue_result and not response['plan_selection_ui']:
            from ..core.automatic_experience import automatic_context
            with workflow.handoff_read_cache():
                response["automatic_docking"] = automatic_context(workflow, real, False, bool(self.tasks.active_for(study_id)))
            response['automatic_docking']['active_task_kind'] = (self.tasks.active_for(study_id) or {}).get('kind')
            if not self.kernel.settings.science_tools_root:
                response["automatic_docking"].update(enabled=False, disabled_reason_zh="尚未配置固定对接工具目录")
            if not self.kernel.settings.science_repair_packages:
                response["automatic_docking"].update(enabled=False, disabled_reason_zh="尚未配置固定侧链修补依赖目录")
            if module_id == "A06_PREP":
                response["module"].update(title_zh="对接准备与自动计算", purpose_zh="连接本研究资料，一次确认后自动准备、质控、对接与出图；结果另行复核。")
                response["review"].update(can_review=False, allowed_decisions=[])
                response["review"]["continue"]["available"] = False
                if response['automatic_docking'].get('latest'):
                    for key in ('docking_trial', 'docking_review', 'docking_preparation', 'docking_coverage', 'docking_candidates'):
                        response[key] = None
            if run and run.get("config", {}).get("schema_version") in ("A06.automatic.1", "A06.automatic.2", "A06.automatic.3"):
                response["review"]["continue"].update(note_zh="独立复核通过后接续双报告；仍需A05复核及同批排名通路图，报告停在A07复核。")
                for key in ("docking_trial", "docking_review", "docking_preparation", "docking_coverage", "docking_candidates"):
                    response[key] = None
        if historical and auto_result:
            from ..core.automatic_experience import historical_context
            response['automatic_docking'] = historical_context(workflow, real, run)
        literature_input = bool(result and result.get('summary', {}).get('input_profile') == 'ModuleA.literature_input.1')
        if literature_input and module_id in ('A01', 'A02'):
            # 文献归档输入不伪装成常规采集表单，原件及身份明细仍可从表格、文件入口核对。
            for key in ('source_uploads', 'disease_scope', 'normalization', 'disease_workflow'):
                response[key] = None
            response['module'].update(title_zh='单成分靶点' if module_id == 'A01' else '文献疾病靶点',
                purpose_zh='核对作者公开历史名单及官方身份标准化结果；本研究为同输入方法对比。')
        if system_structure and result:
            from .system_docking_view import apply as apply_system_docking
            apply_system_docking(workflow,real,run,result,response)
        if rescue_result and result:
            from .system_rescue_view import apply as apply_rescue
            apply_rescue(workflow, real, run, result, response)
        if native_result and result:
            from .native_results import apply as apply_native
            apply_native(workflow, real, run, result, response)
        response['receptor_rescue_available'] = bool(module_id == 'A06_PREP' and system_structure and not historical)
        response['system_exports'] = None
        if system_structure and result and not historical:
            # 只读资格来自本批归档，不在页面请求里生成图表或Excel。
            from ..core.system_export_registry import info as export_info
            from .system_exports import downloads
            exports = export_info(workflow, study_id)
            exports['current'] = downloads(study_id, exports['current'])
            exports['history'] = [downloads(study_id, row) for row in exports['history']]
            if self.tasks.active_for(study_id):
                exports['enabled'] = False
                exports['blockers'].append('请等待本研究当前任务结束')
            response['system_exports'] = exports
        response["operation_guide"] = None if plan_preparation or plan_result or system_structure or system_execution_result or rescue_result or native_result else operation_navigation(response, result)
        if system_execution_result and module_id in ('A01','A02','A03','A04','A05'):
            from ..presenters.base import focus
            response['focus'].append(focus('本版由统一批次接续',
                '请在项目的“统一执行与续做”中查看本批进度并明确续做；此处保留结果和独立复核，不使用旧逐阶段执行表单。系统校验不代表人工复核通过。',tier='should_know'))
        response['system_receptor_selection'] = None
        if system_execution_result and module_id == 'A04':
            from .system_selection_view import context as system_selection_context
            response['system_receptor_selection'] = system_selection_context(workflow, real, run)
            response['ppi_run'] = None
            response['identity_plan'] = None
            response['plan_selection_ui'] = None
            response['docking_candidates'] = None
        response["input_audit"] = input_audit_context(workflow, real, module_id, run, result, stale=not historical and state["code"] == "stale")
        if literature_input and module_id in ('A01', 'A02'):
            response['input_audit'] = None  # 两侧文献数量已由同源结果数量链展示，避免重复常规范围表。
        from .review_blockers import blockers
        response['review']['blockers'] = blockers(response, result, study_id)
        if not historical and module_id in ('A01', 'A02') and is_plan_created(workflow, real):
            plans = workflow._analysis_plan_records(real)
            if plans and plans[-1]['plan']['mode'] == 'personalized':
                response['review']['review_at_intersection'] = True
        if response['review']['blockers']:
            reason = '、'.join(item['title_zh'] for item in response['review']['blockers'])
            response['review']['blocked_reason_zh'] = reason
            response['state']['reason_zh'] = reason
        return response

    @staticmethod
    def _run_info(workflow, manifest, run, result, history) -> dict:
        order = next((h["order_zh"] for h in history if h["run_id"] == run["run_id"]), None)
        return {"run_id": run["run_id"], "artifact_id": run["artifact_id"], "order_zh": order, "created_at": run.get("created_at"),
                "reason_zh": run.get("reason"), "parent_runs": run.get("parent_runs", {}),
                "is_current": manifest["current"].get(run["module_id"]) == run["run_id"],
                "is_active": workflow.active(manifest, run["run_id"]),
                "finished_at": (result or {}).get("created_at")}

    @staticmethod
    def _config_params(run: dict, existing: list[dict]) -> list[dict]:
        """把 run.json 中记录的简单配置项列为参数（来源：运行记录）。"""
        seen = {p["label_zh"] for p in existing}
        params = []
        config=run.get("config") or {}
        display_rule=config.get("display_rule")
        if display_rule:
            for key,label in (("go_graph","GO图各类名额"),("go_table","GO表各类名额"),("kegg_graph","KEGG图名额"),("kegg_tables","KEGG两表各名额")):
                params.append({"label_zh":label,"value":str(display_rule[key]),"origin":"run_config"})
        for key, value in config.items():
            if display_rule and key in ("show_GO","show_KEGG"):
                continue  # 这是冻结统计基线的旧展示字段，当前名额读取版本化display_rule。
            if isinstance(value, (str, int, float, bool)) and key not in seen and len(params) < 30:
                params.append({"label_zh": key, "value": value if isinstance(value, str) else str(value), "origin": "run_config"})
        return params

    def _review_info(self, workflow, manifest, module_id, state, result, review, historical) -> dict:
        reviews = self._reviews_for(workflow, manifest, result["artifact_id"]) if result else []
        blocked = state.get("handoff_blocked")
        can = bool(state.get("can_review")) and not historical and not manifest.get("trashed") and bool(result) and result.get("outcome") != "failed"
        batch = None
        if module_id in ("A01", "A02") and manifest.get("workflow_profile") in PREUPLOAD_PROFILES:
            batch = "A02" if module_id == "A01" else "A01"
            a01 = manifest['current'].get('A01')
            if a01 and workflow.run(manifest, a01).get('config', {}).get('version') == 'A01.multisource.collect.1':
                batch = None  # 新三库独立复核，不能因补A01重新签署已经批准的A02。
        return {
            "current": ({k: review.get(k) for k in ("review_id", "decision", "reviewer", "note", "created_at", "batch")} if review else None),
            "history": reviews,
            "can_review": can,
            "allowed_decisions": [d for d in ("approved", "rejected", "pending") if not (d == "approved" and blocked)],
            "blocked_reason_zh": state.get("reason_zh") if blocked else None,
            "expected_review_id": review["review_id"] if review else None,
            "run_id": result["run_id"] if result else None,
            "batch_with": batch,
            "continue": {"available": can and not blocked and module_id != "A07",
                         "note_zh": ("A07 是最后一步，通过后两份正式报告即发布，没有下一关口。" if module_id == "A07"
                                     else "仍有待处理事项，暂不能通过，只能保存决定。" if blocked
                                     else "通过后将按既定规则在后台自动生成下一批结果，并停在下一个人工关口；程序不会代签任何模块。")},
            "already_approved": state.get("code") in ("approved", "published"),
        }

    @staticmethod
    def _reviews_for(workflow, manifest, artifact_id) -> list[dict]:
        out = []
        root = workflow.location(manifest["study_id"])
        for record in manifest.get("reviews", []):
            try:
                item = read_json(verified_file(root, record))
            except Exception:
                continue
            if item.get("artifact_id") == artifact_id:
                out.append({k: item.get(k) for k in ("review_id", "decision", "reviewer", "note", "created_at", "previous_review_id", "batch")})
        return out

    @staticmethod
    def _trace(study_id, run, result, review) -> list[dict]:
        if not run:
            return [{"label_zh": "研究编号", "value": study_id}]
        rows = [("研究编号", study_id), ("运行编号", run.get("run_id")), ("产物编号", run.get("artifact_id")),
                ("复核编号", review.get("review_id") if review else "待复核"), ("输入指纹", run.get("input_hash")),
                ("配置指纹", run.get("config_hash")), ("代码版本", run.get("code_version")), ("环境版本", run.get("environment_version")),
                ("开始时间", run.get("created_at")), ("完成时间", (result or {}).get("created_at"))]
        for module, parent in (run.get("parent_runs") or {}).items():
            rows.append(("上游 " + module, parent))
        return [{"label_zh": k, "value": v} for k, v in rows if v]

    # ------------------------------------------------------------------ 历史、表格、文件
    def runs(self, study_id: str, module_id: str, workflow=None, manifest=None) -> list[dict]:
        workflow = workflow or self.kernel.read_workflow()
        manifest = manifest or self._manifest(study_id)
        items = []
        for run_id in manifest["runs"]:
            try:
                run = workflow.run(manifest, run_id)
            except Exception:
                continue
            if run["module_id"] != module_id:
                continue
            outcome, decision = None, None
            record = manifest["runs"][run_id].get("result_file")
            if record:
                # 历史列表只核验 result.json 本身，不逐个核验全部附件，保证列表打开速度
                try:
                    result = read_json(verified_file(workflow.location(study_id), record))
                    outcome = result["outcome"]
                    latest = workflow.latest_review(manifest, result["artifact_id"])
                    decision = latest["decision"] if latest else None
                except Exception:
                    outcome = "unavailable"
            items.append({"run_id": run_id, "created_at": run.get("created_at"), "reason_zh": run.get("reason"), "outcome": outcome,
                          "review_decision": decision, "is_current": manifest["current"].get(module_id) == run_id})
        items.sort(key=lambda r: r["created_at"] or "")
        for index, item in enumerate(items, start=1):
            item["order_zh"] = f"第 {index} 次运行"
        return list(reversed(items))

    @staticmethod
    def _table_index(result) -> list[dict]:
        out = []
        for name, rows in ((result or {}).get("tables") or {}).items():
            if isinstance(rows, list):
                columns = list(dict.fromkeys(k for row in rows[:200] for k in row))
                out.append({"name": name, "kind": "rows", "row_count": len(rows), "columns": columns})
            else:
                out.append({"name": name, "kind": "object", "row_count": None, "columns": []})
        return out

    def _read_result(self, workflow, manifest, run_id):
        """同批表格/图像并发读取只合并正在进行的完整核验，结束或失败即清除。"""
        key = (manifest["study_id"], run_id, fingerprint(manifest["runs"][run_id]))
        return self._result_flight.run(key, lambda: workflow.result(manifest, run_id))

    def table(self, study_id: str, module_id: str, name: str, run_id: str | None, page: int, size: int, q: str) -> dict:
        workflow = self.kernel.read_workflow()
        manifest = self._manifest(study_id)
        run_id = run_id or manifest["current"].get(module_id)
        if not run_id or run_id not in manifest["runs"]:
            raise not_found("运行")
        try:
            result = self._read_result(workflow, manifest, run_id)
        except ContractError as error:
            raise from_contract(str(error))
        if not result or workflow.run(manifest, run_id)["module_id"] != module_id:
            raise not_found("结果")
        rows = (result.get("tables") or {}).get(name)
        if rows is None:
            raise not_found("表格 " + name)
        if isinstance(rows, dict):
            return {"name": name, "kind": "object", "data": rows}
        if module_id == "A02" and name == "source_summary":
            from ..presenters.sources import source_display_rows
            rows = source_display_rows(rows)
        if q:
            needle = q.lower()
            rows = [r for r in rows if any(needle in str(v).lower() for v in r.values())]
        size = max(1, min(size, 500))
        page = max(1, page)
        columns = list(dict.fromkeys(k for row in rows[:200] for k in row))
        return {"name": name, "kind": "rows", "columns": columns, "total": len(rows), "page": page, "size": size,
                "items": rows[(page - 1) * size: page * size]}

    @staticmethod
    def _files(run, result) -> list[dict]:
        """结果索引中的全部归档文件。下载键为 <run_id>.<序号>，只能指向索引内文件。"""
        if not result:
            return []
        out = []
        for index, record in enumerate(result.get("files") or []):
            path = record.get("path", "")
            suffix = Path(path).suffix.lower()
            out.append({"key": f"{result['run_id']}.{index}", "role": record.get("role"), "name": Path(path).name, "path": path,
                        "bytes": record.get("bytes"), "sha256": record.get("sha256"), "inline": suffix in INLINE_TYPES})
        return out

    @staticmethod
    def _link_report_files(parts: dict, files: list[dict], result: dict | None) -> None:
        """A07 的两份 Word：优先用结果文件索引的下载键；报告登记在 report_files 表中时用 <run_id>.r<行号>。"""
        by_path = {f["path"]: f["key"] for f in files}
        for item in parts.get("special", {}).get("report_files", []) or []:
            key = by_path.get(item.get("path"))
            if key is None and result is not None and item.get("row") is not None:
                key = f"{result['run_id']}.r{item['row']}"
            item["key"] = key

    def file(self, study_id: str, key: str) -> tuple[Path, str, str]:
        run_id, _, index = key.rpartition(".")
        if run_id.startswith("ranked_maps_") and index.isdigit():
            workflow = self.kernel.read_workflow()
            manifest = self._manifest(study_id)
            try:
                path = workflow.ranked_map_file(manifest, run_id, int(index))
            except ContractError as error:
                raise from_contract(str(error))
            return path, path.name, mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        if run_id.startswith("bilingual_display_") and index.isdigit():
            workflow = self.kernel.read_workflow()
            manifest = self._manifest(study_id)
            rows = manifest.get("bilingual_display_records", [])
            row = next((r for r in rows if r["display_id"] == run_id), None)
            if not row or row["binding"]["study_id"] != study_id or int(index) >= len(row["files"]):
                raise not_found("双语显示文件")
            path = verified_file(workflow.location(study_id), row["files"][int(index)])
            return path, path.name, mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        if run_id.startswith("dock_artifact_") and index.isdigit():
            workflow = self.kernel.read_workflow()
            manifest = self._manifest(study_id)
            try:
                path = workflow.docking_artifact_file(manifest, run_id, int(index))
            except ContractError as error:
                if str(error) == "附件文件不存在":
                    raise not_found("本研究的出图附件")
                raise from_contract(str(error))
            item = next(r for r in workflow.artifact_records(manifest) if r["artifact_id"] == run_id)
            name = (item["name_zh"] + ".zip"
                    if index == "0" and item["kind"] in ("package", "bundle") else path.name)
            if index == "0" and item["kind"] == "image":
                name = item["name_zh"]
            return path, name, mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        if run_id.startswith("prep_link_") and index.isdigit():
            workflow = self.kernel.read_workflow()
            manifest = self._manifest(study_id)
            matches = [read_json(verified_file(workflow.location(study_id), r)) for r in manifest.get("trial_preparation_link_records", [])]
            link = next((r for r in matches if r["link_id"] == run_id), None)
            if not link or link["binding"]["study_id"] != study_id or int(index) >= len(link["files"]):
                raise not_found("准备关联文件")
            record = link["files"][int(index)]
            path = verified_file(workflow.location(study_id), record)
            return path, Path(record["path"]).name, mimetypes.guess_type(record["path"])[0] or "application/octet-stream"
        if run_id.startswith("trial_") and index.isdigit():
            workflow = self.kernel.read_workflow()
            manifest = self._manifest(study_id)
            rows = [r for r in manifest.get("docking_trial_records", []) if r["trial_id"] == run_id]
            if len(rows) != 1 or rows[0]["state"] != "completed":
                raise not_found("试算归档")
            records = rows[0].get("files", [])
            position = int(index)
            if position >= len(records):
                raise not_found("试算文件")
            record = records[position]
            try:
                path = verified_file(workflow.location(study_id), record)
            except ContractError as error:
                raise from_contract(str(error))
            mime = INLINE_TYPES.get(Path(record["path"]).suffix.lower()) or mimetypes.guess_type(record["path"])[0] or "application/octet-stream"
            return path, Path(record["path"]).name, mime
        from_report_table = index.startswith("r") and index[1:].isdigit()
        if not run_id.startswith("run_") or not (index.isdigit() or from_report_table):
            raise ApiError(400, "BAD_REQUEST", "文件编号格式不正确")
        workflow = self.kernel.read_workflow()
        manifest = self._manifest(study_id)
        if run_id not in manifest["runs"]:
            raise not_found("文件")
        try:
            # 并发共享整批核验；下面仍逐个核验所选附件，不跳过下载指纹。
            result = self._read_result(workflow, manifest, run_id)
        except ContractError as error:
            raise from_contract(str(error))
        if from_report_table:
            # A07 报告登记在 report_files 表中：同样要求含路径、大小和指纹，并逐字节核验
            records = ((result or {}).get("tables") or {}).get("report_files") or []
            position = int(index[1:])
        else:
            records = (result or {}).get("files") or []
            position = int(index)
        if position >= len(records) or not all(k in records[position] for k in ("path", "sha256", "bytes")):
            raise not_found("文件")
        record = records[position]
        try:
            path = verified_file(workflow.location(study_id), record)
        except ContractError as error:
            raise from_contract(str(error))
        suffix = Path(record["path"]).suffix.lower()
        mime = INLINE_TYPES.get(suffix) or mimetypes.guess_type(record["path"])[0] or "application/octet-stream"
        return Path(path), Path(record["path"]).name, mime


__all__ = ["Views", "LABELS", "PREUPLOAD_PROFILES"]
