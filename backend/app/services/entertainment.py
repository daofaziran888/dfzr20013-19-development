"""演出节目领域服务。

节目点「编排节目」时先按台口/场次/节目编号/排练码核验联排导入的音轨凭证，
凭证通过校验后由本场节目签领；之后「音控签到」确认这次真正试播的音轨。
两个场次的同名同码节目各有独立凭证，不能混用；已完成试播的节目不可回写。
"""
from __future__ import annotations

from typing import Any

from app.services.audio_cue import SCOPE_FIELDS, AudioCueService
from app.services.base import BaseModuleService
from app.store import store


class EntertainmentService(BaseModuleService):
    MODULE = "entertainment"
    ENTITY = "节目单"
    OPERATION_TERM = "编排节目"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "节目编号", "台口", "场次", "排练码", "节目类型", "表演时长", "演员名单",
        "设备要求", "签领凭证", "实际试播音轨", "登记编号", "负责人", "生效版本", "备注说明",
    ]
    # 业务对应关系（台口/场次/节目/排练码）是凭证核验前提，与原有节目信息同为必填。
    REQUIRED_FIELDS = [
        "节目编号", "台口", "场次", "排练码", "节目类型", "表演时长", "演员名单",
    ]
    STATUS_ORDER = ["草稿", "待确认", "已编排", "已试播", "已撤回"]
    ACTION_RULES = {
        "编排节目": "已编排",
        "音控签到": "已试播",
        "提交确认": "待确认",
        "撤回记录": "已撤回",
    }
    NEGATIVE_ACTIONS = ["撤回记录"]
    TERMINAL_STATUSES = ("已试播",)

    def __init__(self) -> None:
        self.cues = AudioCueService()

    def run_action(
        self,
        entry_id: int,
        action: str,
        values: dict[str, Any] | None = None,
        actual_track: str | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        if action not in ("编排节目", "音控签到"):
            return super().run_action(entry_id, action)
        # 先在事务外完成全部只读核验，避免凭证与节目两个模块的写事务嵌套。
        program = store.find(self.MODULE, entry_id)
        if program is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if program.get("status") in self.TERMINAL_STATUSES:
            return None, "节目已完成试播，试播事实不可回写"

        scope = {field: str(program.get(field) or "").strip() for field in SCOPE_FIELDS}
        # 允许在动作里显式给出排练码（例如测试/补录），给出时必须与节目登记一致。
        supplied_code = str((values or {}).get("排练码") or "").strip()
        if supplied_code and supplied_code != scope["排练码"]:
            return None, f"排练码 {supplied_code} 与节目登记的 {scope['排练码']} 不一致"

        cue = self.cues.find_active_cue(scope)
        if cue is None:
            return None, (
                f"找不到 {scope['台口']}/{scope['场次']} 场次下节目 {scope['节目编号']} "
                f"排练码 {scope['排练码']} 对应的已审核音轨凭证，请先完成联排导入"
            )

        if action == "编排节目":
            if cue.get("status") not in ("已审核", "已签领"):
                return None, (
                    f"排练码 {scope['排练码']} 的音轨 {cue.get('音轨编号')} "
                    f"当前为{cue.get('status')}，没有可签领的正式凭证"
                )
            # 凭证已被别的节目领用：同台口下场次/节目必须对应，不能冒用。
            if cue.get("status") == "已签领" and cue.get("签领节目") != entry_id:
                return None, (
                    f"音轨 {cue.get('音轨编号')} 已由节目 {cue.get('签领节目')} 领用，"
                    "另一场同名同码不能冒用即将确认的节目"
                )
            # 凭证签领与节目编排分两个事务顺序提交：先凭证后节目；原领用继续时为幂等更新。
            claimed, message = self.cues.claim(cue["id"], scope, entry_id)
            if claimed is None:
                return None, message
            with store.edit(self.MODULE):
                entry = store.find(self.MODULE, entry_id)
                entry["status"] = "已编排"
                entry["pending"] = True
                entry["abnormal"] = False
                entry["签领凭证"] = claimed["id"]
            return entry, f"节目已编排并签领音轨 {claimed.get('音轨编号')}（批次 {claimed.get('导入批次')}）"

        # 音控签到：节目必须已编排，且实际听到的轨号与当前凭证一致。
        if program.get("status") != "已编排":
            return None, f"节目当前为{program.get('status')}，需先编排节目并签领凭证才能音控签到"
        actual_track = str(actual_track or "").strip()
        if not actual_track:
            return None, "缺少实际听到的音轨轨号，无法音控签到"
        if actual_track != str(cue.get("音轨编号") or "").strip():
            return None, (
                f"实际听到的轨号 {actual_track} 与签领凭证 {cue.get('音轨编号')} 不一致，"
                "请核对实际轨号后再签到"
            )
        checked, message = self.cues.check_in(cue["id"], actual_track)
        if checked is None:
            return None, message
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, entry_id)
            entry["status"] = "已试播"
            entry["pending"] = False
            entry["abnormal"] = False
            entry["实际试播音轨"] = actual_track
            entry["签领凭证"] = checked["id"]
        return entry, f"音控签到完成：{scope['场次']} 实际响起 {actual_track}"
