"""FastAPI 入口（v1）：书目/读者管理、借阅与归还、静态页面。"""
from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, Query
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import db, service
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


class LoanIn(BaseModel):
    member_id: int
    book_id: int


def create_app() -> FastAPI:
    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        db.init_db()
        yield

    app = FastAPI(title="青禾社区图书馆 · 借阅系统", version="1.0", lifespan=lifespan)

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
        return {"status": "ok", "today": day.isoformat(), "is_open_day": not cfg.is_closed(day)}

    # ------------------------------ 读者 ------------------------------ #
    @app.get("/api/members")
    def api_list_members():
        with db.session() as conn:
            return {"items": service.list_members(conn)}

    @app.post("/api/admin/members", status_code=201)
    def api_create_member(payload: MemberIn):
        with db.session() as conn:
            return service.create_member(conn, payload.card_no, payload.name, payload.tier, today())

    # ------------------------------ 书目 ------------------------------ #
    @app.get("/api/books")
    def api_list_books(q: Optional[str] = None, available: Optional[bool] = None):
        with db.session() as conn:
            return {"items": service.list_books(conn, q=q, available=available)}

    @app.get("/api/books/{book_id}")
    def api_get_book(book_id: int):
        with db.session() as conn:
            return service.get_book(conn, book_id)

    @app.post("/api/admin/books", status_code=201)
    def api_create_book(payload: BookIn):
        with db.session() as conn:
            return service.create_book(
                conn, payload.isbn, payload.title, payload.author, payload.category, payload.copies, today()
            )

    @app.post("/api/admin/books/{book_id}/copies", status_code=201)
    def api_add_copy(book_id: int, payload: CopyIn):
        with db.session() as conn:
            return service.add_copy(conn, book_id, payload.barcode)

    # ------------------------------ 借阅 ------------------------------ #
    @app.get("/api/members/{member_id}/loans")
    def api_list_loans(member_id: int, status: Optional[str] = Query(default=None)):
        with db.session() as conn:
            return {"items": service.list_loans(conn, member_id, status)}

    @app.post("/api/loans", status_code=201)
    def api_create_loan(payload: LoanIn):
        with db.session() as conn:
            return service.create_loan(conn, load_config(), payload.member_id, payload.book_id, today())

    @app.post("/api/loans/{loan_id}/return")
    def api_return_loan(loan_id: int):
        with db.session() as conn:
            return service.return_loan(conn, loan_id, today())

    # ------------------------------ 页面 ------------------------------ #
    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(STATIC_DIR / "index.html")

    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
    return app
