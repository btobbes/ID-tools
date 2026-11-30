/* IDV admin review portal.
 * Vanilla JS, no dependencies. All API strings are treated as hostile:
 * they are only ever written with textContent / text nodes, never innerHTML. */
(function () {
  "use strict";

  // ---------------------------------------------------------------- helpers

  function h(tag, attrs) {
    const el = document.createElement(tag);
    if (attrs) {
      for (const k of Object.keys(attrs)) {
        const v = attrs[k];
        if (v == null || v === false) continue;
        if (k === "class") el.className = v;
        else if (k === "text") el.textContent = String(v);
        else if (k.slice(0, 2) === "on" && typeof v === "function") el.addEventListener(k.slice(2), v);
        else if (k === "value" || k === "disabled" || k === "hidden" || k === "checked" || k === "readOnly") el[k] = v;
        else el.setAttribute(k, v === true ? "" : String(v));
      }
    }
    for (let i = 2; i < arguments.length; i++) append(el, arguments[i]);
    return el;
  }

  function append(el, child) {
    if (child == null || child === false) return;
    if (Array.isArray(child)) { child.forEach((c) => append(el, c)); return; }
    el.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }

  const arr = (v) => (Array.isArray(v) ? v : []);
  const obj = (v) => (v && typeof v === "object" && !Array.isArray(v) ? v : {});
  const num = (v) => (typeof v === "number" && isFinite(v) ? v : 0);
  const isNum = (v) => typeof v === "number" && isFinite(v);
  const str = (v) => (v == null ? "" : String(v));
  const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
  const humanize = (k) => str(k).replace(/_/g, " ");
  const sessionHash = (id) => "#/sessions/" + encodeURIComponent(str(id));

  function dash(v) {
    if (v == null || v === "") return h("span", { class: "muted", text: "-" });
    if (typeof v === "boolean") return v ? "Yes" : "No";
    if (typeof v === "object") return h("span", { class: "mono", text: JSON.stringify(v) });
    return String(v);
  }

  function parseDate(iso) {
    if (!iso) return null;
    const d = new Date(iso);
    return isNaN(d.getTime()) ? null : d;
  }

  function fmtTime(iso) {
    const d = parseDate(iso);
    if (!d) return str(iso);
    return d.toLocaleString(undefined, { year: "numeric", month: "short", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit" });
  }

  function relTime(iso) {
    const d = parseDate(iso);
    if (!d) return str(iso);
    const s = Math.round((Date.now() - d.getTime()) / 1000);
    const a = Math.abs(s);
    let out;
    if (a < 45) out = "just now";
    else if (a < 3600) out = Math.round(a / 60) + "m";
    else if (a < 86400) out = Math.round(a / 3600) + "h";
    else if (a < 86400 * 30) out = Math.round(a / 86400) + "d";
    else return d.toLocaleDateString();
    if (out === "just now") return out;
    return s >= 0 ? out + " ago" : "in " + out;
  }

  function timeEl(iso, relative) {
    if (!iso) return dash(null);
    return h("time", { datetime: str(iso), title: fmtTime(iso), text: relative ? relTime(iso) : fmtTime(iso) });
  }

  function fmtScore(v, digits) {
    return isNum(v) ? v.toFixed(digits == null ? 3 : digits) : "-";
  }

  function hasKeys(v) {
    return v && typeof v === "object" && Object.keys(v).length > 0;
  }

  function jsonBlock(data, label) {
    return h("details", { class: "raw" }, h("summary", { text: label || "Raw data" }),
      h("pre", { text: JSON.stringify(data, null, 2) }));
  }

  function kvList(pairs) {
    const dl = h("dl", { class: "kv" });
    pairs.forEach(([k, v]) => dl.append(h("dt", { text: k }), h("dd", null, v instanceof Node ? v : dash(v))));
    return dl;
  }

  function table(headers, rows, opts) {
    const o = opts || {};
    const thead = h("thead", null, h("tr", null, headers.map((x) => {
      const label = typeof x === "string" ? x : x.label;
      return h("th", { class: x && x.num ? "num" : null, text: label });
    })));
    const tbody = h("tbody", null, rows);
    return h("div", { class: "table-wrap" + (o.wrapClass ? " " + o.wrapClass : "") }, h("table", null, thead, tbody));
  }

  function card(title, children, extraClass) {
    return h("section", { class: "card" + (extraClass ? " " + extraClass : "") },
      title ? h("h2", null, title) : null, children);
  }

  function errorBox(message, retry) {
    return h("div", { class: "error-box", role: "alert" },
      h("span", { text: message }),
      retry ? h("button", { class: "btn btn-sm", text: "Retry", onclick: retry }) : null);
  }

  let toastHost = null;
  function toast(message, kind) {
    if (!toastHost) { toastHost = h("div", { class: "toasts", "aria-live": "polite" }); document.body.append(toastHost); }
    const t = h("div", { class: "toast" + (kind ? " " + kind : ""), text: message });
    toastHost.append(t);
    setTimeout(() => t.remove(), kind === "error" ? 6000 : 2600);
  }

  async function copyText(text) {
    try {
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(text);
        toast("Copied.");
        return;
      }
    } catch (e) { /* fall through to the legacy path */ }
    const ta = h("textarea", { class: "offscreen", readonly: true });
    ta.value = text;
    document.body.append(ta);
    ta.select();
    let ok = false;
    try { ok = document.execCommand("copy"); } catch (e) { ok = false; }
    ta.remove();
    if (ok) toast("Copied."); else toast("Copy failed. Select the text and copy it manually.", "error");
  }

  function isTyping(target) {
    return !!(target && target.closest && target.closest("input, textarea, select, [contenteditable=''], [contenteditable=true]"));
  }

  // ---------------------------------------------------------------- badges

  const STATUS = {
    pass: ["pass", "✓", "Pass"],
    fail: ["fail", "✕", "Fail"],
    warn: ["warn", "!", "Warn"],
    skipped: ["skip", "○", "Skipped"],
    error: ["fail", "?", "Error"],
    info: ["info", "i", "Info"],
    match: ["pass", "✓", "Match"],
    mismatch: ["fail", "✕", "Mismatch"],
    partial_match: ["warn", "~", "Partial match"],
    low_confidence: ["warn", "?", "Low confidence"],
    unavailable: ["skip", "○", "Unavailable"],
  };

  function statusBadge(status, label) {
    const m = STATUS[status] || ["skip", "·", status ? humanize(status) : "Unknown"];
    return h("span", { class: "badge badge-" + m[0] },
      h("span", { class: "icon", "aria-hidden": "true", text: m[1] }), label || m[2]);
  }

  const DECISIONS = {
    approved: ["pass", "✓", "Approved"],
    declined: ["fail", "✕", "Declined"],
    needs_review: ["warn", "!", "Needs review"],
  };

  function decisionBadge(decision) {
    if (!decision) return h("span", { class: "badge badge-outline", text: "No decision" });
    const m = DECISIONS[decision] || ["skip", "·", humanize(decision)];
    return h("span", { class: "badge badge-" + m[0] },
      h("span", { class: "icon", "aria-hidden": "true", text: m[1] }), m[2]);
  }

  function sessionStatusBadge(status) {
    const cls = status === "processing" ? "badge badge-accent" : "badge badge-outline";
    return h("span", { class: cls, text: status ? humanize(status) : "unknown" });
  }

  function boolBadge(v, yes, no) {
    if (v === true) return statusBadge("pass", yes || "Yes");
    if (v === false) return statusBadge("fail", no || "No");
    return dash(null);
  }

  // ---------------------------------------------------------------- api

  class ApiError extends Error {
    constructor(status, code, message) { super(message); this.status = status; this.code = code; }
  }

  const api = {
    async req(method, path, body) {
      const opts = { method, credentials: "same-origin", headers: { Accept: "application/json" } };
      if (body !== undefined) {
        opts.headers["Content-Type"] = "application/json";
        opts.body = JSON.stringify(body);
      }
      let res;
      try { res = await fetch(path, opts); } catch (e) {
        throw new ApiError(0, "network", "Network error. Check the connection and try again.");
      }
      let data = null;
      const text = await res.text().catch(() => "");
      if (text) { try { data = JSON.parse(text); } catch (e) { data = null; } }
      if (!res.ok) {
        const err = obj(data && data.error);
        if (res.status === 401) onUnauthorized();
        throw new ApiError(res.status, str(err.code) || "http_" + res.status,
          str(err.message) || "Request failed (" + res.status + ").");
      }
      return data;
    },
    me: () => api.req("GET", "/admin/api/me"),
    login: (password) => api.req("POST", "/admin/api/login", { password }),
    logout: () => api.req("POST", "/admin/api/logout", {}),
    listSessions(params) {
      const qs = new URLSearchParams();
      Object.keys(params).forEach((k) => {
        if (params[k] !== undefined && params[k] !== null && params[k] !== "") qs.set(k, String(params[k]));
      });
      return api.req("GET", "/admin/api/sessions?" + qs.toString());
    },
    getSession: (id) => api.req("GET", "/admin/api/sessions/" + encodeURIComponent(id)),
    review: (id, decision, note) =>
      api.req("POST", "/admin/api/sessions/" + encodeURIComponent(id) + "/review", { decision, note }),
    redact: (id) => api.req("POST", "/admin/api/sessions/" + encodeURIComponent(id) + "/redact", {}),
    createSession: (referenceId) =>
      api.req("POST", "/admin/api/sessions", referenceId ? { reference_id: referenceId } : {}),
    settings: () => api.req("GET", "/admin/api/settings"),
    imageUrl: (id, name) =>
      "/admin/api/sessions/" + encodeURIComponent(id) + "/images/" + encodeURIComponent(name),
  };

  // ---------------------------------------------------------------- state and routing

  const PAGE_SIZE = 50;
  const FILTERS = [
    { key: "needs_review", label: "Needs review", params: { decision: "needs_review" } },
    { key: "approved", label: "Approved", params: { decision: "approved" } },
    { key: "declined", label: "Declined", params: { decision: "declined" } },
    { key: "in_progress", label: "In progress", params: { status: "in_progress" } },
    { key: "all", label: "All", params: {} },
  ];

  const state = {
    reviewer: null,
    queue: { filter: null, q: "", page: 0, items: [], total: 0, counts: null },
    routeToken: 0,
    cleanups: [],
    keyHandler: null,
    lightbox: null,
  };

  const app = document.getElementById("app");
  let mainEl = null;
  let navEl = null;

  function addCleanup(fn) { state.cleanups.push(fn); }
  function alive(token) { return token === state.routeToken; }
  function setKeys(fn) {
    state.keyHandler = fn;
    addCleanup(() => { if (state.keyHandler === fn) state.keyHandler = null; });
  }

  function teardown() {
    closeLightbox();
    while (state.cleanups.length) {
      const fn = state.cleanups.pop();
      try { fn(); } catch (e) { console.error(e); }
    }
    state.keyHandler = null;
  }

  function parseHash() {
    const raw = (location.hash || "").replace(/^#/, "");
    const m = raw.match(/^\/sessions\/([^/?#]+)/);
    if (m) {
      let id = m[1];
      try { id = decodeURIComponent(id); } catch (e) { /* keep raw */ }
      return { name: "detail", id };
    }
    if (/^\/settings\b/.test(raw)) return { name: "settings" };
    return { name: "queue" };
  }

  function router() {
    if (!state.reviewer || !mainEl) return;
    teardown();
    const token = ++state.routeToken;
    const route = parseHash();
    navEl.querySelectorAll("[data-route]").forEach((a) => {
      a.classList.toggle("active", a.getAttribute("data-route") === (route.name === "detail" ? "queue" : route.name));
    });
    mainEl.replaceChildren();
    window.scrollTo(0, 0);
    if (route.name === "detail") renderDetail(mainEl, route.id, token);
    else if (route.name === "settings") renderSettings(mainEl, token);
    else renderQueue(mainEl, token);
  }

  function onUnauthorized() {
    if (!state.reviewer) return; // already on the login screen or booting
    renderLogin("Your session ended. Sign in again.");
  }

  document.addEventListener("keydown", (e) => {
    if (state.lightbox || !state.keyHandler) return;
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    if (isTyping(e.target)) return;
    state.keyHandler(e);
  });

  window.addEventListener("hashchange", router);

  // ---------------------------------------------------------------- shell and login

  function renderShell() {
    navEl = h("nav", { class: "nav", "aria-label": "Main" },
      h("div", { class: "brand", text: "IDV Review" }),
      h("a", { href: "#/", class: "nav-link", "data-route": "queue", text: "Queue" }),
      h("a", { href: "#/settings", class: "nav-link", "data-route": "settings", text: "Settings" }),
      h("div", { class: "nav-spacer" }),
      h("div", { class: "nav-user", text: "Signed in as " + str(state.reviewer) }),
      h("button", { class: "nav-link", type: "button", text: "Log out", onclick: logout }));
    mainEl = h("main", { class: "main", id: "main", tabindex: "-1" });
    app.replaceChildren(navEl, mainEl);
  }

  async function logout() {
    try { await api.logout(); } catch (e) { /* the cookie may already be gone */ }
    state.queue = { filter: null, q: "", page: 0, items: [], total: 0, counts: null };
    renderLogin();
  }

  function renderLogin(message) {
    teardown();
    state.reviewer = null;
    state.routeToken++;
    mainEl = null;
    const err = h("p", { class: "form-error", role: "alert", text: message || "" });
    const pw = h("input", { type: "password", id: "pw", autocomplete: "current-password", required: true });
    const btn = h("button", { class: "btn btn-primary", type: "submit", text: "Sign in" });
    const form = h("form", {
      class: "login-card",
      onsubmit: async (e) => {
        e.preventDefault();
        if (!pw.value) return;
        btn.disabled = true;
        err.textContent = "";
        try {
          await api.login(pw.value);
          await boot();
        } catch (ex) {
          err.textContent = ex.status === 401 ? "Wrong password." : ex.message;
          btn.disabled = false;
          pw.select();
        }
      },
    }, h("h1", { text: "IDV Review" }), h("label", { for: "pw", text: "Password" }), pw, err, btn);
    app.replaceChildren(h("div", { class: "login-wrap" }, form));
    pw.focus();
  }

  async function boot() {
    let me;
    try {
      me = await api.me();
    } catch (e) {
      if (e.status === 401) { renderLogin(); return; }
      app.replaceChildren(h("div", { class: "login-wrap" },
        errorBox("Could not reach the server. " + e.message, boot)));
      return;
    }
    state.reviewer = str(me && me.reviewer) || "reviewer";
    renderShell();
    router();
  }

  // ---------------------------------------------------------------- queue

  function queueParams() {
    const q = state.queue;
    const f = FILTERS.find((x) => x.key === q.filter) || FILTERS[FILTERS.length - 1];
    return Object.assign({}, f.params, { q: q.q || undefined, limit: PAGE_SIZE, offset: q.page * PAGE_SIZE });
  }

  function storeQueue(data) {
    const q = state.queue;
    q.items = arr(data && data.items).filter((it) => it && typeof it === "object");
    q.total = num(data && data.total);
    q.counts = obj(data && data.counts);
  }

  function renderQueue(main, token) {
    const q = state.queue;
    let loadSeq = 0;
    let debounce = null;

    const tiles = h("div", { class: "tiles" });
    const search = h("input", {
      type: "search", class: "search", value: q.q, "aria-label": "Search sessions",
      placeholder: "Search id, reference, name, document number",
    });
    const status = h("span", { class: "muted", "aria-live": "polite" });
    const tableHost = h("div");
    const pager = h("div", { class: "pager" });
    const newPanel = h("div", { class: "card", hidden: true });
    const newBtn = h("button", { class: "btn", type: "button", text: "New test session",
      onclick: () => toggleNewSession(newPanel) });

    main.append(
      h("div", { class: "page-head" }, h("h1", { text: "Queue" }), h("div", { class: "head-actions" }, newBtn)),
      newPanel, tiles, h("div", { class: "toolbar" }, search, status), tableHost, pager);

    search.addEventListener("input", () => {
      clearTimeout(debounce);
      debounce = setTimeout(() => { q.q = search.value.trim(); q.page = 0; load(false); }, 250);
    });
    search.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && search.value) { search.value = ""; q.q = ""; q.page = 0; load(false); }
      if (e.key === "ArrowDown") { const r = tableHost.querySelector("tbody tr"); if (r) { e.preventDefault(); r.focus(); } }
    });
    addCleanup(() => clearTimeout(debounce));

    async function load(silent) {
      const seq = ++loadSeq;
      if (!silent) status.textContent = "Loading";
      try {
        let data = await api.listSessions(queueParams());
        if (!alive(token) || seq !== loadSeq) return;
        if (q.filter == null) {
          q.filter = num(obj(data && data.counts).needs_review) > 0 ? "needs_review" : "all";
          if (q.filter !== "all") {
            data = await api.listSessions(queueParams());
            if (!alive(token) || seq !== loadSeq) return;
          }
        }
        storeQueue(data);
        paint();
        status.textContent = "Updated " + new Date().toLocaleTimeString();
      } catch (e) {
        if (!alive(token) || seq !== loadSeq || e.status === 401) return;
        status.textContent = "";
        if (silent) { status.textContent = "Refresh failed: " + e.message; return; }
        tableHost.replaceChildren(errorBox(e.message, () => load(false)));
      }
    }

    function paint() {
      const counts = q.counts || {};
      tiles.replaceChildren(...FILTERS.map((f) => h("button", {
        type: "button",
        class: "tile" + (f.key === "needs_review" && num(counts[f.key]) > 0 ? " tile-attn" : ""),
        "aria-pressed": String(q.filter === f.key),
        onclick: () => { q.filter = f.key; q.page = 0; load(false); },
      }, h("span", { class: "tile-count", text: isNum(counts[f.key]) ? String(counts[f.key]) : "-" }),
      h("span", { class: "tile-label", text: f.label }))));

      // keep keyboard focus and scroll position across auto-refresh
      const oldWrap = tableHost.querySelector(".table-wrap");
      const scrollTop = oldWrap ? oldWrap.scrollTop : 0;
      const oldRows = Array.from(tableHost.querySelectorAll("tbody tr"));
      const focusIdx = oldRows.indexOf(document.activeElement);

      if (!q.items.length) {
        tableHost.replaceChildren(h("div", { class: "card empty", text: q.q ? "No sessions match this search." : "No sessions in this view." }));
      } else {
        const rows = q.items.map((it) => {
          const open = () => { location.hash = sessionHash(it.id); };
          const fails = num(it.fail_count), warns = num(it.warn_count);
          return h("tr", {
            tabindex: "0",
            onclick: (e) => { if (!e.target.closest("a")) open(); },
            onkeydown: (e) => { if (e.key === "Enter") open(); },
          },
          h("td", { class: "nowrap" }, timeEl(it.created_at, true)),
          h("td", null, h("a", { href: sessionHash(it.id), text: str(it.name) || "Unnamed" }),
            h("div", { class: "mono muted", text: str(it.id) })),
          h("td", null, dash(it.state)),
          h("td", { class: "mono nowrap" }, dash(it.document_number_masked)),
          h("td", { class: "mono" }, dash(it.reference_id)),
          h("td", null, it.decision ? decisionBadge(it.decision) : sessionStatusBadge(it.status)),
          h("td", null, dash(it.decision_source)),
          h("td", { class: "num" + (fails ? " cnt-fail" : ""), text: isNum(it.fail_count) ? String(fails) : "-" }),
          h("td", { class: "num" + (warns ? " cnt-warn" : ""), text: isNum(it.warn_count) ? String(warns) : "-" }),
          h("td", { class: "num", text: fmtScore(it.face_similarity) }));
        });
        tableHost.replaceChildren(table(["Created", "Name", "State", "Document", "Reference", "Decision", "Source",
          { label: "Fails", num: true }, { label: "Warns", num: true }, { label: "Face", num: true }], rows,
        { wrapClass: "queue-table" }));
        const wrap = tableHost.querySelector(".table-wrap");
        if (wrap) wrap.scrollTop = scrollTop;
        if (focusIdx >= 0) {
          const rowsNow = tableHost.querySelectorAll("tbody tr");
          const r = rowsNow[Math.min(focusIdx, rowsNow.length - 1)];
          if (r) r.focus({ preventScroll: true });
        }
      }

      const first = q.total ? q.page * PAGE_SIZE + 1 : 0;
      const last = Math.min(q.total, q.page * PAGE_SIZE + q.items.length);
      const pages = Math.max(1, Math.ceil(q.total / PAGE_SIZE));
      pager.replaceChildren(
        h("span", { class: "num muted", text: first + "-" + last + " of " + q.total }),
        h("button", { class: "btn btn-sm", type: "button", text: "Previous", disabled: q.page <= 0,
          onclick: () => { q.page = Math.max(0, q.page - 1); load(false); } }),
        h("span", { class: "num", text: "Page " + (q.page + 1) + " of " + pages }),
        h("button", { class: "btn btn-sm", type: "button", text: "Next", disabled: q.page + 1 >= pages,
          onclick: () => { q.page += 1; load(false); } }));
    }

    function moveRow(delta) {
      const rows = Array.from(tableHost.querySelectorAll("tbody tr"));
      if (!rows.length) return;
      const i = rows.indexOf(document.activeElement);
      const next = rows[clamp(i < 0 ? 0 : i + delta, 0, rows.length - 1)];
      next.focus();
    }

    setKeys((e) => {
      if (e.key === "j" || e.key === "ArrowDown") moveRow(1);
      else if (e.key === "k" || e.key === "ArrowUp") moveRow(-1);
      else if (e.key === "/") search.focus();
      else return;
      e.preventDefault();
    });

    const timer = setInterval(() => { if (document.visibilityState === "visible") load(true); }, 10000);
    const onVis = () => { if (document.visibilityState === "visible") load(true); };
    document.addEventListener("visibilitychange", onVis);
    addCleanup(() => { clearInterval(timer); document.removeEventListener("visibilitychange", onVis); });

    if (q.counts) paint(); // show the cached page instantly, then refresh
    load(!!q.counts);
  }

  function toggleNewSession(panel) {
    if (!panel.hidden) { panel.hidden = true; return; }
    panel.hidden = false;
    const ref = h("input", { type: "text", placeholder: "reference_id (optional)", "aria-label": "Reference id" });
    const err = h("p", { class: "form-error", role: "alert" });
    const out = h("div");
    const create = h("button", { class: "btn btn-primary", type: "button", text: "Create" });
    create.addEventListener("click", async () => {
      create.disabled = true;
      err.textContent = "";
      try {
        const res = obj(await api.createSession(ref.value.trim()));
        const url = str(res.url);
        const safe = /^https?:\/\//i.test(url);
        const field = h("input", { type: "text", readOnly: true, value: url, "aria-label": "Session URL" });
        out.replaceChildren(h("div", { class: "newsession" }, field,
          h("button", { class: "btn", type: "button", text: "Copy", onclick: () => copyText(url) }),
          safe ? h("a", { class: "btn", href: url, target: "_blank", rel: "noopener noreferrer", text: "Open" }) : null),
        h("p", { class: "muted" }, "Session ", h("span", { class: "mono", text: str(res.id) }),
          res.expires_at ? [", expires ", timeEl(res.expires_at)] : null, "."));
        field.select();
      } catch (e) {
        if (e.status !== 401) err.textContent = e.message;
      } finally {
        create.disabled = false;
      }
    });
    ref.addEventListener("keydown", (e) => { if (e.key === "Enter") create.click(); });
    panel.replaceChildren(h("h2", { text: "New test session" }), h("div", { class: "newsession" }, ref, create), err, out);
    ref.focus();
  }

  // ---------------------------------------------------------------- detail

  const IMAGE_NAMES = [["front", "Front"], ["back", "Back"], ["selfie", "Selfie"], ["selfie_turn", "Selfie, head turned"]];
  const CHECK_GROUPS = ["capture", "barcode", "aamva", "consistency", "document", "face", "liveness"];
  const CHECK_ORDER = { fail: 0, error: 1, warn: 2, pass: 3, skipped: 4 };
  const COMPARISON_ORDER = { mismatch: 0, low_confidence: 1, partial_match: 2, match: 3, unavailable: 4 };
  const SEVERITY_ORDER = { fail: 0, warn: 1, info: 2 };
  const FIELD_ORDER = ["first_name", "middle_name", "last_name", "date_of_birth", "sex", "document_number",
    "issue_date", "expiration_date", "street", "city", "state", "postal_code", "height", "weight_lbs",
    "eye_color", "hair_color", "real_id"];

  function personName(s) {
    const f = obj(obj(s.document).fields);
    return [f.first_name, f.middle_name, f.last_name].map(str).filter(Boolean).join(" ");
  }

  function sortBy(list, order, key) {
    return list.slice().sort((a, b) => {
      const x = order[a[key]], y = order[b[key]];
      return (x == null ? 99 : x) - (y == null ? 99 : y);
    });
  }

  function renderDetail(main, id, token) {
    let session = null;
    let lastJson = "";
    let pollTimer = null;
    let panelHost = null;
    let panelKind = null;

    main.append(h("a", { class: "back", href: "#/", text: "Back to queue" }), h("p", { class: "muted", text: "Loading session" }));

    async function load(isPoll) {
      try {
        const s = await api.getSession(id);
        if (!alive(token)) return;
        const json = JSON.stringify(s);
        if (json !== lastJson) { lastJson = json; session = obj(s); paint(); }
      } catch (e) {
        if (!alive(token) || e.status === 401) return;
        if (!isPoll || !session) {
          main.replaceChildren(h("a", { class: "back", href: "#/", text: "Back to queue" }),
            errorBox(e.status === 404 ? "Session not found." : e.message, () => load(false)));
        }
      }
      schedulePoll();
    }

    function schedulePoll() {
      clearTimeout(pollTimer);
      if (alive(token) && session && session.status === "processing") pollTimer = setTimeout(() => load(true), 2000);
    }
    addCleanup(() => clearTimeout(pollTimer));

    function setSession(s) {
      session = obj(s);
      lastJson = JSON.stringify(s);
      paint();
      schedulePoll();
      // keep the cached queue row in step so the list looks right on return
      const row = state.queue.items.find((it) => it.id === session.id);
      if (row) { row.decision = session.decision; row.decision_source = session.decision_source; row.status = session.status; }
    }

    function canReview() { return !!session && session.status === "completed"; }

    function closePanel() { if (panelHost) panelHost.replaceChildren(); panelKind = null; }

    function openReview(decision) {
      if (!canReview()) { toast("Only completed sessions can be reviewed."); return; }
      if (panelKind === decision) { const t = panelHost.querySelector("textarea"); if (t) t.focus(); return; }
      panelKind = decision;
      const isDecline = decision === "declined";
      const note = h("textarea", { "aria-label": "Review note", maxlength: "2000",
        placeholder: isDecline ? "Reason for declining (required)" : "Note (optional)" });
      const err = h("p", { class: "form-error", role: "alert" });
      const confirm = h("button", { class: "btn solid " + (isDecline ? "btn-decline" : "btn-approve"), type: "button",
        text: isDecline ? "Confirm decline" : "Confirm approve", disabled: isDecline });
      const cancel = h("button", { class: "btn", type: "button", text: "Cancel", onclick: closePanel });
      const submit = async () => {
        const text = note.value.trim();
        if (isDecline && !text) { err.textContent = "A note is required to decline."; note.focus(); return; }
        confirm.disabled = true;
        err.textContent = "";
        try {
          const res = await api.review(id, decision, text);
          if (!alive(token)) return;
          panelKind = null;
          setSession(res);
          toast(isDecline ? "Declined." : "Approved.");
        } catch (e) {
          if (e.status === 401) return;
          err.textContent = e.message;
          confirm.disabled = false;
        }
      };
      note.addEventListener("input", () => { if (isDecline) confirm.disabled = !note.value.trim(); });
      note.addEventListener("keydown", (e) => {
        if (e.key === "Escape") { e.preventDefault(); closePanel(); }
        else if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) { e.preventDefault(); submit(); }
      });
      confirm.addEventListener("click", submit);
      const current = session.decision ? " Current decision: " + humanize(session.decision) + "." : "";
      panelHost.replaceChildren(h("div", { class: "panel " + (isDecline ? "panel-fail" : "panel-pass") },
        h("strong", { text: (isDecline ? "Decline this session?" : "Approve this session?") + current }),
        note, err,
        h("div", { class: "row" }, confirm, cancel,
          h("span", { class: "muted", text: "Ctrl or Cmd + Enter to confirm, Esc to cancel" }))));
      note.focus();
    }

    async function go(delta) {
      const q = state.queue;
      const idx = q.items.findIndex((it) => it.id === id);
      if (idx === -1) { toast("This session is not in the loaded queue page."); return; }
      const t = idx + delta;
      if (t >= 0 && t < q.items.length) { location.hash = sessionHash(q.items[t].id); return; }
      const page = q.page + (delta > 0 ? 1 : -1);
      if (page < 0 || page * PAGE_SIZE >= q.total) { toast(delta > 0 ? "Last session in the queue." : "First session in the queue."); return; }
      const oldPage = q.page;
      try {
        q.page = page;
        const data = await api.listSessions(queueParams());
        if (!alive(token)) return;
        storeQueue(data);
        const target = delta > 0 ? q.items[0] : q.items[q.items.length - 1];
        if (target) location.hash = sessionHash(target.id);
      } catch (e) {
        q.page = oldPage;
        if (e.status !== 401) toast(e.message, "error");
      }
    }

    setKeys((e) => {
      if (e.key === "a") openReview("approved");
      else if (e.key === "d") openReview("declined");
      else if (e.key === "j" || e.key === "ArrowRight") go(1);
      else if (e.key === "k" || e.key === "ArrowLeft") go(-1);
      else if (e.key === "Escape") { if (panelKind) closePanel(); else location.hash = "#/"; }
      else return;
      e.preventDefault();
    });

    function paint() {
      const s = session;
      panelKind = null;
      panelHost = h("div");
      main.replaceChildren(
        detailHeader(s, panelHost, openReview, () => copyText(JSON.stringify(s, null, 2))),
        reasonsCard(s),
        h("div", { class: "detail-grid" },
          h("div", { class: "col-left" }, imagesCard(s), faceCard(s), livenessCard(s)),
          h("div", { class: "col-right" }, comparisonCard(s), checksCard(s), documentCard(s), aamvaCard(s),
            mrzCard(s), consentCard(s), reviewsCard(s), eventsCard(s), redactCard(s, setSession, token))));
    }

    load(false);
  }

  function detailHeader(s, panelHost, openReview, copyJson) {
    const reviewable = s.status === "completed";
    const why = reviewable ? null : "Only completed sessions can be reviewed";
    return h("section", { class: "card detail-head" },
      h("a", { class: "back", href: "#/", text: "Back to queue" }),
      h("div", { class: "title-row" },
        h("h1", { text: personName(s) || "Unnamed session" }),
        decisionBadge(s.decision),
        s.decision_source ? h("span", { class: "badge badge-outline", text: s.decision_source }) : null,
        sessionStatusBadge(s.status)),
      h("div", { class: "meta" },
        h("span", null, "ID ", h("b", { class: "mono", text: str(s.id) })),
        h("span", null, "Reference ", h("b", { class: "mono", text: str(s.reference_id) || "-" })),
        h("span", null, "Created ", h("b", null, timeEl(s.created_at))),
        s.submitted_at ? h("span", null, "Submitted ", h("b", null, timeEl(s.submitted_at))) : null,
        h("span", null, "Completed ", h("b", null, timeEl(s.completed_at))),
        s.status !== "completed" && s.expires_at ? h("span", null, "Expires ", h("b", null, timeEl(s.expires_at))) : null),
      h("div", { class: "actions" },
        h("button", { class: "btn btn-approve", type: "button", text: "Approve", disabled: !reviewable, title: why,
          onclick: () => openReview("approved") }),
        h("button", { class: "btn btn-decline", type: "button", text: "Decline", disabled: !reviewable, title: why,
          onclick: () => openReview("declined") }),
        h("button", { class: "btn", type: "button", text: "Copy JSON", onclick: copyJson }),
        h("div", { class: "legend", "aria-label": "Keyboard shortcuts" },
          h("span", null, h("kbd", { text: "a" }), " approve"),
          h("span", null, h("kbd", { text: "d" }), " decline"),
          h("span", null, h("kbd", { text: "j" }), " / ", h("kbd", { text: "k" }), " next / previous"),
          h("span", null, h("kbd", { text: "Esc" }), " queue"))),
      panelHost);
  }

  function reasonsCard(s) {
    const reasons = sortBy(arr(s.reasons).filter((r) => r && typeof r === "object"), SEVERITY_ORDER, "severity");
    let body;
    if (reasons.length) {
      body = h("ul", { class: "reasons" }, reasons.map((r) => h("li", { class: "sev-" + str(r.severity) },
        statusBadge(r.severity === "fail" || r.severity === "warn" ? r.severity : "info"),
        h("span", { text: str(r.message) || humanize(r.code) }),
        r.code ? h("span", { class: "code mono", text: str(r.code) }) : null)));
    } else {
      body = h("p", { class: "empty", text: s.status === "completed" || s.status === "redacted"
        ? "No reasons recorded." : "No result yet. Status: " + humanize(s.status || "unknown") + "." });
    }
    const fails = reasons.filter((r) => r.severity === "fail").length;
    const warns = reasons.filter((r) => r.severity === "warn").length;
    return card(["Reasons", reasons.length ? h("span", { class: "count", text: fails + " fail, " + warns + " warn" }) : null], body);
  }

  function imageTile(s, name, label) {
    const has = obj(s.images)[name] === true;
    let thumb;
    if (has) {
      const src = api.imageUrl(s.id, name);
      const img = h("img", { src, alt: label, loading: "lazy", decoding: "async" });
      thumb = h("button", { class: "thumb", type: "button", "aria-label": "Open " + label,
        onclick: () => openLightbox(src, label) }, img);
      img.addEventListener("error", () => {
        thumb.replaceChildren("Failed to load");
        thumb.classList.add("none");
        thumb.disabled = true;
      });
    } else {
      thumb = h("div", { class: "thumb none", text: s.status === "redacted" ? "Redacted" : "Not available" });
    }
    return h("figure", null, thumb, h("figcaption", { text: label }));
  }

  function imagesCard(s) {
    return card("Images", h("div", { class: "thumbs" }, IMAGE_NAMES.map(([n, l]) => imageTile(s, n, l))));
  }

  function gauge(sim, review, thr) {
    const pct = (v) => clamp(v, 0, 1) * 100;
    const r = isNum(review) ? pct(review) : null;
    const t = isNum(thr) ? pct(thr) : null;
    const g = h("div", { class: "gauge", role: "img",
      "aria-label": "Similarity " + fmtScore(sim) + ", review threshold " + fmtScore(review) + ", match threshold " + fmtScore(thr) });
    const lo = r != null ? r : (t != null ? t : 0);
    const hi = t != null ? t : lo;
    const zones = [["z-fail", lo], ["z-warn", Math.max(0, hi - lo)], ["z-pass", Math.max(0, 100 - hi)]];
    zones.forEach(([cls, w]) => { const z = h("div", { class: "zone " + cls }); z.style.width = w + "%"; g.append(z); });
    if (r != null) { const m = h("div", { class: "mark", title: "Review threshold " + fmtScore(review) }); m.style.left = r + "%"; g.append(m); }
    if (t != null) { const m = h("div", { class: "mark thr", title: "Match threshold " + fmtScore(thr) }); m.style.left = t + "%"; g.append(m); }
    if (isNum(sim)) { const n = h("div", { class: "needle", title: "Similarity " + fmtScore(sim) }); n.style.left = pct(sim) + "%"; g.append(n); }
    return h("div", null, g,
      h("div", { class: "gauge-scale" }, h("span", { text: "0" }), h("span", { text: "0.5" }), h("span", { text: "1" })),
      h("div", { class: "gauge-legend" },
        h("span", null, "Dashed line: review threshold"), h("span", null, "Solid line: match threshold"),
        h("span", null, "Bar: similarity")));
  }

  function faceCard(s) {
    const face = obj(s.face);
    const hasFace = hasKeys(face);
    return card("Face match", [
      h("div", { class: "thumbs faces" }, imageTile(s, "front_face", "Face on document"), imageTile(s, "selfie_face", "Face in selfie")),
      hasFace ? [
        h("div", { class: "score-row" },
          h("span", { class: "score", text: fmtScore(face.similarity) }),
          boolBadge(face.match, "Match", "No match"),
          h("span", { class: "muted num", text: "threshold " + fmtScore(face.threshold) + ", review below " + fmtScore(face.review_threshold) })),
        gauge(face.similarity, face.review_threshold, face.threshold),
      ] : h("p", { class: "empty", text: "No face comparison yet." }),
    ]);
  }

  function livenessCard(s) {
    const l = obj(obj(s.face).liveness);
    if (!hasKeys(l)) return card("Liveness", h("p", { class: "empty", text: "No liveness result yet." }));
    const turn = (v) => (isNum(v) ? (v > 0 ? "+" : "") + v.toFixed(2) : null);
    return card("Liveness", kvList([
      ["Passed", boolBadge(l.passed)],
      ["Challenge", l.challenge ? "Turn " + str(l.challenge) : null],
      ["Turn, frontal frame", turn(l.turn_frontal)],
      ["Turn, turned frame", turn(l.turn_turned)],
      ["Turn required", turn(l.required_turn)],
      ["Same person", boolBadge(l.same_person)],
    ]));
  }

  function comparisonCard(s) {
    const rows = sortBy(arr(s.comparison).filter((r) => r && typeof r === "object"), COMPARISON_ORDER, "status");
    if (!rows.length) return card("Front vs barcode", h("p", { class: "empty", text: "No comparison available." }));
    const mism = rows.filter((r) => r.status === "mismatch").length;
    const trs = rows.map((r) => h("tr", {
      class: r.status === "mismatch" ? "row-mismatch" : r.status === "unavailable" ? "row-muted"
        : (r.status === "low_confidence" || r.status === "partial_match") ? "row-warn" : null,
    },
    h("td", { class: "nowrap", text: humanize(r.field) }),
    h("td", { class: "mono val" }, dash(r.front)),
    h("td", { class: "mono val" }, dash(r.barcode)),
    h("td", { class: "nowrap" }, statusBadge(r.status)),
    h("td", { class: "num", text: isNum(r.front_confidence) ? r.front_confidence.toFixed(0) : "-" })));
    return card(["Front vs barcode", h("span", { class: "count", text: mism + " mismatch" + (mism === 1 ? "" : "es") })],
      table(["Field", "Front", "Barcode", "Status", { label: "OCR conf.", num: true }], trs));
  }

  function checksCard(s) {
    const checks = arr(s.checks).filter((c) => c && typeof c === "object");
    if (!checks.length) return card("Checks", h("p", { class: "empty", text: "No checks have run yet." }));
    const groups = CHECK_GROUPS.slice();
    checks.forEach((c) => { const g = str(c.group) || "other"; if (!groups.includes(g)) groups.push(g); });
    const sections = groups.map((g) => {
      const list = sortBy(checks.filter((c) => (str(c.group) || "other") === g), CHECK_ORDER, "status");
      if (!list.length) return null;
      const bad = list.filter((c) => c.status === "fail" || c.status === "error").length;
      const warn = list.filter((c) => c.status === "warn").length;
      return h("div", { class: "check-group" },
        h("h3", null, humanize(g),
          bad ? h("span", { class: "cnt-fail", text: bad + " fail" }) : null,
          warn ? h("span", { class: "cnt-warn", text: warn + " warn" }) : null),
        list.map((c) => h("div", { class: "check" },
          h("div", null, statusBadge(c.status)),
          h("div", { class: "body" },
            h("div", { class: "title", text: str(c.title) || str(c.id) }),
            c.detail ? h("div", { class: "detail", text: str(c.detail) }) : null,
            hasKeys(c.data) || (Array.isArray(c.data) && c.data.length) ? jsonBlock(c.data, "Data") : null))));
    });
    const totals = { fail: 0, warn: 0, pass: 0 };
    checks.forEach((c) => { if (c.status === "fail" || c.status === "error") totals.fail++; else if (c.status === "warn") totals.warn++; else if (c.status === "pass") totals.pass++; });
    return card(["Checks", h("span", { class: "count", text: totals.fail + " fail, " + totals.warn + " warn, " + totals.pass + " pass" })], sections);
  }

  function documentCard(s) {
    const d = obj(s.document);
    if (!hasKeys(d)) return card("Document", h("p", { class: "empty", text: "No document data yet." }));
    const issuer = obj(d.issuer);
    const issuerText = [issuer.name, issuer.state, issuer.country].map(str).filter(Boolean).join(", ");
    const fields = obj(d.fields);
    const keys = FIELD_ORDER.filter((k) => k in fields).concat(Object.keys(fields).filter((k) => !FIELD_ORDER.includes(k)));
    return card("Document", [
      kvList([
        ["Type", d.type ? humanize(d.type) : null],
        ["Issuer", issuerText || null],
        ["IIN", issuer.iin ? h("span", { class: "mono", text: str(issuer.iin) }) : null],
        ["AAMVA version", d.aamva_version],
        ["Age", d.age],
        ["Expired", d.expired === true ? statusBadge("fail", "Expired") : d.expired === false ? statusBadge("pass", "Not expired") : null],
        ["Field source", d.field_source],
      ]),
      keys.length ? h("div", { class: "sub" }, h("h3", { text: "Fields" }),
        table(["Field", "Value"], keys.map((k) => h("tr", null,
          h("td", { class: "nowrap", text: humanize(k) }), h("td", { class: "mono val" }, dash(fields[k])))))) : null,
    ]);
  }

  function aamvaCard(s) {
    const a = obj(s.aamva);
    if (!hasKeys(a)) return card("AAMVA", h("p", { class: "empty", text: "No barcode data yet." }));
    const hd = obj(a.header);
    const findings = sortBy(arr(a.findings).filter((f) => f && typeof f === "object"), SEVERITY_ORDER, "severity");
    const elements = arr(a.elements).filter((e) => e && typeof e === "object");
    return card("AAMVA", [
      hasKeys(hd) ? kvList([
        ["IIN", h("span", { class: "mono", text: str(hd.iin) || "-" })],
        ["AAMVA version", hd.aamva_version],
        ["Jurisdiction version", hd.jurisdiction_version],
        ["Entries", hd.entry_count],
      ]) : null,
      h("div", { class: "sub" }, h("h3", { text: "Findings (" + findings.length + ")" }),
        findings.length ? table(["Severity", "Element", "Message", "Rule", "Reference"], findings.map((f) => h("tr", {
          class: f.severity === "fail" ? "row-mismatch" : f.severity === "warn" ? "row-warn" : null,
        },
        h("td", { class: "nowrap" }, statusBadge(f.severity)),
        h("td", { class: "mono" }, dash(f.element)),
        h("td", { class: "val" }, dash(f.message)),
        h("td", { class: "mono nowrap" }, dash(f.rule)),
        h("td", { class: "val muted" }, dash(f.reference))))) : h("p", { class: "empty", text: "No findings." })),
      elements.length ? h("details", { class: "sub" }, h("summary", { text: "Raw elements (" + elements.length + ")" }),
        table(["ID", "Name", "Value"], elements.map((e) => h("tr", null,
          h("td", { class: "mono", text: str(e.id) }), h("td", null, dash(e.name)), h("td", { class: "mono val" }, dash(e.value)))))) : null,
    ]);
  }

  function mrzCard(s) {
    const m = obj(s.mrz);
    if (m.present !== true) return null;
    const f = obj(m.fields);
    return card("MRZ", [
      kvList([["Format", m.format], ["Check digits", boolBadge(m.check_digits_valid, "Valid", "Invalid")]]),
      hasKeys(f) ? h("div", { class: "sub" }, table(["Field", "Value"], Object.keys(f).map((k) => h("tr", null,
        h("td", { class: "nowrap", text: humanize(k) }), h("td", { class: "mono val" }, dash(f[k])))))) : null,
    ]);
  }

  function consentCard(s) {
    const c = obj(s.consent);
    const meta = s.metadata;
    return card("Consent", [
      hasKeys(c) ? kvList([
        ["Accepted", c.accepted_at ? timeEl(c.accepted_at) : null],
        ["Text version", c.text_version],
        ["IP", c.ip ? h("span", { class: "mono", text: str(c.ip) }) : null],
        ["User agent", c.user_agent ? h("span", { class: "mono", text: str(c.user_agent) }) : null],
      ]) : h("p", { class: "empty", text: "No consent recorded." }),
      hasKeys(meta) ? h("div", { class: "sub" }, jsonBlock(meta, "Metadata")) : null,
    ]);
  }

  function reviewsCard(s) {
    const list = arr(s.reviews).filter((r) => r && typeof r === "object");
    return card("Review history", list.length
      ? table(["When", "Decision", "Reviewer", "Note"], list.map((r) => h("tr", null,
        h("td", { class: "nowrap" }, timeEl(r.created_at)),
        h("td", null, decisionBadge(r.decision)),
        h("td", null, dash(r.reviewer)),
        h("td", { class: "val" }, dash(r.note)))))
      : h("p", { class: "empty", text: "No manual reviews." }));
  }

  function eventsCard(s) {
    const list = arr(s.events).filter((e) => e && typeof e === "object");
    return card("Events", list.length
      ? h("ol", { class: "timeline" }, list.map((e) => h("li", null,
        h("span", { class: "time muted" }, timeEl(e.at)),
        h("div", null, h("span", { class: "mono", text: str(e.type) }),
          hasKeys(e.data) ? jsonBlock(e.data, "Data") : null))))
      : h("p", { class: "empty", text: "No events." }));
  }

  function redactCard(s, setSession, token) {
    const host = h("div");
    const done = s.status === "redacted";
    const btn = h("button", { class: "btn btn-danger", type: "button", text: "Redact personal data", disabled: done });
    btn.addEventListener("click", () => {
      const input = h("input", { type: "text", "aria-label": "Type redact to confirm", autocomplete: "off", spellcheck: "false" });
      const err = h("p", { class: "form-error", role: "alert" });
      const confirm = h("button", { class: "btn btn-danger solid", type: "button", text: "Redact now", disabled: true });
      const cancel = h("button", { class: "btn", type: "button", text: "Cancel", onclick: () => host.replaceChildren() });
      input.addEventListener("input", () => { confirm.disabled = input.value.trim().toLowerCase() !== "redact"; });
      input.addEventListener("keydown", (e) => {
        if (e.key === "Escape") { e.preventDefault(); host.replaceChildren(); }
        else if (e.key === "Enter" && !confirm.disabled) confirm.click();
      });
      confirm.addEventListener("click", async () => {
        confirm.disabled = true;
        err.textContent = "";
        try {
          const res = await api.redact(s.id);
          if (!alive(token)) return;
          setSession(res);
          toast("Personal data redacted.");
        } catch (e) {
          if (e.status === 401) return;
          err.textContent = e.message;
          confirm.disabled = false;
        }
      });
      host.replaceChildren(h("div", { class: "panel panel-fail" },
        h("span", { text: "This deletes the stored images and personal fields. The decision and audit trail are kept. It cannot be undone." }),
        h("label", null, "Type ", h("span", { class: "mono", text: "redact" }), " to confirm"),
        h("div", { class: "row" }, input, confirm, cancel), err));
      input.focus();
    });
    return card("Danger zone", [
      h("p", { class: "muted", text: done ? "Personal data has been redacted." : "Remove images and personal fields from this session." }),
      btn, host,
    ], "danger");
  }

  // ---------------------------------------------------------------- lightbox

  function openLightbox(src, label) {
    closeLightbox();
    let scale = 1, rot = 0, tx = 0, ty = 0;
    const pointers = new Map();
    let pinch = null;

    const img = h("img", { class: "lb-img", src, alt: label, draggable: "false" });
    const stage = h("div", { class: "lb-stage" }, img);
    const zoomLabel = h("span", { class: "lb-zoom", text: "100%" });
    const apply = () => {
      img.style.transform = "translate(" + tx + "px, " + ty + "px) rotate(" + rot + "deg) scale(" + scale + ")";
      zoomLabel.textContent = Math.round(scale * 100) + "%";
    };
    const zoomBy = (f) => { scale = clamp(scale * f, 0.2, 12); apply(); };
    const reset = () => { scale = 1; rot = 0; tx = 0; ty = 0; apply(); };
    const rotate = () => { rot = (rot + 90) % 360; apply(); };

    const btn = (text, title, fn) => h("button", { class: "btn btn-sm", type: "button", text, title, "aria-label": title, onclick: fn });
    const closeBtn = btn("Close", "Close (Esc)", () => closeLightbox());
    const bar = h("div", { class: "lb-bar" },
      h("span", { class: "lb-title", text: label }),
      btn("−", "Zoom out (-)", () => zoomBy(1 / 1.25)), zoomLabel, btn("+", "Zoom in (+)", () => zoomBy(1.25)),
      btn("Rotate", "Rotate 90 degrees (r)", rotate), btn("Reset", "Reset view (0)", reset), closeBtn);
    const overlay = h("div", { class: "lightbox", role: "dialog", "aria-modal": "true", "aria-label": label }, bar, stage);

    stage.addEventListener("wheel", (e) => { e.preventDefault(); zoomBy(e.deltaY < 0 ? 1.12 : 1 / 1.12); }, { passive: false });
    stage.addEventListener("pointerdown", (e) => {
      stage.setPointerCapture(e.pointerId);
      pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
      stage.classList.add("dragging");
      if (pointers.size === 2) {
        const [a, b] = Array.from(pointers.values());
        pinch = { dist: Math.hypot(a.x - b.x, a.y - b.y) || 1, scale };
      }
    });
    stage.addEventListener("pointermove", (e) => {
      const prev = pointers.get(e.pointerId);
      if (!prev) return;
      const cur = { x: e.clientX, y: e.clientY };
      pointers.set(e.pointerId, cur);
      if (pointers.size === 1) {
        tx += cur.x - prev.x;
        ty += cur.y - prev.y;
        apply();
      } else if (pointers.size === 2 && pinch) {
        const [a, b] = Array.from(pointers.values());
        scale = clamp(pinch.scale * (Math.hypot(a.x - b.x, a.y - b.y) / pinch.dist), 0.2, 12);
        apply();
      }
    });
    const up = (e) => {
      pointers.delete(e.pointerId);
      if (pointers.size < 2) pinch = null;
      if (!pointers.size) stage.classList.remove("dragging");
    };
    stage.addEventListener("pointerup", up);
    stage.addEventListener("pointercancel", up);
    stage.addEventListener("dblclick", () => (scale === 1 ? zoomBy(2) : reset()));

    const onKey = (e) => {
      const k = e.key;
      if (k === "Escape") closeLightbox();
      else if (k === "+" || k === "=") zoomBy(1.25);
      else if (k === "-" || k === "_") zoomBy(1 / 1.25);
      else if (k === "r" || k === "R") rotate();
      else if (k === "0") reset();
      else if (k === "Tab") { /* keep focus inside the dialog */
        const items = Array.from(bar.querySelectorAll("button"));
        const i = items.indexOf(document.activeElement);
        const n = items[(i + (e.shiftKey ? -1 : 1) + items.length) % items.length];
        if (n) n.focus();
      } else return;
      e.preventDefault();
      e.stopPropagation();
    };
    document.addEventListener("keydown", onKey, true);

    const prevFocus = document.activeElement;
    state.lightbox = {
      close() {
        document.removeEventListener("keydown", onKey, true);
        overlay.remove();
        state.lightbox = null;
        if (prevFocus && prevFocus.isConnected && prevFocus.focus) prevFocus.focus();
      },
    };
    document.body.append(overlay);
    closeBtn.focus();
  }

  function closeLightbox() {
    if (state.lightbox) state.lightbox.close();
  }

  // ---------------------------------------------------------------- settings

  async function renderSettings(main, token) {
    const loading = h("p", { class: "muted", text: "Loading settings" });
    main.append(h("div", { class: "page-head" }, h("h1", { text: "Settings" })), loading);
    let s;
    try {
      s = obj(await api.settings());
    } catch (e) {
      if (!alive(token) || e.status === 401) return;
      loading.replaceWith(errorBox(e.message, () => router()));
      return;
    }
    if (!alive(token)) return;
    const base = (str(s.base_url) || location.origin).replace(/\/+$/, "");
    const th = obj(s.thresholds);
    const curl = [
      "curl -X POST " + base + "/v1/sessions \\",
      "  -H \"Authorization: Bearer $IDV_SECRET_KEY\" \\",
      "  -H \"Content-Type: application/json\" \\",
      "  -d '{\"reference_id\": \"user_123\", \"redirect_url\": \"https://your.app/done\"}'",
    ].join("\n");
    const embed = [
      "<div id=\"idv\"></div>",
      "<script src=\"" + base + "/embed.js\"></script>",
      "<script>",
      "  const flow = IDV.open({",
      "    url: sessionUrlFromYourServer,   // the `url` from POST /v1/sessions",
      "    container: \"#idv\",               // optional; omit for a full-screen modal",
      "    onEvent: (e) => console.log(e.type),",
      "    onComplete: (e) => { /* poll your own server for the decision */ }",
      "  });",
      "</script>",
    ].join("\n");
    const iframe = "<iframe src=\"SESSION_URL\" allow=\"camera; microphone; fullscreen\"\n        style=\"width:100%;height:720px;border:0\"></iframe>";
    const snippet = (title, text) => h("div", { class: "sub" },
      h("div", { class: "row actions" }, h("h3", { text: title }),
        h("button", { class: "btn btn-sm", type: "button", text: "Copy", onclick: () => copyText(text) })),
      h("pre", { class: "snippet", text }));

    loading.replaceWith(
      card("Configuration", kvList([
        ["API key", s.api_key_masked ? h("span", { class: "mono", text: str(s.api_key_masked) }) : null],
        ["Webhook URL", s.webhook_url ? h("span", { class: "mono", text: str(s.webhook_url) }) : null],
        ["Base URL", h("span", { class: "mono", text: base })],
      ])),
      card("Thresholds", Object.keys(th).length
        ? table(["Name", { label: "Value", num: true }], Object.keys(th).map((k) => h("tr", null,
          h("td", { class: "mono", text: k }),
          h("td", { class: "num mono" }, isNum(th[k]) ? String(th[k]) : dash(th[k])))))
        : h("p", { class: "empty", text: "No thresholds reported." })),
      card("Integration", [
        h("p", { class: "muted", text: "Create a session from your server with the secret key, then load its url in the embed or an iframe. Never send the secret key to a browser." }),
        snippet("Create a session", curl),
        snippet("Embed", embed),
        snippet("Plain iframe", iframe),
      ]));
  }

  // ---------------------------------------------------------------- start

  boot();
})();
