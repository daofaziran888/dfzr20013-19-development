"""流程彩排领域服务。

「联排导入」把舞监的音控对照表导入为演出节目可签领的音轨凭证，实际的
凭证规则（同场替代、缺项暂存、试播不可回写）由 AudioCueService 持有，
这里只做动作分派，避免在彩排记录里复制一份音轨状态机。
"""
from __future__ import annotations

from typing import Any

from app.services.audio_cue import AudioCueService
from app.services.base import BaseModuleService


class RunwayService(BaseModuleService):
    MODULE = "runway"
    ENTITY = "彩排记录"
    OPERATION_TERM = "记录彩排"
    ACTION_HOLD = None
    LIST_FIELDS = ["彩排日期", "参与人员", "环节时长", "衔接问题", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["彩排日期", "参与人员", "环节时长"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {
        "联排导入": "已确认",
        "记录彩排": "已确认",
        "提交确认": "待确认",
        "撤回记录": "已撤回",
    }
    NEGATIVE_ACTIONS = ["撤回记录"]

    def __init__(self) -> None:
        self.cues = AudioCueService()

    def run_action(
        self,
        entry_id: int,
        action: str,
        values: dict[str, Any] | None = None,
        actual_track: str | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        if action != "联排导入":
            return super().run_action(entry_id, action)
        record = self.get_entry(entry_id)
        if record is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        cue, message = self.cues.import_cue(values or {})
        if cue is None:
            return None, message
        return record, f"彩排记录 {entry_id} 已联排导入：{message}"
