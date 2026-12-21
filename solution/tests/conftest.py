"""pytest 夹具：每个用例一个临时数据目录 + 独立的配置文件 + 固定业务日期。"""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

DEFAULT_TODAY = "2026-12-14"


def _write_config(target: Path, overrides: dict | None = None) -> None:
    cfg = json.loads((ROOT / "config" / "library.json").read_text(encoding="utf-8"))
    if overrides:
        cfg.update(overrides)
    target.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


@pytest.fixture()
def env(tmp_path, monkeypatch):
    """空库环境：返回 (TestClient, data_dir, config_path, set_today)。"""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    cfg_path = tmp_path / "library.json"
    _write_config(cfg_path)
    monkeypatch.setenv("LIB_DATA_DIR", str(data_dir))
    monkeypatch.setenv("LIB_CONFIG", str(cfg_path))
    monkeypatch.setenv("LIB_TODAY", DEFAULT_TODAY)

    from app.main import create_app

    with TestClient(create_app()) as client:
        def set_today(day: str) -> None:
            monkeypatch.setenv("LIB_TODAY", day)

        yield client, data_dir, cfg_path, set_today


@pytest.fixture()
def snapshot_env(tmp_path, monkeypatch):
    """把仓库自带的数据快照复制到临时目录后启动。"""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    snapshot = ROOT / "data" / "library.db"
    assert snapshot.exists(), "缺少 data/library.db 数据快照（先运行 python scripts/seed.py）"
    shutil.copy2(snapshot, data_dir / "library.db")
    cfg_path = tmp_path / "library.json"
    _write_config(cfg_path)
    monkeypatch.setenv("LIB_DATA_DIR", str(data_dir))
    monkeypatch.setenv("LIB_CONFIG", str(cfg_path))
    monkeypatch.setenv("LIB_TODAY", DEFAULT_TODAY)

    from app.main import create_app

    with TestClient(create_app()) as client:
        yield client, data_dir
