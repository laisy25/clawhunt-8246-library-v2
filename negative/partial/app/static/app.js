/* 青禾社区图书馆 · 前端（v1） */
(function () {
  "use strict";

  const TIER_LABELS = { student: "学生", teacher: "教师", visitor: "访客" };

  const state = {
    today: "",
    members: [],
    currentMemberId: null,
    books: [],
    loans: [],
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
    node.textContent = message;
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
    const todayLabel = document.getElementById("today-label");
    todayLabel.textContent = `今日 ${data.today}`;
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
    select.addEventListener("change", () => {
      state.currentMemberId = Number(select.value);
      localStorage.setItem("lib_member_id", String(state.currentMemberId));
      loadLoans();
    });
  }

  async function loadBooks() {
    const params = new URLSearchParams();
    if (state.q.trim()) params.set("q", state.q.trim());
    const data = await api("/api/books" + (params.toString() ? `?${params}` : ""));
    state.books = data.items || [];
    renderCatalog();
  }

  async function loadLoans() {
    if (state.currentMemberId === null) return;
    const data = await api(`/api/members/${state.currentMemberId}/loans?status=all`);
    state.loans = data.items || [];
    renderLoans();
  }

  // ------------------------------ 渲染 ------------------------------ //
  function borrowReason(book) {
    return book.available_copies > 0 ? "" : "暂无可借副本";
  }

  function renderCatalog() {
    const list = document.getElementById("catalog-list");
    list.innerHTML = "";
    if (!state.books.length) {
      list.append(h("div", { class: "empty", "data-testid": "catalog-empty" }, "没有找到匹配的书目"));
      return;
    }
    for (const book of state.books) {
      const borrowBtn = h("button", {
        class: "btn",
        "data-testid": `borrow-button-${book.id}`,
        disabled: book.available_copies <= 0,
        onClick: () => onBorrow(book),
      }, "借阅");
      list.append(
        h("article", { class: "book-card", "data-testid": `book-card-${book.id}` },
          h("h3", { "data-testid": `book-title-${book.id}` }, book.title),
          h("div", { class: "book-author" }, `作者：${book.author}`),
          h("div", { class: "book-meta" },
            h("span", { class: "pill", "data-testid": `book-category-${book.id}` }, book.category),
            h("span", {
              class: "pill " + (book.available_copies > 0 ? "available" : "unavailable"),
              "data-testid": `book-available-${book.id}`,
            }, `可借 ${book.available_copies} / ${book.total_copies}`)
          ),
          h("div", { class: "card-actions" },
            borrowBtn,
            h("span", { class: "hint", "data-testid": `borrow-reason-${book.id}` }, borrowReason(book))
          )
        )
      );
    }
  }

  function loanStatusLabel(loan) {
    if (loan.returned_on) return "已归还";
    if (state.today && loan.due_on < state.today) return "已逾期";
    return "借阅中";
  }

  function renderLoans() {
    const wrap = document.getElementById("my-loans");
    wrap.innerHTML = "";
    if (!state.loans.length) {
      wrap.append(h("div", { class: "empty", "data-testid": "my-loans-empty" }, "暂无借阅记录"));
      return;
    }
    for (const loan of state.loans) {
      const label = loanStatusLabel(loan);
      const actions = [];
      if (!loan.returned_on) {
        actions.push(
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
              }, label)
            )
          ),
          h("div", { class: "loan-actions" }, actions)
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
      toast(`已借出《${book.title}》`, "success");
      await Promise.all([loadBooks(), loadLoans()]);
    } catch (err) {
      toast(err.message, "error");
    }
  }

  async function onReturn(loan) {
    try {
      await api(`/api/loans/${loan.id}/return`, { method: "POST" });
      toast(`已归还《${loan.book_title}》`, "success");
      await Promise.all([loadBooks(), loadLoans()]);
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
    if (name === "my") loadLoans();
  }

  async function init() {
    try {
      await loadHealth();
      await loadMembers();
      await Promise.all([loadBooks(), loadLoans()]);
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
