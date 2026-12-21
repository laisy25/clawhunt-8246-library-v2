"""随机场景的独立参考模型（model-based oracle）。

只按 task/TASK.md 的规则推演，不 import 候选应用代码；测试用固定种子生成随机操作序列，
每一步把候选实现的 HTTP 响应/最终状态与模型对照。
"""
from __future__ import annotations

from datetime import date

from oracle import (
    TIER_RANK,
    d,
    due_on_borrow,
    due_on_renew,
    fine_cents,
    is_blocked,
    iso,
    pickup_deadline,
)


class Model:
    def __init__(self, cfg: dict, today: str):
        self.cfg = cfg
        self.today = today
        self.members: dict[str, dict] = {}
        self.books: dict[str, dict] = {}
        self.loans: dict[str, dict] = {}
        self.holds: dict[str, dict] = {}
        self.fines: list[dict] = []
        self.member_by_id: dict[int, str] = {}
        self.book_by_id: dict[int, str] = {}

    # ------------------------------ 造册 ------------------------------ #
    def add_member(self, key: str, tier: str, api_id: int) -> None:
        self.members[key] = {"id": api_id, "tier": tier}
        self.member_by_id[api_id] = key

    def add_book(self, key: str, total: int, api_id: int) -> None:
        self.books[key] = {"id": api_id, "total": total, "loaned": 0, "reserved": 0}
        self.book_by_id[api_id] = key

    # ------------------------------ 查询辅助 ------------------------------ #
    def avail(self, bk: str) -> int:
        b = self.books[bk]
        return b["total"] - b["loaned"] - b["reserved"]

    def active_loans(self, mk: str) -> list[str]:
        return [k for k, l in self.loans.items() if l["member"] == mk and l["returned_on"] is None]

    def active_loan_for(self, mk: str, bk: str) -> str | None:
        for k in self.active_loans(mk):
            if self.loans[k]["book"] == bk:
                return k
        return None

    def active_hold_for(self, mk: str, bk: str) -> str | None:
        for k, h in self.holds.items():
            if h["member"] == mk and h["book"] == bk and h["status"] in ("waiting", "ready"):
                return k
        return None

    def waiting_order(self, bk: str) -> list[str]:
        keys = [k for k, h in self.holds.items() if h["book"] == bk and h["status"] == "waiting"]
        return sorted(keys, key=lambda k: (TIER_RANK[self.members[self.holds[k]["member"]]["tier"]], self.holds[k]["id"]))

    def position(self, hk: str) -> int | None:
        h = self.holds[hk]
        if h["status"] != "waiting":
            return None
        return self.waiting_order(h["book"]).index(hk) + 1

    def outstanding(self, mk: str) -> int:
        return sum(f["amount"] for f in self.fines if f["member"] == mk and f["paid_on"] is None)

    def blocked(self, mk: str) -> bool:
        return is_blocked(self.outstanding(mk), self.cfg)

    def limit(self, mk: str) -> int:
        return int(self.cfg["tier_limits"][self.members[mk]["tier"]])

    def renew_reason(self, lk: str) -> str | None:
        loan = self.loans[lk]
        if loan["returned_on"] is not None:
            return "LOAN_RETURNED"
        if loan["due_on"] < self.today:
            return "OVERDUE"
        if any(h["book"] == loan["book"] and h["status"] == "waiting" for h in self.holds.values()):
            return "HOLD_QUEUED"
        if loan["renew_count"] >= int(self.cfg["max_renewals"]):
            return "MAX_RENEWALS"
        return None

    def accrued_fine(self, lk: str) -> int:
        loan = self.loans[lk]
        if loan["returned_on"] is not None:
            return loan["fine"]
        return fine_cents(self.cfg, loan["due_on"], self.today)

    # ------------------------------ 分配 / 过期 ------------------------------ #
    def _assign(self, bk: str, ready_on: str) -> None:
        waiting = self.waiting_order(bk)
        if not waiting:
            return
        hk = waiting[0]
        h = self.holds[hk]
        h["status"] = "ready"
        h["ready_on"] = ready_on
        h["pickup_deadline"] = pickup_deadline(self.cfg, ready_on)
        self.books[bk]["reserved"] += 1

    def expire(self) -> None:
        while True:
            expired = sorted(
                [k for k, h in self.holds.items() if h["status"] == "ready" and h["pickup_deadline"] < self.today],
                key=lambda k: self.holds[k]["id"],
            )
            if not expired:
                return
            for hk in expired:
                h = self.holds[hk]
                h["status"] = "expired"
                h["expired_on"] = self.today
                self.books[h["book"]]["reserved"] -= 1
                self._assign(h["book"], self.today)

    # ------------------------------ 操作：期望结果 ------------------------------ #
    def borrow_expect(self, mk: str, bk: str) -> dict:
        if self.active_loan_for(mk, bk) is not None:
            return {"ok": False, "code": "ALREADY_BORROWED"}
        if self.active_hold_for(mk, bk) is not None:
            return {"ok": False, "code": "ACTIVE_HOLD_EXISTS"}
        if self.blocked(mk):
            return {"ok": False, "code": "FINES_BLOCKED"}
        if len(self.active_loans(mk)) >= self.limit(mk):
            return {"ok": False, "code": "BORROW_LIMIT_REACHED"}
        if self.avail(bk) <= 0:
            return {"ok": False, "code": "NO_AVAILABLE_COPY"}
        return {"ok": True, "due_on": due_on_borrow(self.cfg, self.today)}

    def borrow_apply(self, mk: str, bk: str, body: dict) -> None:
        lk = f"L{body['id']}"
        self.loans[lk] = {
            "id": body["id"],
            "member": mk,
            "book": bk,
            "borrowed_on": self.today,
            "due_on": due_on_borrow(self.cfg, self.today),
            "returned_on": None,
            "renew_count": 0,
            "fine": 0,
        }
        self.books[bk]["loaned"] += 1

    def return_expect(self, lk: str) -> dict:
        loan = self.loans[lk]
        if loan["returned_on"] is not None:
            return {"ok": False, "code": "LOAN_NOT_ACTIVE"}
        amount = fine_cents(self.cfg, loan["due_on"], self.today)
        return {"ok": True, "due_on": loan["due_on"], "fine_cents": amount}

    def return_apply(self, lk: str, body: dict) -> None:
        loan = self.loans[lk]
        amount = body["fine_cents"]
        loan["returned_on"] = self.today
        loan["fine"] = amount
        if amount > 0:
            self.fines.append({"loan": lk, "member": loan["member"], "amount": amount, "assessed_on": self.today, "paid_on": None})
        self.books[loan["book"]]["loaned"] -= 1
        self._assign(loan["book"], self.today)

    def renew_expect(self, lk: str) -> dict:
        loan = self.loans[lk]
        if loan["returned_on"] is not None:
            return {"ok": False, "code": "LOAN_NOT_ACTIVE"}
        reason = self.renew_reason(lk)
        if reason is not None:
            return {"ok": False, "code": "RENEW_BLOCKED", "reason": reason}
        return {"ok": True, "due_on": due_on_renew(self.cfg, loan["due_on"])}

    def renew_apply(self, lk: str, body: dict) -> None:
        self.loans[lk]["due_on"] = due_on_renew(self.cfg, self.loans[lk]["due_on"])
        self.loans[lk]["renew_count"] += 1

    def hold_expect(self, mk: str, bk: str) -> dict:
        if self.active_loan_for(mk, bk) is not None:
            return {"ok": False, "code": "ALREADY_BORROWED"}
        if self.active_hold_for(mk, bk) is not None:
            return {"ok": False, "code": "ACTIVE_HOLD_EXISTS"}
        if self.avail(bk) > 0:
            return {"ok": False, "code": "HOLD_NOT_ALLOWED_AVAILABLE"}
        if self.blocked(mk):
            return {"ok": False, "code": "FINES_BLOCKED"}
        return {"ok": True}

    def hold_apply(self, mk: str, bk: str, body: dict) -> None:
        hk = f"H{body['id']}"
        self.holds[hk] = {
            "id": body["id"],
            "member": mk,
            "book": bk,
            "status": "waiting",
            "created_on": self.today,
            "ready_on": None,
            "pickup_deadline": None,
            "fulfilled_on": None,
            "cancelled_on": None,
            "expired_on": None,
        }

    def cancel_expect(self, hk: str) -> dict:
        if self.holds[hk]["status"] not in ("waiting", "ready"):
            return {"ok": False, "code": "HOLD_NOT_ACTIVE"}
        return {"ok": True}

    def cancel_apply(self, hk: str, _body: dict) -> None:
        h = self.holds[hk]
        was_ready = h["status"] == "ready"
        h["status"] = "cancelled"
        h["cancelled_on"] = self.today
        if was_ready:
            self.books[h["book"]]["reserved"] -= 1
            self._assign(h["book"], self.today)

    def fulfill_expect(self, hk: str) -> dict:
        h = self.holds[hk]
        if h["status"] != "ready":
            return {"ok": False, "code": "HOLD_NOT_READY"}
        mk, bk = h["member"], h["book"]
        if self.blocked(mk):
            return {"ok": False, "code": "FINES_BLOCKED"}
        if len(self.active_loans(mk)) >= self.limit(mk):
            return {"ok": False, "code": "BORROW_LIMIT_REACHED"}
        if self.active_loan_for(mk, bk) is not None:
            return {"ok": False, "code": "ALREADY_BORROWED"}
        return {"ok": True, "due_on": due_on_borrow(self.cfg, self.today)}

    def fulfill_apply(self, hk: str, body: dict) -> None:
        h = self.holds[hk]
        mk, bk = h["member"], h["book"]
        lk = f"L{body['id']}"
        self.loans[lk] = {
            "id": body["id"],
            "member": mk,
            "book": bk,
            "borrowed_on": self.today,
            "due_on": due_on_borrow(self.cfg, self.today),
            "returned_on": None,
            "renew_count": 0,
            "fine": 0,
        }
        h["status"] = "fulfilled"
        h["fulfilled_on"] = self.today
        self.books[bk]["reserved"] -= 1
        self.books[bk]["loaned"] += 1

    def pay_expect(self, mk: str) -> dict:
        amount = self.outstanding(mk)
        if amount <= 0:
            return {"ok": False, "code": "NO_OUTSTANDING_FINES"}
        return {"ok": True, "paid_cents": amount}

    def pay_apply(self, mk: str, _body: dict) -> None:
        for f in self.fines:
            if f["member"] == mk and f["paid_on"] is None:
                f["paid_on"] = self.today

    # ------------------------------ 与候选实现对账 ------------------------------ #
    def assert_books(self, api) -> None:
        items = api.books()
        assert len(items) == len(self.books), f"书目数量不符：模型 {len(self.books)}，实际 {len(items)}"
        assert [b["id"] for b in items] == sorted(b["id"] for b in items)
        for bk, b in self.books.items():
            got = next((x for x in items if x["id"] == b["id"]), None)
            assert got is not None, f"书目 {bk} 缺失"
            assert got["total_copies"] == b["total"], f"书目 {bk} total_copies：期望 {b['total']}，实际 {got['total_copies']}"
            assert got["available_copies"] == self.avail(bk), (
                f"书目 {bk} available_copies：期望 {self.avail(bk)}，实际 {got['available_copies']}（loaned={b['loaned']}, reserved={b['reserved']}）"
            )
            assert got["reserved_copies"] == b["reserved"], f"书目 {bk} reserved_copies：期望 {b['reserved']}，实际 {got['reserved_copies']}"
            waiting = len(self.waiting_order(bk))
            assert got["waiting_holds"] == waiting, f"书目 {bk} waiting_holds：期望 {waiting}，实际 {got['waiting_holds']}"

    def assert_queue(self, api) -> None:
        groups = api.queue()
        expected_books = []
        for bk in sorted(self.books, key=lambda k: self.books[k]["id"]):
            waiting = self.waiting_order(bk)
            ready = sorted(
                [k for k, h in self.holds.items() if h["book"] == bk and h["status"] == "ready"],
                key=lambda k: (self.holds[k]["pickup_deadline"], self.holds[k]["id"]),
            )
            if waiting or ready:
                expected_books.append((bk, waiting, ready))
        assert [g["book_id"] for g in groups] == [self.books[bk]["id"] for bk, _, _ in expected_books], (
            f"队列题名集合/顺序不符：期望 {[self.books[bk]['id'] for bk, _, _ in expected_books]}，实际 {[g['book_id'] for g in groups]}"
        )
        for group, (bk, waiting, ready) in zip(groups, expected_books):
            assert [h["id"] for h in group["waiting"]] == [self.holds[k]["id"] for k in waiting], f"题名 {bk} waiting 顺序不符"
            assert [h["position"] for h in group["waiting"]] == list(range(1, len(waiting) + 1))
            assert [h["id"] for h in group["ready"]] == [self.holds[k]["id"] for k in ready], f"题名 {bk} ready 顺序不符"
            for h in group["ready"]:
                hk = f"H{h['id']}"
                assert h["pickup_deadline"] == self.holds[hk]["pickup_deadline"]

    def assert_member(self, api, mk: str) -> None:
        mid = self.members[mk]["id"]
        holds = api.holds(mid)
        exp_holds = [h for h in self.holds.values() if h["member"] == mk]
        assert [h["id"] for h in holds] == sorted(h["id"] for h in exp_holds), f"读者 {mk} 预约集合不符"
        for h in holds:
            hk = f"H{h['id']}"
            e = self.holds[hk]
            assert h["status"] == e["status"], f"预约 {hk} status：期望 {e['status']}，实际 {h['status']}"
            assert h["position"] == self.position(hk), f"预约 {hk} position：期望 {self.position(hk)}，实际 {h['position']}"
            assert h["ready_on"] == e["ready_on"], f"预约 {hk} ready_on：期望 {e['ready_on']}，实际 {h['ready_on']}"
            assert h["pickup_deadline"] == e["pickup_deadline"], f"预约 {hk} pickup_deadline：期望 {e['pickup_deadline']}，实际 {h['pickup_deadline']}"
            assert h["fulfilled_on"] == e["fulfilled_on"], f"预约 {hk} fulfilled_on 不符"
            assert h["cancelled_on"] == e["cancelled_on"], f"预约 {hk} cancelled_on 不符"
            assert h["expired_on"] == e["expired_on"], f"预约 {hk} expired_on：期望 {e['expired_on']}，实际 {h['expired_on']}"

        loans = api.loans(mid, "all")
        exp_loans = [l for l in self.loans.values() if l["member"] == mk]
        assert [l["id"] for l in loans] == sorted(l["id"] for l in exp_loans), f"读者 {mk} 借阅集合不符"
        for l in loans:
            lk = f"L{l['id']}"
            e = self.loans[lk]
            assert l["due_on"] == e["due_on"], f"借阅 {lk} due_on：期望 {e['due_on']}，实际 {l['due_on']}"
            assert l["returned_on"] == e["returned_on"], f"借阅 {lk} returned_on：期望 {e['returned_on']}，实际 {l['returned_on']}"
            assert l["renew_count"] == e["renew_count"], f"借阅 {lk} renew_count：期望 {e['renew_count']}，实际 {l['renew_count']}"
            assert l["status"] == ("active" if e["returned_on"] is None else "returned")
            assert l["fine_cents"] == (e["fine"] if e["returned_on"] is not None else 0), f"借阅 {lk} fine_cents 不符"
            assert l["accrued_fine_cents"] == self.accrued_fine(lk), f"借阅 {lk} accrued_fine_cents：期望 {self.accrued_fine(lk)}，实际 {l['accrued_fine_cents']}"
            reason = self.renew_reason(lk)
            assert l["renewable"] == (reason is None), f"借阅 {lk} renewable：期望 {reason is None}，实际 {l['renewable']}"
            assert l["renew_block_reason"] == reason, f"借阅 {lk} renew_block_reason：期望 {reason}，实际 {l['renew_block_reason']}"

        fines = api.fines(mid)
        assert fines["outstanding_cents"] == self.outstanding(mk), (
            f"读者 {mk} 未缴罚款：期望 {self.outstanding(mk)}，实际 {fines['outstanding_cents']}"
        )
        assert fines["blocked"] == self.blocked(mk)
        exp_items = sorted([f for f in self.fines if f["member"] == mk], key=lambda f: f["assessed_on"])
        got_items = fines["items"]
        assert sum(i["amount_cents"] for i in got_items) == sum(f["amount"] for f in exp_items)
        assert sum(i["amount_cents"] for i in got_items if i["paid_on"] is None) == self.outstanding(mk)
        for i in got_items:
            assert i["paid_on"] is None or i["paid_on"] == self.today or i["paid_on"] <= self.today

    def assert_all(self, api) -> None:
        self.assert_books(api)
        self.assert_queue(api)
        for mk in self.members:
            self.assert_member(api, mk)
