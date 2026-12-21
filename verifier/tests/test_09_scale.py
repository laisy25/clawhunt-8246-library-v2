"""09 · 规模与响应（R3-D3）：1,500 题名 × 2 副本 + 300 读者 + 200 借阅 + 120 预约。

数据通过公开接口批量创建，一次模块级建库后复用；性能阈值按 P95 ≤ 1000 ms 的宽松口径，
主要防退化与明显 N+1 拖垮，不追求微基准。
"""
from __future__ import annotations

import time

import pytest

from oracle import TIER_RANK
from verifier_harness import Api, CandidateServer, base_config, write_config

N_BOOKS = 1500
N_MEMBERS = 300
N_LOAN_BOOKS = 100      # 前 100 个题名各 2 副本全部借出 = 200 条借阅
N_HOLD_BOOKS = 40       # 前 40 个题名各 3 条预约 = 120 条预约


def _p95(samples: list[float]) -> float:
    ordered = sorted(samples)
    idx = min(len(ordered) - 1, int(round(0.95 * (len(ordered) - 1))))
    return ordered[idx]


@pytest.fixture(scope="module")
def scale_env(tmp_path_factory):
    base = tmp_path_factory.mktemp("scale")
    data_dir = base / "data"
    data_dir.mkdir()
    cfg = base_config(closed_weekdays=[5, 6], holidays=[])
    cfg_path = write_config(base / "library.json", cfg)
    srv = CandidateServer(data_dir, cfg_path, today="2026-12-14")
    srv.start()
    api = Api(srv)
    try:
        teachers = [api.member(f"T-9{i:04d}", f"教师{i}", "teacher") for i in range(60)]
        students = [api.member(f"S-9{i:04d}", f"学生{i}", "student") for i in range(180)]
        visitors = [api.member(f"V-9{i:04d}", f"访客{i}", "visitor") for i in range(60)]

        books = []
        for i in range(N_BOOKS):
            books.append(
                api.book(f"978-9-0000-{i:04d}-1", f"规模书{i:04d}", f"作者{i % 50}", "文学", copies=2)
            )

        loans = []
        for i in range(N_LOAN_BOOKS * 2):
            book = books[i // 2]
            member = teachers[i % 60]
            resp = api.borrow(member["id"], book["id"])
            assert resp.status_code == 201, f"批量造借阅失败：{resp.status_code} {resp.text[:200]}"
            loans.append(resp.json())

        holds = []
        for b in range(N_HOLD_BOOKS):
            book = books[b]
            for k in range(3):
                member = students[(b * 3 + k) % 180]
                resp = api.hold(member["id"], book["id"])
                assert resp.status_code == 201, f"批量造预约失败：{resp.status_code} {resp.text[:200]}"
                holds.append(resp.json())

        yield srv, api, {
            "books": books,
            "teachers": teachers,
            "students": students,
            "visitors": visitors,
            "loans": loans,
            "holds": holds,
        }
    finally:
        srv.stop()


def test_catalog_p95_and_correct_counts_at_scale(scale_env):
    srv, api, data = scale_env
    books = data["books"]

    # 预热 2 次，再采样 20 次
    for _ in range(2):
        assert api.get("/api/books").status_code == 200
    samples = []
    for _ in range(20):
        t0 = time.perf_counter()
        resp = api.get("/api/books")
        elapsed = (time.perf_counter() - t0) * 1000
        assert resp.status_code == 200
        samples.append(elapsed)
    p95 = _p95(samples)
    assert p95 <= 1000, f"GET /api/books P95={p95:.1f}ms 超过 1000ms（样本 {[round(s, 1) for s in samples]}）"

    items = resp.json()["items"]
    assert len(items) == N_BOOKS
    assert [b["id"] for b in items] == sorted(b["id"] for b in items), "馆藏应按 id 升序"
    assert [b["title"] for b in items[:3]] == ["规模书0000", "规模书0001", "规模书0002"]

    # 前 40 个题名：2 副本全借出 + 3 条 waiting
    for b in books[:N_HOLD_BOOKS]:
        got = next(x for x in items if x["id"] == b["id"])
        assert (got["total_copies"], got["available_copies"], got["reserved_copies"], got["waiting_holds"]) == (2, 0, 0, 3), got
    # 第 41–100 个题名：2 副本全借出、无预约
    for b in books[N_HOLD_BOOKS:N_LOAN_BOOKS]:
        got = next(x for x in items if x["id"] == b["id"])
        assert (got["total_copies"], got["available_copies"], got["reserved_copies"], got["waiting_holds"]) == (2, 0, 0, 0), got
    # 第 101 个之后：都在架
    for b in books[N_LOAN_BOOKS:]:
        got = next(x for x in items if x["id"] == b["id"])
        assert (got["total_copies"], got["available_copies"], got["waiting_holds"]) == (2, 2, 0), got

    # 搜索在规模数据下仍正确
    matched = api.get("/api/books", q="规模书0142").json()["items"]
    assert [b["title"] for b in matched] == ["规模书0142"]
    prefix = api.get("/api/books", q="规模书01").json()["items"]
    assert len(prefix) == 100
    avail = api.get("/api/books", available="true").json()["items"]
    assert len(avail) == N_BOOKS - N_LOAN_BOOKS


def test_queue_p95_and_order_at_scale(scale_env):
    srv, api, data = scale_env
    books = data["books"]
    students = data["students"]

    for _ in range(2):
        assert api.get("/api/holds/queue").status_code == 200
    samples = []
    for _ in range(20):
        t0 = time.perf_counter()
        resp = api.get("/api/holds/queue")
        elapsed = (time.perf_counter() - t0) * 1000
        assert resp.status_code == 200
        samples.append(elapsed)
    p95 = _p95(samples)
    assert p95 <= 1000, f"GET /api/holds/queue P95={p95:.1f}ms 超过 1000ms（样本 {[round(s, 1) for s in samples]}）"

    groups = resp.json()["items"]
    assert len(groups) == N_HOLD_BOOKS
    assert [g["book_id"] for g in groups] == [b["id"] for b in books[:N_HOLD_BOOKS]]

    rank = {m["id"]: TIER_RANK[m["tier"]] for m in students}
    total_waiting = 0
    for g in groups:
        assert g["ready"] == []
        waiting = g["waiting"]
        assert len(waiting) == 3
        total_waiting += len(waiting)
        assert [h["position"] for h in waiting] == [1, 2, 3]
        order = [(rank[h["member_id"]], h["id"]) for h in waiting]
        assert order == sorted(order), f"题名 {g['book_id']} 的队列顺序不符合等级优先/同级 id 升序"
        assert all(h["tier"] == "student" for h in waiting)
        assert all(h["book_title"] == g["title"] for h in waiting)
    assert total_waiting == N_HOLD_BOOKS * 3


def test_member_loans_and_holds_at_scale(scale_env):
    srv, api, data = scale_env
    teacher = data["teachers"][0]
    loans = api.loans(teacher["id"], "all")
    # 每位教师 200/60 ≈ 3~4 条借阅
    assert 3 <= len(loans) <= 4, f"教师0 借阅数异常：{len(loans)}"
    assert all(l["status"] == "active" for l in loans)
    assert all(l["due_on"] == "2026-12-28" for l in loans)
    hold_book_ids = {b["id"] for b in data["books"][:N_HOLD_BOOKS]}
    for loan in loans:
        if loan["book_id"] in hold_book_ids:
            assert loan["renewable"] is False and loan["renew_block_reason"] == "HOLD_QUEUED"
        else:
            assert loan["renewable"] is True and loan["renew_block_reason"] is None

    student = data["students"][0]
    holds = api.holds(student["id"])
    assert len(holds) >= 1
    assert all(h["status"] == "waiting" for h in holds)
    assert all(h["position"] in (1, 2, 3) for h in holds)
    # 队首（position=1）在第 1 个题名上
    first_book = data["books"][0]
    h = next(h for h in holds if h["book_id"] == first_book["id"])
    assert h["position"] == 1
