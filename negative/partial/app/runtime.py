"""请求级运行时：串行化事务、惰性过期、幂等键（v2）。

- 所有请求（含读）都在进程级可重入锁内执行：单进程 Uvicorn 下天然串行，避免 SQLite 写冲突与超借；
- 每个请求开始时先做一次过期处理（提交），再执行业务动作；
- 幂等键作用域为 (method, path, key)：首次成功（2xx）落库，重放返回原状态码与响应体；
  同 key 不同请求体 → 409 IDEMPOTENCY_KEY_REUSED；失败响应不缓存；记录持久化在 SQLite。
"""
from __future__ import annotations

import hashlib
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
    """串行化请求：先处理过期预约，再执行业务动作；异常回滚业务改动。"""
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


def _request_hash(body: Any) -> str:
    canonical = json.dumps(
        {} if body is None else body, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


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
    """执行读者写操作并处理 Idempotency-Key；返回 (status_code, body)。"""
    idem_key = None  # partial（不完整示例）：未实现 R3-D1 幂等，直接忽略 Idempotency-Key
    request_hash = _request_hash(body)
    if idem_key is not None:
        if not IDEM_KEY_RE.match(idem_key):
            raise bad_request("VALIDATION_ERROR", "Idempotency-Key 必须是 1–64 位 [A-Za-z0-9._-] 字符")
        existing = conn.execute(
            "SELECT * FROM idempotency_keys WHERE key = ? AND method = ? AND path = ?",
            (idem_key, method, path),
        ).fetchone()
        if existing is not None:
            if existing["request_hash"] != request_hash:
                raise conflict("IDEMPOTENCY_KEY_REUSED", "同一 Idempotency-Key 被用于不同的请求内容")
            return int(existing["status_code"]), json.loads(existing["response_body"])

    status, payload = action()

    if idem_key is not None:
        try:
            conn.execute(
                """INSERT INTO idempotency_keys
                   (key, method, path, request_hash, status_code, response_body, created_on)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (idem_key, method, path, request_hash, status, json.dumps(payload, ensure_ascii=False), day),
            )
        except sqlite3.IntegrityError:
            row = conn.execute(
                "SELECT * FROM idempotency_keys WHERE key = ? AND method = ? AND path = ?",
                (idem_key, method, path),
            ).fetchone()
            if row is not None and row["request_hash"] == request_hash:
                return int(row["status_code"]), json.loads(row["response_body"])
            raise conflict("IDEMPOTENCY_KEY_REUSED", "同一 Idempotency-Key 被用于不同的请求内容")
    return status, payload
