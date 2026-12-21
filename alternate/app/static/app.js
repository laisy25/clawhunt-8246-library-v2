/* alternate 前端实现：模板字符串整块渲染 + 事件委托（与参考解的 DOM API + 闭包写法不同，DOM 契约一致） */
(function () {
  "use strict";

  const TIER = { student: "学生", teacher: "教师", visitor: "访客" };
  const HOLD_LABEL = { waiting: "排队中", ready: "待取书", fulfilled: "已取书", cancelled: "已取消", expired: "已过期" };
  const RENEW_LABEL = {
    OVERDUE: "已逾期，不可续借",
    HOLD_QUEUED: "有读者排队，不可续借",
    MAX_RENEWALS: "已达续借上限",
    LOAN_RETURNED: "已归还",
  };

  const S = {
    today: "",
    members: [],
    memberId: null,
    books: [],
    loans: [],
    holds: [],
    fines: { outstanding_cents: 0, blocked: false, items: [] },
    queue: [],
    tab: "catalog",
    q: "",
  };

  function esc(value) {
    return String(value === null || value === undefined ? "" : value)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }
  const yuan = (cents) => "¥" + ((Number(cents) || 0) / 100).toFixed(2);
  const byId = (arr, id) => arr.find((x) => x.id === Number(id));

  async function api(path, options) {
    const res = await fetch(path, { headers: { "Content-Type": "application/json" }, ...(options || {}) });
    let data = null;
    try { data = await res.json(); } catch (_e) { data = null; }
    if (!res.ok) {
      const err = new Error((data && data.message) || ("HTTP " + res.status));
      err.code = data && data.code;
      throw err;
    }
    return data;
  }

  let timer = null;
  function toast(msg, kind) {
    const el = document.getElementById("toast");
    el.textContent = msg || "";
    el.className = "toast " + (kind || "success");
    if (timer) clearTimeout(timer);
    timer = setTimeout(() => { el.className = "toast hidden"; }, 3500);
  }

  // ------------------------------ 数据 ------------------------------ //
  async function loadHealth() {
    const d = await api("/api/health");
    S.today = d.today;
    document.getElementById("today-label").textContent = "今日 " + d.today;
    const badge = document.getElementById("open-status");
    badge.textContent = d.is_open_day ? "今日开馆" : "今日闭馆";
    badge.className = "badge" + (d.is_open_day ? "" : " closed");
  }

  async function loadMembers() {
    const d = await api("/api/members");
    S.members = d.items || [];
    const sel = document.getElementById("member-select");
    sel.innerHTML = S.members
      .map((m) => `<option value="${m.id}">${esc(m.name)}（${TIER[m.tier] || m.tier}）</option>`)
      .join("");
    const saved = Number(localStorage.getItem("lib_member_id"));
    const init = S.members.find((m) => m.id === saved) || S.members[0];
    S.memberId = init ? init.id : null;
    if (init) sel.value = String(init.id);
  }

  async function loadMember() {
    if (S.memberId === null) {
      S.loans = []; S.holds = []; S.fines = { outstanding_cents: 0, blocked: false, items: [] };
    } else {
      const id = S.memberId;
      const [loans, holds, fines] = await Promise.all([
        api(`/api/members/${id}/loans?status=all`),
        api(`/api/members/${id}/holds`),
        api(`/api/members/${id}/fines`),
      ]);
      S.loans = loans.items || [];
      S.holds = holds.items || [];
      S.fines = fines;
    }
    paintLoans();
    paintHolds();
    paintFines();
  }

  async function loadBooks() {
    const q = S.q.trim();
    const d = await api("/api/books" + (q ? "?q=" + encodeURIComponent(q) : ""));
    S.books = d.items || [];
    paintCatalog();
  }

  async function loadQueue() {
    const d = await api("/api/holds/queue");
    S.queue = d.items || [];
    paintQueue();
  }

  async function refresh() {
    await loadMember();
    await Promise.all([loadBooks(), loadQueue()]);
  }

  // ------------------------------ 渲染：馆藏 ------------------------------ //
  function holdInfo(book) {
    if (S.memberId === null) return [false, "请先选择读者"];
    if (S.loans.some((l) => l.status === "active" && l.book_id === book.id)) return [false, "已借阅该书"];
    if (S.holds.some((h) => (h.status === "waiting" || h.status === "ready") && h.book_id === book.id)) return [false, "已有有效预约"];
    if (book.available_copies > 0) return [false, "可借副本在架，无需预约"];
    if (S.fines && S.fines.blocked) return [false, "未缴罚款达到上限"];
    return [true, ""];
  }

  function paintCatalog() {
    const box = document.getElementById("catalog-list");
    if (!S.books.length) {
      box.innerHTML = '<div class="empty" data-testid="catalog-empty">没有找到匹配的书目</div>';
      return;
    }
    box.innerHTML = S.books.map((b) => {
      const [canHold, holdReason] = holdInfo(b);
      const canBorrow = b.available_copies > 0;
      return `
        <article class="book-card" data-testid="book-card-${b.id}">
          <h3 data-testid="book-title-${b.id}">${esc(b.title)}</h3>
          <div class="book-author">作者：${esc(b.author)}</div>
          <div class="book-meta">
            <span class="pill" data-testid="book-category-${b.id}">${esc(b.category)}</span>
            <span class="pill ${canBorrow ? "available" : "unavailable"}" data-testid="book-available-${b.id}">可借 ${b.available_copies} / ${b.total_copies}</span>
            <span class="pill" data-testid="book-reserved-${b.id}">待取 ${b.reserved_copies}</span>
            <span class="pill" data-testid="book-waiting-${b.id}">排队 ${b.waiting_holds} 人</span>
          </div>
          <div class="card-actions">
            <button class="btn" data-testid="borrow-button-${b.id}" ${canBorrow ? "" : "disabled"}>借阅</button>
            <button class="btn ghost" data-testid="hold-button-${b.id}" ${canHold ? "" : "disabled"}>预约</button>
            <span class="hint" data-testid="borrow-reason-${b.id}">${canBorrow ? "" : "暂无可借副本"}</span>
            <span class="hint" data-testid="hold-reason-${b.id}">${esc(holdReason)}</span>
          </div>
        </article>`;
    }).join("");
  }

  // ------------------------------ 渲染：我的借阅 ------------------------------ //
  function loanStatus(l) {
    if (l.returned_on) return "已归还";
    return S.today && l.due_on < S.today ? "已逾期" : "借阅中";
  }
  function fineLabel(l) {
    if (l.returned_on) return l.fine_cents > 0 ? "罚款 " + yuan(l.fine_cents) : "无罚款";
    return l.accrued_fine_cents > 0 ? "预计罚款 " + yuan(l.accrued_fine_cents) : "无罚款";
  }

  function paintLoans() {
    const box = document.getElementById("my-loans");
    if (!S.loans.length) {
      box.innerHTML = '<div class="empty" data-testid="my-loans-empty">暂无借阅记录</div>';
      return;
    }
    const ordered = [...S.loans].sort((a, b) => {
      const aa = a.status === "active" ? 0 : 1;
      const bb = b.status === "active" ? 0 : 1;
      return aa !== bb ? aa - bb : (aa === 0 ? a.id - b.id : b.id - a.id);
    });
    box.innerHTML = ordered.map((l) => {
      const status = loanStatus(l);
      const active = !l.returned_on;
      const reason = l.renewable ? "可续借" : (RENEW_LABEL[l.renew_block_reason] || "不可续借");
      const actions = active ? `
        <button class="btn ghost small" data-testid="renew-button-${l.id}" ${l.renewable ? "" : "disabled"}>续借</button>
        <span class="hint ${l.renewable ? "" : "warn"}" data-testid="renew-reason-${l.id}">${esc(reason)}</span>
        <button class="btn ghost small" data-testid="return-button-${l.id}">归还</button>` : "";
      return `
        <div class="loan-row" data-testid="loan-row-${l.id}">
          <div class="loan-main">
            <div class="loan-title" data-testid="loan-book-title-${l.id}">${esc(l.book_title)}</div>
            <div class="loan-meta">
              <span>借出 ${esc(l.borrowed_on)}</span>
              <span data-testid="loan-due-${l.id}">到期 ${esc(l.due_on)}</span>
              <span class="${status === "已逾期" ? "overdue" : ""}" data-testid="loan-status-${l.id}">${status}</span>
              <span data-testid="loan-fine-${l.id}">${fineLabel(l)}</span>
              <span class="hint">已续借 ${l.renew_count} 次</span>
            </div>
          </div>
          <div class="loan-actions">${actions}</div>
        </div>`;
    }).join("");
  }

  function paintHolds() {
    const box = document.getElementById("my-holds");
    if (!S.holds.length) {
      box.innerHTML = '<div class="empty" data-testid="my-holds-empty">暂无预约</div>';
      return;
    }
    const rank = { ready: 0, waiting: 1 };
    const ordered = [...S.holds].sort((a, b) => {
      const ra = rank[a.status] === undefined ? 9 : rank[a.status];
      const rb = rank[b.status] === undefined ? 9 : rank[b.status];
      return ra !== rb ? ra - rb : (ra === 9 ? b.id - a.id : a.id - b.id);
    });
    box.innerHTML = ordered.map((h) => {
      let actions = "";
      if (h.status === "waiting" || h.status === "ready") {
        actions += `<button class="btn ghost small" data-testid="cancel-hold-button-${h.id}">取消预约</button>`;
      }
      if (h.status === "ready") {
        actions += `<button class="btn small" data-testid="fulfill-hold-button-${h.id}">取书</button>`;
      }
      return `
        <div class="loan-row" data-testid="hold-row-${h.id}">
          <div class="loan-main">
            <div class="loan-title" data-testid="hold-book-title-${h.id}">${esc(h.book_title)}</div>
            <div class="loan-meta">
              <span data-testid="hold-status-${h.id}">${HOLD_LABEL[h.status] || esc(h.status)}</span>
              <span data-testid="hold-position-${h.id}">${h.status === "waiting" && h.position ? "第 " + h.position + " 位" : ""}</span>
              <span data-testid="hold-pickup-deadline-${h.id}">${h.status === "ready" && h.pickup_deadline ? "取书截止 " + h.pickup_deadline : ""}</span>
              <span class="hint">预约于 ${esc(h.created_on)}</span>
            </div>
          </div>
          <div class="loan-actions">${actions}</div>
        </div>`;
    }).join("");
  }

  function paintFines() {
    const box = document.getElementById("fines-panel");
    const f = S.fines || { outstanding_cents: 0, blocked: false, items: [] };
    const rows = (f.items || []).map((it) => `
      <div class="fine-row" data-testid="fine-row-${it.id}">
        <span>${esc(it.book_title)} · ${esc(it.assessed_on)} 核定</span>
        <span>${yuan(it.amount_cents)} · ${it.paid_on ? "已缴" : "未缴"}</span>
      </div>`).join("");
    box.innerHTML = `
      <div class="fines-row">
        <span class="fines-total" data-testid="fines-total">未缴罚款 ${yuan(f.outstanding_cents)}</span>
        <button class="btn small" data-testid="pay-fines-button" ${f.outstanding_cents > 0 ? "" : "disabled"}>缴清罚款</button>
        <span class="hint warn" data-testid="fines-blocked-tip">${f.blocked ? "未缴罚款已达上限，暂不能借阅、预约或取书" : ""}</span>
      </div>
      ${rows || '<div class="empty" data-testid="fines-empty">暂无罚款记录</div>'}`;
  }

  function paintQueue() {
    const box = document.getElementById("queue-list");
    if (!S.queue.length) {
      box.innerHTML = '<div class="empty" data-testid="queue-empty">暂无预约</div>';
      return;
    }
    box.innerHTML = S.queue.map((g) => {
      const waiting = (g.waiting || []).map((h) => `
        <div class="queue-row" data-testid="queue-row-${h.id}">
          <span class="queue-pos" data-testid="queue-position-${h.id}">第 ${h.position} 位</span>
          <span data-testid="queue-member-${h.id}">${esc(h.member_name)}（${TIER[h.tier] || h.tier}）</span>
          <span class="hint">预约于 ${esc(h.created_on)}</span>
        </div>`).join("");
      const ready = (g.ready || []).map((h) => `
        <div class="queue-row ready" data-testid="queue-ready-${h.id}">
          <span data-testid="queue-ready-member-${h.id}">${esc(h.member_name)}（${TIER[h.tier] || h.tier}）</span>
          <span data-testid="queue-ready-deadline-${h.id}">取书截止 ${esc(h.pickup_deadline)}</span>
        </div>`).join("");
      return `
        <div class="queue-book" data-testid="queue-book-${g.book_id}">
          <div class="queue-head">
            <strong data-testid="queue-book-title-${g.book_id}">${esc(g.title)}</strong>
            <span class="hint">排队 ${(g.waiting || []).length} 人 · 待取 ${(g.ready || []).length} 人</span>
          </div>
          <div class="queue-rows">${waiting}${ready}</div>
        </div>`;
    }).join("");
  }

  // ------------------------------ 动作 ------------------------------ //
  async function act(fn, okMsg) {
    try {
      await fn();
      await refresh();
      if (okMsg) toast(okMsg, "success");
    } catch (err) {
      toast(err.message, "error");
    }
  }

  const actions = {
    async borrow(id) {
      const book = byId(S.books, id);
      await act(() => api("/api/loans", { method: "POST", body: JSON.stringify({ member_id: S.memberId, book_id: id }) }),
        book ? `已借出《${book.title}》` : "借阅成功");
    },
    async hold(id) {
      const book = byId(S.books, id);
      await act(() => api("/api/holds", { method: "POST", body: JSON.stringify({ member_id: S.memberId, book_id: id }) }),
        book ? `已预约《${book.title}》` : "预约成功");
    },
    async returnLoan(id) {
      const loan = byId(S.loans, id);
      await act(() => api(`/api/loans/${id}/return`, { method: "POST" }),
        loan ? `已归还《${loan.book_title}》` : "归还成功");
    },
    async renew(id) {
      const loan = byId(S.loans, id);
      await act(() => api(`/api/loans/${id}/renew`, { method: "POST" }),
        loan ? `已续借《${loan.book_title}》` : "续借成功");
    },
    async cancelHold(id) {
      const hold = byId(S.holds, id);
      await act(() => api(`/api/holds/${id}/cancel`, { method: "POST" }),
        hold ? `已取消《${hold.book_title}》的预约` : "已取消预约");
    },
    async fulfillHold(id) {
      const hold = byId(S.holds, id);
      await act(() => api(`/api/holds/${id}/fulfill`, { method: "POST" }),
        hold ? `已取书《${hold.book_title}》` : "取书成功");
    },
    async payFines() {
      await act(() => api(`/api/members/${S.memberId}/fines/pay`, { method: "POST" }), "已缴清罚款");
    },
  };

  function switchTab(name) {
    S.tab = name;
    document.querySelectorAll(".tab").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
    ["catalog", "my", "queue"].forEach((t) => {
      const panel = document.getElementById("panel-" + t);
      if (panel) panel.classList.toggle("hidden", t !== name);
    });
    if (name === "my") refresh().catch((e) => toast(e.message, "error"));
    if (name === "queue") loadQueue().catch((e) => toast(e.message, "error"));
  }

  document.addEventListener("click", (event) => {
    const node = event.target.closest("[data-testid]");
    if (!node) return;
    const tid = node.getAttribute("data-testid") || "";
    if (node.disabled) return;
    let m;
    if ((m = /^borrow-button-(\d+)$/.exec(tid))) return actions.borrow(Number(m[1]));
    if ((m = /^hold-button-(\d+)$/.exec(tid))) return actions.hold(Number(m[1]));
    if ((m = /^return-button-(\d+)$/.exec(tid))) return actions.returnLoan(Number(m[1]));
    if ((m = /^renew-button-(\d+)$/.exec(tid))) return actions.renew(Number(m[1]));
    if ((m = /^cancel-hold-button-(\d+)$/.exec(tid))) return actions.cancelHold(Number(m[1]));
    if ((m = /^fulfill-hold-button-(\d+)$/.exec(tid))) return actions.fulfillHold(Number(m[1]));
    if (tid === "pay-fines-button") return actions.payFines();
    if (tid === "tab-catalog") return switchTab("catalog");
    if (tid === "tab-my") return switchTab("my");
    if (tid === "tab-queue") return switchTab("queue");
  });

  document.addEventListener("input", (event) => {
    if (event.target && event.target.getAttribute("data-testid") === "catalog-search") {
      S.q = event.target.value;
      loadBooks().catch((e) => toast(e.message, "error"));
    }
  });

  document.addEventListener("change", (event) => {
    if (event.target && event.target.getAttribute("data-testid") === "member-select") {
      S.memberId = Number(event.target.value);
      localStorage.setItem("lib_member_id", String(S.memberId));
      refresh().catch((e) => toast(e.message, "error"));
    }
  });

  async function boot() {
    try {
      await loadHealth();
      await loadMembers();
      await loadMember();
      await Promise.all([loadBooks(), loadQueue()]);
    } catch (err) {
      toast(err.message || "初始化失败", "error");
    }
  }

  document.addEventListener("DOMContentLoaded", boot);
})();
