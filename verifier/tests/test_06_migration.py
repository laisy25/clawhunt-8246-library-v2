"""06 · 存量 v1 库迁移：数据不丢、active 到期日顺延一次、已归还不动、迁移后 v2 功能可用。"""
from __future__ import annotations

from oracle import due_on_borrow, due_on_renew, fine_cents
from verifier_harness import Api, base_config, write_config


def _member_by_card(api: Api, card_no: str) -> dict:
    for m in api.members():
        if m["card_no"] == card_no:
            return m
    raise AssertionError(f"迁移后找不到读者 {card_no}")


def _loan_of(api: Api, member_id: int, book_title: str, status: str = "all") -> dict:
    matches = [l for l in api.loans(member_id, status) if l["book_title"] == book_title]
    if not matches:
        raise AssertionError(f"读者 {member_id} 找不到《{book_title}》的 {status} 借阅")
    return matches[0]


def _books_by_isbn(api: Api) -> dict[str, dict]:
    return {b["isbn"]: b for b in api.books()}


def test_v1_snapshot_migrates_without_losing_records(make_server):
    cfg = base_config(closed_weekdays=[5, 6], holidays=[])
    srv = make_server(config=cfg, today="2026-12-14", v1_db=True)
    api = Api(srv)

    members = api.members()
    assert len(members) == 8
    assert {m["card_no"] for m in members} == {
        "T2026001", "T2026002", "S2026001", "S2026002",
        "S2026003", "S2026004", "V2026001", "V2026002",
    }

    books = _books_by_isbn(api)
    assert len(books) == 6
    expected_books = {
        "978-7-1000-0001-1": ("雾港手记", 3, 2),
        "978-7-1000-0002-8": ("麦田与钟表", 2, 1),
        "978-7-1000-0003-5": ("星轨下的邮差", 1, 0),
        "978-7-1000-0004-2": ("纸上的潮汐", 2, 0),
        "978-7-1000-0005-9": ("长夜灯窗", 1, 0),
        "978-7-1000-0006-6": ("南方食谱", 2, 2),
    }
    for isbn, (title, total, available) in expected_books.items():
        b = books[isbn]
        assert (b["title"], b["total_copies"], b["available_copies"]) == (title, total, available)
        assert b["reserved_copies"] == 0 and b["waiting_holds"] == 0

    # 全部 8 条借阅都在
    total_loans = 0
    for m in members:
        total_loans += len(api.loans(m["id"], "all"))
    assert total_loans == 8

    t1 = _member_by_card(api, "T2026001")
    loan = _loan_of(api, t1["id"], "雾港手记", "active")
    assert loan["due_on"] == "2026-12-15" and loan["renew_count"] == 0
    assert loan["fine_cents"] == 0 and loan["accrued_fine_cents"] == 0
    assert loan["renewable"] is True and loan["renew_block_reason"] is None

    # 到期日落在周六/周日的两条 active 借阅被顺延到周一 2026-12-21
    v1 = _member_by_card(api, "V2026001")
    assert _loan_of(api, v1["id"], "纸上的潮汐", "active")["due_on"] == "2026-12-21"
    s3 = _member_by_card(api, "S2026003")
    assert _loan_of(api, s3["id"], "长夜灯窗", "active")["due_on"] == "2026-12-21"

    # 逾期存量借阅：预计罚款按新口径算，但尚未核定、不拦截
    s4 = _member_by_card(api, "S2026004")
    overdue = _loan_of(api, s4["id"], "纸上的潮汐", "active")
    assert overdue["due_on"] == "2026-12-08"
    assert overdue["fine_cents"] == 0
    assert overdue["accrued_fine_cents"] == fine_cents(cfg, "2026-12-08", "2026-12-14") == 200
    assert overdue["renewable"] is False and overdue["renew_block_reason"] == "OVERDUE"
    assert api.fines(s4["id"])["outstanding_cents"] == 0
    assert api.fines(s4["id"])["blocked"] is False

    # 已归还的存量借阅：到期日不变、不补罚款
    t2 = _member_by_card(api, "T2026002")
    returned = _loan_of(api, t2["id"], "雾港手记", "returned")
    assert returned["due_on"] == "2026-12-04" and returned["returned_on"] == "2026-12-03"
    assert returned["fine_cents"] == 0 and returned["accrued_fine_cents"] == 0
    assert returned["renewable"] is False and returned["renew_block_reason"] == "LOAN_RETURNED"

    v2 = _member_by_card(api, "V2026002")
    returned_old = _loan_of(api, v2["id"], "南方食谱", "returned")
    assert returned_old["due_on"] == "2026-11-29"   # 11-29 是周日，但已归还：不原地顺延
    assert returned_old["returned_on"] == "2026-12-02"
    assert returned_old["fine_cents"] == 0
    assert api.queue() == []


def test_migration_rolls_active_due_dates_with_holiday_config(make_server):
    cfg = base_config(closed_weekdays=[5, 6], holidays=["2026-12-21"])
    srv = make_server(config=cfg, today="2026-12-14", v1_db=True)
    api = Api(srv)

    v1 = _member_by_card(api, "V2026001")
    # 12-19（周六）→ 12-20（周日）→ 12-21（节假日）→ 12-22（周二）
    assert _loan_of(api, v1["id"], "纸上的潮汐", "active")["due_on"] == "2026-12-22"
    s3 = _member_by_card(api, "S2026003")
    # 12-20（周日）→ 12-21（节假日）→ 12-22
    assert _loan_of(api, s3["id"], "长夜灯窗", "active")["due_on"] == "2026-12-22"

    # 原本就在开馆日的到期日不变
    t1 = _member_by_card(api, "T2026001")
    assert _loan_of(api, t1["id"], "雾港手记", "active")["due_on"] == "2026-12-15"
    s1 = _member_by_card(api, "S2026001")
    assert _loan_of(api, s1["id"], "星轨下的邮差", "active")["due_on"] == "2026-12-16"
    s4 = _member_by_card(api, "S2026004")
    assert _loan_of(api, s4["id"], "纸上的潮汐", "active")["due_on"] == "2026-12-08"


def test_migration_roll_is_applied_only_once(make_server, tmp_path):
    cfg1 = base_config(closed_weekdays=[5, 6], holidays=["2026-12-21"])
    srv = make_server(config=cfg1, today="2026-12-14", v1_db=True)
    api = Api(srv)
    v1 = _member_by_card(api, "V2026001")
    assert _loan_of(api, v1["id"], "纸上的潮汐", "active")["due_on"] == "2026-12-22"

    # 之后把 12-22 也配成节假日并重启：已经迁移过的存量到期日不应再次顺延
    cfg2 = base_config(closed_weekdays=[5, 6], holidays=["2026-12-21", "2026-12-22"])
    cfg2_path = write_config(tmp_path / "cfg2.json", cfg2)
    srv.restart(today="2026-12-14", config_path=cfg2_path)
    v1 = _member_by_card(api, "V2026001")
    assert _loan_of(api, v1["id"], "纸上的潮汐", "active")["due_on"] == "2026-12-22"
    s3 = _member_by_card(api, "S2026003")
    assert _loan_of(api, s3["id"], "长夜灯窗", "active")["due_on"] == "2026-12-22"
    # 数据仍未丢
    assert len(api.members()) == 8 and len(api.books()) == 6


def test_migrated_overdue_loan_fine_and_blocking(make_server):
    cfg = base_config(closed_weekdays=[5, 6], holidays=[], hold_block_fine_cents=500)
    srv = make_server(config=cfg, today="2026-12-21", v1_db=True)
    api = Api(srv)
    s4 = _member_by_card(api, "S2026004")
    loan = _loan_of(api, s4["id"], "纸上的潮汐", "active")
    # 12-21 − 12-08 = 13 天 → (13-2)×50 = 550
    assert loan["accrued_fine_cents"] == 550

    ret = api.json(api.return_loan(loan["id"]), 200)
    assert ret["fine_cents"] == 550
    fines = api.fines(s4["id"])
    assert fines["outstanding_cents"] == 550 and fines["blocked"] is True

    new_book = api.book("978-0-0000-6001-1", "迁移后新书", "作者", "文学", copies=1)
    api.error(api.borrow(s4["id"], new_book["id"]), 409, "FINES_BLOCKED")
    paid = api.json(api.pay(s4["id"]), 200)
    assert paid["paid_cents"] == 550
    assert api.borrow(s4["id"], new_book["id"]).status_code == 201

    # 已归还存量借阅仍未补罚款
    v2 = _member_by_card(api, "V2026002")
    assert api.fines(v2["id"])["outstanding_cents"] == 0


def test_migrated_snapshot_supports_renew_hold_and_fulfill(make_server):
    cfg = base_config(closed_weekdays=[5, 6], holidays=[])
    srv = make_server(config=cfg, today="2026-12-14", v1_db=True)
    api = Api(srv)
    t1 = _member_by_card(api, "T2026001")
    s1 = _member_by_card(api, "S2026001")
    s2 = _member_by_card(api, "S2026002")

    # 存量借阅可续借：12-15 +14 = 12-29（周二）
    loan = _loan_of(api, t1["id"], "雾港手记", "active")
    r = api.json(api.renew(loan["id"]), 200)
    assert r["due_on"] == due_on_renew(cfg, "2026-12-15") == "2026-12-29"
    assert r["renew_count"] == 1

    # 存量题名可预约：星轨下的邮差唯一副本在 S2026001 手上
    star = [b for b in api.books() if b["isbn"] == "978-7-1000-0003-5"][0]
    assert star["available_copies"] == 0
    hold = api.json(api.hold(s2["id"], star["id"]), 201)
    assert hold["status"] == "waiting" and hold["position"] == 1

    loan_star = _loan_of(api, s1["id"], "星轨下的邮差", "active")
    api.json(api.return_loan(loan_star["id"]), 200)
    h = api.holds(s2["id"])[0]
    assert h["status"] == "ready" and h["pickup_deadline"] == "2026-12-17"

    fulfilled = api.json(api.fulfill(h["id"]), 201)
    assert fulfilled["member_id"] == s2["id"]
    assert fulfilled["due_on"] == due_on_borrow(cfg, "2026-12-14") == "2026-12-28"

    # 另一笔存量借阅（V2026001，纸潮）：无 waiting 预约，可续借
    v1 = _member_by_card(api, "V2026001")
    tide_loan = _loan_of(api, v1["id"], "纸上的潮汐", "active")
    assert tide_loan["due_on"] == "2026-12-21"
    r2 = api.json(api.renew(tide_loan["id"]), 200)
    assert r2["due_on"] == "2027-01-04"  # 12-21 +14 = 2027-01-04（周一）
