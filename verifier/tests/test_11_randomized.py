"""11 · 随机化模型对账（固定种子）：随机配置 + 随机操作序列 + 独立 oracle 逐步对照。

覆盖：闭馆日/节假日随机、罚款政策随机、续借/预约/取书/取消/缴罚款/跨天过期交错。
"""
from __future__ import annotations

import random
from datetime import timedelta

import pytest

from model_oracle import Model
from oracle import d, iso
from verifier_harness import Api, base_config

MEMBER_DEFS = [
    ("m_teacher", "teacher"),
    ("m_s1", "student"),
    ("m_s2", "student"),
    ("m_s3", "student"),
    ("m_visitor", "visitor"),
]
BOOK_DEFS = [
    ("b_a", 2),
    ("b_b", 1),
    ("b_c", 1),
    ("b_d", 2),
    ("b_e", 0),
]


def _random_config(rng: random.Random) -> dict:
    start = d("2026-12-14")
    holidays = sorted({iso(start + timedelta(days=rng.randint(3, 25))) for _ in range(3)})
    return base_config(
        loan_days=rng.choice([3, 4, 5, 6]),
        renew_days=rng.choice([2, 3, 4, 5]),
        max_renewals=rng.choice([1, 2]),
        grace_days=rng.choice([0, 1, 2]),
        fine_per_day_cents=rng.choice([30, 50, 70]),
        fine_cap_cents=rng.choice([200, 300, 500]),
        pickup_days=rng.choice([1, 2, 3]),
        hold_block_fine_cents=rng.choice([150, 200, 250, 300]),
        closed_weekdays=rng.choice([[5, 6], [5, 6], [6]]),
        holidays=holidays,
        tier_limits={"teacher": 8, "student": rng.choice([2, 3]), "visitor": 2},
    )


def _scenario(seed: int, make_server) -> None:
    rng = random.Random(seed)
    cfg = _random_config(rng)
    today = "2026-12-14"
    srv = make_server(config=cfg, today=today)
    api = Api(srv)
    model = Model(cfg, today)

    member_keys = [k for k, _ in MEMBER_DEFS]
    book_keys = [k for k, _ in BOOK_DEFS]
    for i, (key, tier) in enumerate(MEMBER_DEFS):
        m = api.member(f"R{seed}-M{i}", f"随机读者{i}", tier)
        model.add_member(key, tier, m["id"])
    for i, (key, copies) in enumerate(BOOK_DEFS):
        b = api.book(f"978-8-{seed % 100000:05d}-{i:04d}-1", f"随机书{i}", "作者", "文学", copies=copies)
        model.add_book(key, copies, b["id"])

    history: list[str] = []
    horizon = d("2027-01-18")

    def mid(mk: str) -> int:
        return model.members[mk]["id"]

    def bid(bk: str) -> int:
        return model.books[bk]["id"]

    for step in range(42):
        op = rng.choice(
            ["borrow", "borrow", "borrow", "hold", "hold", "return", "return",
             "renew", "renew", "cancel", "fulfill", "pay", "day", "day"]
        )

        if op == "day":
            new_day = d(model.today) + timedelta(days=rng.randint(1, 3))
            if new_day > horizon:
                op = "borrow"
            else:
                model.today = iso(new_day)
                srv.restart(today=model.today)
                model.expire()
                api.get("/api/holds/queue")  # 任意 GET 触发候选的惰性过期
                history.append(f"[{step}] day -> {model.today}")
                model.assert_books(api)
                continue

        if op == "borrow":
            mk, bk = rng.choice(member_keys), rng.choice(book_keys)
            exp = model.borrow_expect(mk, bk)
            resp = api.borrow(mid(mk), bid(bk))
            if exp["ok"]:
                body = api.json(resp, 201)
                assert body["borrowed_on"] == model.today, f"[{step}] borrow 借出日不符 {body}"
                assert body["due_on"] == exp["due_on"], f"[{step}] borrow 到期日：期望 {exp['due_on']}，实际 {body['due_on']}"
                assert body["status"] == "active" and body["renew_count"] == 0
                model.borrow_apply(mk, bk, body)
                history.append(f"[{step}] {mk} borrow {bk} -> due {body['due_on']}")
            else:
                api.error(resp, 409, exp["code"])
                history.append(f"[{step}] {mk} borrow {bk} -> 409 {exp['code']}")

        elif op == "hold":
            mk, bk = rng.choice(member_keys), rng.choice(book_keys)
            exp = model.hold_expect(mk, bk)
            resp = api.hold(mid(mk), bid(bk))
            if exp["ok"]:
                body = api.json(resp, 201)
                model.hold_apply(mk, bk, body)
                assert body["status"] == "waiting"
                assert body["created_on"] == model.today
                assert body["book_title"] == f"随机书{book_keys.index(bk)}"
                assert body["member_name"] == f"随机读者{member_keys.index(mk)}"
                assert body["position"] == model.position(f"H{body['id']}"), (
                    f"[{step}] hold position：期望 {model.position(f'H{body['id']}')}，实际 {body['position']}"
                )
                history.append(f"[{step}] {mk} hold {bk} -> pos {body['position']}")
            else:
                api.error(resp, 409, exp["code"])
                history.append(f"[{step}] {mk} hold {bk} -> 409 {exp['code']}")

        elif op == "return":
            active = [lk for lk in model.loans if model.loans[lk]["returned_on"] is None]
            if not active:
                continue
            lk = rng.choice(active)
            exp = model.return_expect(lk)
            resp = api.return_loan(model.loans[lk]["id"])
            if exp["ok"]:
                body = api.json(resp, 200)
                assert body["returned_on"] == model.today
                assert body["fine_cents"] == exp["fine_cents"], (
                    f"[{step}] {lk} 归还罚款：期望 {exp['fine_cents']}，实际 {body['fine_cents']}"
                )
                assert body["accrued_fine_cents"] == exp["fine_cents"]
                model.return_apply(lk, body)
                history.append(f"[{step}] return {lk} -> fine {body['fine_cents']}")
            else:
                api.error(resp, 409, exp["code"])

        elif op == "renew":
            active = [lk for lk in model.loans if model.loans[lk]["returned_on"] is None]
            if not active:
                continue
            lk = rng.choice(active)
            exp = model.renew_expect(lk)
            resp = api.renew(model.loans[lk]["id"])
            if exp["ok"]:
                body = api.json(resp, 200)
                assert body["due_on"] == exp["due_on"], f"[{step}] {lk} 续借到期日：期望 {exp['due_on']}，实际 {body['due_on']}"
                model.renew_apply(lk, body)
                assert body["renew_count"] == model.loans[lk]["renew_count"]
                history.append(f"[{step}] renew {lk} -> due {body['due_on']}")
            elif exp["code"] == "RENEW_BLOCKED":
                err = api.error(resp, 409, "RENEW_BLOCKED")
                assert err["details"]["reason"] == exp["reason"], (
                    f"[{step}] {lk} 续借原因：期望 {exp['reason']}，实际 {err.get('details')}"
                )
                history.append(f"[{step}] renew {lk} -> 409 {exp['reason']}")
            else:
                api.error(resp, 409, exp["code"])

        elif op == "cancel":
            cancelable = [hk for hk, h in model.holds.items() if h["status"] in ("waiting", "ready")]
            if not cancelable:
                continue
            hk = rng.choice(cancelable)
            exp = model.cancel_expect(hk)
            resp = api.cancel_hold(model.holds[hk]["id"])
            if exp["ok"]:
                body = api.json(resp, 200)
                assert body["status"] == "cancelled" and body["cancelled_on"] == model.today
                model.cancel_apply(hk, body)
                history.append(f"[{step}] cancel {hk}")
            else:
                api.error(resp, 409, exp["code"])

        elif op == "fulfill":
            ready = [hk for hk, h in model.holds.items() if h["status"] == "ready"]
            if not ready:
                continue
            hk = rng.choice(ready)
            exp = model.fulfill_expect(hk)
            resp = api.fulfill(model.holds[hk]["id"])
            if exp["ok"]:
                body = api.json(resp, 201)
                assert body["borrowed_on"] == model.today
                assert body["due_on"] == exp["due_on"], f"[{step}] {hk} 取书到期日：期望 {exp['due_on']}，实际 {body['due_on']}"
                model.fulfill_apply(hk, body)
                history.append(f"[{step}] fulfill {hk} -> {body['id']}")
            else:
                api.error(resp, 409, exp["code"])
                history.append(f"[{step}] fulfill {hk} -> 409 {exp['code']}")

        elif op == "pay":
            candidates = [mk for mk in member_keys if model.outstanding(mk) > 0]
            if not candidates:
                continue
            mk = rng.choice(candidates)
            exp = model.pay_expect(mk)
            body = api.json(api.pay(mid(mk)), 200)
            assert body["paid_cents"] == exp["paid_cents"], f"[{step}] pay：期望 {exp['paid_cents']}，实际 {body['paid_cents']}"
            assert body["outstanding_cents"] == 0 and body["paid_on"] == model.today
            model.pay_apply(mk, body)
            history.append(f"[{step}] pay {mk} -> {body['paid_cents']}")

        # 每一步都对账：馆藏汇总；每 4 步再对账队列与随机读者；最后全量
        model.assert_books(api)
        if step % 4 == 3:
            model.assert_queue(api)
            model.assert_member(api, rng.choice(member_keys))

    model.assert_all(api)


@pytest.mark.parametrize("seed", [20261221, 20261222])
def test_randomized_model_matches_independent_oracle(seed, make_server):
    _scenario(seed, make_server)
