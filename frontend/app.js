"use strict";

/* ════════════════════════════════════════════════════════════════════
   Config — change these when you deploy
   ════════════════════════════════════════════════════════════════════ */
const API_BASE = "http://localhost:8000";                 // where the FastAPI backend runs
const DIALECTS = ["postgresql", "mysql"];                 // values of DbDialect
const SSL_MODES = ["disable", "allow", "prefer", "require", "verify-ca", "verify-full"]; // values of SSLMode — adjust to your enum
const TOKEN_KEY = "sqlagent.token";

/* ════════════════════════════════════════════════════════════════════
   Helpers
   ════════════════════════════════════════════════════════════════════ */
const $ = (sel, root = document) => root.querySelector(sel);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const state = { user: null, dbFilter: "" };

const store = {
  get() { try { return localStorage.getItem(TOKEN_KEY); } catch { return null; } },
  set(v) { try { localStorage.setItem(TOKEN_KEY, v); } catch { /* ignore */ } },
  clear() { try { localStorage.removeItem(TOKEN_KEY); } catch { /* ignore */ } },
};

class ApiError extends Error {
  constructor(status, message, data) { super(message); this.status = status; this.data = data; }
}

function formatDetail(d) {
  if (!d) return "";
  if (typeof d === "string") return d;
  if (Array.isArray(d)) {
    return d.map((x) => {
      const field = (x.loc || []).filter((p) => p !== "body").join(".");
      return field ? `${field}: ${x.msg}` : x.msg;
    }).join("; ");
  }
  return JSON.stringify(d);
}

async function api(path, { method = "GET", body, auth = true } = {}) {
  const headers = {};
  if (body !== undefined) headers["Content-Type"] = "application/json";
  const token = store.get();
  if (auth && token) headers.Authorization = `Bearer ${token}`;
  let res;
  try {
    res = await fetch(API_BASE + path, {
      method, headers, body: body !== undefined ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw new ApiError(0, `Can't reach the server at ${API_BASE}. Check that the backend is running and CORS_ORIGINS includes ${location.origin}.`);
  }
  if (res.status === 204) return null;
  let data = null;
  try { data = await res.json(); } catch { /* no body */ }
  if (!res.ok) {
    if (res.status === 401 && auth) sessionExpired();
    const err = new ApiError(res.status, formatDetail(data?.detail) || res.statusText, data);
    err.headers = res.headers;
    throw err;
  }
  return data;
}

function sessionExpired() {
  store.clear();
  state.user = null;
  toast("Your session has ended. Log in again.", true);
  go("/login");
}

function parseDate(s) {
  if (!s) return null;
  return new Date(/[zZ]$|[+-]\d\d:?\d\d$/.test(s) ? s : s + "Z"); // treat naive timestamps as UTC
}
function timeAgo(s) {
  const d = parseDate(s);
  if (!d || isNaN(d)) return "";
  const secs = Math.round((d - Date.now()) / 1000);
  const rtf = new Intl.RelativeTimeFormat(undefined, { numeric: "auto" });
  for (const [unit, n] of [["day", 86400], ["hour", 3600], ["minute", 60]]) {
    if (Math.abs(secs) >= n) return rtf.format(Math.round(secs / n), unit);
  }
  return "just now";
}
function fullDate(s) {
  const d = parseDate(s);
  return d && !isNaN(d) ? d.toLocaleString() : "never";
}

function toast(msg, bad = false) {
  const el = document.createElement("div");
  el.className = "toast" + (bad ? " bad" : "");
  el.textContent = msg;
  $("#toasts").append(el);
  setTimeout(() => el.remove(), 5000);
}

function showError(el, msg) { el.textContent = msg; el.hidden = false; }

async function busy(btn, label, fn) {
  const original = btn.textContent;
  btn.disabled = true;
  if (label) btn.textContent = label;
  try { return await fn(); }
  finally { btn.disabled = false; btn.textContent = original; }
}

function modal(html, { wide = false } = {}) {
  const d = document.createElement("dialog");
  if (wide) d.className = "wide";
  d.innerHTML = html;
  document.body.append(d);
  d.addEventListener("close", () => d.remove());
  d.showModal();
  return d;
}

function confirmDialog(title, message, action = "Delete") {
  return new Promise((resolve) => {
    const d = modal(`<h2>${esc(title)}</h2><p>${esc(message)}</p>
      <div class="row end"><button value="no" class="small">Cancel</button>
      <button value="yes" class="primary small">${esc(action)}</button></div>`);
    d.addEventListener("click", (e) => {
      const v = e.target.closest("button")?.value;
      if (v) { d.close(); resolve(v === "yes"); }
    });
    d.addEventListener("cancel", () => resolve(false));
  });
}

function go(path) {
  if (location.hash === "#" + path) route();
  else location.hash = path;
}

/* ════════════════════════════════════════════════════════════════════
   Shells
   ════════════════════════════════════════════════════════════════════ */
function authShell(inner) {
  $("#app").innerHTML = `<main class="auth"><div class="auth-card"><h1>SQL Database Agent</h1>${inner}</div></main>`;
}

function shell(active) {
  const nav = [["chat", "Chat"], ["databases", "Databases"], ["settings", "LLM settings"]]
    .map(([k, l]) => `<a href="#/${k}" class="${k === active ? "on" : ""}">${l}</a>`).join("");
  $("#app").innerHTML = `<header class="topbar">
      <a class="brand" href="#/chat">SQL Database Agent</a>
      <nav>${nav}</nav>
      <div class="who"><span>${esc(state.user.email)}</span><button class="link" id="logout">Log out</button></div>
    </header><main id="main"></main>`;
  $("#logout").onclick = () => { store.clear(); state.user = null; go("/login"); };
  return $("#main");
}

const errorBlock = (e) => `<p class="error">${esc(e.message || e)}</p>`;

/* ════════════════════════════════════════════════════════════════════
   Auth views
   ════════════════════════════════════════════════════════════════════ */
function loginView() {
  authShell(`<h2>Log in</h2>
    <form id="f" class="stack">
      <label>Email<input name="email" type="email" required autocomplete="email"></label>
      <label>Password<input name="password" type="password" required autocomplete="current-password"></label>
      <p class="error" id="err" hidden></p>
      <p class="hint" id="resend" hidden>Didn't get the email? <button type="button" class="link" id="resendBtn">Send a new verification link</button></p>
      <button class="primary">Log in</button>
    </form>
    <p class="alt"><a href="#/forgot">Forgot password?</a><a href="#/register">Create account</a></p>`);
  const f = $("#f");
  f.onsubmit = async (e) => {
    e.preventDefault();
    $("#err").hidden = true; $("#resend").hidden = true;
    await busy($("button.primary", f), "Logging in…", async () => {
      try {
        const out = await api("/auth/login", { method: "POST", auth: false,
          body: { email: f.email.value.trim(), password: f.password.value } });
        store.set(out.access_token);
        go("/chat");
      } catch (err) {
        showError($("#err"), err.message);
        if (err.status === 403 && /verified/i.test(err.message)) $("#resend").hidden = false;
      }
    });
  };
  $("#resendBtn").onclick = async () => {
    try {
      const out = await api("/auth/resend-verification", { method: "POST", auth: false, body: { email: f.email.value.trim() } });
      toast(out.message);
    } catch (err) { toast(err.message, true); }
  };
}

function registerView() {
  authShell(`<h2>Create account</h2>
    <form id="f" class="stack">
      <label>Email<input name="email" type="email" required autocomplete="email"></label>
      <label>Password<small>8 to 128 characters</small><input name="password" type="password" minlength="8" maxlength="128" required autocomplete="new-password"></label>
      <p class="error" id="err" hidden></p>
      <button class="primary">Create account</button>
    </form>
    <p class="alt"><a href="#/login">I already have an account</a></p>`);
  const f = $("#f");
  f.onsubmit = async (e) => {
    e.preventDefault();
    $("#err").hidden = true;
    await busy($("button.primary", f), "Creating…", async () => {
      try {
        const out = await api("/auth/register", { method: "POST", auth: false,
          body: { email: f.email.value.trim(), password: f.password.value } });
        authShell(`<h2>Check your email</h2><p class="notice">${esc(out.message)}</p>
          <p class="hint">Running locally without Brevo? The verification link is printed in the backend's console.</p>
          <p class="alt"><a href="#/login">Go to log in</a></p>`);
      } catch (err) { showError($("#err"), err.message); }
    });
  };
}

function forgotView() {
  authShell(`<h2>Reset your password</h2>
    <form id="f" class="stack">
      <label>Email<input name="email" type="email" required autocomplete="email"></label>
      <p class="error" id="err" hidden></p><p class="notice" id="ok" hidden></p>
      <button class="primary">Send reset link</button>
    </form>
    <p class="alt"><a href="#/login">Back to log in</a></p>`);
  const f = $("#f");
  f.onsubmit = async (e) => {
    e.preventDefault();
    $("#err").hidden = true; $("#ok").hidden = true;
    await busy($("button.primary", f), "Sending…", async () => {
      try {
        const out = await api("/auth/forgot-password", { method: "POST", auth: false, body: { email: f.email.value.trim() } });
        showError($("#ok"), out.message);
      } catch (err) { showError($("#err"), err.message); }
    });
  };
}

async function verifyView(query) {
  const token = query.get("token");
  authShell(`<h2>Verifying your email…</h2>`);
  if (!token) { authShell(`<h2>Verification link is incomplete</h2><p class="error">No token found in the link.</p><p class="alt"><a href="#/login">Go to log in</a></p>`); return; }
  try {
    const out = await api("/auth/verify-email", { method: "POST", auth: false, body: { token } });
    authShell(`<h2>Email verified</h2><p class="notice">${esc(out.message)}</p><p class="alt"><a href="#/login">Log in</a></p>`);
  } catch (err) {
    authShell(`<h2>Couldn't verify</h2><p class="error">${esc(err.message)}</p><p class="alt"><a href="#/login">Go to log in and request a new link</a></p>`);
  }
}

function resetView(query) {
  const token = query.get("token");
  if (!token) { authShell(`<h2>Reset link is incomplete</h2><p class="error">No token found in the link.</p><p class="alt"><a href="#/forgot">Request a new link</a></p>`); return; }
  authShell(`<h2>Set a new password</h2>
    <form id="f" class="stack">
      <label>New password<small>8 to 128 characters</small><input name="pw" type="password" minlength="8" maxlength="128" required autocomplete="new-password"></label>
      <label>Confirm password<input name="pw2" type="password" required autocomplete="new-password"></label>
      <p class="error" id="err" hidden></p>
      <button class="primary">Save new password</button>
    </form>`);
  const f = $("#f");
  f.onsubmit = async (e) => {
    e.preventDefault();
    $("#err").hidden = true;
    if (f.pw.value !== f.pw2.value) return showError($("#err"), "The two passwords don't match.");
    await busy($("button.primary", f), "Saving…", async () => {
      try {
        const out = await api("/auth/reset-password", { method: "POST", auth: false, body: { token, new_password: f.pw.value } });
        authShell(`<h2>Password updated</h2><p class="notice">${esc(out.message)}</p><p class="alt"><a href="#/login">Log in</a></p>`);
      } catch (err) { showError($("#err"), err.message); }
    });
  };
}

/* ════════════════════════════════════════════════════════════════════
   Chat
   ════════════════════════════════════════════════════════════════════ */
const ERROR_LABELS = {
  llm_auth: "The LLM rejected your API key. Check it in LLM settings.",
  llm_rate_limit: "The LLM provider is rate limiting you. Try again shortly.",
  db_connection: "Couldn't connect to the database. Test the connection in Databases.",
  internal: "Something went wrong on the server.",
};

function colName(c) {
  if (typeof c === "string") return c;
  if (c && typeof c === "object") return c.name ?? c.column ?? c.key ?? c.label ?? JSON.stringify(c);
  return String(c);
}
function cell(v) {
  if (v === null || v === undefined) return `<td class="null">NULL</td>`;
  const s = typeof v === "object" ? JSON.stringify(v) : String(v);
  return `<td title="${esc(s)}">${esc(s)}</td>`;
}

function runHtml(q) {
  const cols = (q.columns || []).map(colName);
  const rows = q.rows_preview || [];
  let table = "";
  if (cols.length && rows.length) {
    table = `<div class="tablewrap"><table class="result"><thead><tr>${cols.map((c) => `<th>${esc(c)}</th>`).join("")}</tr></thead><tbody>${
      rows.map((r) => `<tr>${(Array.isArray(r) ? r : cols.map((c) => r[c])).map(cell).join("")}</tr>`).join("")}</tbody></table></div>`;
  }
  const bits = [];
  if (q.row_count != null) bits.push(`${q.row_count} row${q.row_count === 1 ? "" : "s"}`);
  if (q.truncated) bits.push(`showing the first ${rows.length}`);
  if (q.duration_ms != null) bits.push(`${q.duration_ms} ms`);
  return `<div class="run">
    <div class="run-head"><span class="pill ${esc(q.status)}">${esc(q.status)}</span>
      <span class="grow">Attempt ${q.attempt}</span>
      <button class="small" data-copy="${esc(q.sql)}">Copy SQL</button></div>
    <pre class="sql">${esc(q.sql)}</pre>
    ${q.error ? `<p class="run-err">${esc(q.error)}</p>` : ""}
    ${table}
    ${bits.length ? `<div class="run-foot">${esc(bits.join(", "))}</div>` : ""}
  </div>`;
}

function messageHtml(m) {
  if (m.role === "user") return `<div class="msg user"><div class="bubble">${esc(m.content)}</div></div>`;
  const runs = [...(m.query_runs || [])].sort((a, b) => a.attempt - b.attempt);
  const final = runs.at(-1);
  const earlier = runs.slice(0, -1);
  const err = m.error_code
    ? `<p class="error">${esc(ERROR_LABELS[m.error_code] || `Error: ${m.error_code}`)}</p>` : "";
  return `<div class="msg assistant">
    ${err}
    ${m.content ? `<div class="answer">${esc(m.content)}</div>` : ""}
    ${final ? runHtml(final) : ""}
    ${earlier.length ? `<details class="earlier"><summary>${earlier.length} earlier attempt${earlier.length > 1 ? "s" : ""}</summary>${earlier.map(runHtml).join("")}</details>` : ""}
  </div>`;
}

async function chatView(convId) {
  const main = shell("chat");
  main.innerHTML = `<div class="chat"><aside class="side" id="side"></aside><section class="thread" id="thread"><p class="muted pad">Loading…</p></section></div>`;

  let dbs, convs, llm;
  try {
    [dbs, convs, llm] = await Promise.all([
      api("/databases"),
      api("/conversations"),
      api("/settings/llm").catch((e) => (e.status === 404 ? null : Promise.reject(e))),
    ]);
  } catch (e) { $("#thread").innerHTML = `<div class="pad">${errorBlock(e)}</div>`; return; }

  const dbName = (id) => dbs.find((d) => d.id === id)?.name ?? "Deleted database";

  function renderSide() {
    const list = convs.filter((c) => !state.dbFilter || c.database_id === state.dbFilter);
    $("#side").innerHTML = `
      <button class="primary block" id="newChat">New chat</button>
      <label><span class="sr">Filter by database</span>
        <select id="dbf"><option value="">All databases</option>${dbs.map((d) =>
          `<option value="${esc(d.id)}" ${d.id === state.dbFilter ? "selected" : ""}>${esc(d.name)}</option>`).join("")}</select></label>
      <ul class="convs">${list.map((c) => `<li><a href="#/chat/${esc(c.id)}" class="${c.id === convId ? "on" : ""}">
          <span class="t">${esc(c.title || "Untitled chat")}</span>
          <span class="d"><span>${esc(dbName(c.database_id))}</span><span>${esc(timeAgo(c.updated_at))}</span></span></a></li>`).join("")
        || `<li class="muted">No chats yet.</li>`}</ul>`;
    $("#dbf").onchange = (e) => { state.dbFilter = e.target.value; renderSide(); };
    $("#newChat").onclick = newChatDialog;
  }

  function newChatDialog() {
    if (!dbs.length) { toast("Add a database first.", true); return go("/databases"); }
    const d = modal(`<h2>New chat</h2>
      <form class="stack" id="ncf">
        <label>Database<select name="db" required>${dbs.map((x) =>
          `<option value="${esc(x.id)}" ${x.id === state.dbFilter ? "selected" : ""}>${esc(x.name)}</option>`).join("")}</select></label>
        <label>Title <small>optional</small><input name="title" maxlength="200"></label>
        <p class="error" id="err" hidden></p>
        <div class="row end"><button type="button" class="small" value="x">Cancel</button><button class="primary small">Start chat</button></div>
      </form>`);
    const f = $("#ncf", d);
    $("button[value=x]", d).onclick = () => d.close();
    f.onsubmit = async (e) => {
      e.preventDefault();
      await busy($("button.primary", f), "Creating…", async () => {
        try {
          const c = await api("/conversations", { method: "POST", body: { database_id: f.db.value, title: f.title.value || null } });
          d.close(); go(`/chat/${c.id}`);
        } catch (err) { showError($("#err", d), err.message); }
      });
    };
  }

  renderSide();

  const thread = $("#thread");
  const llmBanner = llm ? "" : `<p class="banner">No LLM is configured yet, so questions can't be answered. <a href="#/settings">Set one up</a>.</p>`;

  if (!convId) {
    thread.innerHTML = `${llmBanner}<div class="messages"><div class="empty">
      ${dbs.length
        ? `<h3>Ask your database a question</h3><p>Pick a chat on the left or start a new one.</p>`
        : `<h3>Add a database first</h3><p>Chats are tied to a saved database. <a href="#/databases">Add one</a> to get started.</p>`}
      </div></div>`;
    return;
  }

  const conv = convs.find((c) => c.id === convId);
  if (!conv) { thread.innerHTML = `<div class="pad"><p class="error">That conversation doesn't exist.</p></div>`; return; }

  let messages;
  try { messages = await api(`/conversations/${convId}/messages`); }
  catch (e) { thread.innerHTML = `<div class="pad">${errorBlock(e)}</div>`; return; }

  thread.innerHTML = `${llmBanner}
    <div class="thread-head">
      <div style="min-width:0"><h2>${esc(conv.title || "Untitled chat")}</h2><div class="sub">${esc(dbName(conv.database_id))}</div></div>
      <div class="row"><button class="small" id="rename">Rename</button><button class="small danger" id="del">Delete</button></div>
    </div>
    <div class="messages" id="msgs"></div>
    <div class="composer"><form id="ask">
      <textarea name="q" rows="1" maxlength="4000" placeholder="Ask a question about ${esc(dbName(conv.database_id))}…" aria-label="Your question" required></textarea>
      <button class="primary" id="send">Ask</button></form></div>`;

  const msgs = $("#msgs");
  const scroll = () => { msgs.scrollTop = msgs.scrollHeight; };
  const paint = () => {
    msgs.innerHTML = messages.length ? messages.map(messageHtml).join("")
      : `<div class="empty"><h3>No questions yet</h3><p>Try something like "How many orders did we get last month?"</p></div>`;
    scroll();
  };
  paint();

  msgs.addEventListener("click", async (e) => {
    const b = e.target.closest("[data-copy]");
    if (!b) return;
    try { await navigator.clipboard.writeText(b.dataset.copy); toast("SQL copied."); }
    catch { toast("Couldn't copy to the clipboard.", true); }
  });

  $("#rename").onclick = () => {
    const d = modal(`<h2>Rename chat</h2><form class="stack" id="rf">
      <label>Title<input name="t" maxlength="200" required value="${esc(conv.title || "")}"></label>
      <p class="error" id="err" hidden></p>
      <div class="row end"><button type="button" class="small" value="x">Cancel</button><button class="primary small">Save</button></div></form>`);
    $("button[value=x]", d).onclick = () => d.close();
    $("#rf", d).onsubmit = async (e) => {
      e.preventDefault();
      try {
        await api(`/conversations/${convId}`, { method: "PATCH", body: { title: e.target.t.value } });
        d.close(); route();
      } catch (err) { showError($("#err", d), err.message); }
    };
  };
  $("#del").onclick = async () => {
    if (!(await confirmDialog("Delete this chat?", "The conversation and its messages will be removed."))) return;
    try { await api(`/conversations/${convId}`, { method: "DELETE" }); go("/chat"); }
    catch (err) { toast(err.message, true); }
  };

  const form = $("#ask"), box = form.q;
  box.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); form.requestSubmit(); }
  });
  box.addEventListener("input", () => { box.style.height = "auto"; box.style.height = Math.min(box.scrollHeight, 160) + "px"; });

  form.onsubmit = async (e) => {
    e.preventDefault();
    const text = box.value.trim();
    if (!text) return;
    box.value = ""; box.style.height = "auto";
    box.disabled = true; $("#send").disabled = true;
    if (!messages.length) msgs.innerHTML = "";
    msgs.insertAdjacentHTML("beforeend",
      `<div class="msg user"><div class="bubble">${esc(text)}</div></div>
       <div class="msg assistant" id="pending"><span class="pending">Writing and running SQL</span></div>`);
    scroll();
    try {
      const out = await api(`/conversations/${convId}/messages`, { method: "POST", body: { content: text } });
      messages.push(out.user_message, out.assistant_message);
      paint();
      api("/conversations").then((c) => { convs = c; renderSide(); }).catch(() => {});
    } catch (err) {
      $("#pending")?.remove();
      msgs.lastElementChild?.remove(); // optimistic user bubble
      box.value = text;
      toast(err.status === 409 ? `${err.message} Set it up under LLM settings.` : err.message, true);
    } finally {
      box.disabled = false; $("#send").disabled = false; box.focus();
    }
  };
  box.focus();
}

/* ════════════════════════════════════════════════════════════════════
   Databases
   ════════════════════════════════════════════════════════════════════ */
function dbFormHtml(d) {
  const edit = !!d;
  const sel = (arr, cur) => arr.map((v) => `<option ${v === cur ? "selected" : ""}>${esc(v)}</option>`).join("");
  return `<h2>${edit ? "Edit database" : "Add database"}</h2>
    <form id="dbf" class="stack">
      <label>Name<input name="name" required maxlength="100" value="${esc(d?.name)}"></label>
      <label>Description <small>Business context for the LLM, e.g. "orders.status 3 means refunded"</small>
        <textarea name="description" rows="3" maxlength="2000">${esc(d?.description)}</textarea></label>
      <div class="grid2">
        <label>Dialect<select name="dialect">${sel(DIALECTS, d?.dialect)}</select></label>
        <label>SSL mode<select name="ssl_mode">${sel(SSL_MODES, d?.ssl_mode ?? "prefer")}</select></label>
      </div>
      <div class="grid2">
        <label>Host <small>Hostname or IP only, no scheme or port</small><input name="host" required maxlength="255" value="${esc(d?.host)}" placeholder="localhost"></label>
        <label>Port <small>Blank uses the dialect default</small><input name="port" type="number" min="1" max="65535" value="${esc(d?.port)}"></label>
      </div>
      <label>Database name<input name="database_name" required maxlength="255" value="${esc(d?.database_name)}"></label>
      <div class="grid2">
        <label>Username<input name="username" required maxlength="255" autocomplete="off" value="${esc(d?.username)}"></label>
        <label>Password<input name="password" type="password" maxlength="500" autocomplete="new-password"
          placeholder="${edit && d.has_password ? "Leave blank to keep current" : ""}"></label>
      </div>
      ${edit && d.has_password ? `<label class="check"><input type="checkbox" name="remove_pw"> Remove the saved password</label>` : ""}
      <label>Allowed schemas <small>Comma separated. Blank means "public" (PostgreSQL) or the database itself (MySQL)</small>
        <input name="allowed_schemas" value="${esc((d?.allowed_schemas || []).join(", "))}"></label>
      <div class="grid2">
        <label>Row limit<input name="row_limit" type="number" min="1" max="10000" required value="${esc(d?.row_limit ?? 1000)}"></label>
        <label>Query timeout (seconds)<input name="query_timeout_seconds" type="number" min="1" max="120" required value="${esc(d?.query_timeout_seconds ?? 30)}"></label>
      </div>
      <p class="error" id="err" hidden></p>
      <div class="row end"><button type="button" class="small" value="x">Cancel</button><button class="primary small">${edit ? "Save changes" : "Add database"}</button></div>
    </form>`;
}

function openDbForm(existing, done) {
  const d = modal(dbFormHtml(existing));
  $("button[value=x]", d).onclick = () => d.close();
  const f = $("#dbf", d);
  f.onsubmit = async (e) => {
    e.preventDefault();
    const v = {
      name: f.name.value.trim(),
      description: f.description.value.trim() || null,
      dialect: f.dialect.value,
      ssl_mode: f.ssl_mode.value,
      host: f.host.value.trim(),
      database_name: f.database_name.value.trim(),
      username: f.username.value.trim(),
      allowed_schemas: f.allowed_schemas.value.split(",").map((s) => s.trim()).filter(Boolean),
      row_limit: Number(f.row_limit.value),
      query_timeout_seconds: Number(f.query_timeout_seconds.value),
    };
    const portVal = f.port.value ? Number(f.port.value) : undefined;
    await busy($("button.primary", f), "Saving…", async () => {
      try {
        if (!existing) {
          await api("/databases", { method: "POST", body: { ...v, port: portVal, password: f.password.value || null } });
        } else {
          const changes = {};
          for (const [k, val] of Object.entries(v)) {
            const old = existing[k];
            const same = Array.isArray(val) ? val.join(",") === (old || []).join(",") : val === (old ?? null);
            if (!same) changes[k] = val;
          }
          if (portVal !== undefined && portVal !== existing.port) changes.port = portVal;
          if (f.remove_pw?.checked) changes.password = null;
          else if (f.password.value) changes.password = f.password.value;
          if (Object.keys(changes).length) await api(`/databases/${existing.id}`, { method: "PATCH", body: changes });
        }
        d.close(); done();
      } catch (err) { showError($("#err", d), err.message); }
    });
  };
}

async function databasesView() {
  const main = shell("databases");
  main.innerHTML = `<div class="page"><div class="page-head"><h2>Databases</h2><button class="primary" id="add">Add database</button></div><div id="list" class="cards"><p class="muted">Loading…</p></div></div>`;
  $("#add").onclick = () => openDbForm(null, load);
  const list = $("#list");

  async function load() {
    let dbs;
    try { dbs = await api("/databases"); } catch (e) { list.innerHTML = errorBlock(e); return; }
    if (!dbs.length) {
      list.innerHTML = `<div class="card"><h3>No databases yet</h3><p class="muted">Add a PostgreSQL or MySQL database, then ask it questions in plain English.</p></div>`;
      return;
    }
    list.innerHTML = dbs.map((d) => {
      const status = d.last_test_ok === null ? `<span class="pill">Not tested</span>`
        : d.last_test_ok ? `<span class="pill ok">Connected</span>` : `<span class="pill fail">Failed</span>`;
      return `<article class="card dbcard" data-id="${esc(d.id)}">
        <h3>${esc(d.name)} ${status}</h3>
        <div class="meta">${esc(d.dialect)}://${esc(d.username)}@${esc(d.host)}:${d.port}/${esc(d.database_name)}</div>
        ${d.description ? `<p class="facts">${esc(d.description)}</p>` : ""}
        <p class="facts">Schema loaded: ${d.schema_refreshed_at ? esc(timeAgo(d.schema_refreshed_at)) : "not yet"}.
          Row limit ${d.row_limit}, timeout ${d.query_timeout_seconds}s.</p>
        ${d.last_test_ok === false && d.last_test_error ? `<p class="err">${esc(d.last_test_error)}</p>` : ""}
        <div class="actions">
          <button class="small" data-a="test">Test connection</button>
          <button class="small" data-a="refresh">Refresh schema</button>
          <button class="small" data-a="schema" ${d.schema_refreshed_at ? "" : "disabled"}>View schema</button>
          <button class="small" data-a="chat">Start chat</button>
          <button class="small" data-a="edit">Edit</button>
          <button class="small danger" data-a="delete">Delete</button>
        </div></article>`;
    }).join("");
    list._dbs = dbs;
  }

  list.onclick = async (e) => {
    const btn = e.target.closest("button[data-a]");
    if (!btn) return;
    const id = btn.closest("[data-id]").dataset.id;
    const d = list._dbs.find((x) => x.id === id);
    const a = btn.dataset.a;
    try {
      if (a === "test") {
        await busy(btn, "Testing…", async () => {
          const r = await api(`/databases/${id}/test`, { method: "POST" });
          toast(r.ok ? `Connected${r.server_version ? ` (${r.server_version})` : ""} in ${r.latency_ms} ms.` : `Connection failed: ${r.error}`, !r.ok);
        });
        load();
      } else if (a === "refresh") {
        await busy(btn, "Refreshing…", () => api(`/databases/${id}/refresh-schema`, { method: "POST" }));
        toast("Schema refreshed."); load();
      } else if (a === "schema") {
        const s = await api(`/databases/${id}/schema`);
        modal(`<h2>Schema for ${esc(d.name)}</h2><p class="hint">Refreshed ${esc(fullDate(s.refreshed_at))}</p>
          <pre class="json">${esc(JSON.stringify(s.snapshot, null, 2))}</pre>
          <div class="row end"><form method="dialog"><button class="small">Close</button></form></div>`, { wide: true });
      } else if (a === "chat") {
        const c = await api("/conversations", { method: "POST", body: { database_id: id, title: null } });
        go(`/chat/${c.id}`);
      } else if (a === "edit") {
        openDbForm(d, load);
      } else if (a === "delete") {
        if (await confirmDialog(`Delete "${d.name}"?`, "The saved connection will be removed. Its chats may be removed too.")) {
          await api(`/databases/${id}`, { method: "DELETE" });
          toast("Database deleted."); load();
        }
      }
    } catch (err) { toast(err.message, true); }
  };
  load();
}

/* ════════════════════════════════════════════════════════════════════
   LLM settings
   ════════════════════════════════════════════════════════════════════ */
async function settingsView() {
  const main = shell("settings");
  main.innerHTML = `<div class="page"><div class="page-head"><h2>LLM settings</h2></div><div id="body"><p class="muted">Loading…</p></div></div>`;
  let providers, cur;
  try {
    [providers, cur] = await Promise.all([
      api("/settings/llm/providers"),
      api("/settings/llm").catch((e) => (e.status === 404 ? null : Promise.reject(e))),
    ]);
  } catch (e) { $("#body").innerHTML = errorBlock(e); return; }

  const names = Object.keys(providers);
  $("#body").innerHTML = `<div class="card"><form id="f" class="stack">
      <p class="hint">${cur ? `Currently using <b>${esc(cur.provider)}</b> / <b>${esc(cur.model)}</b>, key ${esc(cur.api_key_hint)}, updated ${esc(timeAgo(cur.updated_at))}.`
        : "Choose the model that will write SQL for you. Your key is stored encrypted and is never shown again."}</p>
      <label>Provider<select name="provider">${names.map((n) => `<option ${n === cur?.provider ? "selected" : ""}>${esc(n)}</option>`).join("")}</select></label>
      <label>Model <small>Pick a suggestion or type any model id</small>
        <input name="model" list="models" required maxlength="120" value="${esc(cur?.model)}"><datalist id="models"></datalist></label>
      <label>API key <small id="keyhint"></small>
        <input name="api_key" type="password" minlength="8" maxlength="500" autocomplete="new-password"></label>
      <p class="error" id="err" hidden></p><p class="notice" id="ok" hidden></p>
      <div class="row"><button class="primary" id="save">Save settings</button>
        <button type="button" id="test" ${cur ? "" : "disabled"}>Test saved settings</button>
        ${cur ? `<button type="button" class="danger" id="remove">Remove</button>` : ""}</div>
    </form></div>`;

  const f = $("#f");
  const fillModels = () => {
    $("#models").innerHTML = (providers[f.provider.value] || []).map((m) => `<option value="${esc(m)}">`).join("");
    if (!f.model.value) f.model.value = (providers[f.provider.value] || [])[0] || "";
    const need = !cur || cur.provider !== f.provider.value;
    $("#keyhint").textContent = need ? "Required" : "Leave blank to keep the stored key";
    f.api_key.required = need;
  };
  f.provider.onchange = () => { if (cur && cur.provider !== f.provider.value) f.model.value = ""; fillModels(); };
  fillModels();

  f.onsubmit = async (e) => {
    e.preventDefault();
    $("#err").hidden = true; $("#ok").hidden = true;
    await busy($("#save"), "Saving…", async () => {
      try {
        const body = { provider: f.provider.value, model: f.model.value.trim() };
        if (f.api_key.value.trim()) body.api_key = f.api_key.value.trim();
        await api("/settings/llm", { method: "PUT", body });
        toast("LLM settings saved."); settingsView();
      } catch (err) { showError($("#err"), err.message); }
    });
  };
  $("#test").onclick = async (e) => {
    $("#err").hidden = true; $("#ok").hidden = true;
    await busy(e.target, "Testing…", async () => {
      try {
        const r = await api("/settings/llm/test", { method: "POST" });
        if (r.ok) showError($("#ok"), `${r.provider} / ${r.model} responded correctly.`);
        else showError($("#err"), r.error || "The test failed.");
      } catch (err) { showError($("#err"), err.message); }
    });
  };
  $("#remove")?.addEventListener("click", async () => {
    if (!(await confirmDialog("Remove LLM settings?", "You won't be able to ask questions until you set them up again.", "Remove"))) return;
    try { await api("/settings/llm", { method: "DELETE" }); toast("LLM settings removed."); settingsView(); }
    catch (err) { toast(err.message, true); }
  });
}

/* ════════════════════════════════════════════════════════════════════
   Router (hash based, matches the links email_service.py builds:
   #/verify?token=…  and  #/reset?token=…)
   ════════════════════════════════════════════════════════════════════ */
const PUBLIC = new Set(["login", "register", "forgot", "verify", "reset"]);

async function route() {
  const raw = location.hash.slice(1) || "/";
  const [path, qs] = raw.split("?");
  const parts = path.split("/").filter(Boolean);
  const query = new URLSearchParams(qs || "");
  const page = parts[0] || "chat";

  // These two work whether or not you're logged in (the person arrives from an email).
  if (page === "verify") return verifyView(query);
  if (page === "reset") return resetView(query);

  if (!store.get()) {
    if (!PUBLIC.has(page)) return go("/login");
    return ({ login: loginView, register: registerView, forgot: forgotView }[page] || loginView)();
  }

  if (!state.user) {
    try { state.user = await api("/auth/me"); }
    catch (e) {
      if (e.status !== 401) { authShell(`<h2>Can't load your account</h2>${errorBlock(e)}<p class="alt"><button class="link" onclick="location.reload()">Retry</button></p>`); }
      return;
    }
  }
  if (PUBLIC.has(page)) return go("/chat");

  if (page === "chat") return chatView(parts[1]);
  if (page === "databases") return databasesView();
  if (page === "settings") return settingsView();
  go("/chat");
}

window.addEventListener("hashchange", route);
route();