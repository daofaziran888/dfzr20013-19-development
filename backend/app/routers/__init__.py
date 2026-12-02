"""业务路由汇总：联排导入固定路径在前，通用模块资源路由在后。"""
from __future__ import annotations

from app.routers import audio_cue, resource

ROUTERS = [audio_cue, resource]
