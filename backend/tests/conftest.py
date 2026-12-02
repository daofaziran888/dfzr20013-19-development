"""联排导入 / 音控签到端到端测试夹具：每个用例使用独立的临时数据库。"""
from __future__ import annotations

import importlib
import os
import sys
from pathlib import Path

import pytest

BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT))


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db_path = tmp_path / "workbench.sqlite3"
    monkeypatch.setenv("WORKBENCH_DB", str(db_path))
    # 确保 store 是在临时库环境下全新构建的，而不是导入时绑定的默认库。
    for name in list(sys.modules):
        if name == "app" or name.startswith("app."):
            del sys.modules[name]
    from fastapi.testclient import TestClient

    main = importlib.import_module("app.main")
    importlib.import_module("app.services")
    with TestClient(main.app) as test_client:
        yield test_client
    os.environ.pop("WORKBENCH_DB", None)
