"""verifier 夹具：候选服务、HTTP 客户端、Playwright 浏览器。"""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest

VERIFIER_DIR = Path(__file__).resolve().parent
if str(VERIFIER_DIR) not in sys.path:
    sys.path.insert(0, str(VERIFIER_DIR))

from verifier_harness import (  # noqa: E402
    Api,
    CandidateServer,
    FIXTURE_V1_DB,
    base_config,
    write_config,
)


@pytest.fixture()
def make_server(tmp_path):
    """创建并启动候选服务；测试可传自定义配置/业务日期/是否预置 v1 快照。"""
    servers: list[CandidateServer] = []
    counter = {"n": 0}

    def _make(config=None, today: str = "2026-12-14", v1_db: bool = False, data_dir=None) -> CandidateServer:
        idx = counter["n"]
        counter["n"] += 1
        dd = Path(data_dir) if data_dir is not None else (tmp_path / f"data-{idx}")
        dd.mkdir(parents=True, exist_ok=True)
        if v1_db:
            shutil.copy2(FIXTURE_V1_DB, dd / "library.db")
        cfg = config if config is not None else base_config()
        cfg_path = tmp_path / f"config-{idx}.json"
        write_config(cfg_path, cfg)
        srv = CandidateServer(dd, cfg_path, today=today)
        srv.start()
        servers.append(srv)
        return srv

    yield _make
    for srv in servers:
        srv.stop()


@pytest.fixture()
def server(make_server) -> CandidateServer:
    return make_server(today="2026-12-14")


@pytest.fixture()
def api(server) -> Api:
    return Api(server)


@pytest.fixture(scope="session")
def browser():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        try:
            yield browser
        finally:
            browser.close()
