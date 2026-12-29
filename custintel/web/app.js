// Customer Intelligence web app. No build step, no outside scripts.
// Everything from the server is put on the page as text (never as HTML), so a customer
// name like <script> shows as those characters and does nothing.

const app = document.getElementById("app");
const state = { token: sessionStorage.getItem("ci_token"), me: null, ws: sessionStorage.getItem("ci_ws"), role: null };
const RANK = { viewer: 0, agent: 1, manager: 2, owner: 3 };
const naira = new Intl.NumberFormat("en-NG", { style: "currency", currency: "NGN", maximumFractionDigits: 0 });
const num = new Intl.NumberFormat("en-NG");
const pct = (x) => `${Math.round(x * 100)}%`;
const SAFE_LINK = /^(https:\/\/wa\.me\/|tel:\+|mailto:)/;

// ---- small helpers ---------------------------------------------------------------------

function h(tag, props = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") el.className = v;
    else if (k === "style") el.style.cssText = v;  // set through the page's script, which the security policy allows
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "href") { if (typeof v === "string" && (v.startsWith("#") || SAFE_LINK.test(v))) el.setAttribute("href", v); }
    else el.setAttribute(k, v === true ? "" : String(v));
  }
  for (const kid of kids.flat(Infinity)) {
    if (kid === null || kid === undefined || kid === false) continue;
    el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  }
  return el;
}
const can = (role) => RANK[state.role] >= RANK[role];
function riskClass(p) { return p >= 0.6 ? "high" : p >= 0.35 ? "mid" : "low"; }
function riskCell(p) { return h("span", { class: `risk ${riskClass(p)}` }, pct(p)); }
function notice(kind, ...kids) { return h("div", { class: `notice ${kind}`, role: kind === "bad" ? "alert" : "status" }, ...kids); }
function field(labelText, input, hint) {
  const id = input.id || `f${Math.random().toString(36).slice(2, 8)}`;
  input.id = id;
  return h("div", { class: "field" }, h("label", { for: id }, labelText), input, hint ? h("div", { class: "hint" }, hint) : null);
}
function card(...kids) { return h("section", { class: "card" }, ...kids); }
function stat(label, value, note) {
  return h("div", { class: "card stat" }, h("div", { class: "label" }, label), h("div", { class: "value" }, value),
    note ? h("div", { class: "note" }, note) : null);
}
function busy(button, fn) {
  return async (e) => {
    e && e.preventDefault();
    const was = button.textContent;
    button.disabled = true;
    button.textContent = "Working…";
    try { await fn(); } finally { button.disabled = false; button.textContent = was; }
  };
}
function errText(err) { return err && err.message ? err.message : "Something went wrong. Please try again."; }

class ApiError extends Error {
  constructor(status, detail) {
    super(typeof detail === "string" ? detail : (detail && detail.message) || "Something went wrong. Please try again.");
    this.status = status; this.detail = detail;
  }
}

async function api(method, path, { json, body, blob } = {}) {
  const headers = {};
  if (state.token) headers.Authorization = `Bearer ${state.token}`;
  if (state.ws) headers["X-Workspace-Id"] = state.ws;
  if (json !== undefined) { headers["Content-Type"] = "application/json"; body = JSON.stringify(json); }
  const res = await fetch(path, { method, headers, body, credentials: "omit", cache: "no-store" });
  if (res.status === 401 && state.token && !path.startsWith("/v1/auth/")) { signOut("Your session ended. Please sign in again."); throw new ApiError(401, "Signed out"); }
  if (blob && res.ok) return res;
  if (res.status === 204) return null;
  let data = null;
  try { data = await res.json(); } catch { data = null; }
  if (!res.ok) {
    let detail = data && data.detail;
    if (Array.isArray(detail)) detail = "Please check what you typed.";
    throw new ApiError(res.status, detail || `Request failed (${res.status}).`);
  }
  return data;
}

async function download(path, fallbackName) {
  const res = await api("GET", path, { blob: true });
  const disp = res.headers.get("Content-Disposition") || "";
  const m = disp.match(/filename="([^"]+)"/);
  const url = URL.createObjectURL(await res.blob());
  const a = h("a", {});
  a.href = url; a.download = m ? m[1] : fallbackName;
  document.body.append(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

// ---- session -----------------------------------------------------------------------------

function saveSession(token, workspaces) {
  state.token = token;
  sessionStorage.setItem("ci_token", token);
  if (workspaces && workspaces.length && !workspaces.some((w) => w.id === state.ws)) setWorkspace(workspaces[0].id);
}
function setWorkspace(id) { state.ws = id; sessionStorage.setItem("ci_ws", id); }
function signOut(message) {
  const token = state.token;
  state.token = null; state.me = null; state.role = null;
  sessionStorage.removeItem("ci_token");
  if (token) fetch("/v1/auth/logout", { method: "POST", headers: { Authorization: `Bearer ${token}` } }).catch(() => {});
  location.hash = "#/";
  renderAuth("login", message);
}

// ---- sign-in screens ---------------------------------------------------------------------

function authFrame(title, ...kids) {
  app.replaceChildren(h("div", { class: "auth" },
    h("div", { class: "brand" }, h("img", { src: "/static/icon.svg", alt: "" }), "Customer Intelligence"),
    card(h("h1", {}, title), ...kids)));
}

function renderAuth(mode = "login", message) {
  const email = h("input", { type: "email", autocomplete: "email", required: true, maxlength: 254 });
  const password = h("input", { type: "password", autocomplete: mode === "signup" ? "new-password" : "current-password", required: true, maxlength: 200 });
  const business = h("input", { type: "text", autocomplete: "organization", required: true, maxlength: 120 });
  const out = h("div");
  const button = h("button", { type: "submit" }, mode === "signup" ? "Create account" : mode === "forgot" ? "Send the link" : "Sign in");
  const form = h("form", {},
    message ? notice("info", message) : null, out,
    mode === "signup" ? field("Business name", business) : null,
    field("Email", email),
    mode !== "forgot" ? field("Password", password, mode === "signup" ? "At least 10 characters." : null) : null,
    button);
  form.addEventListener("submit", busy(button, async () => {
    out.replaceChildren();
    try {
      if (mode === "forgot") {
        const r = await api("POST", "/v1/auth/password-reset", { json: { email: email.value } });
        out.replaceChildren(notice("good", r.detail || "If an account uses that email, a link is on its way."));
        return;
      }
      const path = mode === "signup" ? "/v1/auth/signup" : "/v1/auth/login";
      const payload = { email: email.value, password: password.value };
      if (mode === "signup") payload.business_name = business.value;
      const r = await api("POST", path, { json: payload });
      saveSession(r.token, r.workspaces);
      location.hash = "#/overview";
      await start();
    } catch (err) { out.replaceChildren(notice("bad", errText(err))); }
  }));
  const links = {
    login: [["Forgot your password?", "forgot"], ["New here? Create an account", "signup"]],
    signup: [["Already have an account? Sign in", "login"]],
    forgot: [["Back to sign in", "login"]],
  }[mode];
  authFrame(mode === "signup" ? "Create your business account" : mode === "forgot" ? "Reset your password" : "Sign in",
    form, h("div", { class: "switch" }, links.map(([t, m], i) => [i ? " · " : "", h("button", { class: "link", type: "button", onclick: () => renderAuth(m) }, t)])));
}

async function handleEmailLink(kind, token) {
  history.replaceState(null, "", location.pathname);  // keep the one-time token out of the address bar
  const out = h("div");
  if (kind === "verify") {
    try {
      const r = await api("POST", "/v1/auth/verify-email/confirm", { json: { token } });
      if (state.token) { location.hash = "#/overview"; await start(); } else renderAuth("login", `${r.detail} Sign in to carry on.`);
    }
    catch (err) { renderAuth("login", errText(err)); }
    return;
  }
  const password = h("input", { type: "password", autocomplete: "new-password", maxlength: 200 });
  const button = h("button", { type: "submit" }, kind === "reset" ? "Save new password" : "Join");
  const form = h("form", {}, out,
    field(kind === "reset" ? "New password" : "Choose a password", password,
      kind === "reset" ? "At least 10 characters." : "Only needed if you don't have an account yet. At least 10 characters."),
    button);
  form.addEventListener("submit", busy(button, async () => {
    try {
      if (kind === "reset") {
        await api("POST", "/v1/auth/password-reset/confirm", { json: { token, password: password.value } });
        renderAuth("login", "Your password is changed. Sign in with the new one.");
      } else {
        const r = await api("POST", "/v1/invites/accept", { json: { token, password: password.value || null } });
        if (r.token) { saveSession(r.token, [r.workspace]); setWorkspace(r.workspace.id); location.hash = "#/overview"; await start(); }
        else renderAuth("login", r.detail);
      }
    } catch (err) { out.replaceChildren(notice("bad", errText(err))); }
  }));
  authFrame(kind === "reset" ? "Choose a new password" : "Join your team", form);
}

// ---- the signed-in frame -----------------------------------------------------------------

const PAGES = [
  ["overview", "Overview", "viewer"], ["data", "Your data", "viewer"], ["model", "Model", "viewer"],
  ["customers", "Customers", "viewer"], ["call-list", "Call list", "viewer"], ["campaigns", "Campaigns", "viewer"],
  ["my-calls", "My calls", "agent"], ["team", "Team", "viewer"], ["plan", "Plan", "viewer"], ["account", "Account", "viewer"],
];

async function start() {
  if (!state.token) return renderAuth("login");
  try { state.me = await api("GET", "/v1/me"); } catch { return; }
  const workspaces = state.me.workspaces;
  if (!workspaces.length) { state.role = null; return renderNoWorkspace(); }
  if (!workspaces.some((w) => w.id === state.ws)) setWorkspace(workspaces[0].id);
  state.role = workspaces.find((w) => w.id === state.ws).role;
  route();
}

function frame(pageId, ...content) {
  const ws = state.me.workspaces.find((w) => w.id === state.ws);
  const picker = state.me.workspaces.length > 1
    ? h("select", { "aria-label": "Business", onchange: (e) => { setWorkspace(e.target.value); start(); } },
      state.me.workspaces.map((w) => { const o = h("option", { value: w.id }, w.name); if (w.id === state.ws) o.selected = true; return o; }))
    : null;
  const nav = h("nav", { class: "nav", "aria-label": "Main" },
    PAGES.filter(([, , role]) => can(role)).map(([id, label]) =>
      h("a", { href: `#/${id}`, "aria-current": id === pageId ? "page" : null }, label)));
  app.replaceChildren(h("div", { class: "shell" },
    h("aside", { class: "side" },
      h("div", { class: "brand" }, h("img", { src: "/static/icon.svg", alt: "" }), ws ? ws.name : "Customer Intelligence"),
      picker ? h("div", { class: "field" }, picker) : null,
      nav,
      h("div", { class: "who" }, h("div", { class: "muted" }, state.me.user.email), h("div", { class: "muted" }, `Role: ${state.role}`),
        h("button", { class: "link", onclick: () => signOut() }, "Sign out"))),
    h("main", { class: "main", id: "main" }, ...content)));
}

function head(title, sub, ...actions) {
  return h("div", { class: "page-head" }, h("div", {}, h("h1", {}, title), sub ? h("p", { class: "muted" }, sub) : null),
    actions.length ? h("div", { class: "actions" }, ...actions) : null);
}

function staleNotice(status) {
  if (!status || !status.stale) return null;
  const refresh = can("manager") ? h("button", { class: "secondary" }, "Refresh scores") : null;
  if (refresh) refresh.addEventListener("click", busy(refresh, async () => { await api("POST", "/v1/scores/refresh"); route(); }));
  return notice("warn", h("strong", {}, "These scores are out of date."), h("ul", {}, status.stale_reasons.map((r) => h("li", {}, r))),
    refresh ? h("div", { style: "margin-top:8px" }, refresh) : null);
}

async function loadPage(pageId, render) {
  frame(pageId, h("p", { class: "muted" }, "Loading…"));
  try { await render(document.getElementById("main")); }
  catch (err) { if (err.status !== 401) document.getElementById("main").replaceChildren(notice("bad", errText(err))); }
}

function route() {
  // Back from Paystack's checkout: ?reference=ci_... on the address. Check it, then tidy the address.
  const ref = new URLSearchParams(location.search).get("reference");
  if (ref && /^ci_[0-9a-f]{24}$/.test(ref)) {
    history.replaceState(null, "", "/#/plan");
    sessionStorage.setItem("ci_paid_ref", ref);
  }
  const hash = location.hash;
  const link = hash.match(/^#(reset|verify|invite)=([A-Za-z0-9_\-.]{10,200})$/);
  if (link) return handleEmailLink(link[1], link[2]);
  if (!state.token) return renderAuth("login");
  if (!state.me) return start();
  const page = (hash.match(/^#\/([a-z-]+)/) || [])[1] || "overview";
  const rest = hash.split("/").slice(2);
  const renderers = {
    overview: pageOverview, data: pageData, model: pageModel, customers: () => pageCustomers(rest[0]),
    "call-list": pageCallList, campaigns: () => pageCampaigns(rest[0]), "my-calls": pageMyCalls, team: pageTeam, plan: pagePlan,
    account: pageAccount,
  };
  const found = PAGES.find(([id, , role]) => id === page && can(role));
  return loadPage(found ? page : "overview", renderers[found ? page : "overview"]);
}

function renderNoWorkspace() {
  const name = h("input", { type: "text", maxlength: 120, required: true });
  const out = h("div");
  const button = h("button", { type: "submit" }, "Create");
  const form = h("form", {}, out, field("Business name", name), button);
  form.addEventListener("submit", busy(button, async () => {
    try { const ws = await api("POST", "/v1/workspaces", { json: { name: name.value } }); setWorkspace(ws.id); await start(); }
    catch (err) { out.replaceChildren(notice("bad", errText(err))); }
  }));
  authFrame("Add a business", h("p", { class: "muted" }, "You're not part of a business yet. Create one, or ask a colleague to invite you."), form,
    h("div", { class: "switch" }, h("button", { class: "link", onclick: () => signOut() }, "Sign out")));
}

// ---- Overview ----------------------------------------------------------------------------

async function pageOverview(main) {
  const data = await api("GET", "/v1/data");
  const t = data.tables;
  let seg = null, card_ = null;
  if (data.model) {
    [seg, card_] = await Promise.all([api("GET", "/v1/segments").catch(() => null), api("GET", "/v1/model/scorecard").catch(() => null)]);
  }
  const steps = h("ol", { class: "steps" },
    h("li", { class: t.transactions.rows ? "done" : "" }, "Upload your sales. ", h("a", { href: "#/data" }, "Go to Your data")),
    h("li", { class: t.customers.rows ? "done" : "" }, "Add your customer list and complaints, if you have them (optional)."),
    h("li", { class: data.model ? "done" : "" }, "Train a model on your own history. ", h("a", { href: "#/model" }, "Go to Model")),
    h("li", {}, "Start a campaign from the call list and record what happened. ", h("a", { href: "#/campaigns" }, "Go to Campaigns")));
  const content = [head("Overview", "Who is about to stop buying, what they're worth, and who to call first.")];
  if (seg) {
    content.push(staleNotice(seg.status));
    content.push(h("div", { class: "grid three" },
      stat("Customers scored", num.format(seg.customers), `As of ${seg.status.scored_as_of}`),
      stat("Expected to stop buying", num.format(seg.expected_leavers), "in the next 90 days"),
      stat("Value at risk", naira.format(seg.value_at_risk_ngn), "a year, if nothing is done")));
    content.push(card(h("h2", {}, "Where the money at risk is"), segmentTable(seg.segments)));
  } else {
    content.push(card(h("h2", {}, "Getting started"), steps));
    if (can("manager") && !t.transactions.rows) {
      const sample = h("button", { class: "secondary" }, "Try it with a made-up shop");
      sample.addEventListener("click", busy(sample, async () => {
        await api("POST", "/v1/data/sample"); await api("POST", "/v1/model/train"); route();
      }));
      content.push(card(h("h2", {}, "Just looking?"), h("p", { class: "muted" }, "Load a made-up Nigerian shop with 3,000 customers and train a model on it, so you can see every screen. You can replace it with your own data later."), sample));
    }
  }
  if (card_) content.push(card(h("h2", {}, "How well the model did on your history"), scorecardSummary(card_), h("a", { href: "#/model" }, "See the full scorecard")));
  main.replaceChildren(...content.filter(Boolean));
}

function segmentTable(segments) {
  const max = Math.max(...segments.map((s) => s.value_at_risk_ngn), 1);
  return h("div", { class: "table-wrap" }, h("table", {},
    h("thead", {}, h("tr", {}, h("th", {}, "Segment"), h("th", { class: "num" }, "Customers"), h("th", { class: "num" }, "Avg. chance of stopping"),
      h("th", { class: "num" }, "Value at risk"), h("th", { class: "hide-phone" }, ""))),
    h("tbody", {}, segments.map((s) => h("tr", { class: "clickable", onclick: () => { location.hash = `#/customers?segment=${encodeURIComponent(s.segment)}`; } },
      h("td", {}, s.segment), h("td", { class: "num" }, num.format(s.customers)), h("td", { class: "num" }, riskCell(s.average_chance_of_stopping)),
      h("td", { class: "num" }, naira.format(s.value_at_risk_ngn)),
      h("td", { class: "hide-phone" }, h("div", { class: "bar" }, h("span", { style: `width:${Math.round((s.value_at_risk_ngn / max) * 100)}%` }))))))));
}

function scorecardSummary(c) {
  return h("div", { class: "grid three" },
    stat("Finds leavers", `${c.model.pr_auc.toFixed(2)}`, `PR-AUC; picking at random scores ${c.random_pick_pr_auc.toFixed(2)}`),
    stat("Checked on", num.format(c.test_customers), `customers as of ${c.test_date}`),
    stat("Of whom stopped", pct(c.test_stop_rate), "in the next 90 days"));
}

// ---- Your data ---------------------------------------------------------------------------

const TABLES = [
  ["transactions", "Sales", "Required. Customer, date and amount; payment method if you have it."],
  ["customers", "Customer list", "Optional. Customer, plus name, phone, email, city, how they found you, loyalty member."],
  ["interactions", "Complaints, late deliveries, refunds", "Optional. Customer, date and what happened, in your own words."],
];

async function pageData(main) {
  const data = await api("GET", "/v1/data");
  const cards = TABLES.map(([kind, title, help]) => {
    const info = data.tables[kind];
    const summary = info.rows
      ? `${num.format(info.rows)} rows${info.from ? `, ${info.from} to ${info.to}` : ""}${info.revenue_ngn ? `, ${naira.format(info.revenue_ngn)}` : ""}`
      : "Nothing uploaded yet.";
    return card(h("h2", {}, title), h("p", { class: "muted small" }, help), h("p", {}, summary), can("manager") ? uploader(kind, info.rows) : null);
  });
  main.replaceChildren(head("Your data", "CSV or Excel files, as they come out of your till or shop system. Up to 20 MB each."),
    data.model ? notice("info", "After uploading, refresh the scores on the Customers page, or train again on Model.") : null, ...cards);
}

function uploader(kind, hasRows) {
  const file = h("input", { type: "file", accept: ".csv,.txt,.xlsx,text/csv" });
  const mode = h("select", {}, h("option", { value: "add" }, "Add to what's there"), h("option", { value: "replace" }, "Replace what's there"));
  const out = h("div");
  const check = h("button", { class: "secondary", type: "button" }, "Check the file");
  const save = h("button", { type: "button", disabled: true }, "Save");
  let bytes = null;
  file.addEventListener("change", () => { save.disabled = true; out.replaceChildren(); bytes = null; });
  check.addEventListener("click", busy(check, async () => {
    out.replaceChildren();
    const f = file.files[0];
    if (!f) return out.replaceChildren(notice("warn", "Choose a file first."));
    if (f.size > 20 * 1024 * 1024) return out.replaceChildren(notice("bad", "The file is larger than 20 MB. Split it and upload the parts."));
    bytes = await f.arrayBuffer();
    try {
      const r = await api("POST", `/v1/data/${kind}/preview`, { body: bytes });
      out.replaceChildren(previewView(r));
      save.disabled = r.rows_ok === 0;
    } catch (err) { out.replaceChildren(notice("bad", errText(err))); }
  }));
  save.addEventListener("click", busy(save, async () => {
    try {
      const r = await api("PUT", `/v1/data/${kind}?mode=${mode.value}`, { body: bytes });
      out.replaceChildren(notice("good", `Saved ${num.format(r.saved)} new rows (${num.format(r.total)} in all).${r.already_there ? ` ${num.format(r.already_there)} were already there.` : ""}`));
      save.disabled = true;
      setTimeout(route, 1200);
    } catch (err) { out.replaceChildren(notice("bad", errText(err))); }
  }));
  const remove = hasRows ? h("button", { class: "danger", type: "button" }, "Remove") : null;
  if (remove) remove.addEventListener("click", busy(remove, async () => {
    if (!confirm("Remove this table? This can't be undone.")) return;
    await api("DELETE", `/v1/data/${kind}`); route();
  }));
  return h("div", {}, h("div", { class: "row" }, h("div", { class: "field" }, file), h("div", { class: "field" }, mode)),
    h("div", { class: "actions", style: "margin-top:10px" }, check, save, remove), out);
}

function previewView(r) {
  const cols = Object.keys(r.sample[0] || {});
  return h("div", { style: "margin-top:12px" },
    notice(r.rows_skipped ? "warn" : "good", `${num.format(r.rows_ok)} rows can be saved.`,
      r.rows_skipped ? [` ${num.format(r.rows_skipped)} can't:`, h("ul", {}, Object.entries(r.skipped_by_reason).map(([k, v]) => h("li", {}, `${num.format(v)} × ${k}`)))] : null),
    h("p", { class: "small muted" }, "Columns used: ", Object.entries(r.columns_used).map(([k, v], i) => `${i ? ", " : ""}${v} → ${k}`).join("")),
    r.customers_merged || r.item_rows_folded ? h("p", { class: "small" },
      r.customers_merged ? `${num.format(r.customers_merged)} customers were written more than one way (like 0803… and +234 803…) and are counted once. ` : "",
      r.item_rows_folded ? `${num.format(r.item_rows_folded)} item rows were added into their orders, so each order counts once.` : "") : null,
    r.date_order === "mdy" ? notice("warn", "Dates in this file are month-first (like 12/29/2026), so 03/04 is read as 4 March.") : null,
    cols.length ? h("div", { class: "table-wrap" }, h("table", {}, h("thead", {}, h("tr", {}, cols.map((c) => h("th", {}, c)))),
      h("tbody", {}, r.sample.map((row) => h("tr", {}, cols.map((c) => h("td", {}, row[c] === null ? "" : row[c]))))))) : null,
    r.skipped_lines.length ? h("details", {}, h("summary", {}, "Rows left out"),
      h("ul", { class: "small" }, r.skipped_lines.map((s) => h("li", {}, `Line ${s.line}: ${s.reason}`)))) : null);
}

// ---- Model -------------------------------------------------------------------------------

async function pageModel(main) {
  let c = null;
  try { c = await api("GET", "/v1/model/scorecard"); } catch (err) { if (err.status !== 404) throw err; }
  const out = h("div");
  const train = can("manager") ? h("button", {}, c ? "Train again" : "Train a model") : null;
  if (train) train.addEventListener("click", busy(train, async () => {
    out.replaceChildren(notice("info", "Training on your history. This takes from a few seconds to a minute."));
    try { await api("POST", "/v1/model/train"); route(); } catch (err) { out.replaceChildren(notice("bad", errText(err))); }
  }));
  const content = [head("Model", "Trained on your own sales and judged on a date it never saw.", train), out];
  if (!c) {
    content.push(card(h("p", {}, "No model yet."), h("p", { class: "muted" }, "Upload at least 9 months of sales, then train. The model needs at least 100 recent customers, 20 who left and 20 who stayed, and says so if there aren't enough.")));
  } else {
    const m = c.model;
    content.push(scorecardSummary(c));
    content.push(card(h("h2", {}, "What it can't do"), h("ul", {}, c.limits.map((l) => h("li", {}, l)))));
    content.push(card(h("h2", {}, "Details"), h("div", { class: "table-wrap" }, h("table", {}, h("tbody", {},
      [["Model used", c.chosen_model === "boosted" ? "Boosted trees, calibrated" : "Simpler (logistic) model"],
        ["Learned from", c.learned_from_dates.join(", ")], ["Judged on", c.test_date],
        ["PR-AUC (95% range)", `${m.pr_auc.toFixed(3)} (${m.pr_auc_ci95[0].toFixed(3)} to ${m.pr_auc_ci95[1].toFixed(3)})`],
        ["ROC-AUC", m.roc_auc.toFixed(3)], ["Brier score (lower is better)", m.brier.toFixed(3)],
        ["Leavers reached by calling the top 20%", pct(m.recall_at_20pct)],
        ["Revenue check", c.revenue_check ? `${c.revenue_check.error_pct > 0 ? "+" : ""}${c.revenue_check.error_pct}% on ${c.revenue_check.date}` : "Needs about 15 months of sales"],
        ["Your data", `${num.format(c.data.sales)} sales, ${num.format(c.data.customers_with_sales)} customers, ${c.data.first_sale} to ${c.data.last_sale}`],
        ["Trained", c.trained_at.replace("T", " ").replace("+00:00", " UTC")]].map(([k, v]) => h("tr", {}, h("th", {}, k), h("td", {}, v))))))));
  }
  main.replaceChildren(...content);
}

// ---- Customers ---------------------------------------------------------------------------

async function pageCustomers(arg) {
  const main = document.getElementById("main");
  const params = new URLSearchParams((location.hash.split("?")[1]) || "");
  if (arg && !arg.startsWith("?") && arg.length < 90) return customerDetail(main, decodeURIComponent(arg.split("?")[0]));
  const segment = params.get("segment") || "";
  const q = params.get("q") || "";
  const sort = params.get("sort") || "value_at_risk";
  const page = Math.max(0, parseInt(params.get("page") || "0", 10) || 0);
  const limit = 50;
  const query = new URLSearchParams({ sort, limit, offset: page * limit });
  if (segment) query.set("segment", segment);
  if (q) query.set("q", q);
  let r, seg;
  try { [r, seg] = await Promise.all([api("GET", `/v1/scores?${query}`), api("GET", "/v1/segments")]); }
  catch (err) { if (err.status === 404) return main.replaceChildren(head("Customers"), card(h("p", {}, errText(err)))); throw err; }
  const go = (p) => { const n = new URLSearchParams({ segment: p.segment ?? segment, q: p.q ?? q, sort: p.sort ?? sort, page: p.page ?? 0 }); location.hash = `#/customers?${n}`; };
  const search = h("input", { type: "search", value: q, placeholder: "Customer id, name or phone", maxlength: 80 });
  const segSel = h("select", {}, h("option", { value: "" }, "All segments"), seg.segments.map((s) => { const o = h("option", { value: s.segment }, s.segment); if (s.segment === segment) o.selected = true; return o; }));
  const sortSel = h("select", {}, [["value_at_risk", "Value at risk"], ["risk", "Chance of stopping"], ["revenue", "Expected revenue"], ["recency", "Longest since last order"], ["spend", "Total spend"]]
    .map(([v, t]) => { const o = h("option", { value: v }, t); if (v === sort) o.selected = true; return o; }));
  const filters = h("form", { class: "row", style: "margin-bottom:12px" }, field("Search", search), field("Segment", segSel), field("Sort by", sortSel), h("button", { type: "submit", class: "secondary" }, "Show"));
  filters.addEventListener("submit", (e) => { e.preventDefault(); go({ q: search.value.trim(), segment: segSel.value, sort: sortSel.value }); });
  const refresh = can("manager") ? h("button", { class: "secondary" }, "Refresh scores") : null;
  if (refresh) refresh.addEventListener("click", busy(refresh, async () => { await api("POST", "/v1/scores/refresh"); route(); }));
  const pages = Math.ceil(r.total / limit);
  main.replaceChildren(
    head("Customers", `${num.format(r.total)} customers, scored as of ${r.status.scored_as_of}.`, refresh),
    staleNotice(r.status),
    card(filters, r.customers.length ? customerTable(r.customers, page * limit) : h("div", { class: "empty" }, "No customers match."),
      pages > 1 ? h("div", { class: "pager" },
        h("button", { class: "secondary", disabled: page === 0, onclick: () => go({ page: page - 1 }) }, "Previous"),
        h("span", { class: "muted small" }, `Page ${page + 1} of ${pages}`),
        h("button", { class: "secondary", disabled: page + 1 >= pages, onclick: () => go({ page: page + 1 }) }, "Next")) : null));
}

function customerTable(rows, offset = 0, withRank = false) {
  return h("div", { class: "table-wrap" }, h("table", {},
    h("thead", {}, h("tr", {}, withRank ? h("th", { class: "num" }, "#") : null, h("th", {}, "Customer"), h("th", { class: "hide-phone" }, "Segment"),
      h("th", { class: "num" }, "Chance of stopping"), h("th", { class: "num" }, "Value at risk"), h("th", { class: "num hide-phone" }, "Days since last order"), h("th", { class: "hide-phone" }, "Why"))),
    h("tbody", {}, rows.map((c, i) => h("tr", { class: "clickable", onclick: () => { location.hash = `#/customers/${encodeURIComponent(c.customer_id)}`; } },
      withRank ? h("td", { class: "num" }, c.rank || offset + i + 1) : null,
      h("td", {}, h("div", {}, c.name || c.customer_id), c.name ? h("div", { class: "small muted" }, c.customer_id) : null),
      h("td", { class: "hide-phone" }, h("span", { class: "pill" }, c.segment)),
      h("td", { class: "num" }, riskCell(c.chance_of_stopping)), h("td", { class: "num" }, naira.format(c.value_at_risk_ngn)),
      h("td", { class: "num hide-phone" }, num.format(c.days_since_last_order)),
      h("td", { class: "hide-phone small muted" }, c.reasons.join("; ")))))));
}

async function customerDetail(main, id) {
  const c = await api("GET", `/v1/scores/${encodeURIComponent(id)}`);
  const content = [head(c.name || c.customer_id, c.name ? c.customer_id : null, h("a", { class: "button secondary", href: "#/customers" }, "Back to customers"))];
  if (!c.scored) content.push(notice("info", c.why_not_scored));
  else {
    content.push(h("div", { class: "grid three" },
      stat("Chance of stopping", pct(c.chance_of_stopping), "in the next 90 days"),
      stat("Value at risk", naira.format(c.value_at_risk_ngn), "a year"),
      stat("Place on the call list", num.format(c.call_list_rank), c.segment)));
    content.push(card(h("h2", {}, "Why"), c.reasons.length ? h("ul", {}, c.reasons.map((r) => h("li", {}, r))) : h("p", { class: "muted" }, "Nothing stands out."),
      h("p", { class: "small muted" }, `${num.format(c.orders)} orders, ${naira.format(c.spend_ngn)} in all, usually ${naira.format(c.average_basket_ngn)}. Last order ${num.format(c.days_since_last_order)} days before the scores' date.`),
      c.phone ? h("p", {}, h("a", { href: `tel:${c.phone}` }, c.phone)) : null));
  }
  content.push(h("div", { class: "grid two" },
    card(h("h2", {}, "Recent orders"), c.recent_orders.length ? h("table", {}, h("tbody", {}, c.recent_orders.map((o) => h("tr", {}, h("td", {}, o.date), h("td", { class: "num" }, naira.format(o.amount_ngn)), h("td", { class: "muted" }, o.payment))))) : h("p", { class: "muted" }, "None.")),
    card(h("h2", {}, "Recent problems"), c.recent_problems.length ? h("table", {}, h("tbody", {}, c.recent_problems.map((o) => h("tr", {}, h("td", {}, o.date), h("td", {}, o.kind.replace("_", " ")))))) : h("p", { class: "muted" }, "None recorded."))));
  main.replaceChildren(...content);
}

// ---- Call list ---------------------------------------------------------------------------

async function pageCallList(main) {
  const size = parseInt(new URLSearchParams(location.hash.split("?")[1] || "").get("size") || "50", 10);
  let r;
  try { r = await api("GET", `/v1/call-list?size=${size}`); }
  catch (err) { if (err.status === 404) return main.replaceChildren(head("Call list"), card(h("p", {}, errText(err)))); throw err; }
  const sizeSel = h("select", { "aria-label": "How many", onchange: (e) => { location.hash = `#/call-list?size=${e.target.value}`; } },
    [25, 50, 100, 200, 500].map((n) => { const o = h("option", { value: n }, `Top ${n}`); if (n === size) o.selected = true; return o; }));
  const csv = h("button", { class: "secondary" }, "Download for a spreadsheet");
  csv.addEventListener("click", busy(csv, () => download(`/v1/call-list?size=${size}&format=csv`, "call-list.csv")));
  const start_ = can("manager") ? h("a", { class: "button", href: "#/campaigns/new" }, "Start a campaign") : null;
  main.replaceChildren(
    head("Call list", "Customers ranked by the money at risk if they leave.", sizeSel, csv, start_),
    staleNotice(r.status),
    h("div", { class: "grid three" },
      stat("Customers on the list", num.format(r.size)),
      stat("Expected to leave among them", num.format(Math.round(r.expected_leavers_on_list))),
      stat("Share of all value at risk", pct(r.share_of_all_value_at_risk), naira.format(r.value_at_risk_on_list_ngn))),
    card(customerTable(r.customers, 0, true)));
}

// ---- Campaigns ---------------------------------------------------------------------------

async function pageCampaigns(arg) {
  const main = document.getElementById("main");
  if (arg === "new") return newCampaign(main);
  if (arg && /^\d+$/.test(arg)) return campaignDetail(main, parseInt(arg, 10));
  const r = await api("GET", "/v1/campaigns");
  const newBtn = can("manager") ? h("a", { class: "button", href: "#/campaigns/new" }, "New campaign") : null;
  main.replaceChildren(head("Campaigns", "Contact the customers most likely to leave, and measure what it saved.", newBtn),
    r.campaigns.length ? card(h("div", { class: "table-wrap" }, h("table", {},
      h("thead", {}, h("tr", {}, h("th", {}, "Campaign"), h("th", {}, "Status"), h("th", { class: "num" }, "To contact"), h("th", { class: "num" }, "Kept aside"), h("th", { class: "num" }, "Done"))),
      h("tbody", {}, r.campaigns.map((c) => h("tr", { class: "clickable", onclick: () => { location.hash = `#/campaigns/${c.id}`; } },
        h("td", {}, c.name, h("div", { class: "small muted" }, `Started ${c.start_date}`)), h("td", {}, h("span", { class: "pill" }, c.status)),
        h("td", { class: "num" }, num.format(c.to_contact)), h("td", { class: "num" }, num.format(c.kept_aside)),
        h("td", { class: "num" }, `${num.format(c.done)} of ${num.format(c.to_contact)}`)))))))
      : card(h("div", { class: "empty" }, "No campaigns yet.")));
}

function newCampaign(main) {
  if (!can("manager")) { location.hash = "#/campaigns"; return; }
  const name = h("input", { type: "text", maxlength: 80, required: true, value: "Win-back" });
  const size = h("input", { type: "number", min: 10, max: 2000, value: 100 });
  const share = h("select", {}, [[0.2, "20% (suggested)"], [0.1, "10%"], [0.15, "15%"], [0.25, "25%"], [0.3, "30%"], [0.4, "40%"], [0.5, "50%"], [0, "Nobody (can't measure)"]]
    .map(([v, t]) => h("option", { value: v }, t)));
  const minRisk = h("select", {}, [[0, "Any"], [0.35, "35% or more"], [0.5, "50% or more"], [0.7, "70% or more"]].map(([v, t]) => h("option", { value: v }, t)));
  const message = h("textarea", { maxlength: 1000 });
  message.value = "Hello {name}, it's {business}. We haven't seen you in a while and wanted to check all is well. Is there anything we can do better?";
  const out = h("div");
  const button = h("button", { type: "submit" }, "Start campaign");
  const form = h("form", {}, out, field("Name", name),
    h("div", { class: "row" }, field("How many customers", size), field("Keep aside, not contacted", share, "So you can see what contacting saved."), field("Chance of stopping", minRisk)),
    field("Message staff will send", message, "{name} becomes the customer's first name and {business} your business's name. Staff send it themselves from their own WhatsApp or email."),
    button);
  form.addEventListener("submit", busy(button, async () => {
    try {
      const c = await api("POST", "/v1/campaigns", { json: { name: name.value, size: parseInt(size.value, 10), holdout_share: parseFloat(share.value), min_risk: parseFloat(minRisk.value), message: message.value } });
      location.hash = `#/campaigns/${c.id}`;
    } catch (err) { out.replaceChildren(notice("bad", errText(err))); }
  }));
  main.replaceChildren(head("New campaign", "Takes the top of the call list, leaving out customers in an open campaign or who asked not to be contacted."), card(form));
}

async function campaignDetail(main, id) {
  const [c, results, members] = await Promise.all([
    api("GET", `/v1/campaigns/${id}`), api("GET", `/v1/campaigns/${id}/results`),
    can("manager") ? api("GET", `/v1/workspaces/${state.ws}/members`) : Promise.resolve(null)]);
  const content = [head(c.name, `Started ${c.start_date} · ${c.status}`, h("a", { class: "button secondary", href: "#/campaigns" }, "All campaigns"))];
  content.push(h("div", { class: "grid three" },
    stat("To contact", num.format(c.to_contact), `${num.format(c.assigned)} handed out`),
    stat("Done", `${num.format(c.done)} of ${num.format(c.to_contact)}`),
    stat("Kept aside", num.format(c.kept_aside), "not contacted, for comparison")));
  content.push(card(h("h2", {}, "What it saved"), results.ready
    ? [h("p", {}, results.verdict), h("div", { class: "table-wrap" }, h("table", {},
      h("thead", {}, h("tr", {}, h("th", {}, ""), h("th", { class: "num" }, "Customers"), h("th", { class: "num" }, "Bought again"), h("th", { class: "num" }, "Revenue each"))),
      h("tbody", {}, [["Picked for contact", results.contacted_group], ["Kept aside", results.kept_aside_group]].map(([k, g]) =>
        h("tr", {}, h("th", {}, k), h("td", { class: "num" }, num.format(g.customers)), h("td", { class: "num" }, pct(g.rate)), h("td", { class: "num" }, naira.format(g.revenue_per_customer_ngn))))))),
    h("p", { class: "small muted" }, `Difference ${results.difference.rate > 0 ? "+" : ""}${pct(results.difference.rate)} (95% range ${pct(results.difference.rate_95ci[0])} to ${pct(results.difference.rate_95ci[1])}), over ${results.days_measured} days. ${results.note}`)]
    : h("p", { class: "muted" }, results.detail)));
  if (members && c.status === "open") {
    const agents = members.members.filter((m) => RANK[m.role] >= RANK.agent);
    const boxes = agents.map((m) => h("label", { style: "font-weight:400" }, h("input", { type: "checkbox", value: m.id }), ` ${m.email} (${m.role})`));
    const assign = h("button", { type: "button" }, "Share out the calls");
    const out = h("div");
    assign.addEventListener("click", busy(assign, async () => {
      const ids = boxes.map((b) => b.querySelector("input")).filter((i) => i.checked).map((i) => parseInt(i.value, 10));
      if (!ids.length) return out.replaceChildren(notice("warn", "Tick at least one person."));
      try { const r = await api("POST", `/v1/campaigns/${id}/assign`, { json: { user_ids: ids } }); out.replaceChildren(notice("good", `${num.format(r.assigned)} calls handed out.`)); setTimeout(route, 900); }
      catch (err) { out.replaceChildren(notice("bad", errText(err))); }
    }));
    const close = h("button", { class: "danger", type: "button" }, "Close campaign");
    close.addEventListener("click", busy(close, async () => { if (confirm("Close this campaign? No more calls can be recorded.")) { await api("POST", `/v1/campaigns/${id}/close`); route(); } }));
    content.push(card(h("h2", {}, "Who makes the calls"), c.assigned < c.to_contact ? h("p", { class: "muted" }, `${num.format(c.to_contact - c.assigned)} calls not handed out yet. They're shared in turn among the people you tick.`) : h("p", { class: "muted" }, "Every call is handed out."),
      boxes.length ? h("div", {}, boxes.map((b) => h("div", {}, b))) : h("p", { class: "muted" }, "Invite people with the agent role on the Team page first."),
      out, h("div", { class: "actions", style: "margin-top:10px" }, c.assigned < c.to_contact && boxes.length ? assign : null, close)));
  }
  const outcomes = c.outcomes;
  content.push(card(h("h2", {}, "Customers"), Object.keys(outcomes).length ? h("p", { class: "small muted" }, Object.entries(outcomes).map(([k, v]) => `${k.replaceAll("_", " ")}: ${v}`).join(" · ")) : null,
    h("div", { class: "table-wrap" }, h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, "Customer"), h("th", {}, "Group"), h("th", { class: "num" }, "Chance"), h("th", { class: "num" }, "Value at risk"), h("th", {}, "Outcome"))),
      h("tbody", {}, c.customers.slice(0, 300).map((x) => h("tr", {}, h("td", {}, h("a", { href: `#/customers/${encodeURIComponent(x.customer_id)}` }, x.customer_id)),
        h("td", {}, x.group === "holdout" ? "kept aside" : "contact"), h("td", { class: "num" }, riskCell(x.chance_of_stopping)),
        h("td", { class: "num" }, naira.format(x.value_at_risk_ngn)), h("td", {}, x.outcome ? x.outcome.replaceAll("_", " ") : "", x.note ? h("div", { class: "small muted" }, x.note) : null))))))));
  main.replaceChildren(...content);
}

// ---- My calls ----------------------------------------------------------------------------

async function pageMyCalls(main) {
  const r = await api("GET", "/v1/my-calls");
  const list = r.calls.map((call) => {
    const note = h("input", { type: "text", maxlength: 500, placeholder: "Note (optional)" });
    const sel = h("select", { "aria-label": "What happened" }, h("option", { value: "" }, "What happened?"), Object.entries(r.outcomes).map(([k, v]) => h("option", { value: k }, v)));
    const save = h("button", { type: "button" }, "Save");
    const out = h("div");
    const box = h("div", { class: "call" },
      h("div", { class: "row", style: "justify-content:space-between;align-items:flex-start" },
        h("div", {}, h("h3", {}, call.name || call.customer_id), h("div", { class: "small muted" }, `${call.customer_id} · ${call.campaign}`)),
        call.days_since_last_order !== null ? h("div", { class: "small muted" }, `Last order ${call.days_since_last_order} days ago · usual basket ${naira.format(call.average_basket_ngn)}`) : null),
      call.reasons.length ? h("ul", { class: "reasons" }, call.reasons.map((x) => h("li", {}, x))) : null,
      h("div", { class: "msg" }, call.message),
      h("div", { class: "actions" },
        call.whatsapp_link ? h("a", { class: "button", href: call.whatsapp_link, target: "_blank", rel: "noopener noreferrer" }, "Open in WhatsApp") : null,
        call.call_link ? h("a", { class: "button secondary", href: call.call_link }, "Call") : null,
        call.email_link ? h("a", { class: "button secondary", href: call.email_link }, "Email") : null,
        !call.whatsapp_link && !call.email_link ? h("span", { class: "small muted" }, "No phone or email on file. Add them to the customer list, or copy the message.") : null),
      h("div", { class: "row", style: "margin-top:10px" }, h("div", { class: "field" }, sel), h("div", { class: "field" }, note), save), out);
    save.addEventListener("click", busy(save, async () => {
      if (!sel.value) return out.replaceChildren(notice("warn", "Choose what happened."));
      try { await api("POST", `/v1/campaigns/${call.campaign_id}/outcomes`, { json: { customer_id: call.customer_id, outcome: sel.value, note: note.value } }); box.remove(); }
      catch (err) { out.replaceChildren(notice("bad", errText(err))); }
    }));
    return box;
  });
  main.replaceChildren(head("My calls", r.note), list.length ? h("div", {}, list) : card(h("div", { class: "empty" }, "No calls for you right now.")));
}

// ---- Team --------------------------------------------------------------------------------

async function pageTeam(main) {
  const owner = can("owner");
  const [members, invites, keys] = await Promise.all([
    api("GET", `/v1/workspaces/${state.ws}/members`),
    owner ? api("GET", `/v1/workspaces/${state.ws}/invites`) : null,
    owner ? api("GET", `/v1/workspaces/${state.ws}/api-keys`) : null]);
  const content = [head("Team", "Who can see and work on this business's customers.")];
  content.push(card(h("h2", {}, "People"), h("div", { class: "table-wrap" }, h("table", {}, h("tbody", {}, members.members.map((m) => h("tr", {},
    h("td", {}, m.email), h("td", {}, h("span", { class: "pill" }, m.role)),
    h("td", { class: "num" }, owner && m.id !== state.me.user.id ? removeButton(`/v1/workspaces/${state.ws}/members/${m.id}`, "Remove") : null))))))));
  if (owner) {
    const email = h("input", { type: "email", maxlength: 254, required: true });
    const role = h("select", {}, [["agent", "Agent: makes the calls"], ["manager", "Manager: uploads, trains, runs campaigns"], ["viewer", "Viewer: reads only"], ["owner", "Owner: everything, including people and keys"]].map(([v, t]) => h("option", { value: v }, t)));
    const out = h("div");
    const add = h("button", { type: "submit" }, "Invite");
    const form = h("form", {}, out, h("div", { class: "row" }, field("Email", email), field("Role", role), add));
    form.addEventListener("submit", busy(add, async () => {
      try { const r = await api("POST", `/v1/workspaces/${state.ws}/members`, { json: { email: email.value, role: role.value } }); out.replaceChildren(notice("good", r.status === "added" ? "Added." : "Invitation sent.")); setTimeout(route, 900); }
      catch (err) { out.replaceChildren(notice("bad", errText(err))); }
    }));
    content.push(card(h("h2", {}, "Invite someone"), form,
      invites.invites.length ? h("div", { style: "margin-top:12px" }, h("h3", {}, "Waiting to join"), h("table", {}, h("tbody", {}, invites.invites.map((i) => h("tr", {}, h("td", {}, i.email), h("td", {}, i.role), h("td", { class: "num" }, removeButton(`/v1/workspaces/${state.ws}/invites/${i.id}`, "Cancel"))))))) : null));
    const keyName = h("input", { type: "text", maxlength: 60, required: true, placeholder: "e.g. Till sync" });
    const keyOut = h("div");
    const makeKey = h("button", { type: "submit", class: "secondary" }, "Make a key");
    const keyForm = h("form", {}, keyOut, h("div", { class: "row" }, field("Name", keyName), makeKey));
    keyForm.addEventListener("submit", busy(makeKey, async () => {
      try { const k = await api("POST", `/v1/workspaces/${state.ws}/api-keys`, { json: { name: keyName.value } });
        keyOut.replaceChildren(notice("warn", h("strong", {}, "Copy this key now. It won't be shown again."), h("div", { style: "font-family:monospace;word-break:break-all;margin-top:6px" }, k.key)));
      } catch (err) { keyOut.replaceChildren(notice("bad", errText(err))); }
    }));
    content.push(card(h("h2", {}, "API keys"), h("p", { class: "muted small" }, "For your till or shop system to upload sales on its own. A key acts as a manager of this business, never on people or keys."), keyForm,
      keys.api_keys.filter((k) => !k.revoked_at).length ? h("table", { style: "margin-top:12px" }, h("tbody", {}, keys.api_keys.filter((k) => !k.revoked_at).map((k) => h("tr", {}, h("td", {}, k.name), h("td", { class: "muted small" }, k.prefix || ""), h("td", { class: "num" }, removeButton(`/v1/workspaces/${state.ws}/api-keys/${k.id}`, "Revoke")))))) : null));
  }
  main.replaceChildren(...content);
}

function removeButton(path, label) {
  const b = h("button", { class: "danger", type: "button" }, label);
  b.addEventListener("click", busy(b, async () => { if (confirm(`${label}?`)) { await api("DELETE", path); route(); } }));
  return b;
}

// ---- Plan --------------------------------------------------------------------------------

async function pagePlan(main) {
  const out = h("div");
  const ref = sessionStorage.getItem("ci_paid_ref");
  if (ref && can("owner")) {
    sessionStorage.removeItem("ci_paid_ref");
    try { await api("POST", `/v1/workspaces/${state.ws}/billing/verify`, { json: { reference: ref } }); out.append(notice("good", "Thank you. Your payment went through.")); }
    catch (err) { out.append(notice("warn", `We couldn't confirm the payment yet: ${errText(err)} It's checked again when Paystack tells us.`)); }
  }
  const b = await api("GET", `/v1/workspaces/${state.ws}/billing`);
  const until = b.current_period_end ? new Date(b.current_period_end * 1000).toLocaleDateString("en-NG", { day: "numeric", month: "long", year: "numeric" }) : null;
  // Plans are paid ahead and don't renew by themselves; a year costs ten months.
  const term = h("select", { "aria-label": "How long to pay for" },
    (b.terms || [{ months: 1, pay_for_months: 1 }]).map((t) => h("option", { value: t.months },
      t.months === 1 ? "1 month" : t.pay_for_months < t.months ? `${t.months} months (pay for ${t.pay_for_months})` : `${t.months} months`)));
  const rows = b.plans.map((p) => {
    const current = p.code === b.plan.code;
    let action = null;
    if (can("owner") && p.price_ngn > 0 && b.payments_enabled) {
      action = h("button", { class: current ? "secondary" : "" }, current ? "Pay for more time" : `Choose ${p.name}`);
      action.addEventListener("click", busy(action, async () => {
        try {
          const r = await api("POST", `/v1/workspaces/${state.ws}/billing/checkout`, { json: { plan: p.code, months: Number(term.value) || 1 } });
          const url = new URL(r.authorization_url);
          if (url.protocol === "https:" && url.hostname.endsWith(".paystack.com")) location.assign(url.href);
        } catch (err) { out.replaceChildren(notice("bad", errText(err))); }
      }));
    }
    return h("tr", {}, h("td", {}, h("strong", {}, p.name), current ? [" ", h("span", { class: "pill" }, "your plan")] : null),
      h("td", { class: "num" }, p.price_ngn ? `${naira.format(p.price_ngn)} a month` : "Free"),
      h("td", { class: "num" }, `${num.format(p.customers)} customers`), h("td", { class: "num" }, `${num.format(p.people)} people`),
      h("td", { class: "num" }, action));
  });
  const content = [head("Plan", until ? `${b.plan.name}, paid until ${until}.` : `${b.plan.name}.`), out,
    b.lapsed ? notice("warn", "The last paid month has ended, so the Starter plan applies until the next payment.") : null,
    h("div", { class: "grid two" },
      stat("Customers scored", `${num.format(b.usage.customers)} of ${num.format(b.plan.customers)}`, "who bought in the last six months"),
      stat("People", `${num.format(b.usage.people)} of ${num.format(b.plan.people)}`, "invitations included")),
    card(h("h2", {}, "Plans"), h("div", { class: "table-wrap" }, h("table", {}, h("tbody", {}, rows))),
      !b.payments_enabled ? h("p", { class: "muted small" }, "Online payment isn't switched on for this server yet.") : null,
      can("owner") && b.payments_enabled ? h("label", { class: "small" }, "Pay for ", term) : null,
      h("p", { class: "muted small" }, "You pay on Paystack's own page; no card details reach this app. Each payment adds the months you choose. Plans don't renew by themselves: owners get an email 7, 3 and 1 days before the end."))];
  if (b.payments && b.payments.length) {
    content.push(card(h("h2", {}, "Payments"), h("table", {}, h("tbody", {}, b.payments.map((p) => h("tr", {},
      h("td", {}, new Date(p.created_at * 1000).toLocaleDateString("en-NG")), h("td", {}, p.plan),
      h("td", { class: "num" }, naira.format(p.amount_kobo / 100)), h("td", {}, p.status)))))));
  }
  main.replaceChildren(...content.filter(Boolean));
}

// ---- Account -----------------------------------------------------------------------------

async function pageAccount(main) {
  const me = await api("GET", "/v1/me");
  const current = h("input", { type: "password", autocomplete: "current-password", maxlength: 200 });
  const next = h("input", { type: "password", autocomplete: "new-password", maxlength: 200 });
  const pwOut = h("div");
  const pwBtn = h("button", { type: "submit" }, "Change password");
  const pwForm = h("form", {}, pwOut, h("div", { class: "row" }, field("Current password", current), field("New password", next)), h("div", { style: "margin-top:10px" }, pwBtn));
  pwForm.addEventListener("submit", busy(pwBtn, async () => {
    try { await api("POST", "/v1/me/password", { json: { current_password: current.value, new_password: next.value } }); pwOut.replaceChildren(notice("good", "Password changed.")); current.value = next.value = ""; }
    catch (err) { pwOut.replaceChildren(notice("bad", errText(err))); }
  }));
  const weekly = h("input", { type: "checkbox" });
  weekly.checked = me.user.weekly_emails;
  weekly.addEventListener("change", async () => { await api("POST", "/v1/me/weekly-emails", { json: { on: weekly.checked } }); });
  const content = [head("Account", me.user.email),
    me.user.email_verified ? null : notice("warn", "Your email isn't confirmed yet. Check your inbox for the link."),
    card(h("h2", {}, "Password"), pwForm),
    card(h("h2", {}, "Emails"), h("label", { style: "font-weight:400" }, weekly, " Weekly email of customers at risk"))];
  // Where this person is signed in; a sign-in ends after an hour without use, or 7 days at most.
  try {
    const { sessions } = await api("GET", "/v1/me/sessions");
    const others = h("button", { class: "secondary" }, "End all other sign-ins");
    others.addEventListener("click", busy(others, async () => { await api("POST", "/v1/me/sessions/end-others"); route(); }));
    content.push(card(h("h2", {}, "Where you're signed in"),
      h("p", { class: "muted small" }, "A sign-in ends after an hour without use, or 7 days at most."),
      h("div", { class: "table-wrap" }, h("table", {}, h("tbody", {}, sessions.map((s) => {
        const end = h("button", { class: "secondary" }, "End this sign-in");
        end.addEventListener("click", busy(end, async () => { await api("DELETE", `/v1/me/sessions/${s.id}`); route(); }));
        return h("tr", {}, h("td", { class: "small" }, s.user_agent || "Unknown browser"), h("td", { class: "small muted" }, s.ip || ""),
          h("td", { class: "small muted" }, new Date((s.last_seen_at || s.created_at) * 1000).toLocaleString("en-NG")),
          h("td", {}, s.current ? h("span", { class: "pill" }, "this one") : end));
      })))),
      sessions.length > 1 ? others : null));
  } catch { /* an older server has no list */ }
  if (can("owner")) {
    const dl = h("button", { class: "secondary" }, "Download everything");
    dl.addEventListener("click", busy(dl, () => download(`/v1/workspaces/${state.ws}/data`, "workspace.json")));
    const act = h("button", { class: "secondary" }, "Download the activity log");
    act.addEventListener("click", busy(act, () => download(`/v1/workspaces/${state.ws}/audit.csv`, "activity.csv")));
    content.push(card(h("h2", {}, "This business's data"), h("p", { class: "muted small" }, "Customers, sales, complaints, the model's scorecard, campaigns and who is in the team, as one file. The activity log says who did what, and from where."), dl, " ", act));
  }
  const pw = h("input", { type: "password", autocomplete: "current-password", maxlength: 200 });
  const confirmBox = h("input", { type: "text", maxlength: 10, placeholder: "DELETE" });
  const delOut = h("div");
  const del = h("button", { class: "danger", type: "submit" }, "Delete my account");
  const delForm = h("form", {}, delOut, h("div", { class: "row" }, field("Password", pw), field("Type DELETE", confirmBox), del));
  delForm.addEventListener("submit", busy(del, async () => {
    try { await api("POST", "/v1/me/delete", { json: { password: pw.value, confirm: confirmBox.value } }); signOut("Your account is deleted."); }
    catch (err) { delOut.replaceChildren(notice("bad", errText(err))); }
  }));
  content.push(card(h("h2", {}, "Delete account"), h("p", { class: "muted small" }, "Businesses where you're the only member are deleted with it. If you're the only owner of a shared business, hand it over first."), delForm));
  content.push(h("p", { class: "small muted" }, h("a", { href: "/legal/terms" }, "Terms"), " · ",
    h("a", { href: "/legal/privacy" }, "Privacy"), " · ", h("a", { href: "/legal/refunds" }, "Refunds")));
  main.replaceChildren(...content.filter(Boolean));
}

window.addEventListener("hashchange", route);
route();
