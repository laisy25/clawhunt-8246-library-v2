"""alternate 运行时：幂等实现改为“保存规范化请求 JSON + idem_log 表”，不计算哈希。

行为与 task/TASK.md 契约一致，仅内部结构/存储不同，用于验证 verifier 不依赖具体实现。
"""
from __future__ import annotations

import json
import re
import sqlite3
import threading
from contextlib import contextmanager
from typing import Any, Callable

from . import db
from .clock import today
from .config import load_config
from .errors import bad_request, conflict
from .service import expire_ready_holds

WRITE_LOCK = threading.RLock()
IDEM_KEY_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


@contextmanager
def request_scope():
    cfg = load_config()
    day = today()
    with WRITE_LOCK:
        conn = db.connect()
        try:
            expire_ready_holds(conn, cfg, day)
            conn.commit()
        except Exception:
            conn.rollback()
            conn.close()
            raise
        try:
            yield conn, cfg, day
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()


def _canonical(body: Any) -> str:
    return json.dumps({} if body is None else body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def run_idempotent(
    conn: sqlite3.Connection,
    *,
    method: str,
    path: str,
    idem_key: str | None,
    body: Any,
    day: str,
    action: Callable[[], tuple[int, dict[str, Any]]],
) -> tuple[int, dict[str, Any]]:
    key = idem_key
    canonical = _canonical(body)
    if key is not None:
        if not IDEM_KEY_RE.match(key):
            raise bad_request("VALIDATION_ERROR", "Idempotency-Key 必须是 1–64 位 [A-Za-z0-9._-] 字符")
        row = conn.execute(
            "SELECT * FROM idem_log WHERE key = ? AND method = ? AND path = ?", (key, method, path)
        ).fetchone()
        if row is not None:
            if row["request_canonical"] != canonical:
                raise conflict("IDEMPOTENCY_KEY_REUSED", "同一 Idempotency-Key 被用于不同的请求内容")
            return int(row["status_code"]), json.loads(row["response_json"])

    status, payload = action()
    if key is not None:
        conn.execute(
            """INSERT OR REPLACE INTO idem_log
               (key, method, path, request_canonical, status_code, response_json, created_on)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (key, method, path, canonical, status, json.dumps(payload, ensure_ascii=False), day),
        )
    return status, payload
