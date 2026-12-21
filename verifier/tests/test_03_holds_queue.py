"""03 · 预约排队、等级优先、副本分配、取消/取书（R1+R2）。"""
from __future__ import annotations

from oracle import TIER_RANK, pickup_deadline, due_on_borrow
from verifier_harness import Api, base_config


def _group(api: Api, book_id: int):
    for group in api.queue():
        if group["book_id"] == book_id:
            return group
    return None


def test_hold_only_when_no_available_copy(api):
    m = api.member("S-2001", "甲", "student")
    b_avail = api.book("978-0-0000-3001-1", "有副本", "作者", "文学", copies=1)
    b_empty = api.book("978-0-0000-3002-8", "无副本", "作者", "文学", copies=0)
    b_other = api.member("S-2002", "乙", "student")

    api.error(api.hold(m["id"], b_avail["id"]), 409, "HOLD_NOT_ALLOWED_AVAILABLE")
    hold = api.json(api.hold(m["id"], b_empty["id"]), 201)
    assert hold["status"] == "waiting" and hold["position"] == 1
    assert hold["ready_on"] is None and hold["pickup_deadline"] is None
    assert hold["book_title"] == "无副本" and hold["member_name"] == "甲" and hold["tier"] == "student"

    # 借走最后一册后即可预约
    api.json(api.borrow(b_other["id"], b_avail["id"]), 201)
    hold2 = api.json(api.hold(m["id"], b_avail["id"]), 201)
    assert hold2["position"] == 1


def test_hold_duplicate_and_borrowed_conflicts(api):
    m = api.member("S-2101", "甲", "student")
    m2 = api.member("S-2102", "乙", "student")
    b = api.book("978-0-0000-3101-1", "一册书", "作者", "文学", copies=1)
    b_empty = api.book("978-0-0000-3102-8", "无副本", "作者", "文学", copies=0)

    api.json(api.borrow(m["id"], b["id"]), 201)
    api.error(api.hold(m["id"], b["id"]), 409, "ALREADY_BORROWED")

    api.json(api.hold(m2["id"], b_empty["id"]), 201)
    api.error(api.hold(m2["id"], b_empty["id"]), 409, "ACTIVE_HOLD_EXISTS")

    api.error(api.hold(999999, b_empty["id"]), 404, "MEMBER_NOT_FOUND")
    api.error(api.hold(m2["id"], 999999), 404, "BOOK_NOT_FOUND")


def test_queue_priority_is_tier_then_creation_and_dynamic(api):
    owner = api.member("S-2200", "借书人", "student")
    s1 = api.member("S-2201", "学生一", "student")
    v1 = api.member("V-2201", "访客一", "visitor")
    s2 = api.member("S-2202", "学生二", "student")
    t1 = api.member("T-2201", "教师一", "teacher")
    t2 = api.member("T-2202", "教师二", "teacher")
    b = api.book("978-0-0000-3201-1", "排队书", "作者", "文学", copies=1)
    api.json(api.borrow(owner["id"], b["id"]), 201)

    holds = []
    for m in (s1, v1, s2, t1):
        holds.append(api.json(api.hold(m["id"], b["id"]), 201))

    # 期望：教师一 > 学生一 > 学生二 > 访客一
    group = _group(api, b["id"])
    assert [h["member_id"] for h in group["waiting"]] == [t1["id"], s1["id"], s2["id"], v1["id"]]
    assert [h["position"] for h in group["waiting"]] == [1, 2, 3, 4]
    assert api.holds(v1["id"])[0]["position"] == 4

    # 新来的教师二排在教师一之后（同级按创建先后）、但在所有学生/访客之前
    h_t2 = api.json(api.hold(t2["id"], b["id"]), 201)
    holds.append(h_t2)
    assert h_t2["position"] == 2
    group = _group(api, b["id"])
    assert [h["member_id"] for h in group["waiting"]] == [t1["id"], t2["id"], s1["id"], s2["id"], v1["id"]]
    assert [h["position"] for h in group["waiting"]] == [1, 2, 3, 4, 5]
    assert api.holds(v1["id"])[0]["position"] == 5
    assert api.holds(s1["id"])[0]["position"] == 3


def test_return_promotes_top_and_reserves_copy(api):
    owner = api.member("S-2300", "借书人", "student")
    student = api.member("S-2301", "学生一", "student")
    teacher = api.member("T-2301", "教师一", "teacher")
    b = api.book("978-0-0000-3301-1", "热门书", "作者", "文学", copies=1)
    loan = api.json(api.borrow(owner["id"], b["id"]), 201)
    h_student = api.json(api.hold(student["id"], b["id"]), 201)
    h_teacher = api.json(api.hold(teacher["id"], b["id"]), 201)

    returned = api.json(api.return_loan(loan["id"]), 200)
    assert returned["returned_on"] == "2026-12-14"

    th = api.holds(teacher["id"])[0]
    assert th["status"] == "ready"
    assert th["ready_on"] == "2026-12-14"
    assert th["pickup_deadline"] == pickup_deadline(base_config(), "2026-12-14") == "2026-12-17"
    assert th["position"] is None

    book = api.book_by_id(b["id"])
    assert book["available_copies"] == 0 and book["reserved_copies"] == 1 and book["waiting_holds"] == 1
    assert api.holds(student["id"])[0]["position"] == 1
    # 被保留的副本不能再被直接借阅
    other = api.member("S-2399", "路人", "student")
    api.error(api.borrow(other["id"], b["id"]), 409, "NO_AVAILABLE_COPY")
    # 同一读者不能绕过预约直接借阅（已有 ready 预约）
    api.error(api.borrow(teacher["id"], b["id"]), 409, "ACTIVE_HOLD_EXISTS")


def test_add_copy_assigns_immediately(api):
    owner = api.member("S-2400", "借书人", "student")
    first = api.member("S-2401", "学生一", "student")
    second = api.member("T-2401", "教师一", "teacher")
    b = api.book("978-0-0000-3401-1", "一册书", "作者", "文学", copies=1)
    api.json(api.borrow(owner["id"], b["id"]), 201)
    h1 = api.json(api.hold(first["id"], b["id"]), 201)
    h2 = api.json(api.hold(second["id"], b["id"]), 201)
    assert h2["position"] == 1 and api.holds(first["id"])[0]["position"] == 2

    added = api.json(api.add_copy(b["id"], "BC-3401-1"), 201)
    assert added["status"] == "reserved" and added["assigned_hold_id"] == h2["id"]
    book = api.book_by_id(b["id"])
    assert (book["total_copies"], book["available_copies"], book["reserved_copies"], book["waiting_holds"]) == (2, 0, 1, 1)
    assert api.holds(second["id"])[0]["status"] == "ready"
    assert api.holds(second["id"])[0]["pickup_deadline"] == "2026-12-17"

    added2 = api.json(api.add_copy(b["id"], "BC-3401-2"), 201)
    assert added2["status"] == "reserved" and added2["assigned_hold_id"] == h1["id"]
    book = api.book_by_id(b["id"])
    assert (book["total_copies"], book["available_copies"], book["reserved_copies"], book["waiting_holds"]) == (3, 0, 2, 0)

    added3 = api.json(api.add_copy(b["id"], "BC-3401-3"), 201)
    assert added3["status"] == "available" and added3["assigned_hold_id"] is None
    book = api.book_by_id(b["id"])
    assert (book["available_copies"], book["reserved_copies"], book["waiting_holds"]) == (1, 2, 0)


def test_cancel_waiting_and_ready(api):
    owner = api.member("S-2500", "借书人", "student")
    m1 = api.member("S-2501", "学生一", "student")
    m2 = api.member("S-2502", "学生二", "student")
    b = api.book("978-0-0000-3501-1", "取消书", "作者", "文学", copies=1)
    loan = api.json(api.borrow(owner["id"], b["id"]), 201)
    h1 = api.json(api.hold(m1["id"], b["id"]), 201)
    h2 = api.json(api.hold(m2["id"], b["id"]), 201)
    assert api.holds(m2["id"])[0]["position"] == 2

    # 取消 waiting：后面的人位置前移
    cancelled = api.json(api.cancel_hold(h1["id"]), 200)
    assert cancelled["status"] == "cancelled" and cancelled["cancelled_on"] == "2026-12-14"
    assert cancelled["position"] is None
    assert api.holds(m2["id"])[0]["position"] == 1
    api.error(api.cancel_hold(h1["id"]), 409, "HOLD_NOT_ACTIVE")
    api.error(api.cancel_hold(999999), 404, "HOLD_NOT_FOUND")

    # 归还 → m2 ready；取消 ready → 副本回到可借池
    api.json(api.return_loan(loan["id"]), 200)
    assert api.holds(m2["id"])[0]["status"] == "ready"
    cancelled2 = api.json(api.cancel_hold(h2["id"]), 200)
    assert cancelled2["status"] == "cancelled" and cancelled2["cancelled_on"] == "2026-12-14"
    book = api.book_by_id(b["id"])
    assert (book["available_copies"], book["reserved_copies"], book["waiting_holds"]) == (1, 0, 0)

    # 取消 ready 时若有下一位 waiting，则顺位递补
    b2 = api.book("978-0-0000-3502-8", "递补书", "作者", "文学", copies=1)
    loan2 = api.json(api.borrow(owner["id"], b2["id"]), 201)
    m3 = api.member("S-2503", "学生三", "student")
    h3 = api.json(api.hold(m1["id"], b2["id"]), 201)
    h4 = api.json(api.hold(m3["id"], b2["id"]), 201)
    api.json(api.return_loan(loan2["id"]), 200)
    h3_now = next(h for h in api.holds(m1["id"]) if h["id"] == h3["id"])
    assert h3_now["status"] == "ready"
    api.json(api.cancel_hold(h3["id"]), 200)
    h4_now = api.holds(m3["id"])[0]
    assert h4_now["status"] == "ready" and h4_now["ready_on"] == "2026-12-14"
    assert h4_now["pickup_deadline"] == "2026-12-17"
    assert api.book_by_id(b2["id"])["reserved_copies"] == 1


def test_fulfill_ready_creates_loan(api):
    owner = api.member("S-2600", "借书人", "student")
    holder = api.member("T-2600", "教师", "teacher")
    b = api.book("978-0-0000-3601-1", "取书书", "作者", "文学", copies=1)
    loan = api.json(api.borrow(owner["id"], b["id"]), 201)
    h = api.json(api.hold(holder["id"], b["id"]), 201)
    api.json(api.return_loan(loan["id"]), 200)

    fulfilled = api.json(api.fulfill(h["id"]), 201)
    assert fulfilled["member_id"] == holder["id"]
    assert fulfilled["book_id"] == b["id"]
    assert fulfilled["borrowed_on"] == "2026-12-14"
    assert fulfilled["due_on"] == due_on_borrow(base_config(), "2026-12-14") == "2026-12-28"
    assert fulfilled["status"] == "active" and fulfilled["renew_count"] == 0
    assert fulfilled["fine_cents"] == 0 and fulfilled["renewable"] is True

    hold_now = api.holds(holder["id"])[0]
    assert hold_now["status"] == "fulfilled" and hold_now["fulfilled_on"] == "2026-12-14"
    book = api.book_by_id(b["id"])
    assert (book["available_copies"], book["reserved_copies"], book["waiting_holds"]) == (0, 0, 0)
    assert api.queue() == []
    # 再取一次 → HOLD_NOT_READY；再借同一题名 → ALREADY_BORROWED
    api.error(api.fulfill(h["id"]), 409, "HOLD_NOT_READY")
    api.error(api.borrow(holder["id"], b["id"]), 409, "ALREADY_BORROWED")


def test_fulfill_rejects_non_ready_states(api):
    owner = api.member("S-2700", "借书人", "student")
    holder = api.member("S-2701", "预约人", "student")
    b = api.book("978-0-0000-3701-1", "状态书", "作者", "文学", copies=1)
    loan = api.json(api.borrow(owner["id"], b["id"]), 201)
    h = api.json(api.hold(holder["id"], b["id"]), 201)
    api.error(api.fulfill(h["id"]), 409, "HOLD_NOT_READY")       # waiting
    api.json(api.return_loan(loan["id"]), 200)
    assert api.holds(holder["id"])[0]["status"] == "ready"

    # 取消后再取 → HOLD_NOT_READY
    api.json(api.cancel_hold(h["id"]), 200)
    api.error(api.fulfill(h["id"]), 409, "HOLD_NOT_READY")
    api.error(api.fulfill(999999), 404, "HOLD_NOT_FOUND")


def test_fulfill_respects_borrow_limit(api):
    owner = api.member("S-2800", "借书人", "student")
    other = api.member("S-2801", "占位人", "student")
    student = api.member("S-2802", "受限学生", "student")
    b1 = api.book("978-0-0000-3801-1", "上限书一", "作者", "文学", copies=1)
    b2 = api.book("978-0-0000-3802-8", "上限书二", "作者", "文学", copies=1)
    b3 = api.book("978-0-0000-3803-5", "上限书三", "作者", "文学", copies=1)

    # 学生上限 5：先借满 5 本
    extra = [api.book(f"978-0-0000-381{i}-1", f"上限书{i}", "作者", "文学", copies=1) for i in range(4, 9)]
    for b in [b1] + extra[:4]:
        api.json(api.borrow(student["id"], b["id"]), 201)

    # 先让 b3 借出、学生预约、归还 → ready
    api.json(api.borrow(other["id"], b3["id"]), 201)
    h = api.json(api.hold(student["id"], b3["id"]), 201)
    api.json(api.return_loan(api.loans(other["id"], "active")[0]["id"]), 200)

    api.error(api.fulfill(h["id"]), 409, "BORROW_LIMIT_REACHED")
    assert api.holds(student["id"])[0]["status"] == "ready"
    # 归还一本后再取 → 成功
    first_extra = extra[0]
    loan_id = [l for l in api.loans(student["id"], "active") if l["book_id"] == first_extra["id"]][0]["id"]
    api.json(api.return_loan(loan_id), 200)
    fulfilled = api.json(api.fulfill(h["id"]), 201)
    assert fulfilled["member_id"] == student["id"]


def test_fulfill_blocked_by_fines_until_pay(make_server):
    cfg = base_config(
        loan_days=3,
        grace_days=0,
        fine_per_day_cents=100,
        fine_cap_cents=500,
        hold_block_fine_cents=200,
        pickup_days=3,
        closed_weekdays=[5, 6],
        holidays=[],
    )
    srv = make_server(config=cfg, today="2026-12-14")
    api = Api(srv)
    owner = api.member("S-2900", "借书人", "student")
    payer = api.member("S-2901", "欠费学生", "student")
    b1 = api.book("978-0-0000-3901-1", "欠费书", "作者", "文学", copies=1)
    b2 = api.book("978-0-0000-3902-8", "待取书", "作者", "文学", copies=1)

    # payer 借 b1，12-17 到期；b2 由 owner 借出，payer 预约
    loan1 = api.json(api.borrow(payer["id"], b1["id"]), 201)
    loan2 = api.json(api.borrow(owner["id"], b2["id"]), 201)
    hold = api.json(api.hold(payer["id"], b2["id"]), 201)

    srv.restart(today="2026-12-19")  # b1 逾期 2 天（12-17 到期）→ grace 0 → 2×100 = 200 分
    api.json(api.return_loan(loan1["id"]), 200)
    fines = api.fines(payer["id"])
    assert fines["outstanding_cents"] == 200 and fines["blocked"] is True

    api.json(api.return_loan(loan2["id"]), 200)  # payer 的预约变 ready
    assert api.holds(payer["id"])[0]["status"] == "ready"
    api.error(api.fulfill(hold["id"]), 409, "FINES_BLOCKED")
    # 有 ready 预约时直接借阅也报 ACTIVE_HOLD_EXISTS（在罚款拦截之前）
    api.error(api.borrow(payer["id"], b2["id"]), 409, "ACTIVE_HOLD_EXISTS")
    # 罚款拦截同样作用于其他书的借阅与预约
    b3 = api.book("978-0-0000-3903-5", "拦截书", "作者", "文学", copies=1)
    b4 = api.book("978-0-0000-3904-2", "拦截预约书", "作者", "文学", copies=0)
    api.error(api.borrow(payer["id"], b3["id"]), 409, "FINES_BLOCKED")
    api.error(api.hold(payer["id"], b4["id"]), 409, "FINES_BLOCKED")

    paid = api.json(api.pay(payer["id"]), 200)
    assert paid["paid_cents"] == 200 and paid["outstanding_cents"] == 0
    assert api.fines(payer["id"])["blocked"] is False
    fulfilled = api.json(api.fulfill(hold["id"]), 201)
    assert fulfilled["member_id"] == payer["id"]
    assert api.borrow(payer["id"], b3["id"]).status_code == 201


def test_hold_not_blocked_by_borrow_limit(make_server):
    cfg = base_config(tier_limits={"student": 2, "teacher": 8, "visitor": 2}, closed_weekdays=[5, 6], holidays=[])
    srv = make_server(config=cfg, today="2026-12-14")
    api = Api(srv)
    owner = api.member("S-2950", "借书人", "student")
    student = api.member("S-2951", "满额学生", "student")
    b1 = api.book("978-0-0000-3951-1", "满额书一", "作者", "文学", copies=1)
    b2 = api.book("978-0-0000-3952-8", "满额书二", "作者", "文学", copies=1)
    b3 = api.book("978-0-0000-3953-5", "满额书三", "作者", "文学", copies=1)

    # 学生借满 2 本
    api.json(api.borrow(student["id"], b1["id"]), 201)
    api.json(api.borrow(student["id"], b2["id"]), 201)
    # 预约不检查借阅上限
    api.json(api.borrow(owner["id"], b3["id"]), 201)
    h = api.json(api.hold(student["id"], b3["id"]), 201)
    assert h["status"] == "waiting"
    api.json(api.return_loan(api.loans(owner["id"], "active")[0]["id"]), 200)
    assert api.holds(student["id"])[0]["status"] == "ready"
    # 取书时才检查上限
    api.error(api.fulfill(h["id"]), 409, "BORROW_LIMIT_REACHED")
    loan1 = [l for l in api.loans(student["id"], "active") if l["book_id"] == b1["id"]][0]["id"]
    api.json(api.return_loan(loan1), 200)
    assert api.json(api.fulfill(h["id"]), 201)["member_id"] == student["id"]


def test_queue_endpoint_shape_and_ordering(api):
    owner = api.member("S-2960", "借书人", "student")
    t = api.member("T-2960", "教师", "teacher")
    s1 = api.member("S-2961", "学生一", "student")
    s2 = api.member("S-2962", "学生二", "student")
    v = api.member("V-2960", "访客", "visitor")
    b1 = api.book("978-0-0000-3961-1", "队列书一", "作者", "文学", copies=1)
    b2 = api.book("978-0-0000-3962-8", "队列书二", "作者", "文学", copies=2)
    b3 = api.book("978-0-0000-3963-5", "无预约书", "作者", "文学", copies=1)

    # b1：先借出，再排 4 人（教师后到）
    loan1 = api.json(api.borrow(owner["id"], b1["id"]), 201)
    h_s1 = api.json(api.hold(s1["id"], b1["id"]), 201)
    h_v = api.json(api.hold(v["id"], b1["id"]), 201)
    h_t = api.json(api.hold(t["id"], b1["id"]), 201)
    h_s2 = api.json(api.hold(s2["id"], b1["id"]), 201)

    # b2：两册都借出，排 2 人；归还一册 → 第 1 人 ready，第 2 人 waiting
    loan2a = api.json(api.borrow(owner["id"], b2["id"]), 201)
    loan2b = api.json(api.borrow(api.member("S-2963", "第二位借书人", "student")["id"], b2["id"]), 201)
    h_b2_1 = api.json(api.hold(s1["id"], b2["id"]), 201)
    h_b2_2 = api.json(api.hold(t["id"], b2["id"]), 201)
    api.json(api.return_loan(loan2b["id"]), 200)

    groups = api.queue()
    assert [g["book_id"] for g in groups] == [b1["id"], b2["id"]]  # 只含有 waiting/ready 的题名，按 book_id 升序

    g1 = groups[0]
    assert g1["title"] == "队列书一"
    assert [(h["id"], h["position"]) for h in g1["waiting"]] == [
        (h_t["id"], 1),
        (h_s1["id"], 2),
        (h_s2["id"], 3),
        (h_v["id"], 4),
    ]
    assert g1["ready"] == []
    first = g1["waiting"][0]
    assert first["member_name"] == "教师" and first["tier"] == "teacher" and first["book_title"] == "队列书一"

    g2 = groups[1]
    # 教师（h_b2_2）凭等级优先拿到归还的那册 → ready；学生（h_b2_1）留在 waiting 第 1 位
    assert [(h["id"], h["status"]) for h in g2["waiting"]] == [(h_b2_1["id"], "waiting")]
    assert [h["id"] for h in g2["ready"]] == [h_b2_2["id"]]
    assert g2["waiting"][0]["position"] == 1
    assert g2["ready"][0]["position"] is None
    assert g2["ready"][0]["pickup_deadline"] == "2026-12-17"


def test_member_holds_list_all_statuses(api):
    owner = api.member("S-2970", "借书人", "student")
    m = api.member("S-2971", "预约人", "student")
    b = api.book("978-0-0000-3971-1", "状态书", "作者", "文学", copies=1)
    loan = api.json(api.borrow(owner["id"], b["id"]), 201)
    h1 = api.json(api.hold(m["id"], b["id"]), 201)
    api.json(api.cancel_hold(h1["id"]), 200)

    b2 = api.book("978-0-0000-3972-8", "状态书二", "作者", "文学", copies=1)
    loan2 = api.json(api.borrow(owner["id"], b2["id"]), 201)
    h2 = api.json(api.hold(m["id"], b2["id"]), 201)
    api.json(api.return_loan(loan2["id"]), 200)
    api.json(api.fulfill(h2["id"]), 201)

    holds = api.holds(m["id"])
    assert [h["id"] for h in holds] == [h1["id"], h2["id"]]  # id 升序
    assert holds[0]["status"] == "cancelled" and holds[0]["cancelled_on"] == "2026-12-14" and holds[0]["position"] is None
    assert holds[1]["status"] == "fulfilled" and holds[1]["fulfilled_on"] == "2026-12-14"
    assert holds[1]["ready_on"] == "2026-12-14" and holds[1]["pickup_deadline"] == "2026-12-17"
    api.error(api.get("/api/members/999999/holds"), 404, "MEMBER_NOT_FOUND")
