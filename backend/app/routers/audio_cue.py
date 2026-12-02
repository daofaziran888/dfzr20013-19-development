"""联排导入路由：舞监音控对照表 → 节目可签领的音轨凭证。

导入是音轨凭证特有的写入入口（草稿补齐、同场替代、试播不可回写），与通用
资源登记分开；列表/详情/动作仍复用通用资源路由。本路由必须先于 resource
注册，避免 /api/audio_cue/import 被动态路径抢占。
"""
from __future__ import annotations

from fastapi import APIRouter

from app.schemas import ActionResult, EntryPayload
from app.services import service_for

router = APIRouter(prefix="/api/audio_cue", tags=["联排导入"])


@router.post("/import", response_model=ActionResult)
def import_cue(payload: EntryPayload) -> ActionResult:
    service = service_for("audio_cue")
    entry, message = service.import_cue(payload.values)
    return ActionResult(ok=entry is not None, message=message, entry=entry)
