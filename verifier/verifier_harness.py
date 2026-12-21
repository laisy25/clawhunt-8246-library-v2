"""verifier 公共设施：启动候选应用、HTTP 客户端、并发请求、配置构造。"""
from __future__ import annotations

import concurrent.futures
import http.client
import json
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

VERIFIER_DIR = Path(__file__).resolve().parent
FIXTURE_V1_DB = VERIFIER_DIR / "fixtures" / "library-v1.db"

BASE_CONFIG: dict[str, Any] = {
    "loan_days": 14,
    "max_renewals": 2,
    "renew_days": 14,
    "grace_days": 2,
    "fine_per_day_cents": 50,
    "fine_cap_cents": 2000,
    "pickup_days": 3,
    "hold_block_fine_cents": 2000,
    "closed_weekdays": [5, 6],
    "holidays": [
        "2026-01-01",
        "2027-01-01",
        "2026-02-16",
        "2026-02-17",
        "2026-02-18",
        "2026-02-19",
        "2026-02-20",
        "2026-04-06",
        "2026-05-01",
        "2026-06-19",
        "2026-09-25",
        "2026-10-01",
        "2026-10-02",
        "2026-10-05",
        "2026-10-06",
        "2026-10-07",
    ],
    "tier_limits": {"student": 5, "teacher": 8, "visitor": 2},
}


def base_config(**overrides: Any) -> dict[str, Any]:
    cfg = json.loads(json.dumps(BASE_CONFIG))
    cfg.update(overrides)
    return cfg


def write_config(path: Path, cfg: dict[str, Any]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def free_port() -> int:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def candidate_dir() -> Path:
    raw = os.environ.get("CANDIDATE_DIR")
    if not raw:
        raise RuntimeError("缺少 CANDIDATE_DIR 环境变量（请通过 run_verifier.py 运行）")
    return Path(raw).resolve()


class _PortBindError(RuntimeError):
    """候选进程因端口绑定失败提前退出：可换端口重试。"""


class CandidateServer:
    """以 `python run.py --port <port>` 启动候选应用，使用临时数据目录/配置/业务日期。"""

    def __init__(self, data_dir: Path, config_path: Path, today: str = "2026-12-14", candidate: Path | None = None):
        self.candidate = Path(candidate or candidate_dir()).resolve()
        self.data_dir = Path(data_dir).resolve()
        self.config_path = Path(config_path).resolve()
        self.today = today
        self.proc: subprocess.Popen | None = None
        self.log_file = None
        self.port: int | None = None
        self.base_url: str = ""
        self._log_paths: list[Path] = []
        self.client: httpx.Client | None = None

    # ------------------------------ 进程管理 ------------------------------ #
    def start(self, timeout: float = 30.0, attempts: int = 6) -> "CandidateServer":
        """启动候选；若命中端口被系统/其它进程占用（Windows 10013/10048），换端口重试。"""
        last_error: Exception | None = None
        for attempt in range(attempts):
            try:
                return self._start_once(timeout)
            except _PortBindError as exc:
                last_error = exc
                self.stop()
                time.sleep(0.4 + 0.25 * attempt)
        assert last_error is not None
        raise last_error

    def _start_once(self, timeout: float = 30.0) -> "CandidateServer":
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.port = free_port()
        self.base_url = f"http://127.0.0.1:{self.port}"
        log_path = self.data_dir.parent / f"candidate-{self.port}.log"
        self._log_paths.append(log_path)
        self.log_file = open(log_path, "ab")
        env = os.environ.copy()
        env.update(
            {
                "LIB_DATA_DIR": str(self.data_dir),
                "LIB_CONFIG": str(self.config_path),
                "LIB_TODAY": self.today,
                "PYTHONUNBUFFERED": "1",
                "PYTHONIOENCODING": "utf-8",
            }
        )
        self.proc = subprocess.Popen(
            [sys.executable, "run.py", "--port", str(self.port)],
            cwd=str(self.candidate),
            env=env,
            stdout=self.log_file,
            stderr=subprocess.STDOUT,
        )
        deadline = time.time() + timeout
        last_err: Exception | None = None
        while time.time() < deadline:
            if self.proc.poll() is not None:
                tail = self.log_tail()
                if any(marker in tail for marker in ("error while attempting to bind", "10013", "10048", "address already in use", "Address already in use")):
                    raise _PortBindError(f"端口 {self.port} 绑定失败（重试）：{tail[-300:]}")
                raise RuntimeError(
                    f"候选应用启动后提前退出（exit={self.proc.returncode}）。日志：\n{tail}"
                )
            try:
                status, _body = _raw_http(self.port, "GET", "/api/health", timeout=1.0)
                if status == 200:
                    self.client = httpx.Client(
                        base_url=self.base_url,
                        timeout=30.0,
                        trust_env=False,
                        limits=httpx.Limits(max_keepalive_connections=20, max_connections=40),
                    )
                    return self
                last_err = RuntimeError(f"health HTTP {status}")
            except Exception as exc:  # noqa: BLE001
                last_err = exc
            time.sleep(0.08)
        raise RuntimeError(f"候选应用 {timeout:.0f}s 内未就绪（{last_err}）。日志：\n{self.log_tail()}")

    def stop(self) -> None:
        if self.client is not None:
            try:
                self.client.close()
            except Exception:  # noqa: BLE001
                pass
            self.client = None
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                try:
                    self.proc.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    pass
        if self.log_file is not None:
            try:
                self.log_file.close()
            except Exception:  # noqa: BLE001
                pass
            self.log_file = None

    def restart(self, today: str | None = None, config_path: Path | None = None) -> "CandidateServer":
        self.stop()
        if today is not None:
            self.today = today
        if config_path is not None:
            self.config_path = Path(config_path).resolve()
        return self.start()

    def log_tail(self, limit: int = 4000) -> str:
        if not self._log_paths:
            return "(无日志)"
        path = self._log_paths[-1]
        if not path.exists():
            return "(日志文件不存在)"
        text = path.read_text(encoding="utf-8", errors="replace")
        return text[-limit:]

    # ------------------------------ HTTP ------------------------------ #
    def request(
        self,
        method: str,
        path: str,
        body: Any = None,
        headers: dict[str, str] | None = None,
        timeout: float = 20.0,
    ) -> httpx.Response:
        if self.client is not None:
            return self.client.request(method, path, json=body, headers=headers, timeout=timeout)
        with httpx.Client(base_url=self.base_url, timeout=timeout, trust_env=False) as client:
            return client.request(method, path, json=body, headers=headers)

    def get(self, path: str, **kwargs: Any) -> httpx.Response:
        return self.request("GET", path, **kwargs)

    def post(self, path: str, body: Any = None, headers: dict[str, str] | None = None, timeout: float = 20.0) -> httpx.Response:
        return self.request("POST", path, body=body, headers=headers, timeout=timeout)

    # ------------------------------ 页面 ------------------------------ #
    def page_url(self) -> str:
        return self.base_url + "/"


def _raw_http(
    port: int, method: str, path: str, body: Any = None, headers: dict[str, str] | None = None, timeout: float = 30.0
) -> tuple[int, bytes]:
    """低开销 HTTP（并发测试与健康检查用）：不经过 httpx 客户端初始化，也绕开本机代理环境变量。"""
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        hdrs = {"Accept": "application/json"}
        data = None
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            hdrs["Content-Type"] = "application/json"
        if headers:
            hdrs.update(headers)
        conn.request(method, path, body=data, headers=hdrs)
        resp = conn.getresponse()
        payload = resp.read()
        return resp.status, payload
    finally:
        conn.close()


def parallel_requests(base_url: str, specs: list[tuple[str, str, Any, dict[str, str] | None]]) -> list[dict[str, Any]]:
    """并发发送请求；任何传输层异常都记录为 status=None（测试会因此失败）。"""
    import threading

    url = urlsplit(base_url)
    port = url.port or 80
    barrier = threading.Barrier(len(specs))

    def one(spec: tuple[str, str, Any, dict[str, str] | None]) -> dict[str, Any]:
        method, path, body, headers = spec
        try:
            barrier.wait(timeout=15)
        except Exception:  # noqa: BLE001
            pass
        try:
            status, raw = _raw_http(port, method, path, body=body, headers=headers, timeout=45.0)
            try:
                payload = json.loads(raw.decode("utf-8"))
            except Exception:  # noqa: BLE001
                payload = None
            return {"status": status, "json": payload, "text": raw.decode("utf-8", "replace")[:400], "error": None}
        except Exception as exc:  # noqa: BLE001
            return {"status": None, "json": None, "text": "", "error": repr(exc)}

    with concurrent.futures.ThreadPoolExecutor(max_workers=len(specs)) as pool:
        return list(pool.map(one, specs))


class Api:
    """薄封装：通过候选应用的 HTTP 接口造数与断言。"""

    def __init__(self, server: CandidateServer):
        self.server = server

    # -- 基础 -- #
    def get(self, path: str, **params: Any) -> httpx.Response:
        if not params:
            return self.server.get(path)
        assert self.server.client is not None
        return self.server.client.get(path, params=params)

    def post(self, path: str, body: Any = None, headers: dict[str, str] | None = None) -> httpx.Response:
        return self.server.post(path, body=body, headers=headers, timeout=30.0)

    def json(self, resp: httpx.Response, expected_status: int = 200) -> Any:
        if resp.status_code != expected_status:
            raise AssertionError(f"期望 HTTP {expected_status}，实际 {resp.status_code}：{resp.text[:500]}")
        return resp.json()

    def error(self, resp: httpx.Response, expected_status: int, expected_code: str | None = None) -> dict[str, Any]:
        if resp.status_code != expected_status:
            raise AssertionError(f"期望 HTTP {expected_status}，实际 {resp.status_code}：{resp.text[:500]}")
        payload = resp.json()
        if expected_code is not None and payload.get("code") != expected_code:
            raise AssertionError(f"期望错误码 {expected_code}，实际 {payload.get('code')}：{resp.text[:500]}")
        return payload

    # -- 造数 -- #
    def member(self, card_no: str, name: str = "测试读者", tier: str = "student") -> dict[str, Any]:
        resp = self.post("/api/admin/members", {"card_no": card_no, "name": name, "tier": tier})
        return self.json(resp, 201)

    def book(self, isbn: str, title: str = "测试书目", author: str = "测试作者", category: str = "文学", copies: int = 1) -> dict[str, Any]:
        resp = self.post("/api/admin/books", {"isbn": isbn, "title": title, "author": author, "category": category, "copies": copies})
        return self.json(resp, 201)

    def add_copy(self, book_id: int, barcode: str) -> httpx.Response:
        return self.post(f"/api/admin/books/{book_id}/copies", {"barcode": barcode})

    # -- 业务 -- #
    def borrow(self, member_id: int, book_id: int, key: str | None = None) -> httpx.Response:
        headers = {"Idempotency-Key": key} if key is not None else None
        return self.post("/api/loans", {"member_id": member_id, "book_id": book_id}, headers=headers)

    def return_loan(self, loan_id: int, key: str | None = None) -> httpx.Response:
        headers = {"Idempotency-Key": key} if key is not None else None
        return self.post(f"/api/loans/{loan_id}/return", headers=headers)

    def renew(self, loan_id: int, key: str | None = None) -> httpx.Response:
        headers = {"Idempotency-Key": key} if key is not None else None
        return self.post(f"/api/loans/{loan_id}/renew", headers=headers)

    def hold(self, member_id: int, book_id: int, key: str | None = None) -> httpx.Response:
        headers = {"Idempotency-Key": key} if key is not None else None
        return self.post("/api/holds", {"member_id": member_id, "book_id": book_id}, headers=headers)

    def cancel_hold(self, hold_id: int, key: str | None = None) -> httpx.Response:
        headers = {"Idempotency-Key": key} if key is not None else None
        return self.post(f"/api/holds/{hold_id}/cancel", headers=headers)

    def fulfill(self, hold_id: int, key: str | None = None) -> httpx.Response:
        headers = {"Idempotency-Key": key} if key is not None else None
        return self.post(f"/api/holds/{hold_id}/fulfill", headers=headers)

    def pay(self, member_id: int, key: str | None = None) -> httpx.Response:
        headers = {"Idempotency-Key": key} if key is not None else None
        return self.post(f"/api/members/{member_id}/fines/pay", headers=headers)

    # -- 查询 -- #
    def books(self, q: str | None = None, available: bool | None = None) -> list[dict[str, Any]]:
        params: dict[str, Any] = {}
        if q is not None:
            params["q"] = q
        if available is not None:
            params["available"] = "true" if available else "false"
        resp = self.get("/api/books", **params)
        return self.json(resp)["items"]

    def book_by_isbn(self, isbn: str) -> dict[str, Any]:
        matches = [b for b in self.books() if b["isbn"] == isbn]
        if not matches:
            raise AssertionError(f"未找到 ISBN={isbn} 的书目")
        return matches[0]

    def book_by_id(self, book_id: int) -> dict[str, Any]:
        return self.json(self.get(f"/api/books/{book_id}"))

    def loans(self, member_id: int, status: str = "all") -> list[dict[str, Any]]:
        resp = self.get(f"/api/members/{member_id}/loans", status=status)
        return self.json(resp)["items"]

    def holds(self, member_id: int) -> list[dict[str, Any]]:
        return self.json(self.get(f"/api/members/{member_id}/holds"))["items"]

    def queue(self) -> list[dict[str, Any]]:
        return self.json(self.get("/api/holds/queue"))["items"]

    def fines(self, member_id: int) -> dict[str, Any]:
        return self.json(self.get(f"/api/members/{member_id}/fines"))

    def members(self) -> list[dict[str, Any]]:
        return self.json(self.get("/api/members"))["items"]

    def health(self) -> dict[str, Any]:
        return self.json(self.get("/api/health"))


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def screenshot(page: Any, name: str) -> None:
    """UI 证据：设置 VERIFIER_SCREENSHOTS 时保存关键交互截图（失败不阻断）。"""
    raw = os.environ.get("VERIFIER_SCREENSHOTS")
    if not raw:
        return
    target = Path(raw).resolve()
    target.mkdir(parents=True, exist_ok=True)
    try:
        page.screenshot(path=str(target / f"{name}.png"))
    except Exception:  # noqa: BLE001
        pass
