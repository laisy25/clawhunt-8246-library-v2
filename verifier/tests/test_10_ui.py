"""10 · 页面与交互（Playwright/Chromium）：馆藏、我的借阅、预约队列、罚款、按钮状态与联动。

每个用例独立起服务与数据；页面契约见 task/TASK.md 第 4 节。
"""
from __future__ import annotations

import re

import pytest
from playwright.sync_api import expect

from oracle import due_on_borrow, due_on_renew, pickup_deadline
from verifier_harness import Api, base_config, screenshot

UI_CFG = base_config(
    loan_days=3,
    renew_days=4,
    max_renewals=1,
    grace_days=1,
    fine_per_day_cents=100,
    fine_cap_cents=500,
    pickup_days=2,
    hold_block_fine_cents=200,
    closed_weekdays=[5, 6],
    holidays=[],
    tier_limits={"student": 5, "teacher": 8, "visitor": 2},
)

TODAY = "2026-12-14"


def _assert_toast_visible(page) -> str:
    page.wait_for_function(
        """() => {
            const el = document.querySelector('[data-testid="toast"]');
            if (!el || !el.textContent.trim()) return false;
            const style = window.getComputedStyle(el);
            if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') return false;
            const rect = el.getBoundingClientRect();
            return rect.width > 0 && rect.height > 0;
        }""",
        timeout=6000,
    )
    text = page.get_by_test_id("toast").inner_text().strip()
    assert text, "toast 文本为空"
    return text


def _open_page(browser, srv):
    page = browser.new_page(viewport={"width": 1360, "height": 900})
    page.set_default_timeout(8000)
    errors: list[str] = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.goto(srv.page_url(), wait_until="domcontentloaded")
    page.wait_for_selector('[data-testid="catalog-list"]')
    return page, errors


def _reload(page, srv):
    page.goto(srv.page_url(), wait_until="domcontentloaded")
    page.wait_for_selector('[data-testid="catalog-list"]')


def _select_member(page, member_id: int):
    page.select_option('[data-testid="member-select"]', str(member_id))
    page.wait_for_timeout(300)


def _go_tab(page, name: str):
    page.get_by_test_id(f"tab-{name}").click()


def _seed_common(api: Api):
    t1 = api.member("T-1001", "陈知远", "teacher")
    s1 = api.member("S-1001", "林小满", "student")
    s2 = api.member("S-1002", "赵一鸣", "student")
    v1 = api.member("V-1001", "何秀兰", "visitor")
    books = {
        "b1": api.book("978-0-0000-1001-1", "雾港手记", "林见川", "文学", copies=2),
        "b2": api.book("978-0-0000-1002-8", "星轨下的邮差", "周遥", "科幻", copies=1),
        "b3": api.book("978-0-0000-1003-5", "麦田与钟表", "沈栖", "文学", copies=1),
        "b4": api.book("978-0-0000-1004-2", "长夜灯窗", "顾汀", "历史", copies=1),
        "b5": api.book("978-0-0000-1005-9", "纸上的潮汐", "黎望", "文学", copies=0),
        "b6": api.book("978-0-0000-1006-6", "南方食谱", "苏禾", "生活", copies=1),
    }
    return {"t1": t1, "s1": s1, "s2": s2, "v1": v1, **books}


def test_ui_catalog_search_borrow_return_and_member_switch(browser, make_server):
    srv = make_server(config=UI_CFG, today=TODAY)
    api = Api(srv)
    d = _seed_common(api)
    b1, b2, b5 = d["b1"], d["b2"], d["b5"]

    page, errors = _open_page(browser, srv)
    try:
        expect(page.get_by_test_id("today")).to_have_text("今日 2026-12-14")
        expect(page.get_by_test_id("open-status")).to_have_text("今日开馆")
        expect(page.get_by_test_id(f"book-title-{b1['id']}")).to_have_text("雾港手记")
        expect(page.get_by_test_id(f"book-available-{b1['id']}")).to_have_text("可借 2 / 2")
        expect(page.get_by_test_id(f"book-reserved-{b1['id']}")).to_have_text("待取 0")
        expect(page.get_by_test_id(f"book-waiting-{b1['id']}")).to_have_text("排队 0 人")
        # 借阅按钮与原因：有副本可借 vs 无副本禁用
        expect(page.get_by_test_id(f"borrow-button-{b1['id']}")).to_be_enabled()
        expect(page.get_by_test_id(f"borrow-reason-{b1['id']}")).to_have_text("")
        expect(page.get_by_test_id(f"book-available-{b5['id']}")).to_have_text("可借 0 / 0")
        expect(page.get_by_test_id(f"borrow-button-{b5['id']}")).to_be_disabled()
        expect(page.get_by_test_id(f"borrow-reason-{b5['id']}")).to_have_text("暂无可借副本")
        # 初始空态（当前读者 T1 无借阅/预约/罚款，队列为空）
        _go_tab(page, "my")
        expect(page.get_by_test_id("my-loans-empty")).to_be_visible()
        expect(page.get_by_test_id("my-holds-empty")).to_be_visible()
        expect(page.get_by_test_id("fines-empty")).to_be_visible()
        _go_tab(page, "queue")
        expect(page.get_by_test_id("queue-empty")).to_be_visible()
        _go_tab(page, "catalog")
        screenshot(page, "ui-01-catalog")

        # 搜索过滤
        page.get_by_test_id("catalog-search").fill("邮差")
        expect(page.get_by_test_id(f"book-card-{b2['id']}")).to_be_visible()
        expect(page.get_by_test_id(f"book-card-{b1['id']}")).to_have_count(0)
        page.get_by_test_id("catalog-search").fill("")
        expect(page.get_by_test_id(f"book-card-{b1['id']}")).to_be_visible()

        # 借阅 → 我的借阅
        _select_member(page, d["s1"]["id"])
        page.get_by_test_id(f"borrow-button-{b2['id']}").click()
        expect(page.get_by_test_id(f"book-available-{b2['id']}")).to_have_text("可借 0 / 1")
        _go_tab(page, "my")
        loan = api.loans(d["s1"]["id"], "active")[0]
        expect(page.get_by_test_id(f"loan-row-{loan['id']}")).to_be_visible()
        expect(page.get_by_test_id(f"loan-due-{loan['id']}")).to_have_text("到期 2026-12-17")
        expect(page.get_by_test_id(f"loan-status-{loan['id']}")).to_have_text("借阅中")
        expect(page.get_by_test_id(f"loan-fine-{loan['id']}")).to_have_text("无罚款")
        expect(page.get_by_test_id(f"renew-reason-{loan['id']}")).to_have_text("可续借")
        expect(page.get_by_test_id(f"renew-button-{loan['id']}")).to_be_enabled()
        screenshot(page, "ui-02-my-loans")

        # 归还 → 状态与馆藏同步
        page.get_by_test_id(f"return-button-{loan['id']}").click()
        expect(page.get_by_test_id(f"loan-status-{loan['id']}")).to_have_text("已归还")
        expect(page.get_by_test_id(f"renew-button-{loan['id']}")).to_have_count(0)
        _go_tab(page, "catalog")
        expect(page.get_by_test_id(f"book-available-{b2['id']}")).to_have_text("可借 1 / 1")

        # 切换读者：我的借阅按新读者刷新
        _select_member(page, d["s2"]["id"])
        _go_tab(page, "my")
        expect(page.get_by_test_id("my-loans-empty")).to_be_visible()
        assert errors == [], f"页面出现未捕获 JS 错误：{errors}"
    finally:
        page.close()


def test_ui_member_switch_hold_button_states_and_search_empty(browser, make_server):
    srv = make_server(config=UI_CFG, today=TODAY)
    api = Api(srv)
    d = _seed_common(api)
    b1, b5 = d["b1"], d["b5"]

    # S1 先预约 B5（0 副本），T1 也预约
    api.json(api.hold(d["s1"]["id"], b5["id"]), 201)
    api.json(api.hold(d["t1"]["id"], b5["id"]), 201)

    page, errors = _open_page(browser, srv)
    try:
        # 空搜索状态
        page.get_by_test_id("catalog-search").fill("不存在的书名xyz")
        expect(page.get_by_test_id("catalog-empty")).to_be_visible()
        page.get_by_test_id("catalog-search").fill("")
        expect(page.get_by_test_id(f"book-card-{b5['id']}")).to_be_visible()

        # 有可借副本 → 不能预约
        _select_member(page, d["s2"]["id"])
        expect(page.get_by_test_id(f"hold-button-{b1['id']}")).to_be_disabled()
        expect(page.get_by_test_id(f"hold-reason-{b1['id']}")).to_have_text("可借副本在架，无需预约")

        # 已有有效预约
        _select_member(page, d["s1"]["id"])
        expect(page.get_by_test_id(f"hold-button-{b5['id']}")).to_be_disabled()
        expect(page.get_by_test_id(f"hold-reason-{b5['id']}")).to_have_text("已有有效预约")
        expect(page.get_by_test_id(f"book-waiting-{b5['id']}")).to_have_text("排队 2 人")

        # 换到未预约的 S2 → 可预约；点击后变成已有有效预约
        _select_member(page, d["s2"]["id"])
        expect(page.get_by_test_id(f"hold-button-{b5['id']}")).to_be_enabled()
        expect(page.get_by_test_id(f"hold-reason-{b5['id']}")).to_have_text("")
        page.get_by_test_id(f"hold-button-{b5['id']}").click()
        expect(page.get_by_test_id(f"hold-button-{b5['id']}")).to_be_disabled()
        expect(page.get_by_test_id(f"hold-reason-{b5['id']}")).to_have_text("已有有效预约")
        expect(page.get_by_test_id(f"book-waiting-{b5['id']}")).to_have_text("排队 3 人")
        screenshot(page, "ui-03-hold-states")

        # 已借阅该书 → 不能预约
        loan = api.json(api.borrow(d["s2"]["id"], b1["id"]), 201)
        _reload(page, srv)
        _select_member(page, d["s2"]["id"])
        expect(page.get_by_test_id(f"hold-button-{b1['id']}")).to_be_disabled()
        expect(page.get_by_test_id(f"hold-reason-{b1['id']}")).to_have_text("已借阅该书")

        # 队列页顺序：T1 > S1 > S2
        _go_tab(page, "queue")
        expect(page.get_by_test_id(f"queue-book-{b5['id']}")).to_be_visible()
        rows = page.locator('[data-testid^="queue-row-"]')
        expect(rows).to_have_count(3)
        holds = {h["member_id"]: h["id"] for h in api.holds(d["s1"]["id"]) + api.holds(d["s2"]["id"]) + api.holds(d["t1"]["id"])}
        expect(rows.nth(0)).to_have_attribute("data-testid", f"queue-row-{holds[d['t1']['id']]}")
        expect(rows.nth(1)).to_have_attribute("data-testid", f"queue-row-{holds[d['s1']['id']]}")
        expect(rows.nth(2)).to_have_attribute("data-testid", f"queue-row-{holds[d['s2']['id']]}")
        expect(page.get_by_test_id(f"queue-position-{holds[d['t1']['id']]}")).to_have_text("第 1 位")
        expect(page.get_by_test_id(f"queue-member-{holds[d['t1']['id']]}")).to_contain_text("陈知远")
        assert errors == [], f"页面出现未捕获 JS 错误：{errors}"
    finally:
        page.close()


def test_ui_renew_disabled_reasons_and_fine_display(browser, make_server):
    srv = make_server(config=UI_CFG, today=TODAY)
    api = Api(srv)
    d = _seed_common(api)
    b1, b2, b3 = d["b1"], d["b2"], d["b3"]

    loan_s1 = api.json(api.borrow(d["s1"]["id"], b1["id"]), 201)     # 可续借
    loan_s2 = api.json(api.borrow(d["s2"]["id"], b3["id"]), 201)     # 之后被排队 → HOLD_QUEUED
    loan_v1 = api.json(api.borrow(d["v1"]["id"], b2["id"]), 201)     # 之后逾期 → OVERDUE
    api.json(api.hold(d["t1"]["id"], b3["id"]), 201)

    page, errors = _open_page(browser, srv)
    try:
        # 可续借 → 点击后达到上限
        _select_member(page, d["s1"]["id"])
        _go_tab(page, "my")
        expect(page.get_by_test_id(f"renew-button-{loan_s1['id']}")).to_be_enabled()
        expect(page.get_by_test_id(f"renew-reason-{loan_s1['id']}")).to_have_text("可续借")
        expect(page.get_by_test_id(f"loan-due-{loan_s1['id']}")).to_have_text("到期 2026-12-17")
        page.get_by_test_id(f"renew-button-{loan_s1['id']}").click()
        expect(page.get_by_test_id(f"loan-due-{loan_s1['id']}")).to_have_text("到期 2026-12-21")
        expect(page.get_by_test_id(f"renew-reason-{loan_s1['id']}")).to_have_text("已达续借上限")
        expect(page.get_by_test_id(f"renew-button-{loan_s1['id']}")).to_be_disabled()
        screenshot(page, "ui-04-renewed")

        # 有读者排队 → 不可续借
        _select_member(page, d["s2"]["id"])
        expect(page.get_by_test_id(f"renew-button-{loan_s2['id']}")).to_be_disabled()
        expect(page.get_by_test_id(f"renew-reason-{loan_s2['id']}")).to_have_text("有读者排队，不可续借")

        # 12-18：V1 逾期 1 天（宽限 1 天）→ 已逾期、不可续借、无罚款
        srv.restart(today="2026-12-18")
        _reload(page, srv)
        _select_member(page, d["v1"]["id"])
        _go_tab(page, "my")
        expect(page.get_by_test_id(f"loan-status-{loan_v1['id']}")).to_have_text("已逾期")
        expect(page.get_by_test_id(f"renew-reason-{loan_v1['id']}")).to_have_text("已逾期，不可续借")
        expect(page.get_by_test_id(f"renew-button-{loan_v1['id']}")).to_be_disabled()
        expect(page.get_by_test_id(f"loan-fine-{loan_v1['id']}")).to_have_text("无罚款")

        # 12-19：逾期 2 天 → (2-1)×100 = 100 分 → 预计罚款 ¥1.00
        srv.restart(today="2026-12-19")
        _reload(page, srv)
        _select_member(page, d["v1"]["id"])
        _go_tab(page, "my")
        expect(page.get_by_test_id(f"loan-status-{loan_v1['id']}")).to_have_text("已逾期")
        expect(page.get_by_test_id(f"loan-fine-{loan_v1['id']}")).to_have_text("预计罚款 ¥1.00")
        screenshot(page, "ui-05-overdue-fine")
        assert errors == [], f"页面出现未捕获 JS 错误：{errors}"
    finally:
        page.close()


def test_ui_fines_block_and_pay_unblocks(browser, make_server):
    srv = make_server(config=UI_CFG, today=TODAY)
    api = Api(srv)
    d = _seed_common(api)
    b3, b5, b6 = d["b3"], d["b5"], d["b6"]

    # V1 12-14 借 B3（到期 12-17）；12-20 归还 → 逾期 3 天 → (3-1)×100 = 200 分 → 达到拦截阈值
    loan = api.json(api.borrow(d["v1"]["id"], b3["id"]), 201)
    srv.restart(today="2026-12-20")
    ret = api.json(api.return_loan(loan["id"]), 200)
    assert ret["fine_cents"] == 200
    assert api.fines(d["v1"]["id"])["blocked"] is True

    page, errors = _open_page(browser, srv)
    try:
        _select_member(page, d["v1"]["id"])
        # 馆藏：未缴罚款达到上限 → 不能预约；借阅按钮仍可点，但接口拦截并 toast 报错
        expect(page.get_by_test_id(f"hold-button-{b5['id']}")).to_be_disabled()
        expect(page.get_by_test_id(f"hold-reason-{b5['id']}")).to_have_text("未缴罚款达到上限")
        page.get_by_test_id(f"borrow-button-{b6['id']}").click()
        toast_text = _assert_toast_visible(page)
        assert toast_text.strip()
        assert api.loans(d["v1"]["id"], "active") == [], "被罚款拦截时不应真的借出"
        expect(page.get_by_test_id(f"book-available-{b6['id']}")).to_have_text("可借 1 / 1")
        screenshot(page, "ui-06-fines-blocked")

        # 我的借阅：罚款合计、拦截提示、罚单行、缴清按钮
        _go_tab(page, "my")
        expect(page.get_by_test_id("fines-total")).to_have_text("未缴罚款 ¥2.00")
        expect(page.get_by_test_id("fines-blocked-tip")).to_have_text("未缴罚款已达上限，暂不能借阅、预约或取书")
        expect(page.get_by_test_id("pay-fines-button")).to_be_enabled()
        expect(page.get_by_test_id(f"loan-fine-{loan['id']}")).to_have_text("罚款 ¥2.00")
        fine_id = api.fines(d["v1"]["id"])["items"][0]["id"]
        expect(page.get_by_test_id(f"fine-row-{fine_id}")).to_be_visible()

        # 缴清 → 合计归零、提示消失、馆藏预约入口恢复
        page.get_by_test_id("pay-fines-button").click()
        expect(page.get_by_test_id("fines-total")).to_have_text("未缴罚款 ¥0.00")
        expect(page.get_by_test_id("fines-blocked-tip")).to_have_text("")
        expect(page.get_by_test_id("pay-fines-button")).to_be_disabled()
        _go_tab(page, "catalog")
        expect(page.get_by_test_id(f"hold-button-{b5['id']}")).to_be_enabled()
        expect(page.get_by_test_id(f"hold-reason-{b5['id']}")).to_have_text("")
        # 恢复后可以正常借阅
        page.get_by_test_id(f"borrow-button-{b6['id']}").click()
        expect(page.get_by_test_id(f"book-available-{b6['id']}")).to_have_text("可借 0 / 1")
        expect(page.get_by_test_id(f"hold-button-{b6['id']}")).to_be_disabled()
        expect(page.get_by_test_id(f"hold-reason-{b6['id']}")).to_have_text("已借阅该书")
        screenshot(page, "ui-07-fines-paid-unblocked")
        assert errors == [], f"页面出现未捕获 JS 错误：{errors}"
    finally:
        page.close()


def test_ui_hold_ready_fulfill_and_queue_page(browser, make_server):
    srv = make_server(config=UI_CFG, today=TODAY)
    api = Api(srv)
    d = _seed_common(api)
    b4 = d["b4"]

    # S2 借 B4；T1、V1、S1 依次预约（教师 > 学生 > 访客）
    loan = api.json(api.borrow(d["s2"]["id"], b4["id"]), 201)
    h_t1 = api.json(api.hold(d["t1"]["id"], b4["id"]), 201)
    h_v1 = api.json(api.hold(d["v1"]["id"], b4["id"]), 201)
    h_s1 = api.json(api.hold(d["s1"]["id"], b4["id"]), 201)
    # 创建时 V1 排第 2；S1（学生）后加入后动态插到 V1 前面 → 最终 T1(1) > S1(2) > V1(3)
    assert h_t1["position"] == 1 and h_v1["position"] == 2
    assert api.holds(d["s1"]["id"])[0]["position"] == 2
    assert api.holds(d["v1"]["id"])[0]["position"] == 3

    page, errors = _open_page(browser, srv)
    try:
        # 队列页：T1（教师）> S1（学生）> V1（访客）
        _go_tab(page, "queue")
        rows = page.locator('[data-testid^="queue-row-"]')
        expect(rows).to_have_count(3)
        expect(rows.nth(0)).to_have_attribute("data-testid", f"queue-row-{h_t1['id']}")
        expect(rows.nth(1)).to_have_attribute("data-testid", f"queue-row-{h_s1['id']}")
        expect(rows.nth(2)).to_have_attribute("data-testid", f"queue-row-{h_v1['id']}")
        expect(page.get_by_test_id(f"queue-position-{h_t1['id']}")).to_have_text("第 1 位")
        screenshot(page, "ui-08-queue")

        # S2 在“我的借阅”点归还 → T1 变待取书，取书截止 = 12-14 + 2 = 12-16
        _select_member(page, d["s2"]["id"])
        _go_tab(page, "my")
        page.get_by_test_id(f"return-button-{loan['id']}").click()
        expect(page.get_by_test_id(f"loan-status-{loan['id']}")).to_have_text("已归还")

        _select_member(page, d["t1"]["id"])
        expect(page.get_by_test_id(f"hold-status-{h_t1['id']}")).to_have_text("待取书")
        expect(page.get_by_test_id(f"hold-pickup-deadline-{h_t1['id']}")).to_have_text("取书截止 2026-12-16")
        expect(page.get_by_test_id(f"hold-position-{h_t1['id']}")).to_have_text("")
        expect(page.get_by_test_id(f"fulfill-hold-button-{h_t1['id']}")).to_be_visible()
        expect(page.get_by_test_id(f"cancel-hold-button-{h_t1['id']}")).to_be_visible()
        screenshot(page, "ui-09-ready-hold")

        # 取书 → 生成借阅（到期 = 12-14 + 3 = 12-17），预约已取书，队列页只剩 waiting
        page.get_by_test_id(f"fulfill-hold-button-{h_t1['id']}").click()
        expect(page.get_by_test_id(f"hold-status-{h_t1['id']}")).to_have_text("已取书")
        loan_t1 = [l for l in api.loans(d["t1"]["id"], "active") if l["book_id"] == b4["id"]][0]
        expect(page.get_by_test_id(f"loan-row-{loan_t1['id']}")).to_be_visible()
        expect(page.get_by_test_id(f"loan-due-{loan_t1['id']}")).to_have_text("到期 2026-12-17")

        _go_tab(page, "queue")
        expect(page.get_by_test_id(f"queue-row-{h_t1['id']}")).to_have_count(0)
        expect(page.locator('[data-testid^="queue-row-"]')).to_have_count(2)
        expect(page.get_by_test_id(f"queue-row-{h_s1['id']}")).to_be_visible()
        expect(page.get_by_test_id(f"queue-position-{h_s1['id']}")).to_have_text("第 1 位")
        expect(page.get_by_test_id(f"queue-position-{h_v1['id']}")).to_have_text("第 2 位")
        assert errors == [], f"页面出现未捕获 JS 错误：{errors}"
    finally:
        page.close()


def test_ui_expired_hold_status_and_next_ready(browser, make_server):
    srv = make_server(config=UI_CFG, today=TODAY)
    api = Api(srv)
    d = _seed_common(api)
    b4 = d["b4"]

    # S2 借 B4；S1、V1 排队。12-14 归还 → S1 ready，截止 12-16
    loan = api.json(api.borrow(d["s2"]["id"], b4["id"]), 201)
    h_s1 = api.json(api.hold(d["s1"]["id"], b4["id"]), 201)
    h_v1 = api.json(api.hold(d["v1"]["id"], b4["id"]), 201)
    api.json(api.return_loan(loan["id"]), 200)
    assert api.holds(d["s1"]["id"])[0]["status"] == "ready"
    assert api.holds(d["s1"]["id"])[0]["pickup_deadline"] == pickup_deadline(UI_CFG, TODAY) == "2026-12-16"

    # 12-17（> 截止日）：S1 过期、V1 顺位 ready；V1 截止 = 12-17 + 2 = 12-19（周六）→ 12-21（周一）
    srv.restart(today="2026-12-17")
    page, errors = _open_page(browser, srv)
    try:
        _select_member(page, d["s1"]["id"])
        _go_tab(page, "my")
        expect(page.get_by_test_id(f"hold-status-{h_s1['id']}")).to_have_text("已过期")
        expect(page.get_by_test_id(f"fulfill-hold-button-{h_s1['id']}")).to_have_count(0)
        expect(page.get_by_test_id(f"cancel-hold-button-{h_s1['id']}")).to_have_count(0)

        _select_member(page, d["v1"]["id"])
        expect(page.get_by_test_id(f"hold-status-{h_v1['id']}")).to_have_text("待取书")
        expect(page.get_by_test_id(f"hold-pickup-deadline-{h_v1['id']}")).to_have_text("取书截止 2026-12-21")
        expect(page.get_by_test_id(f"fulfill-hold-button-{h_v1['id']}")).to_be_visible()

        _go_tab(page, "queue")
        expect(page.get_by_test_id(f"queue-row-{h_s1['id']}")).to_have_count(0)
        expect(page.get_by_test_id(f"queue-ready-{h_v1['id']}")).to_be_visible()
        expect(page.get_by_test_id(f"queue-ready-deadline-{h_v1['id']}")).to_have_text("取书截止 2026-12-21")
        screenshot(page, "ui-10-expired-promoted")
        assert errors == [], f"页面出现未捕获 JS 错误：{errors}"
    finally:
        page.close()


def test_ui_cancel_hold_refreshes_queue(browser, make_server):
    srv = make_server(config=UI_CFG, today=TODAY)
    api = Api(srv)
    d = _seed_common(api)
    b5 = d["b5"]

    h_s1 = api.json(api.hold(d["s1"]["id"], b5["id"]), 201)
    h_v1 = api.json(api.hold(d["v1"]["id"], b5["id"]), 201)
    h_t1 = api.json(api.hold(d["t1"]["id"], b5["id"]), 201)

    page, errors = _open_page(browser, srv)
    try:
        _select_member(page, d["s1"]["id"])
        _go_tab(page, "my")
        expect(page.get_by_test_id(f"hold-position-{h_s1['id']}")).to_have_text("第 2 位")
        expect(page.get_by_test_id(f"hold-status-{h_s1['id']}")).to_have_text("排队中")
        page.get_by_test_id(f"cancel-hold-button-{h_s1['id']}").click()
        expect(page.get_by_test_id(f"hold-status-{h_s1['id']}")).to_have_text("已取消")
        expect(page.get_by_test_id(f"cancel-hold-button-{h_s1['id']}")).to_have_count(0)
        expect(page.get_by_test_id(f"hold-position-{h_s1['id']}")).to_have_text("")

        _select_member(page, d["v1"]["id"])
        expect(page.get_by_test_id(f"hold-position-{h_v1['id']}")).to_have_text("第 2 位")
        _go_tab(page, "queue")
        rows = page.locator('[data-testid^="queue-row-"]')
        expect(rows).to_have_count(2)
        expect(rows.nth(0)).to_have_attribute("data-testid", f"queue-row-{h_t1['id']}")
        expect(rows.nth(1)).to_have_attribute("data-testid", f"queue-row-{h_v1['id']}")
        assert errors == [], f"页面出现未捕获 JS 错误：{errors}"
    finally:
        page.close()
