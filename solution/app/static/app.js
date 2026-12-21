/* 青禾社区图书馆 · 前端（v2：预约 / 续借 / 罚款 / 队列 / 闭馆顺延展示） */
(function () {
  "use strict";

  const TIER_LABELS = { student: "学生", teacher: "教师", visitor: "访客" };
  const HOLD_STATUS_LABELS = {
    waiting: "排队中",
    ready: "待取书",
    fulfilled: "已取书",
    cancelled: "已取消",
    expired: "已过期",
  };
  const RENEW_REASON_LABELS = {
    OVERDUE: "已逾期，不可续借",
    HOLD_QUEUED: "有读者排队，不可续借",
    MAX_RENEWALS: "已达续借上限",
    LOAN_RETURNED: "已归还",
  };

  const state = {
    today: "",
    members: [],
    currentMemberId: null,
    books: [],
    loans: [],
    holds: [],
    fines: { outstanding_cents: 0, blocked: false, items: [] },
    queue: [],
    activeTab: "catalog",
    q: "",
  };

  // ------------------------------ 小工具 ------------------------------ //
  function h(tag, attrs, ...children) {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(attrs || {})) {
      if (value === null || value === undefined || value === false) continue;
      if (key === "class") node.className = value;
      else if (key === "dataset") Object.assign(node.dataset, value);
      else if (key.startsWith("on") && typeof value === "function") {
        node.addEventListener(key.slice(2).toLowerCase(), value);
      } else if (value === true) node.setAttribute(key, "");
      else node.setAttribute(key, String(value));
    }
    for (const child of children.flat()) {
      if (child === null || child === undefined || child === false) continue;
      node.append(child instanceof Node ? child : document.createTextNode(String(child)));
    }
    return node;
  }

  function fmtYuan(cents) {
    return "¥" + ((Number(cents) || 0) / 100).toFixed(2);
  }

  async function api(path, options) {
    const resp = await fetch(path, {
      headers: { "Content-Type": "application/json" },
      ...(options || {}),
    });
    let data = null;
    try {
      data = await resp.json();
    } catch (_err) {
      data = null;
    }
    if (!resp.ok) {
      const err = new Error((data && data.message) || `请求失败（HTTP ${resp.status}）`);
      err.code = data && data.code;
      err.status = resp.status;
      err.details = data && data.details;
      throw err;
    }
    return data;
  }

  let toastTimer = null;
  function toast(message, kind) {
    const node = document.getElementById("toast");
    node.textContent = message || "";
    node.className = "toast " + (kind || "success");
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(() => {
      node.className = "toast hidden";
    }, 3500);
  }

  // ------------------------------ 数据加载 ------------------------------ //
  async function loadHealth() {
    const data = await api("/api/health");
    state.today = data.today;
    document.getElementById("today-label").textContent = `今日 ${data.today}`;
    const openStatus = document.getElementById("open-status");
    openStatus.textContent = data.is_open_day ? "今日开馆" : "今日闭馆";
    openStatus.className = "badge" + (data.is_open_day ? "" : " closed");
  }

  async function loadMembers() {
    const data = await api("/api/members");
    state.members = data.items || [];
    const select = document.getElementById("member-select");
    select.innerHTML = "";
    for (const member of state.members) {
      select.append(
        h("option", { value: String(member.id) },
          `${member.name}（${TIER_LABELS[member.tier] || member.tier}）`)
      );
    }
    const saved = Number(localStorage.getItem("lib_member_id"));
    const initial = state.members.find((m) => m.id === saved) || state.members[0];
    state.currentMemberId = initial ? initial.id : null;
    if (initial) select.value = String(initial.id);
    select.addEventListener("change", async () => {
      state.currentMemberId = Number(select.value);
      localStorage.setItem("lib_member_id", String(state.currentMemberId));
      try {
        await refreshAll();
      } catch (err) {
        toast(err.message, "error");
      }
    });
  }

  async function loadMemberData() {
    if (state.currentMemberId === null) {
      state.loans = [];
      state.holds = [];
      state.fines = { outstanding_cents: 0, blocked: false, items: [] };
    } else {
      const id = state.currentMemberId;
      const [loans, holds, fines] = await Promise.all([
        api(`/api/members/${id}/loans?status=all`),
        api(`/api/members/${id}/holds`),
        api(`/api/members/${id}/fines`),
      ]);
      state.loans = loans.items || [];
      state.holds = holds.items || [];
      state.fines = fines;
    }
    renderLoans();
    renderHolds();
    renderFines();
  }

  async function loadBooks() {
    const params = new URLSearchParams();
    if (state.q.trim()) params.set("q", state.q.trim());
    const data = await api("/api/books" + (params.toString() ? `?${params}` : ""));
    state.books = data.items || [];
    renderCatalog();
  }

  async function loadQueue() {
    const data = await api("/api/holds/queue");
    state.queue = data.items || [];
    renderQueue();
  }

  async function refreshAll() {
    await loadMemberData();
    await Promise.all([loadBooks(), loadQueue()]);
  }

  // ------------------------------ 渲染：馆藏 ------------------------------ //
  function holdState(book) {
    const memberId = state.currentMemberId;
    const hasLoan = state.loans.some((l) => l.status === "active" && l.book_id === book.id);
    const hasHold = state.holds.some(
      (hd) => (hd.status === "waiting" || hd.status === "ready") && hd.book_id === book.id
    );
    const blocked = Boolean(state.fines && state.fines.blocked);
    if (memberId === null) return { enabled: false, reason: "请先选择读者" };
    if (hasLoan) return { enabled: false, reason: "已借阅该书" };
    if (hasHold) return { enabled: false, reason: "已有有效预约" };
    if (book.available_copies > 0) return { enabled: false, reason: "可借副本在架，无需预约" };
    if (blocked) return { enabled: false, reason: "未缴罚款达到上限" };
    return { enabled: true, reason: "" };
  }

  function renderCatalog() {
    const list = document.getElementById("catalog-list");
    list.innerHTML = "";
    if (!state.books.length) {
      list.append(h("div", { class: "empty", "data-testid": "catalog-empty" }, "没有找到匹配的书目"));
      return;
    }
    for (const book of state.books) {
      const hs = holdState(book);
      list.append(
        h("article", { class: "book-card", "data-testid": `book-card-${book.id}` },
          h("h3", { "data-testid": `book-title-${book.id}` }, book.title),
          h("div", { class: "book-author" }, `作者：${book.author}`),
          h("div", { class: "book-meta" },
            h("span", { class: "pill", "data-testid": `book-category-${book.id}` }, book.category),
            h("span", {
              class: "pill " + (book.available_copies > 0 ? "available" : "unavailable"),
              "data-testid": `book-available-${book.id}`,
            }, `可借 ${book.available_copies} / ${book.total_copies}`),
            h("span", { class: "pill", "data-testid": `book-reserved-${book.id}` }, `待取 ${book.reserved_copies}`),
            h("span", { class: "pill", "data-testid": `book-waiting-${book.id}` }, `排队 ${book.waiting_holds} 人`)
          ),
          h("div", { class: "card-actions" },
            h("button", {
              class: "btn",
              "data-testid": `borrow-button-${book.id}`,
              disabled: book.available_copies <= 0,
              onClick: () => onBorrow(book),
            }, "借阅"),
            h("button", {
              class: "btn ghost",
              "data-testid": `hold-button-${book.id}`,
              disabled: !hs.enabled,
              onClick: () => onHold(book),
            }, "预约"),
            h("span", { class: "hint", "data-testid": `borrow-reason-${book.id}` },
              book.available_copies > 0 ? "" : "暂无可借副本"),
            h("span", { class: "hint", "data-testid": `hold-reason-${book.id}` }, hs.reason)
          )
        )
      );
    }
  }

  // ------------------------------ 渲染：我的借阅 ------------------------------ //
  function loanStatusLabel(loan) {
    if (loan.returned_on) return "已归还";
    if (state.today && loan.due_on < state.today) return "已逾期";
    return "借阅中";
  }

  function loanFineLabel(loan) {
    if (loan.returned_on) {
      return loan.fine_cents > 0 ? `罚款 ${fmtYuan(loan.fine_cents)}` : "无罚款";
    }
    return loan.accrued_fine_cents > 0 ? `预计罚款 ${fmtYuan(loan.accrued_fine_cents)}` : "无罚款";
  }

  function renderLoans() {
    const wrap = document.getElementById("my-loans");
    wrap.innerHTML = "";
    if (!state.loans.length) {
      wrap.append(h("div", { class: "empty", "data-testid": "my-loans-empty" }, "暂无借阅记录"));
      return;
    }
    const sorted = [...state.loans].sort((a, b) => {
      const aActive = a.status === "active" ? 0 : 1;
      const bActive = b.status === "active" ? 0 : 1;
      if (aActive !== bActive) return aActive - bActive;
      return aActive === 0 ? a.id - b.id : b.id - a.id;
    });
    for (const loan of sorted) {
      const label = loanStatusLabel(loan);
      const actions = [];
      if (!loan.returned_on) {
        const reason = loan.renewable ? "可续借" : (RENEW_REASON_LABELS[loan.renew_block_reason] || "不可续借");
        actions.push(
          h("button", {
            class: "btn ghost small",
            "data-testid": `renew-button-${loan.id}`,
            disabled: !loan.renewable,
            onClick: () => onRenew(loan),
          }, "续借"),
          h("span", {
            class: "hint" + (loan.renewable ? "" : " warn"),
            "data-testid": `renew-reason-${loan.id}`,
          }, reason),
          h("button", {
            class: "btn ghost small",
            "data-testid": `return-button-${loan.id}`,
            onClick: () => onReturn(loan),
          }, "归还")
        );
      }
      wrap.append(
        h("div", { class: "loan-row", "data-testid": `loan-row-${loan.id}` },
          h("div", { class: "loan-main" },
            h("div", { class: "loan-title", "data-testid": `loan-book-title-${loan.id}` }, loan.book_title),
            h("div", { class: "loan-meta" },
              h("span", {}, `借出 ${loan.borrowed_on}`),
              h("span", { "data-testid": `loan-due-${loan.id}` }, `到期 ${loan.due_on}`),
              h("span", {
                "data-testid": `loan-status-${loan.id}`,
                class: label === "已逾期" ? "overdue" : "",
              }, label),
              h("span", { "data-testid": `loan-fine-${loan.id}` }, loanFineLabel(loan)),
              h("span", { class: "hint" }, `已续借 ${loan.renew_count} 次`)
            )
          ),
          h("div", { class: "loan-actions" }, actions)
        )
      );
    }
  }

  // ------------------------------ 渲染：我的预约 ------------------------------ //
  function renderHolds() {
    const wrap = document.getElementById("my-holds");
    wrap.innerHTML = "";
    if (!state.holds.length) {
      wrap.append(h("div", { class: "empty", "data-testid": "my-holds-empty" }, "暂无预约"));
      return;
    }
    const rank = { ready: 0, waiting: 1 };
    const sorted = [...state.holds].sort((a, b) => {
      const ra = rank[a.status] === undefined ? 9 : rank[a.status];
      const rb = rank[b.status] === undefined ? 9 : rank[b.status];
      if (ra !== rb) return ra - rb;
      return ra === 9 ? b.id - a.id : a.id - b.id;
    });
    for (const hold of sorted) {
      const actions = [];
      if (hold.status === "waiting" || hold.status === "ready") {
        actions.push(
          h("button", {
            class: "btn ghost small",
            "data-testid": `cancel-hold-button-${hold.id}`,
            onClick: () => onCancelHold(hold),
          }, "取消预约")
        );
      }
      if (hold.status === "ready") {
        actions.push(
          h("button", {
            class: "btn small",
            "data-testid": `fulfill-hold-button-${hold.id}`,
            onClick: () => onFulfillHold(hold),
          }, "取书")
        );
      }
      wrap.append(
        h("div", { class: "loan-row", "data-testid": `hold-row-${hold.id}` },
          h("div", { class: "loan-main" },
            h("div", { class: "loan-title", "data-testid": `hold-book-title-${hold.id}` }, hold.book_title),
            h("div", { class: "loan-meta" },
              h("span", { "data-testid": `hold-status-${hold.id}` }, HOLD_STATUS_LABELS[hold.status] || hold.status),
              h("span", { "data-testid": `hold-position-${hold.id}` },
                hold.status === "waiting" && hold.position ? `第 ${hold.position} 位` : ""),
              h("span", { "data-testid": `hold-pickup-deadline-${hold.id}` },
                hold.status === "ready" && hold.pickup_deadline ? `取书截止 ${hold.pickup_deadline}` : ""),
              h("span", { class: "hint" }, `预约于 ${hold.created_on}`)
            )
          ),
          h("div", { class: "loan-actions" }, actions)
        )
      );
    }
  }

  // ------------------------------ 渲染：罚款 ------------------------------ //
  function renderFines() {
    const wrap = document.getElementById("fines-panel");
    wrap.innerHTML = "";
    const fines = state.fines || { outstanding_cents: 0, blocked: false, items: [] };
    wrap.append(
      h("div", { class: "fines-row" },
        h("span", { class: "fines-total", "data-testid": "fines-total" },
          `未缴罚款 ${fmtYuan(fines.outstanding_cents)}`),
        h("button", {
          class: "btn small",
          "data-testid": "pay-fines-button",
          disabled: finsZero(fines.outstanding_cents),
          onClick: onPayFines,
        }, "缴清罚款"),
        h("span", { class: "hint warn", "data-testid": "fines-blocked-tip" },
          fines.blocked ? "未缴罚款已达上限，暂不能借阅、预约或取书" : "")
      )
    );
    if (fines.items && fines.items.length) {
      for (const item of fines.items) {
        wrap.append(
          h("div", { class: "fine-row", "data-testid": `fine-row-${item.id}` },
            h("span", {}, `${item.book_title} · ${item.assessed_on} 核定`),
            h("span", {}, `${fmtYuan(item.amount_cents)} · ${item.paid_on ? "已缴" : "未缴"}`)
          )
        );
      }
    } else {
      wrap.append(h("div", { class: "empty", "data-testid": "fines-empty" }, "暂无罚款记录"));
    }
  }

  function finsZero(cents) {
    return !cents || Number(cents) <= 0;
  }

  // ------------------------------ 渲染：预约队列 ------------------------------ //
  function renderQueue() {
    const wrap = document.getElementById("queue-list");
    wrap.innerHTML = "";
    if (!state.queue.length) {
      wrap.append(h("div", { class: "empty", "data-testid": "queue-empty" }, "暂无预约"));
      return;
    }
    for (const group of state.queue) {
      const rows = [];
      for (const hold of group.waiting || []) {
        rows.push(
          h("div", { class: "queue-row", "data-testid": `queue-row-${hold.id}` },
            h("span", { class: "queue-pos", "data-testid": `queue-position-${hold.id}` }, `第 ${hold.position} 位`),
            h("span", { "data-testid": `queue-member-${hold.id}` },
              `${hold.member_name}（${TIER_LABELS[hold.tier] || hold.tier}）`),
            h("span", { class: "hint" }, `预约于 ${hold.created_on}`)
          )
        );
      }
      for (const hold of group.ready || []) {
        rows.push(
          h("div", { class: "queue-row ready", "data-testid": `queue-ready-${hold.id}` },
            h("span", { "data-testid": `queue-ready-member-${hold.id}` },
              `${hold.member_name}（${TIER_LABELS[hold.tier] || hold.tier}）`),
            h("span", { "data-testid": `queue-ready-deadline-${hold.id}` },
              `取书截止 ${hold.pickup_deadline}`)
          )
        );
      }
      wrap.append(
        h("div", { class: "queue-book", "data-testid": `queue-book-${group.book_id}` },
          h("div", { class: "queue-head" },
            h("strong", { "data-testid": `queue-book-title-${group.book_id}` }, group.title),
            h("span", { class: "hint" }, `排队 ${(group.waiting || []).length} 人 · 待取 ${(group.ready || []).length} 人`)
          ),
          h("div", { class: "queue-rows" }, rows)
        )
      );
    }
  }

  // ------------------------------ 交互 ------------------------------ //
  async function onBorrow(book) {
    if (state.currentMemberId === null) return toast("请先选择读者", "error");
    try {
      await api("/api/loans", {
        method: "POST",
        body: JSON.stringify({ member_id: state.currentMemberId, book_id: book.id }),
      });
      await refreshAll();
      toast(`已借出《${book.title}》`, "success");
    } catch (err) {
      toast(err.message, "error");
    }
  }

  async function onHold(book) {
    if (state.currentMemberId === null) return toast("请先选择读者", "error");
    try {
      await api("/api/holds", {
        method: "POST",
        body: JSON.stringify({ member_id: state.currentMemberId, book_id: book.id }),
      });
      await refreshAll();
      toast(`已预约《${book.title}》`, "success");
    } catch (err) {
      toast(err.message, "error");
    }
  }

  async function onReturn(loan) {
    try {
      await api(`/api/loans/${loan.id}/return`, { method: "POST" });
      await refreshAll();
      toast(`已归还《${loan.book_title}》`, "success");
    } catch (err) {
      toast(err.message, "error");
    }
  }

  async function onRenew(loan) {
    try {
      await api(`/api/loans/${loan.id}/renew`, { method: "POST" });
      await refreshAll();
      toast(`已续借《${loan.book_title}》`, "success");
    } catch (err) {
      toast(err.message, "error");
    }
  }

  async function onCancelHold(hold) {
    try {
      await api(`/api/holds/${hold.id}/cancel`, { method: "POST" });
      await refreshAll();
      toast(`已取消《${hold.book_title}》的预约`, "success");
    } catch (err) {
      toast(err.message, "error");
    }
  }

  async function onFulfillHold(hold) {
    try {
      await api(`/api/holds/${hold.id}/fulfill`, { method: "POST" });
      await refreshAll();
      toast(`已取书《${hold.book_title}》`, "success");
    } catch (err) {
      toast(err.message, "error");
    }
  }

  async function onPayFines() {
    if (state.currentMemberId === null) return;
    try {
      await api(`/api/members/${state.currentMemberId}/fines/pay`, { method: "POST" });
      await refreshAll();
      toast("已缴清罚款", "success");
    } catch (err) {
      toast(err.message, "error");
    }
  }

  function switchTab(name) {
    state.activeTab = name;
    document.querySelectorAll(".tab").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.tab === name);
    });
    document.getElementById("panel-catalog").classList.toggle("hidden", name !== "catalog");
    document.getElementById("panel-my").classList.toggle("hidden", name !== "my");
    document.getElementById("panel-queue").classList.toggle("hidden", name !== "queue");
    if (name === "my") refreshAll().catch((err) => toast(err.message, "error"));
    if (name === "queue") loadQueue().catch((err) => toast(err.message, "error"));
  }

  async function init() {
    try {
      await loadHealth();
      await loadMembers();
      await loadMemberData();
      await Promise.all([loadBooks(), loadQueue()]);
    } catch (err) {
      toast(err.message || "初始化失败", "error");
    }
    document.querySelectorAll(".tab").forEach((btn) => {
      btn.addEventListener("click", () => switchTab(btn.dataset.tab));
    });
    document.getElementById("catalog-search").addEventListener("input", (event) => {
      state.q = event.target.value;
      loadBooks().catch((err) => toast(err.message, "error"));
    });
  }

  document.addEventListener("DOMContentLoaded", init);
})();
