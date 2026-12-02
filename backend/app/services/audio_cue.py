"""联排导入领域服务：把舞监音控对照表变成节目可签领的音轨凭证。

一条凭证由「台口 + 场次 + 节目编号 + 排练码 + 音轨编号」唯一确定，前四项
必须与演出节目完全对应，另一场同名同码不能冒用。状态流转：

    草稿（信息不全）→ 已审核（可签领）→ 已签领 → 已试播（终态，不可回写）
                       同场替代导入时旧凭证 → 已停用

导入批次跟随每一条凭证保留；一旦完成试播，实际试播音轨与当时的批次会被
快照下来，后续任何导入都不能改写。
"""
from __future__ import annotations

from typing import Any

from app.store import store

# 一条凭证成立的确认条件：缺一不可，缺项要能逐项报给导入员。
CONFIRM_FIELDS = ["台口", "场次", "节目编号", "排练码", "音轨编号", "导入批次", "审核结论"]
# 用来判定「同一行 / 同一条凭证」的业务键（场次缺失的草稿也参与匹配）。
IDENTITY_FIELDS = ["台口", "场次", "节目编号", "排练码", "音轨编号"]
# 一个节目在一个台口场次下当前可签领/使用的正式凭证键。
SCOPE_FIELDS = ["台口", "场次", "节目编号", "排练码"]
APPROVED = "通过彩排审核"
TERMINAL_STATUSES = ("已试播",)
ACTIVE_STATUSES = ("已审核", "已签领")

STATUS_ORDER = ["草稿", "已审核", "已签领", "已停用", "已试播"]
LIST_FIELDS = [
    "台口", "场次", "节目编号", "排练码", "音轨编号", "导入批次", "审核结论",
    "签领节目", "实际试播音轨", "试播批次", "登记编号", "负责人", "生效版本", "备注说明",
]


def _clean(values: dict[str, Any]) -> dict[str, str]:
    return {key: str(values.get(key) or "").strip() for key in CONFIRM_FIELDS}


def _identity(values: dict[str, str]) -> tuple[str, ...]:
    return tuple(values[field] for field in IDENTITY_FIELDS)


def _scope(values: dict[str, str]) -> tuple[str, ...]:
    return tuple(values[field] for field in SCOPE_FIELDS)


class AudioCueService:
    """音轨凭证的导入、签领与音控签到，不经过通用 CRUD 基类。"""

    MODULE = "audio_cue"
    ENTITY = "音轨凭证"
    LIST_FIELDS = LIST_FIELDS
    REQUIRED_FIELDS = CONFIRM_FIELDS
    STATUS_ORDER = STATUS_ORDER

    # -- 查询 ----------------------------------------------------------------
    def list_entries(
        self,
        *,
        filters: dict[str, str] | None = None,
        keyword: str | None = None,
        status: str | None = None,
        page: int = 1,
        size: int = 20,
    ) -> tuple[list[dict[str, Any]], int]:
        rows = list(store.rows(self.MODULE))
        for field, expected in (filters or {}).items():
            if field in LIST_FIELDS:
                rows = [row for row in rows
                        if expected.casefold() in str(row.get(field, "")).casefold()]
        if keyword:
            rows = [row for row in rows
                    if keyword.casefold() in " ".join(str(row.get(f, "")) for f in LIST_FIELDS).casefold()]
        if status:
            rows = [row for row in rows if row.get("status") == status]
        total = len(rows)
        start = (page - 1) * size
        return rows[start:start + size], total

    def get_entry(self, entry_id: int) -> dict[str, Any] | None:
        return store.find(self.MODULE, entry_id)

    def find_active_cue(self, scope: dict[str, Any]) -> dict[str, Any] | None:
        """返回某个台口/场次/节目/排练码下当前可签领或使用的正式凭证。

        已签领（试播员手里的原领用）优先于仅已审核的替代轨，保证补报替代音轨
        之后仍能用原领用继续试播。
        """
        target = tuple(str(scope.get(field) or "").strip() for field in SCOPE_FIELDS)

        def in_scope(row: dict[str, Any]) -> bool:
            return tuple(str(row.get(field) or "").strip() for field in SCOPE_FIELDS) == target

        rows = store.rows(self.MODULE)
        for preferred in ("已签领", "已审核"):
            for row in rows:
                if in_scope(row) and row.get("status") == preferred:
                    return row
        return None

    # -- 通用登记入口：联排导入模块不开放普通登记，统一走导入规则 --------------
    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        entry, _message = self.import_cue(values)
        if entry is None:
            missing = [field for field in CONFIRM_FIELDS if not str(values.get(field) or "").strip()]
            return None, missing or CONFIRM_FIELDS
        return entry, []

    # -- 联排导入 ------------------------------------------------------------
    def import_cue(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        with store.edit(self.MODULE):
            return self._import_cue(values)

    def _find_same_row(
        self, rows: list[dict[str, Any]], cleaned: dict[str, str],
    ) -> dict[str, Any] | None:
        """定位同一行凭证：先按完整业务键精确匹配，再允许草稿缺项补齐。

        晚场行初次导入时「场次」可能缺失，先落成草稿；后续补齐场次时，草稿
        里为空的确认项视为待补齐，按其余稳定键（台口/节目/排练码/音轨）恢复
        同一行，而不是新建第二条凭证。
        """
        identity = _identity(cleaned)
        for row in rows:
            if tuple(str(row.get(field) or "").strip() for field in IDENTITY_FIELDS) == identity:
                return row
        recoverable = [
            row for row in rows
            if row.get("status") == "草稿"
            and all(
                not str(row.get(field) or "").strip()
                or str(row.get(field) or "").strip() == cleaned[field]
                for field in IDENTITY_FIELDS
            )
        ]
        if recoverable:
            return max(recoverable, key=lambda row: int(row.get("id", 0)))
        return None

    def _import_cue(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        cleaned = _clean(values)
        rows = store.rows(self.MODULE)

        existing = self._find_same_row(rows, cleaned)
        # 已完成试播的凭证是事实记录：实际音轨、当时批次一律不得回写。
        if existing is not None and existing.get("status") in TERMINAL_STATUSES:
            return None, (
                f"音轨 {cleaned['音轨编号']} 已完成试播（实际响起 {existing.get('实际试播音轨')}，"
                f"导入批次 {existing.get('导入批次')}），不能回写已完成试播"
            )

        missing = [field for field in CONFIRM_FIELDS if not cleaned[field]]
        if missing:
            if existing is not None and existing.get("status") != "草稿":
                return None, (
                    f"缺少确认条件：{'、'.join(missing)}；音轨 {cleaned['音轨编号']} 已是"
                    f"{existing.get('status')}正式凭证，不完整输入不能改回草稿"
                )
            # 不完整输入：同一行落到/更新草稿，不创建正式凭证，并点名缺哪项确认条件。
            entry = existing or self._new_draft(rows, cleaned, values)
            for field in LIST_FIELDS:
                if field in values and values.get(field) is not None:
                    entry[field] = values.get(field)
            entry["status"] = "草稿"
            entry["pending"] = True
            entry["abnormal"] = False
            return None, f"缺少确认条件：{'、'.join(missing)}，该行已暂存为草稿，补齐同一行后可恢复"

        if cleaned["审核结论"] != APPROVED:
            return None, f"音轨 {cleaned['音轨编号']} 未通过彩排审核，不能成为可签领凭证"

        if existing is not None:
            # 同一行补齐：恢复原草稿/更新既有凭证，保持同场同轨只有一条，不新增凭证。
            entry = existing
            entry.update({field: cleaned[field] for field in CONFIRM_FIELDS})
            if entry.get("status") == "草稿":
                entry["status"] = "已审核"
        else:
            # 同场替代导入：仅顶替尚未被领用的「已审核」凭证。已签领的原领用仍在
            # 试播员手里（要用原领用继续试播）、已试播凭证是事实记录，都必须保留。
            for row in rows:
                if tuple(str(row.get(field) or "").strip() for field in SCOPE_FIELDS) == _scope(cleaned) \
                        and row.get("status") == "已审核":
                    row["status"] = "已停用"
                    row["pending"] = False
            entry = self._new_draft(rows, cleaned, values)
            entry.update({field: cleaned[field] for field in CONFIRM_FIELDS})
            entry["status"] = "已审核"
        entry["pending"] = entry["status"] != "已试播"
        entry["abnormal"] = False
        return entry, f"音轨凭证已导入：{cleaned['场次']} {cleaned['节目编号']} / {cleaned['音轨编号']}"

    def _new_draft(self, rows: list[dict[str, Any]], cleaned: dict[str, str],
                   raw: dict[str, Any]) -> dict[str, Any]:
        entry: dict[str, Any] = {
            "id": max((int(row.get("id", 0)) for row in rows), default=0) + 1,
            "status": "草稿",
            "pending": True,
            "abnormal": False,
            "签领节目": None,
            "实际试播音轨": None,
            "试播批次": None,
        }
        for field in LIST_FIELDS:
            entry[field] = raw.get(field) if raw.get(field) is not None else cleaned.get(field, "")
        rows.append(entry)
        return entry

    # -- 签领凭证（由演出节目「编排节目」调用，也可直接动作驱动） --------------
    def claim(self, cue_id: int, scope: dict[str, Any], program_id: int) -> tuple[dict[str, Any] | None, str]:
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, cue_id)
            if entry is None:
                return None, f"音轨凭证 {cue_id} 不存在或已归档"
            if entry.get("status") in TERMINAL_STATUSES:
                return None, "该音轨已完成试播，不能再次签领"
            mismatch = [
                field for field in SCOPE_FIELDS
                if str(entry.get(field) or "").strip() != str(scope.get(field) or "").strip()
            ]
            if mismatch:
                # 另一场同名同码不能冒用：台口/场次/节目/排练码必须逐项对应。
                return None, (
                    f"凭证归属 {entry.get('台口')}/{entry.get('场次')}/{entry.get('节目编号')}/"
                    f"{entry.get('排练码')}，与待确认节目不一致（不符项：{'、'.join(mismatch)}），"
                    "两个场次的音轨不能混用"
                )
            if entry.get("status") not in ACTIVE_STATUSES:
                return None, f"音轨 {entry.get('音轨编号')} 当前状态为{entry.get('status')}，不能签领"
            if entry.get("status") == "已签领" and entry.get("签领节目") != program_id:
                # 凭证已被另一个节目领用：同名同码的另一场不能冒用。
                return None, (
                    f"音轨 {entry.get('音轨编号')} 已由节目 {entry.get('签领节目')} 领用，"
                    f"{entry.get('场次')}场次凭证不能用于其他节目"
                )
            entry["status"] = "已签领"
            entry["签领节目"] = program_id
            entry["pending"] = True
            return entry, f"音轨 {entry.get('音轨编号')} 已由节目 {program_id} 签领"

    # -- 音控签到：确认这次真正试播的音轨，落下不可变事实 ----------------------
    def check_in(self, cue_id: int, actual_track: str) -> tuple[dict[str, Any] | None, str]:
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, cue_id)
            if entry is None:
                return None, f"音轨凭证 {cue_id} 不存在或已归档"
            if entry.get("status") in TERMINAL_STATUSES:
                return None, "该音轨已完成试播，不能重复签到"
            if entry.get("status") != "已签领":
                return None, f"音轨 {entry.get('音轨编号')} 尚未签领，不能音控签到"
            actual_track = str(actual_track or "").strip()
            if actual_track != str(entry.get("音轨编号") or "").strip():
                return None, (
                    f"实际听到的轨号 {actual_track} 与当前凭证 {entry.get('音轨编号')} 不一致，"
                    "请先核对轨号再签到"
                )
            # 快照：实际响起的音轨与当时的导入批次永久保留。
            entry["status"] = "已试播"
            entry["实际试播音轨"] = actual_track
            entry["试播批次"] = entry.get("导入批次")
            entry["pending"] = False
            return entry, f"音控签到完成：{entry.get('场次')} 实际响起 {actual_track}"

    # -- 动作入口（路由统一动作协议） ----------------------------------------
    def run_action(
        self, entry_id: int, action: str, values: dict[str, Any] | None = None,
        actual_track: str | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        if action == "签领凭证":
            scope = values or {}
            program_id = scope.get("program_id")
            return self.claim(entry_id, scope, int(program_id) if program_id is not None else 0)
        if action == "音控签到":
            return self.check_in(entry_id, actual_track or "")
        return None, f"动作「{action}」不属于{self.ENTITY}可执行范围"

    def domain_snapshot(self) -> dict[str, Any]:
        rows = store.rows(self.MODULE)
        return {
            "module": self.MODULE,
            "entity": self.ENTITY,
            "artifact": "音轨凭证状态记录",
            "count": len(rows),
            "by_status": {
                status: sum(1 for row in rows if row.get("status") == status)
                for status in STATUS_ORDER
            },
            "abnormal": sum(1 for row in rows if row.get("abnormal")),
        }
