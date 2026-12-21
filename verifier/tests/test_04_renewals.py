"""04 · 续借：到期日顺延、上限、waiting 阻断、原因优先级、罚款不阻断。"""
from __future__ import annotations

from oracle import due_on_borrow, due_on_renew
from verifier_harness import Api, base_config


def _active_loan(api: Api, member_id: int, book_id: int) -> dict:
    for loan in api.loans(member_id, "active"):
        if loan["book_id"] == book_id:
            return loan
    raise AssertionError(f"读者 {member_id} 没有题名 {book_id} 的在借记录")


def test_renew_due_date_rolls_over_closed_days(make_server):
    cfg = base_config(loan_days=4, renew_days=5, max_renewals=2, closed_weekdays=[5, 6], holidays=[])
    srv = make_server(config=cfg, today="2026-12-17")
    api = Api(srv)
    m = api.member("S-4001", "甲", "student")
    b = api.book("978-0-0000-4001-1", "续借书", "作者", "文学", copies=1)

    loan = api.json(api.borrow(m["id"], b["id"]), 201)
    assert loan["due_on"] == "2026-12-21" == due_on_borrow(cfg, "2026-12-17")
    assert loan["renew_count"] == 0 and loan["renewable"] is True and loan["renew_block_reason"] is None

    r1 = api.json(api.renew(loan["id"]), 200)
    assert r1["due_on"] == "2026-12-28" == due_on_renew(cfg, "2026-12-21")
    assert r1["renew_count"] == 1 and r1["renewable"] is True

    r2 = api.json(api.renew(loan["id"]), 200)
    assert r2["due_on"] == "2027-01-04" == due_on_renew(cfg, "2026-12-28")
    assert r2["renew_count"] == 2
    assert r2["renewable"] is False and r2["renew_block_reason"] == "MAX_RENEWALS"

    third = api.error(api.renew(loan["id"]), 409, "RENEW_BLOCKED")
    assert third["details"]["reason"] == "MAX_RENEWALS"
    # 到期日/次数没有被第三次失败的续借改动
    assert _active_loan(api, m["id"], b["id"])["due_on"] == "2027-01-04"
    assert _active_loan(api, m["id"], b["id"])["renew_count"] == 2


def test_max_renewals_is_read_from_config(make_server):
    cfg = base_config(loan_days=3, renew_days=2, max_renewals=1, closed_weekdays=[5, 6], holidays=[])
    srv = make_server(config=cfg, today="2026-12-14")
    api = Api(srv)
    m = api.member("S-4101", "甲", "student")
    b = api.book("978-0-0000-4101-1", "只许续一次", "作者", "文学", copies=1)
    loan = api.json(api.borrow(m["id"], b["id"]), 201)
    assert loan["due_on"] == "2026-12-17"

    r1 = api.json(api.renew(loan["id"]), 200)
    assert r1["due_on"] == "2026-12-21"  # 12-17+2=12-19（周六）→ 12-21（周一）
    assert r1["renew_count"] == 1
    second = api.error(api.renew(loan["id"]), 409, "RENEW_BLOCKED")
    assert second["details"]["reason"] == "MAX_RENEWALS"


def test_waiting_hold_blocks_renewal_but_ready_does_not(api):
    a = api.member("S-4201", "甲", "student")
    b = api.member("S-4202", "乙", "student")
    c = api.member("S-4203", "丙", "student")
    d = api.member("S-4204", "丁", "student")
    book = api.book("978-0-0000-4201-1", "两册书", "作者", "文学", copies=2)
    loan_a = api.json(api.borrow(a["id"], book["id"]), 201)
    loan_b = api.json(api.borrow(b["id"], book["id"]), 201)

    # 有 waiting 预约 → 两笔在借都不可续借
    api.json(api.hold(c["id"], book["id"]), 201)
    for loan in (loan_a, loan_b):
        err = api.error(api.renew(loan["id"]), 409, "RENEW_BLOCKED")
        assert err["details"]["reason"] == "HOLD_QUEUED"
    assert _active_loan(api, a["id"], book["id"])["renew_block_reason"] == "HOLD_QUEUED"

    # 乙归还 → 丙变 ready；ready 不阻止续借（甲可续）
    api.json(api.return_loan(loan_b["id"]), 200)
    assert api.holds(c["id"])[0]["status"] == "ready"
    r = api.json(api.renew(loan_a["id"]), 200)
    assert r["due_on"] == "2027-01-11"  # 12-28 +14
    assert r["renew_count"] == 1
    assert r["renewable"] is True and r["renew_block_reason"] is None

    # 再来一位 waiting → 又不可续借
    api.json(api.hold(d["id"], book["id"]), 201)
    err = api.error(api.renew(loan_a["id"]), 409, "RENEW_BLOCKED")
    assert err["details"]["reason"] == "HOLD_QUEUED"


def test_renew_reason_priority_and_loan_flags(make_server):
    cfg = base_config(loan_days=3, renew_days=2, max_renewals=1, closed_weekdays=[5, 6], holidays=[])
    srv = make_server(config=cfg, today="2026-12-14")
    api = Api(srv)
    a = api.member("S-4301", "甲", "student")
    d = api.member("S-4302", "丁", "student")
    b = api.book("978-0-0000-4301-1", "优先级书", "作者", "文学", copies=1)
    loan = api.json(api.borrow(a["id"], b["id"]), 201)
    assert loan["due_on"] == "2026-12-17"
    assert loan["renewable"] is True and loan["renew_block_reason"] is None

    # 续借一次后达到上限（12-17+2=12-19 周六 → 12-21）
    r = api.json(api.renew(loan["id"]), 200)
    assert r["due_on"] == "2026-12-21"
    assert _active_loan(api, a["id"], b["id"])["renew_block_reason"] == "MAX_RENEWALS"
    err = api.error(api.renew(loan["id"]), 409, "RENEW_BLOCKED")
    assert err["details"]["reason"] == "MAX_RENEWALS"

    # 有 waiting 预约时，HOLD_QUEUED 优先于 MAX_RENEWALS
    hold_d = api.json(api.hold(d["id"], b["id"]), 201)
    assert _active_loan(api, a["id"], b["id"])["renew_block_reason"] == "HOLD_QUEUED"
    err = api.error(api.renew(loan["id"]), 409, "RENEW_BLOCKED")
    assert err["details"]["reason"] == "HOLD_QUEUED"

    # 取消 waiting → 回到 MAX_RENEWALS
    api.json(api.cancel_hold(hold_d["id"]), 200)
    assert _active_loan(api, a["id"], b["id"])["renew_block_reason"] == "MAX_RENEWALS"
    err = api.error(api.renew(loan["id"]), 409, "RENEW_BLOCKED")
    assert err["details"]["reason"] == "MAX_RENEWALS"

    # 逾期后 OVERDUE 优先于 HOLD_QUEUED 与 MAX_RENEWALS
    srv.restart(today="2026-12-22")
    hold_again = api.json(api.hold(d["id"], b["id"]), 201)  # 题名重新出现 waiting 预约
    assert hold_again["status"] == "waiting"
    now = _active_loan(api, a["id"], b["id"])
    assert now["renewable"] is False and now["renew_block_reason"] == "OVERDUE"
    err = api.error(api.renew(loan["id"]), 409, "RENEW_BLOCKED")
    assert err["details"]["reason"] == "OVERDUE"


def test_renew_returned_loan_and_unknown_loan(api):
    m = api.member("S-4401", "甲", "student")
    b = api.book("978-0-0000-4401-1", "归还书", "作者", "文学", copies=1)
    loan = api.json(api.borrow(m["id"], b["id"]), 201)
    api.json(api.return_loan(loan["id"]), 200)

    api.error(api.renew(loan["id"]), 409, "LOAN_NOT_ACTIVE")
    api.error(api.renew(999999), 404, "LOAN_NOT_FOUND")

    returned = api.loans(m["id"], "returned")[0]
    assert returned["renewable"] is False
    assert returned["renew_block_reason"] == "LOAN_RETURNED"


def test_renew_is_not_blocked_by_fines(make_server):
    cfg = base_config(
        loan_days=2,
        renew_days=3,
        max_renewals=2,
        grace_days=0,
        fine_per_day_cents=100,
        fine_cap_cents=500,
        hold_block_fine_cents=100,
        closed_weekdays=[5, 6],
        holidays=[],
    )
    srv = make_server(config=cfg, today="2026-12-14")
    api = Api(srv)
    m = api.member("S-4501", "甲", "student")
    b1 = api.book("978-0-0000-4501-1", "欠费书", "作者", "文学", copies=1)
    b2 = api.book("978-0-0000-4502-8", "续借书", "作者", "文学", copies=1)
    loan1 = api.json(api.borrow(m["id"], b1["id"]), 201)  # 到期 12-16

    # 12-17：b1 已逾期 1 天但尚未归还（未核定、未拦截）；此时借出 b2 → 到期 12-17+2=12-19（周六）→ 12-21（周一）
    srv.restart(today="2026-12-17")
    loan2 = api.json(api.borrow(m["id"], b2["id"]), 201)
    assert loan2["due_on"] == "2026-12-21"

    # 12-18：归还 b1 → 逾期 2 天 → 200 分 ≥ 100 → 拦截；b2 未逾期，续借不受罚款影响
    srv.restart(today="2026-12-18")
    api.json(api.return_loan(loan1["id"]), 200)
    assert api.fines(m["id"])["blocked"] is True
    r = api.json(api.renew(loan2["id"]), 200)
    assert r["due_on"] == "2026-12-24"   # 12-21+3
    assert r["renew_count"] == 1
