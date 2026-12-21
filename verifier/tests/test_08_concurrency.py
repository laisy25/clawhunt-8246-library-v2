"""08 · 并发（R3-D2）：不超借、不重复预约、不重复取书、无 5xx、状态自洽。"""
from __future__ import annotations

from oracle import TIER_RANK
from verifier_harness import Api, base_config, parallel_requests


def _statuses(results: list[dict]) -> list[int | None]:
    return [r["status"] for r in results]


def _assert_no_transport_or_5xx(results: list[dict]) -> None:
    for r in results:
        assert r["error"] is None, f"并发请求出现传输错误：{r['error']}"
        assert r["status"] is not None, "并发请求没有响应"
        assert r["status"] < 500, f"并发请求出现 5xx：{r['status']} {r['text']}"


def _assert_error_codes(results: list[dict], expected_code: str) -> None:
    for r in results:
        if r["status"] == 409:
            assert r["json"] is not None and r["json"].get("code") == expected_code, (
                f"期望错误码 {expected_code}，实际 {r['text']}"
            )


def test_concurrent_borrow_last_copy_only_one_wins(api):
    members = [api.member(f"S-900{i:02d}", f"并发读者{i}", "student") for i in range(1, 13)]
    book = api.book("978-0-0000-9001-1", "最后一册", "作者", "文学", copies=1)
    specs = [("POST", "/api/loans", {"member_id": m["id"], "book_id": book["id"]}, None) for m in members]
    results = parallel_requests(api.server.base_url, specs)

    _assert_no_transport_or_5xx(results)
    statuses = _statuses(results)
    assert statuses.count(201) == 1, f"应恰好 1 个成功，实际 {statuses}"
    assert statuses.count(409) == len(members) - 1
    _assert_error_codes(results, "NO_AVAILABLE_COPY")

    active = []
    for m in members:
        active.extend([l for l in api.loans(m["id"], "active") if l["book_id"] == book["id"]])
    assert len(active) == 1, f"同一副本被借出 {len(active)} 次"
    assert api.book_by_id(book["id"])["available_copies"] == 0


def test_concurrent_same_member_same_title_hold_only_one(api):
    owner = api.member("S-9100", "借书人", "student")
    m = api.member("S-9101", "并发预约人", "student")
    book = api.book("978-0-0000-9101-1", "热门一册", "作者", "文学", copies=1)
    api.json(api.borrow(owner["id"], book["id"]), 201)

    specs = [("POST", "/api/holds", {"member_id": m["id"], "book_id": book["id"]}, None) for _ in range(8)]
    results = parallel_requests(api.server.base_url, specs)
    _assert_no_transport_or_5xx(results)
    statuses = _statuses(results)
    assert statuses.count(201) == 1, f"同一读者并发预约应只成功 1 次，实际 {statuses}"
    assert statuses.count(409) == 7
    _assert_error_codes(results, "ACTIVE_HOLD_EXISTS")

    holds = api.holds(m["id"])
    assert len(holds) == 1 and holds[0]["status"] == "waiting"
    assert api.book_by_id(book["id"])["waiting_holds"] == 1


def test_concurrent_holds_from_many_members_all_succeed_and_are_ordered(api):
    owner = api.member("S-9200", "借书人", "student")
    book = api.book("978-0-0000-9201-1", "多人排队", "作者", "文学", copies=1)
    api.json(api.borrow(owner["id"], book["id"]), 201)

    tiers = ["student", "visitor", "teacher", "student", "visitor", "teacher", "student", "visitor"]
    members = [api.member(f"S-921{i}", f"排队者{i}", tiers[i]) for i in range(8)]
    specs = [("POST", "/api/holds", {"member_id": m["id"], "book_id": book["id"]}, None) for m in members]
    results = parallel_requests(api.server.base_url, specs)
    _assert_no_transport_or_5xx(results)
    assert _statuses(results).count(201) == 8, f"不同读者应都能排队成功：{_statuses(results)}"

    group = [g for g in api.queue() if g["book_id"] == book["id"]][0]
    waiting = group["waiting"]
    assert len(waiting) == 8
    assert [h["position"] for h in waiting] == list(range(1, 9))
    order = [(TIER_RANK[h["tier"]], h["id"]) for h in waiting]
    assert order == sorted(order), "并发入队后队列顺序仍应为：等级优先、同级 id 升序"
    assert {h["member_id"] for h in waiting} == {m["id"] for m in members}
    assert api.book_by_id(book["id"])["waiting_holds"] == 8


def test_concurrent_fulfill_same_hold_only_once(api):
    owner = api.member("S-9300", "借书人", "student")
    holder = api.member("S-9301", "取书人", "student")
    book = api.book("978-0-0000-9301-1", "待取一册", "作者", "文学", copies=1)
    loan = api.json(api.borrow(owner["id"], book["id"]), 201)
    hold = api.json(api.hold(holder["id"], book["id"]), 201)
    api.json(api.return_loan(loan["id"]), 200)
    assert api.holds(holder["id"])[0]["status"] == "ready"

    specs = [("POST", f"/api/holds/{hold['id']}/fulfill", None, None) for _ in range(8)]
    results = parallel_requests(api.server.base_url, specs)
    _assert_no_transport_or_5xx(results)
    statuses = _statuses(results)
    assert statuses.count(201) == 1, f"同一预约并发取书应只成功 1 次，实际 {statuses}"
    assert statuses.count(409) == 7
    _assert_error_codes(results, "HOLD_NOT_READY")

    assert api.holds(holder["id"])[0]["status"] == "fulfilled"
    assert len(api.loans(holder["id"], "active")) == 1
    assert api.book_by_id(book["id"])["available_copies"] == 0


def test_concurrent_returns_same_loan_only_once_and_single_fine(make_server):
    cfg = base_config(
        loan_days=2,
        grace_days=0,
        fine_per_day_cents=100,
        fine_cap_cents=500,
        hold_block_fine_cents=200,
        closed_weekdays=[5, 6],
        holidays=[],
    )
    srv = make_server(config=cfg, today="2026-12-14")
    api = Api(srv)
    m = api.member("S-9401", "甲", "student")
    b = api.book("978-0-0000-9401-1", "并发归还", "作者", "文学", copies=1)
    loan = api.json(api.borrow(m["id"], b["id"]), 201)
    assert loan["due_on"] == "2026-12-16"

    srv.restart(today="2026-12-18")  # 逾期 2 天 → 200 分
    specs = [("POST", f"/api/loans/{loan['id']}/return", None, None) for _ in range(8)]
    results = parallel_requests(srv.base_url, specs)
    _assert_no_transport_or_5xx(results)
    statuses = _statuses(results)
    assert statuses.count(200) == 1, f"同一借阅并发归还应只成功 1 次，实际 {statuses}"
    assert statuses.count(409) == 7
    _assert_error_codes(results, "LOAN_NOT_ACTIVE")

    fines = api.fines(m["id"])
    assert fines["outstanding_cents"] == 200
    assert len(fines["items"]) == 1, f"归还重放/并发不应重复记罚单：{fines['items']}"
    assert api.book_by_id(b["id"])["available_copies"] == 1
    assert api.loans(m["id"], "returned")[0]["fine_cents"] == 200


def test_concurrent_cancel_and_fulfill_are_exclusive(api):
    owner = api.member("S-9500", "借书人", "student")
    holder = api.member("S-9501", "取书人", "student")
    book = api.book("978-0-0000-9501-1", "二选一", "作者", "文学", copies=1)
    loan = api.json(api.borrow(owner["id"], book["id"]), 201)
    hold = api.json(api.hold(holder["id"], book["id"]), 201)
    api.json(api.return_loan(loan["id"]), 200)
    assert api.holds(holder["id"])[0]["status"] == "ready"

    specs = (
        [("POST", f"/api/holds/{hold['id']}/cancel", None, None) for _ in range(4)]
        + [("POST", f"/api/holds/{hold['id']}/fulfill", None, None) for _ in range(4)]
    )
    results = parallel_requests(api.server.base_url, specs)
    _assert_no_transport_or_5xx(results)

    wins = [r for r in results if r["status"] in (200, 201)]
    assert len(wins) == 1, f"取消与取书只能有一个成功，实际：{[(r['status'], r['text'][:80]) for r in results]}"
    assert all(r["status"] in (200, 201, 409) for r in results)

    hold_now = api.holds(holder["id"])[0]
    active = api.loans(holder["id"], "active")
    book_now = api.book_by_id(book["id"])
    if wins[0]["status"] == 201:  # 取书成功
        assert hold_now["status"] == "fulfilled"
        assert len(active) == 1
        assert (book_now["available_copies"], book_now["reserved_copies"]) == (0, 0)
    else:  # 取消成功
        assert hold_now["status"] == "cancelled"
        assert active == []
        assert (book_now["available_copies"], book_now["reserved_copies"]) == (1, 0)


def test_concurrent_add_copies_assign_distinct_waiting_holds(api):
    owner = api.member("S-9600", "借书人", "student")
    book = api.book("978-0-0000-9601-1", "补副本", "作者", "文学", copies=1)
    api.json(api.borrow(owner["id"], book["id"]), 201)
    holders = [api.member(f"S-961{i}", f"预约人{i}", "student") for i in range(3)]
    hold_ids = [api.json(api.hold(h["id"], book["id"]), 201)["id"] for h in holders]

    specs = [("POST", f"/api/admin/books/{book['id']}/copies", {"barcode": f"CONC-{i}"}, None) for i in range(3)]
    results = parallel_requests(api.server.base_url, specs)
    _assert_no_transport_or_5xx(results)
    assert _statuses(results) == [201, 201, 201]
    assigned = [r["json"]["assigned_hold_id"] for r in results]
    assert None not in assigned, f"有副本没有分配给等待中的预约：{assigned}"
    assert sorted(assigned) == sorted(hold_ids), f"分配结果应覆盖全部 3 个预约且不重复：{assigned}"

    book_now = api.book_by_id(book["id"])
    assert (book_now["total_copies"], book_now["available_copies"], book_now["reserved_copies"], book_now["waiting_holds"]) == (4, 0, 3, 0)
    ready_ids = set()
    for h in holders:
        for item in api.holds(h["id"]):
            if item["status"] == "ready":
                ready_ids.add(item["id"])
    assert ready_ids == set(hold_ids)


def test_concurrent_borrow_different_books_all_succeed(api):
    members = [api.member(f"S-970{i}", f"读者{i}", "student") for i in range(6)]
    books = [api.book(f"978-0-0000-97{i:02d}-1", f"并发书{i}", "作者", "文学", copies=1) for i in range(6)]
    specs = [("POST", "/api/loans", {"member_id": members[i]["id"], "book_id": books[i]["id"]}, None) for i in range(6)]
    results = parallel_requests(api.server.base_url, specs)
    _assert_no_transport_or_5xx(results)
    assert _statuses(results) == [201] * 6
    for b in books:
        assert api.book_by_id(b["id"])["available_copies"] == 0
