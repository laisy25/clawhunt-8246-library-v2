"""FastAPI 入口（v2）：v1 的读者/书目/借阅接口 + 预约、续借、罚款、幂等、排队页。"""
from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, Header, Query
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import db, runtime, service
from .clock import today
from .config import load_config
from .errors import ApiError

STATIC_DIR = Path(__file__).resolve().parent / "static"


class MemberIn(BaseModel):
    card_no: str
    name: str
    tier: str


class BookIn(BaseModel):
    isbn: str
    title: str
    author: str
    category: str
    copies: int = 1


class CopyIn(BaseModel):
    barcode: str


class MemberBookIn(BaseModel):
    member_id: int
    book_id: int


def create_app() -> FastAPI:
    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        db.init_db()
        yield

    app = FastAPI(title="青禾社区图书馆 · 借阅与预约系统", version="2.0", lifespan=lifespan)

    @app.exception_handler(ApiError)
    async def handle_api_error(_request, exc: ApiError):
        return JSONResponse(status_code=exc.status_code, content=exc.body())

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(_request, exc: RequestValidationError):
        return JSONResponse(
            status_code=422,
            content={
                "code": "VALIDATION_ERROR",
                "message": "请求参数不合法",
                "details": {"errors": [str(e.get("loc", "")) + ": " + str(e.get("msg", "")) for e in exc.errors()]},
            },
        )

    # ------------------------------ 健康检查 ------------------------------ #
    @app.get("/api/health")
    def health():
        day = today()
        cfg = load_config()
        return {"status": "ok", "today": day.isoformat(), "is_open_day": not cfg.is_closed(day), "x_impl": "alternate"}

    # ------------------------------ 读者 ------------------------------ #
    @app.get("/api/members")
    def api_list_members():
        with runtime.request_scope() as (conn, _cfg, _day):
            return {"items": service.list_members(conn)}

    @app.post("/api/admin/members", status_code=201)
    def api_create_member(payload: MemberIn):
        with runtime.request_scope() as (conn, _cfg, day):
            return service.create_member(conn, payload.card_no, payload.name, payload.tier, day)

    # ------------------------------ 书目 ------------------------------ #
    @app.get("/api/books")
    def api_list_books(q: Optional[str] = None, available: Optional[bool] = None):
        with runtime.request_scope() as (conn, _cfg, _day):
            return {"items": service.list_books(conn, q=q, available=available)}

    @app.get("/api/books/{book_id}")
    def api_get_book(book_id: int):
        with runtime.request_scope() as (conn, _cfg, _day):
            return service.get_book(conn, book_id)

    @app.post("/api/admin/books", status_code=201)
    def api_create_book(payload: BookIn):
        with runtime.request_scope() as (conn, _cfg, day):
            return service.create_book(
                conn, payload.isbn, payload.title, payload.author, payload.category, payload.copies, day
            )

    @app.post("/api/admin/books/{book_id}/copies", status_code=201)
    def api_add_copy(book_id: int, payload: CopyIn):
        with runtime.request_scope() as (conn, cfg, day):
            return service.add_copy(conn, cfg, book_id, payload.barcode, day)

    # ------------------------------ 借阅 / 续借 / 归还 ------------------------------ #
    @app.get("/api/members/{member_id}/loans")
    def api_list_loans(member_id: int, status: Optional[str] = Query(default=None)):
        with runtime.request_scope() as (conn, cfg, day):
            return {"items": service.list_loans(conn, cfg, member_id, day, status)}

    @app.post("/api/loans", status_code=201)
    def api_create_loan(
        payload: MemberBookIn,
        idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    ):
        with runtime.request_scope() as (conn, cfg, day):
            status, body = runtime.run_idempotent(
                conn,
                method="POST",
                path="/api/loans",
                idem_key=idempotency_key,
                body=payload.model_dump(),
                day=day.isoformat(),
                action=lambda: (201, service.create_loan(conn, cfg, payload.member_id, payload.book_id, day)),
            )
            return JSONResponse(status_code=status, content=body)

    @app.post("/api/loans/{loan_id}/return")
    def api_return_loan(
        loan_id: int,
        idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    ):
        path = f"/api/loans/{loan_id}/return"
        with runtime.request_scope() as (conn, cfg, day):
            status, body = runtime.run_idempotent(
                conn,
                method="POST",
                path=path,
                idem_key=idempotency_key,
                body={},
                day=day.isoformat(),
                action=lambda: (200, service.return_loan(conn, cfg, loan_id, day)),
            )
            return JSONResponse(status_code=status, content=body)

    @app.post("/api/loans/{loan_id}/renew")
    def api_renew_loan(
        loan_id: int,
        idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    ):
        path = f"/api/loans/{loan_id}/renew"
        with runtime.request_scope() as (conn, cfg, day):
            status, body = runtime.run_idempotent(
                conn,
                method="POST",
                path=path,
                idem_key=idempotency_key,
                body={},
                day=day.isoformat(),
                action=lambda: (200, service.renew_loan(conn, cfg, loan_id, day)),
            )
            return JSONResponse(status_code=status, content=body)

    # ------------------------------ 预约 ------------------------------ #
    @app.post("/api/holds", status_code=201)
    def api_create_hold(
        payload: MemberBookIn,
        idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    ):
        with runtime.request_scope() as (conn, cfg, day):
            status, body = runtime.run_idempotent(
                conn,
                method="POST",
                path="/api/holds",
                idem_key=idempotency_key,
                body=payload.model_dump(),
                day=day.isoformat(),
                action=lambda: (201, service.create_hold(conn, cfg, payload.member_id, payload.book_id, day)),
            )
            return JSONResponse(status_code=status, content=body)

    @app.get("/api/members/{member_id}/holds")
    def api_list_holds(member_id: int):
        with runtime.request_scope() as (conn, _cfg, _day):
            return {"items": service.list_member_holds(conn, member_id)}

    @app.post("/api/holds/{hold_id}/cancel")
    def api_cancel_hold(
        hold_id: int,
        idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    ):
        path = f"/api/holds/{hold_id}/cancel"
        with runtime.request_scope() as (conn, cfg, day):
            status, body = runtime.run_idempotent(
                conn,
                method="POST",
                path=path,
                idem_key=idempotency_key,
                body={},
                day=day.isoformat(),
                action=lambda: (200, service.cancel_hold(conn, cfg, hold_id, day)),
            )
            return JSONResponse(status_code=status, content=body)

    @app.post("/api/holds/{hold_id}/fulfill", status_code=201)
    def api_fulfill_hold(
        hold_id: int,
        idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    ):
        path = f"/api/holds/{hold_id}/fulfill"
        with runtime.request_scope() as (conn, cfg, day):
            status, body = runtime.run_idempotent(
                conn,
                method="POST",
                path=path,
                idem_key=idempotency_key,
                body={},
                day=day.isoformat(),
                action=lambda: (201, service.fulfill_hold(conn, cfg, hold_id, day)),
            )
            return JSONResponse(status_code=status, content=body)

    @app.get("/api/holds/queue")
    def api_hold_queue():
        with runtime.request_scope() as (conn, _cfg, _day):
            return {"items": service.list_queue(conn)}

    # ------------------------------ 罚款 ------------------------------ #
    @app.get("/api/members/{member_id}/fines")
    def api_member_fines(member_id: int):
        with runtime.request_scope() as (conn, cfg, _day):
            return service.get_member_fines(conn, cfg, member_id)

    @app.post("/api/members/{member_id}/fines/pay")
    def api_pay_fines(
        member_id: int,
        idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    ):
        path = f"/api/members/{member_id}/fines/pay"
        with runtime.request_scope() as (conn, cfg, day):
            status, body = runtime.run_idempotent(
                conn,
                method="POST",
                path=path,
                idem_key=idempotency_key,
                body={},
                day=day.isoformat(),
                action=lambda: (200, service.pay_fines(conn, cfg, member_id, day)),
            )
            return JSONResponse(status_code=status, content=body)

    # ------------------------------ 页面 ------------------------------ #
    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(STATIC_DIR / "index.html")

    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
    return app
