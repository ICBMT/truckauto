/* ================= TruckAuto SPA ================= */
const API = {
  async req(path, opts = {}) {
    const res = await fetch(path, {
      headers: opts.body && !(opts.body instanceof FormData) ? { "Content-Type": "application/json" } : {},
      ...opts,
    });
    if (!res.ok) {
      let msg = res.statusText;
      try { const j = await res.json(); msg = j.detail || JSON.stringify(j); } catch {}
      throw new Error(msg);
    }
    if (res.status === 204) return null;
    const ct = res.headers.get("content-type") || "";
    return ct.includes("application/json") ? res.json() : res.text();
  },
  get: (p) => API.req(p),
  post: (p, b) => API.req(p, { method: "POST", body: b ? JSON.stringify(b) : undefined }),
  put: (p, b) => API.req(p, { method: "PUT", body: JSON.stringify(b) }),
  del: (p) => API.req(p, { method: "DELETE" }),
};

const state = {
  route: "dashboard",
  carriers: [],
  carriersLoaded: false,
  filters: { q: "", status: "", availability: "", phone_status: "", truck_type: "" },
  stats: null,
};

const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const TRUCKS = ["Dry Van", "Reefer", "Flatbed", "Step Deck", "Tanker", "Power Only", "Hotshot", "Box Truck"];
const STATES = ["AL","AK","AZ","AR","CA","CO","CT","DE","FL","GA","HI","ID","IL","IN","IA","KS","KY","LA","ME","MD","MA","MI","MN","MS","MO","MT","NE","NV","NH","NJ","NM","NY","NC","ND","OH","OK","OR","PA","RI","SC","SD","TN","TX","UT","VT","VA","WA","WV","WI","WY"];

/* ---------- helpers ---------- */
function toast(msg, kind = "ok") {
  const el = document.createElement("div");
  el.className = "toast " + (kind === "ok" ? "" : kind);
  el.textContent = msg;
  $("#toasts").appendChild(el);
  setTimeout(() => { el.style.opacity = "0"; el.style.transition = ".3s"; setTimeout(() => el.remove(), 320); }, 3400);
}
const fmtDate = (d) => d ? new Date(d + (d.endsWith("Z") ? "" : "")).toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" }) : "—";
const relTime = (d) => {
  if (!d) return "never";
  const diff = (Date.now() - new Date(d).getTime()) / 1000;
  if (diff < 60) return "just now";
  if (diff < 3600) return Math.floor(diff / 60) + "m ago";
  if (diff < 86400) return Math.floor(diff / 3600) + "h ago";
  if (diff < 604800) return Math.floor(diff / 86400) + "d ago";
  return fmtDate(d);
};
const initials = (n) => (n || "?").split(" ").map((w) => w[0]).slice(0, 2).join("").toUpperCase();

function scoreClass(s) { return s >= 70 ? "hi" : s >= 40 ? "mid" : s > 0 ? "lo" : "na"; }
function scoreHTML(s) {
  const c = scoreClass(s);
  return `<span class="score ${c}"><span class="score-bar"><i style="width:${Math.min(100, s)}%"></i></span>${s || 0}</span>`;
}
const phonePill = (c) => {
  const map = {
    verified: ["green", "Verified"], unverified: ["gray", "Unverified"], invalid: ["red", "Invalid"],
    disconnected_risk: ["red", "Disconnected"], voicemail_risk: ["amber", "Voicemail risk"],
  };
  const [cls, label] = map[c] || ["gray", c || "Unknown"];
  return `<span class="pill ${cls}"><span class="pdot"></span>${label}</span>`;
};
const availPill = (a) => {
  const map = { available: ["green", "Available"], on_load: ["blue", "On load"], home_time: ["amber", "Home time"], unavailable: ["gray", "Unavailable"] };
  const [cls, label] = map[a] || ["gray", a];
  return `<span class="pill ${cls}">${label}</span>`;
};
const OUTCOME_PILL = {
  answered: ["green", "Answered"],
  voicemail: ["amber", "Voicemail"],
  no_answer: ["red", "No answer"],
  busy: ["amber", "Busy"],
  callback_requested: ["purple", "Callback requested"],
  disconnected: ["red", "Disconnected"],
  wrong_number: ["red", "Wrong number"],
};
const outcomePill = (o) => {
  const [cls, label] = OUTCOME_PILL[o] || ["gray", String(o || "").replace(/_/g, " ")];
  return `<span class="pill ${cls}"><span class="pdot"></span>${label}</span>`;
};
const loadStatusPill = (s) => {
  const map = { available: ["amber", "Available"], assigned: ["blue", "Assigned"], in_transit: ["purple", "In transit"], delivered: ["green", "Delivered"], cancelled: ["red", "Cancelled"] };
  const [cls, label] = map[s] || ["gray", s];
  return `<span class="pill ${cls}">${label}</span>`;
};
const money = (n) => "$" + Math.round(n || 0).toLocaleString();
const telHref = (c) => c.phone_e164 ? "tel:" + c.phone_e164 : "tel:" + (c.phone || "").replace(/\D/g, "");

/* ---------- modal ---------- */
function openModal(title, bodyHTML, footHTML) {
  $("#modalTitle").textContent = title;
  $("#modalBody").innerHTML = bodyHTML;
  $("#modalFoot").innerHTML = footHTML || `<button class="btn ghost" onclick="closeModal()">Close</button>`;
  $("#modalScrim").classList.add("open");
}
function closeModal() { $("#modalScrim").classList.remove("open"); }
window.closeModal = closeModal;
$("#modalScrim").addEventListener("click", (e) => { if (e.target.id === "modalScrim") closeModal(); });
$("#modalClose").addEventListener("click", closeModal);

/* ---------- drawer ---------- */
function closeDrawer() {
  $("#drawer").classList.remove("open");
  $("#drawerScrim").classList.remove("open");
}
window.closeDrawer = closeDrawer;
$("#drawerScrim").addEventListener("click", closeDrawer);
$("#drawerClose").addEventListener("click", closeDrawer);

/* ================= ROUTER ================= */
const ROUTES = {
  dashboard: { title: "Dashboard", sub: "Your dispatch operation at a glance", render: renderDashboard },
  carriers: { title: "Carriers", sub: "Verified driver contacts, scored for answerability", render: renderCarriers },
  loads: { title: "Loads", sub: "Available freight and carrier assignments", render: renderLoads },
  calls: { title: "Call Log", sub: "Every call outcome trains your answer-rate model", render: renderCalls },
  import: { title: "Import Data", sub: "Bring in your own carrier list via CSV", render: renderImport },
  settings: { title: "Settings", sub: "Verification provider and company details", render: renderSettings },
};

async function navigate() {
  const hash = location.hash.replace(/^#\/?/, "") || "dashboard";
  const route = ROUTES[hash] ? hash : "dashboard";
  state.route = route;
  $$(".nav-item").forEach((a) => a.classList.toggle("active", a.dataset.route === route));
  $("#pageTitle").textContent = ROUTES[route].title;
  $("#pageSub").textContent = ROUTES[route].sub;
  closeDrawer();
  $("#view").innerHTML = `<div class="empty"><div class="skeleton" style="width:100%;height:80px;margin-bottom:12px"></div><div class="skeleton" style="width:100%;height:160px"></div></div>`;
  try {
    await ROUTES[route].render();
  } catch (e) {
    $("#view").innerHTML = `<div class="empty"><h4>Couldn't load this page</h4><p>${esc(e.message)}</p></div>`;
  }
  window.scrollTo(0, 0);
}
window.addEventListener("hashchange", navigate);

/* ================= DASHBOARD ================= */
async function renderDashboard() {
  const [stats, top, recent] = await Promise.all([
    API.get("/api/dashboard/stats"),
    API.get("/api/dashboard/top-carriers?limit=7"),
    API.get("/api/dashboard/recent-calls?limit=8"),
  ]);
  state.stats = stats;
  $("#navCarrierCount").textContent = stats.total_carriers;

  const statCard = (label, val, sub, icon) => `
    <div class="stat">
      <div class="s-top"><span class="s-label">${label}</span><span class="s-ico">${icon}</span></div>
      <div class="s-val">${val}</div>
      <div class="s-sub">${sub}</div>
    </div>`;

  const icons = {
    users: `<svg viewBox="0 0 24 24"><path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/></svg>`,
    check: `<svg viewBox="0 0 24 24"><path d="M20 6 9 17l-5-5"/></svg>`,
    phone: `<svg viewBox="0 0 24 24"><path d="M22 16.92v3a2 2 0 0 1-2.18 2 19.79 19.79 0 0 1-8.63-3.07 19.5 19.5 0 0 1-6-6 19.79 19.79 0 0 1-3.07-8.67A2 2 0 0 1 4.11 2h3a2 2 0 0 1 2 1.72c.13.96.36 1.9.7 2.81a2 2 0 0 1-.45 2.11L8.09 9.91a16 16 0 0 0 6 6l1.27-1.27a2 2 0 0 1 2.11-.45c.9.34 1.85.57 2.81.7A2 2 0 0 1 22 16.92Z"/></svg>`,
    box: `<svg viewBox="0 0 24 24"><path d="M21 8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16Z"/><path d="m3.3 7 8.7 5 8.7-5"/></svg>`,
    alert: `<svg viewBox="0 0 24 24"><path d="M10.29 3.86 1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0Z"/><path d="M12 9v4M12 17h.01"/></svg>`,
  };

  $("#view").innerHTML = `
    <div class="stat-grid">
      ${statCard("Total carriers", stats.total_carriers, `${stats.active_carriers} active`, icons.users)}
      ${statCard("Verified numbers", stats.verified_numbers, `${stats.unverified_numbers} awaiting check`, icons.check)}
      ${statCard("Answer rate", stats.answer_rate + "%", `${stats.total_calls} calls logged`, icons.phone)}
      ${statCard("Flagged numbers", stats.invalid_numbers, "invalid / disconnected", icons.alert)}
      ${statCard("Available now", stats.available_now, `${stats.active_loads} active loads`, icons.box)}
    </div>

    ${stats.total_calls === 0 ? `<div class="banner" style="margin-top:16px"><svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="10"/><path d="M12 16v-4M12 8h.01"/></svg><div><strong>No calls logged yet.</strong> Answer rates stay at 0% until you log real outcomes in the Call Log — that's what makes the scoreboard meaningful.</div></div>` : ""}

    <div class="grid-2">
      <div class="card">
        <div class="card-head"><div><h3>Top answerability</h3><p>Highest-scoring active drivers to call first</p></div>
          <button class="btn ghost sm" onclick="location.hash='#/carriers'">View all</button></div>
        <div class="card-body flush">
          ${top.length ? `<div class="mini-list">${top.map((c) => `
            <div class="mini-row" style="cursor:pointer" onclick="openCarrier(${c.id})">
              <div class="avatar">${esc(initials(c.driver_name))}</div>
              <div class="m-info">
                <strong>${esc(c.driver_name)}</strong>
                <span>${esc(c.truck_type)} · ${esc(c.home_base_state || "—")} · ${esc(c.phone)}</span>
              </div>
              <div class="m-right">${scoreHTML(c.answerability_score)}<div style="margin-top:5px">${availPill(c.availability)}</div></div>
            </div>`).join("")}</div>`
            : `<div class="empty"><h4>No carriers yet</h4><p>Add a carrier or import a CSV to get started.</p></div>`}
        </div>
      </div>

      <div class="card">
        <div class="card-head"><div><h3>Recent activity</h3><p>Latest call outcomes</p></div></div>
        <div class="card-body flush">
          ${recent.length ? `<div class="mini-list">${recent.map((r) => `
            <div class="mini-row" style="cursor:pointer" onclick="openCarrier(${r.carrier_id})">
              <div class="tl-dot" style="background:${r.outcome === "answered" ? "#22c55e" : r.outcome === "voicemail" ? "#f59e0b" : r.outcome === "callback_requested" ? "#a78bfa" : "#ef4444"}"></div>
              <div class="m-info">
                <strong>${esc(r.driver_name)}</strong>
                <span>${esc(r.outcome.replace(/_/g, " "))} · ${relTime(r.called_at)}</span>
              </div>
              <div class="m-right mono" style="font-size:11.5px;color:var(--muted-2)">${esc(r.phone)}</div>
            </div>`).join("")}</div>`
            : `<div class="empty"><h4>No calls logged</h4><p>Log your first call outcome from a carrier's detail panel.</p></div>`}
        </div>
      </div>
    </div>
  `;
}

/* ================= CARRIERS ================= */
async function loadCarriers(force = false) {
  if (state.carriersLoaded && !force) return state.carriers;
  const f = state.filters;
  const qs = new URLSearchParams();
  if (f.q) qs.set("q", f.q);
  if (f.status) qs.set("status", f.status);
  if (f.availability) qs.set("availability", f.availability);
  if (f.phone_status) qs.set("phone_status", f.phone_status);
  if (f.truck_type) qs.set("truck_type", f.truck_type);
  state.carriers = await API.get("/api/carriers?" + qs.toString());
  state.carriersLoaded = true;
  return state.carriers;
}

async function renderCarriers() {
  await loadCarriers(true);
  const f = state.filters;
  const opt = (arr, cur) => arr.map(([v, l]) => `<option value="${v}" ${cur === v ? "selected" : ""}>${l}</option>`).join("");

  $("#view").innerHTML = `
    <div class="card">
      <div class="toolbar">
        <select class="select" id="fStatus">${opt([["", "All statuses"], ["active", "Active"], ["inactive", "Inactive"]], f.status)}</select>
        <select class="select" id="fAvail">${opt([["", "Any availability"], ["available", "Available"], ["on_load", "On load"], ["home_time", "Home time"], ["unavailable", "Unavailable"]], f.availability)}</select>
        <select class="select" id="fPhone">${opt([["", "Any phone status"], ["verified", "Verified"], ["unverified", "Unverified"], ["voicemail_risk", "Voicemail risk"], ["disconnected_risk", "Disconnected"], ["invalid", "Invalid"]], f.phone_status)}</select>
        <select class="select" id="fTruck">${opt([["", "Any equipment"], ...TRUCKS.map((t) => [t, t])], f.truck_type)}</select>
        <div class="spacer"></div>
        <span class="count-chip" id="carrierCount">${state.carriers.length} carriers</span>
        <a class="btn ghost sm" href="/api/carriers/export.csv">Export CSV</a>
      </div>
      <div class="table-wrap">
        <table>
          <thead><tr>
            <th>Driver / Company</th><th>Phone</th><th>Phone health</th><th>Equipment</th><th>Base</th><th>Availability</th><th>Answer</th><th></th>
          </tr></thead>
          <tbody id="carrierRows">${carrierRowsHTML(state.carriers)}</tbody>
        </table>
      </div>
      <div class="legend">
        <span><i style="background:#22c55e"></i> Answer score ≥70 — call first</span>
        <span><i style="background:#f59e0b"></i> 40–69 — decent, expect some voicemail</span>
        <span><i style="background:#ef4444"></i> &lt;40 — risky, verify before calling</span>
      </div>
    </div>
  `;

  const refresh = async () => {
    state.filters.q = $("#globalSearch").value.trim();
    await loadCarriers(true);
    $("#carrierRows").innerHTML = carrierRowsHTML(state.carriers);
    $("#carrierCount").textContent = state.carriers.length + " carriers";
  };
  $$("#fStatus,#fAvail,#fPhone,#fTruck").forEach((el) => el.addEventListener("change", () => {
    state.filters.status = $("#fStatus").value;
    state.filters.availability = $("#fAvail").value;
    state.filters.phone_status = $("#fPhone").value;
    state.filters.truck_type = $("#fTruck").value;
    refresh();
  }));
}

function carrierRowsHTML(list) {
  if (!list.length) return `<tr><td colspan="8"><div class="empty"><h4>No carriers match</h4><p>Try clearing filters, or import a carrier list from the Import Data page.</p></div></td></tr>`;
  return list.map((c) => `
    <tr onclick="openCarrier(${c.id})">
      <td class="td-name">${esc(c.driver_name)}<small>${esc(c.company_name || "—")}${c.mc_number ? " · " + esc(c.mc_number) : ""}</small></td>
      <td class="mono">${esc(c.phone)}</td>
      <td>${phonePill(c.phone_status)}</td>
      <td>${esc(c.truck_type)}</td>
      <td>${esc(c.home_base_city || "—")}${c.home_base_state ? ", " + esc(c.home_base_state) : ""}</td>
      <td>${availPill(c.availability)}</td>
      <td>${scoreHTML(c.answerability_score)}</td>
      <td class="td-actions">
        <a class="btn ghost sm" href="${telHref(c)}" onclick="event.stopPropagation()">Call</a>
      </td>
    </tr>`).join("");
}

/* ---------- carrier drawer ---------- */
async function openCarrier(id) {
  let c;
  try { c = await API.get("/api/carriers/" + id); } catch (e) { return toast(e.message, "err"); }
  $("#drawerName").textContent = c.driver_name;
  $("#drawerCompany").textContent = c.company_name || "Independent";

  const cls = scoreClass(c.answerability_score);
  const statusColor = { answered: "#22c55e", voicemail: "#f59e0b", no_answer: "#ef4444", callback_requested: "#a78bfa", disconnected: "#ef4444", busy: "#f59e0b", wrong_number: "#ef4444" };

  $("#drawerBody").innerHTML = `
      <div class="verify-box">
      <div class="vb-top">
        <div>
          <div class="vb-score ${cls === "hi" ? "" : ""}" style="color:${cls === "hi" ? "#4ade80" : cls === "mid" ? "#fbbf24" : cls === "lo" ? "#f87171" : "#8b98ad"}">${c.answerability_score}<span style="font-size:13px;font-weight:600;margin-left:4px;color:var(--muted-2)">/100</span></div>
          <div style="font-size:11px;color:var(--muted-2);margin-top:3px;letter-spacing:.4px;text-transform:uppercase;font-weight:600">Answerability score</div>
        </div>
        ${phonePill(c.phone_status)}
      </div>
      <div class="phone-big">${esc(c.phone || "No phone on file")}</div>
      <div class="vb-detail">
        ${c.phone_type ? `<strong style="color:#b6c3d6">${esc(c.phone_type)}</strong>` : ""}${c.phone_carrier ? ` · ${esc(c.phone_carrier)}` : ""}<br/>
        Last checked ${relTime(c.last_verified_at)}.
      </div>
      <div class="vb-actions">
        <button class="btn ghost sm" onclick="verifyCarrier(${c.id})">Re-verify</button>
        <a class="btn primary sm" href="${telHref(c)}">Call now</a>
      </div>
    </div>

    <div class="d-sec">
      <h4>Log a call outcome</h4>
      <div class="call-actions">
        ${[["answered", "Answered"], ["voicemail", "Voicemail"], ["no_answer", "No answer"], ["callback_requested", "Call back"], ["busy", "Busy"], ["disconnected", "Disconnected"], ["wrong_number", "Wrong #"]].map(([v, l]) =>
          `<button class="btn ghost sm" onclick="logCall(${c.id},'${v}')">${l}</button>`).join("")}
      </div>
    </div>

    <div class="d-sec">
      <h4>Details</h4>
      <dl class="kv">
        <dt>MC / DOT</dt><dd>${esc(c.mc_number || "—")} / ${esc(c.dot_number || "—")}</dd>
        <dt>Equipment</dt><dd>${esc(c.truck_type)}${c.equipment ? " · " + esc(c.equipment) : ""}</dd>
        <dt>Home base</dt><dd>${esc(c.home_base_city || "—")}${c.home_base_state ? ", " + esc(c.home_base_state) : ""}</dd>
        <dt>Email</dt><dd>${esc(c.email || "—")}</dd>
        <dt>Availability</dt><dd>${availPill(c.availability)}</dd>
        <dt>Rating</dt><dd>${"★".repeat(Math.round(c.rating || 0))} <span style="color:var(--muted-2)">${(c.rating || 0).toFixed(1)}</span></dd>
        <dt>Loads hauled</dt><dd>${c.total_loads}</dd>
        <dt>Last contact</dt><dd>${c.last_contacted_at ? relTime(c.last_contacted_at) : "Never"}</dd>
        <dt>Source</dt><dd>${esc(c.source || "—")}</dd>
        <dt>Notes</dt><dd>${esc(c.notes || "—")}</dd>
      </dl>
    </div>

    <div class="d-sec">
      <h4>Call history</h4>
      <div class="timeline" id="drawerCalls"></div>
    </div>

    <div class="d-sec" style="display:flex;gap:8px">
      <button class="btn ghost sm" onclick="editCarrier(${c.id})">Edit</button>
      <button class="btn danger sm" onclick="deleteCarrier(${c.id})">Delete</button>
    </div>
  `;

  $("#drawer").classList.add("open");
  $("#drawerScrim").classList.add("open");

  // load history
  try {
    const all = await API.get("/api/calls?limit=500");
    const mine = all.filter((x) => x.carrier_id === c.id).slice(0, 12);
    $("#drawerCalls").innerHTML = mine.length
      ? mine.map((x) => `<div class="tl-item"><div class="tl-dot" style="background:${statusColor[x.outcome] || "#647084"}"></div>
          <div class="tl-body"><strong>${esc(x.outcome.replace(/_/g, " "))}</strong><span>${relTime(x.called_at)}${x.duration_sec ? " · " + x.duration_sec + "s" : ""}</span>
          ${x.notes ? `<small>${esc(x.notes)}</small>` : ""}</div></div>`).join("")
      : `<p style="font-size:12px;color:var(--muted-2)">No calls logged yet. Use the buttons above after you dial.</p>`;
  } catch {}
}
window.openCarrier = openCarrier;

async function verifyCarrier(id) {
  try {
    const v = await API.post(`/api/carriers/${id}/verify`);
    toast(`Verified: ${v.phone_status.replace(/_/g, " ")} (${v.answerability_score}/100)`);
    state.carriersLoaded = false;
    openCarrier(id);
    if (state.route === "carriers") renderCarriers();
  } catch (e) { toast(e.message, "err"); }
}
window.verifyCarrier = verifyCarrier;

async function logCall(carrierId, outcome) {
  const needsNotes = ["answered", "callback_requested"].includes(outcome);
  let notes = "";
  if (needsNotes) {
    notes = prompt("Optional note for this call (rate, lane, follow-up):", "") || "";
  }
  try {
    await API.post("/api/calls", { carrier_id: carrierId, outcome, notes });
    toast(`Logged: ${outcome.replace(/_/g, " ")}`);
    state.carriersLoaded = false;
    openCarrier(carrierId);
    if (state.route === "dashboard") renderDashboard();
    if (state.route === "carriers") renderCarriers();
  } catch (e) { toast(e.message, "err"); }
}
window.logCall = logCall;

/* ---------- carrier form ---------- */
async function showCarrierForm(carrier = null) {
  const c = carrier || {};
  const opt = (arr, cur) => arr.map((v) => `<option value="${v}" ${cur === v ? "selected" : ""}>${v}</option>`).join("");
  openModal(carrier ? "Edit carrier" : "Add carrier", `
    <div class="form-grid">
      <div class="field full"><label>Driver name *</label><input id="fmName" value="${esc(c.driver_name || "")}" placeholder="Marcus Bell" /></div>
      <div class="field"><label>Company</label><input id="fmCompany" value="${esc(c.company_name || "")}" placeholder="Ironline Logistics" /></div>
      <div class="field"><label>Phone *</label><input id="fmPhone" value="${esc(c.phone || "")}" placeholder="(214) 555-0142" /></div>
      <div class="field"><label>Email</label><input id="fmEmail" value="${esc(c.email || "")}" placeholder="driver@company.com" /></div>
      <div class="field"><label>MC number</label><input id="fmMC" value="${esc(c.mc_number || "")}" placeholder="MC123456" /></div>
      <div class="field"><label>DOT number</label><input id="fmDOT" value="${esc(c.dot_number || "")}" placeholder="1234567" /></div>
      <div class="field"><label>Equipment</label><select id="fmTruck">${opt(TRUCKS, c.truck_type || "Dry Van")}</select></div>
      <div class="field"><label>Home base state</label><select id="fmState"><option value="">—</option>${opt(STATES, c.home_base_state)}</select></div>
      <div class="field"><label>City</label><input id="fmCity" value="${esc(c.home_base_city || "")}" placeholder="Dallas" /></div>
      <div class="field"><label>Availability</label><select id="fmAvail">${opt(["available", "on_load", "home_time", "unavailable"], c.availability || "available")}</select></div>
      <div class="field full"><label>Notes</label><textarea id="fmNotes" placeholder="Lanes they like, rate expectations…">${esc(c.notes || "")}</textarea></div>
    </div>
  `, `<button class="btn ghost" onclick="closeModal()">Cancel</button><button class="btn primary" id="fmSave">${carrier ? "Save changes" : "Add carrier"}</button>`);

  $("#fmSave").onclick = async () => {
    const payload = {
      driver_name: $("#fmName").value.trim(),
      company_name: $("#fmCompany").value.trim(),
      phone: $("#fmPhone").value.trim(),
      email: $("#fmEmail").value.trim(),
      mc_number: $("#fmMC").value.trim(),
      dot_number: $("#fmDOT").value.trim(),
      truck_type: $("#fmTruck").value,
      home_base_state: $("#fmState").value,
      home_base_city: $("#fmCity").value.trim(),
      availability: $("#fmAvail").value,
      notes: $("#fmNotes").value.trim(),
    };
    if (!payload.driver_name) return toast("Driver name is required", "err");
    try {
      if (carrier) await API.put("/api/carriers/" + carrier.id, payload);
      else await API.post("/api/carriers", payload);
      closeModal();
      state.carriersLoaded = false;
      toast(carrier ? "Carrier updated" : "Carrier added & phone checked");
      if (state.route === "carriers") renderCarriers();
      else if (state.route === "dashboard") renderDashboard();
      if (carrier) openCarrier(carrier.id);
    } catch (e) { toast(e.message, "err"); }
  };
}
window.showCarrierForm = showCarrierForm;

async function editCarrier(id) {
  try { const c = await API.get("/api/carriers/" + id); showCarrierForm(c); } catch (e) { toast(e.message, "err"); }
}
window.editCarrier = editCarrier;

async function deleteCarrier(id) {
  if (!confirm("Delete this carrier and all their call history?")) return;
  try {
    await API.del("/api/carriers/" + id);
    closeDrawer(); closeModal();
    state.carriersLoaded = false;
    toast("Carrier deleted");
    if (state.route === "carriers") renderCarriers(); else if (state.route === "dashboard") renderDashboard();
  } catch (e) { toast(e.message, "err"); }
}
window.deleteCarrier = deleteCarrier;

/* ================= LOADS ================= */
async function renderLoads() {
  const loads = await API.get("/api/loads");
  const carriers = await API.get("/api/carriers?limit=500");
  const cmap = Object.fromEntries(carriers.map((c) => [c.id, c]));
  LOADS_BY_ID = Object.fromEntries(loads.map((l) => [l.id, l]));

  $("#view").innerHTML = `
    <div class="card">
      <div class="toolbar">
        <span class="count-chip">${loads.length} loads</span>
        <div class="spacer"></div>
        <button class="btn primary sm" onclick="showLoadForm()"><svg viewBox="0 0 24 24"><path d="M12 5v14M5 12h14"/></svg> Post load</button>
      </div>
      <div class="table-wrap">
        <table>
          <thead><tr><th>Load #</th><th>Lane</th><th>Pickup</th><th>Equipment</th><th>Rate</th><th>Status</th><th>Carrier</th><th></th></tr></thead>
          <tbody>
            ${loads.length ? loads.map((l) => {
              const c = l.carrier_id ? cmap[l.carrier_id] : null;
              return `<tr>
                <td class="td-name mono">${esc(l.load_number)}<small>${esc(l.broker || "")}</small></td>
                <td class="td-name">${esc(l.origin)} → ${esc(l.destination)}<small>${l.miles ? l.miles + " mi" : ""} ${l.weight ? "· " + esc(l.weight) : ""}</small></td>
                <td>${esc(l.pickup_date || "—")}</td>
                <td>${esc(l.equipment)}</td>
                <td class="td-name">${money(l.rate)}<small>${l.miles ? "$" + (l.rate / l.miles).toFixed(2) + "/mi" : ""}</small></td>
                <td>${loadStatusPill(l.status)}</td>
                <td>${c ? `<span style="cursor:pointer;color:#dbe4f0" onclick="openCarrier(${c.id})">${esc(c.driver_name)}</span><br><span class="mono" style="font-size:11px;color:var(--muted-2)">${esc(c.phone)}</span>` : `<span style="color:var(--muted-2)">—</span>`}</td>
                <td class="td-actions"><button class="btn ghost sm" onclick="assignLoad(${l.id})">${c ? "Reassign" : "Assign"}</button></td>
              </tr>`;
            }).join("") : `<tr><td colspan="8"><div class="empty"><h4>No loads posted</h4><p>Post your first load to start matching carriers.</p></div></td></tr>`}
          </tbody>
        </table>
      </div>
    </div>
  `;
}

function showLoadForm() {
  const opt = (arr, cur) => arr.map((v) => `<option value="${v}" ${cur === v ? "selected" : ""}>${v}</option>`).join("");
  openModal("Post a load", `
    <div class="form-grid">
      <div class="field"><label>Load number *</label><input id="ldNum" placeholder="TA-2031" /></div>
      <div class="field"><label>Broker</label><input id="ldBroker" placeholder="TQL" /></div>
      <div class="field"><label>Origin</label><input id="ldOrigin" placeholder="Dallas, TX" /></div>
      <div class="field"><label>Destination</label><input id="ldDest" placeholder="Denver, CO" /></div>
      <div class="field"><label>Pickup date</label><input id="ldPickup" type="date" /></div>
      <div class="field"><label>Delivery date</label><input id="ldDelivery" type="date" /></div>
      <div class="field"><label>Equipment</label><select id="ldEquip">${opt(TRUCKS, "Dry Van")}</select></div>
      <div class="field"><label>Weight</label><input id="ldWeight" placeholder="42000 lbs" /></div>
      <div class="field"><label>Rate ($)</label><input id="ldRate" type="number" placeholder="2400" /></div>
      <div class="field"><label>Miles</label><input id="ldMiles" type="number" placeholder="880" /></div>
      <div class="field full"><label>Commodity</label><input id="ldCommodity" placeholder="General freight" /></div>
    </div>
  `, `<button class="btn ghost" onclick="closeModal()">Cancel</button><button class="btn primary" id="ldSave">Post load</button>`);

  $("#ldSave").onclick = async () => {
    const payload = {
      load_number: $("#ldNum").value.trim(),
      broker: $("#ldBroker").value.trim(),
      origin: $("#ldOrigin").value.trim(),
      destination: $("#ldDest").value.trim(),
      pickup_date: $("#ldPickup").value,
      delivery_date: $("#ldDelivery").value,
      equipment: $("#ldEquip").value,
      weight: $("#ldWeight").value.trim(),
      rate: Number($("#ldRate").value) || 0,
      miles: Number($("#ldMiles").value) || 0,
      commodity: $("#ldCommodity").value.trim(),
    };
    if (!payload.load_number) return toast("Load number is required", "err");
    try { await API.post("/api/loads", payload); closeModal(); toast("Load posted"); renderLoads(); }
    catch (e) { toast(e.message, "err"); }
  };
}
window.showLoadForm = showLoadForm;

let LOADS_BY_ID = {};

async function assignLoad(loadId) {
  const load = LOADS_BY_ID[loadId] || {};
  let carriers = await API.get(`/api/loads/match?equipment=${encodeURIComponent(load.equipment || "")}`);
  if (!carriers.length) carriers = await API.get("/api/carriers?status=active&limit=100");
  const rows = carriers.map((c) => `
    <div class="mini-row" style="cursor:pointer;border:1px solid var(--line-soft);border-radius:10px;margin-bottom:7px" onclick="doAssign(${loadId}, ${c.id})">
      <div class="avatar">${esc(initials(c.driver_name))}</div>
      <div class="m-info"><strong>${esc(c.driver_name)}</strong><span>${esc(c.truck_type)} · ${esc(c.home_base_city || "")}${c.home_base_state ? ", " + esc(c.home_base_state) : ""} · ${esc(c.phone)}</span></div>
      <div class="m-right">${scoreHTML(c.answerability_score)}</div>
    </div>`).join("");
  openModal(`Assign load ${load.load_number || ""}`, rows || `<div class="empty"><h4>No matching carriers</h4><p>Add carriers or widen the equipment filter.</p></div>`);
}
window.assignLoad = assignLoad;

async function doAssign(loadId, carrierId) {
  try { await API.put("/api/loads/" + loadId, { carrier_id: carrierId, status: "assigned" }); closeModal(); toast("Carrier assigned"); renderLoads(); }
  catch (e) { toast(e.message, "err"); }
}
window.doAssign = doAssign;

/* ================= CALLS ================= */
async function renderCalls() {
  const [calls, carriers] = await Promise.all([API.get("/api/calls"), API.get("/api/carriers?limit=500")]);
  const cmap = Object.fromEntries(carriers.map((c) => [c.id, c]));
  const answered = calls.filter((c) => c.outcome === "answered").length;
  const rate = calls.length ? Math.round((answered / calls.length) * 100) : 0;

  $("#view").innerHTML = `
    <div class="stat-grid" style="margin-bottom:16px">
      <div class="stat"><div class="s-top"><span class="s-label">Calls logged</span></div><div class="s-val">${calls.length}</div><div class="s-sub">all time</div></div>
      <div class="stat"><div class="s-top"><span class="s-label">Answer rate</span></div><div class="s-val" style="color:#4ade80">${rate}%</div><div class="s-sub">${answered} answered</div></div>
      <div class="stat"><div class="s-top"><span class="s-label">Voicemail</span></div><div class="s-val" style="color:#fbbf24">${calls.filter((c) => c.outcome === "voicemail").length}</div><div class="s-sub">left a message</div></div>
      <div class="stat"><div class="s-top"><span class="s-label">Follow-ups</span></div><div class="s-val" style="color:#c4b5fd">${calls.filter((c) => c.outcome === "callback_requested").length}</div><div class="s-sub">callbacks requested</div></div>
    </div>
    <div class="card">
      <div class="card-head"><div><h3>Call history</h3><p>Newest first — click a row to open the carrier</p></div>
        <button class="btn ghost sm" onclick="showQuickCall()">Log a call</button></div>
      <div class="table-wrap">
        <table>
          <thead><tr><th>Driver</th><th>Phone</th><th>Outcome</th><th>Duration</th><th>Notes</th><th>When</th></tr></thead>
          <tbody>
            ${calls.length ? calls.map((c) => {
              const car = cmap[c.carrier_id];
              return `<tr onclick="openCarrier(${c.carrier_id})">
                <td class="td-name">${esc(car ? car.driver_name : "Deleted carrier")}</td>
                <td class="mono">${esc(car ? car.phone : "—")}</td>
                <td>${outcomePill(c.outcome)}</td>
                <td>${c.duration_sec ? c.duration_sec + "s" : "—"}</td>
                <td style="color:var(--muted-2);max-width:220px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(c.notes || "—")}</td>
                <td style="color:var(--muted-2);white-space:nowrap">${relTime(c.called_at)}</td>
              </tr>`;
            }).join("") : `<tr><td colspan="6"><div class="empty"><h4>No calls logged</h4><p>Open a carrier and tap an outcome button to start tracking.</p></div></td></tr>`}
          </tbody>
        </table>
      </div>
    </div>
  `;
}

function showQuickCall() {
  API.get("/api/carriers?limit=500").then((carriers) => {
    const opts = carriers.map((c) => `<option value="${c.id}">${esc(c.driver_name)} — ${esc(c.phone)}</option>`).join("");
    openModal("Log a call", `
      <div class="form-grid">
        <div class="field full"><label>Carrier</label><select id="qcCarrier">${opts}</select></div>
        <div class="field"><label>Outcome</label><select id="qcOutcome">
          <option value="answered">Answered</option><option value="voicemail">Voicemail</option>
          <option value="no_answer">No answer</option><option value="callback_requested">Callback requested</option>
          <option value="busy">Busy</option><option value="disconnected">Disconnected</option><option value="wrong_number">Wrong number</option>
        </select></div>
        <div class="field"><label>Duration (sec)</label><input id="qcDur" type="number" placeholder="0" /></div>
        <div class="field full"><label>Notes</label><textarea id="qcNotes" placeholder="Rate discussed, lane, follow-up…"></textarea></div>
      </div>
    `, `<button class="btn ghost" onclick="closeModal()">Cancel</button><button class="btn primary" id="qcSave">Save</button>`);
    $("#qcSave").onclick = async () => {
      try {
        await API.post("/api/calls", { carrier_id: Number($("#qcCarrier").value), outcome: $("#qcOutcome").value, duration_sec: Number($("#qcDur").value) || 0, notes: $("#qcNotes").value.trim() });
        closeModal(); toast("Call logged"); renderCalls();
      } catch (e) { toast(e.message, "err"); }
    };
  });
}
window.showQuickCall = showQuickCall;

/* ================= IMPORT ================= */
function renderImport() {
  $("#view").innerHTML = `
    <div class="banner warn">
      <svg viewBox="0 0 24 24"><path d="M10.29 3.86 1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0Z"/><path d="M12 9v4M12 17h.01"/></svg>
      <div><strong>This tool does not scrape phone numbers, and you shouldn't either.</strong> "Live active numbers guaranteed to answer" isn't something any tool can lawfully or reliably deliver — no API can promise a human picks up. Import carriers you have a lawful basis to contact (your own list, referrals, opt-ins, or publicly listed business dispatch lines), and respect TCPA / DNC rules and opt-outs.</div>
    </div>

    <div class="grid-2">
      <div class="card">
        <div class="card-head"><div><h3>Import carriers from CSV</h3><p>Headers are auto-detected — flexible naming</p></div></div>
        <div class="card-body">
          <div class="dropzone" id="dropzone">
            <svg viewBox="0 0 24 24"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><path d="m17 8-5-5-5 5"/><path d="M12 3v12"/></svg>
            <h4>Drop a CSV here, or click to browse</h4>
            <p>Every imported number is auto-checked on arrival</p>
            <input type="file" id="csvFile" accept=".csv" style="display:none" />
          </div>
          <div id="importResult" style="margin-top:16px"></div>
        </div>
      </div>

      <div class="card">
        <div class="card-head"><div><h3>Expected columns</h3><p>Only a driver name or phone is required</p></div></div>
        <div class="card-body">
          <p style="font-size:12.5px;color:var(--muted-2);line-height:1.6;margin-bottom:12px">
            Recognized header aliases are matched automatically, so <span class="mono">phone</span>, <span class="mono">phone_number</span>,
            <span class="mono">mobile</span>, or <span class="mono">cell</span> all work.
          </p>
          <table style="font-size:12.5px">
            <thead><tr><th>Column</th><th>Aliases</th></tr></thead>
            <tbody>
              <tr><td class="mono">driver_name</td><td style="color:var(--muted-2)">driver, name, contact</td></tr>
              <tr><td class="mono">company_name</td><td style="color:var(--muted-2)">company, carrier</td></tr>
              <tr><td class="mono">phone</td><td style="color:var(--muted-2)">phone_number, mobile, cell</td></tr>
              <tr><td class="mono">email</td><td style="color:var(--muted-2)">email_address</td></tr>
              <tr><td class="mono">mc_number</td><td style="color:var(--muted-2)">mc, mc#</td></tr>
              <tr><td class="mono">dot_number</td><td style="color:var(--muted-2)">dot, usdot</td></tr>
              <tr><td class="mono">truck_type</td><td style="color:var(--muted-2)">equipment_type</td></tr>
              <tr><td class="mono">home_base_state</td><td style="color:var(--muted-2)">state</td></tr>
            </tbody>
          </table>
          <a class="btn ghost sm" style="margin-top:14px" href="data:text/csv;charset=utf-8,driver_name,company_name,phone,email,mc_number,dot_number,truck_type,home_base_city,home_base_state%0AMarcus%20Bell,Ironline%20Logistics,(214)%20555-0142,marcus%40ironline.com,MC123456,3456789,Dry%20Van,Dallas,TX%0A" download="carrier-template.csv">Download template</a>
        </div>
      </div>
    </div>
  `;

  const dz = $("#dropzone"), fileInput = $("#csvFile");
  dz.onclick = () => fileInput.click();
  dz.ondragover = (e) => { e.preventDefault(); dz.classList.add("drag"); };
  dz.ondragleave = () => dz.classList.remove("drag");
  dz.ondrop = (e) => { e.preventDefault(); dz.classList.remove("drag"); if (e.dataTransfer.files[0]) uploadCSV(e.dataTransfer.files[0]); };
  fileInput.onchange = () => { if (fileInput.files[0]) uploadCSV(fileInput.files[0]); };
}

async function uploadCSV(file) {
  const fd = new FormData();
  fd.append("file", file);
  $("#importResult").innerHTML = `<div class="skeleton" style="height:60px"></div>`;
  try {
    const res = await fetch("/api/carriers/import", { method: "POST", body: fd });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Import failed");
    $("#importResult").innerHTML = `
      <div class="banner" style="margin:0">
        <svg viewBox="0 0 24 24"><path d="M20 6 9 17l-5-5"/></svg>
        <div><strong>Imported ${data.created} of ${data.total} rows.</strong><br/>
        ${data.skipped_duplicates} skipped (duplicate phone or blank row). Numbers were auto-checked on arrival.</div>
      </div>`;
    toast(`Imported ${data.created} carriers`);
    state.carriersLoaded = false;
    loadCarriers(true);
  } catch (e) {
    $("#importResult").innerHTML = `<div class="banner warn" style="margin:0"><div>${esc(e.message)}</div></div>`;
    toast(e.message, "err");
  }
}

/* ================= SETTINGS ================= */
async function renderSettings() {
  const s = await API.get("/api/settings");
  $("#verifyTitle").textContent = s.twilio_configured ? "Live verification on" : "Heuristic mode";
  $("#verifyText").textContent = s.twilio_configured
    ? "Twilio Lookup is connected — numbers get live carrier + disconnect checks."
    : "Numbers are format-checked only. Add Twilio keys for live disconnect/carrier checks.";
  $("#twilioDot").className = "dot " + (s.twilio_configured ? "on" : "off");

  $("#view").innerHTML = `
    <div class="banner">
      <svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="10"/><path d="M12 16v-4M12 8h.01"/></svg>
      <div><strong>Honest note on "numbers that never go to voicemail":</strong> no technology can guarantee a human answers a call. What this system does is rank numbers by measured likelihood — line type (mobile vs landline vs VoIP), live disconnect status via Twilio, and your own historical answer rate per number. Over time the answer-rate data makes your call list dramatically more efficient.</div>
    </div>

    <div class="grid-2">
      <div class="card">
        <div class="card-head"><div><h3>Verification provider</h3><p>Twilio Lookup v2 — live line type & disconnect checks</p></div>
          <span class="pill ${s.twilio_configured ? "green" : "amber"}"><span class="pdot"></span>${s.twilio_configured ? "Connected" : "Not connected"}</span></div>
        <div class="card-body">
          <p style="font-size:12.5px;color:var(--muted-2);line-height:1.65;margin-bottom:14px">
            Keys are read from environment variables and never stored in the database or exposed to the browser.
            Without them, the app runs in <strong style="color:#c9d5e6">heuristic mode</strong>: it validates NANP/E.164 format and
            estimates answerability from line type, but cannot detect a disconnected line.
          </p>
          <div class="form-grid">
            <div class="field full"><label>TWILIO_ACCOUNT_SID</label><input value="${s.twilio_sid_set ? "•••••••• configured" : ""}" placeholder="ACxxxxxxxx…" disabled /></div>
            <div class="field full"><label>TWILIO_AUTH_TOKEN</label><input value="${s.twilio_sid_set ? "•••••••• configured" : ""}" placeholder="set in .env" disabled /></div>
            <div class="field full"><label>TWILIO_LOOKUP_ENABLED</label><input value="${s.twilio_configured ? "true" : "false"}" disabled /></div>
          </div>
          <p style="font-size:11.5px;color:#5b6678;margin-top:12px">
            Set these in <span class="mono">.env</span>, then restart the server. Get keys at console.twilio.com.
          </p>
        </div>
      </div>

      <div class="card">
        <div class="card-head"><div><h3>Dispatch profile</h3><p>Shown across the workspace</p></div></div>
        <div class="card-body">
          <div class="form-grid">
            <div class="field full"><label>Company name</label><input id="setCompany" value="${esc(s.company_name)}" /></div>
            <div class="field full"><label>Dispatcher name</label><input id="setDispatcher" value="${esc(s.dispatcher_name)}" /></div>
          </div>
          <div style="display:flex;gap:8px;margin-top:16px">
            <button class="btn primary" id="saveSettings">Save profile</button>
            <button class="btn ghost" onclick="verifyAll()">Verify all unverified</button>
          </div>
          <div style="margin-top:22px;padding-top:18px;border-top:1px solid var(--line-soft)">
            <h4 style="font-size:11px;letter-spacing:.7px;text-transform:uppercase;color:var(--muted-2);margin-bottom:10px">About</h4>
            <dl class="kv" style="font-size:12.5px">
              <dt>Version</dt><dd>1.0.0</dd>
              <dt>Database</dt><dd>SQLite (truckauto.db)</dd>
              <dt>Stack</dt><dd>FastAPI · SQLAlchemy · vanilla JS</dd>
            </dl>
          </div>
        </div>
      </div>
    </div>
  `;
  $("#saveSettings").onclick = async () => {
    try {
      await API.put("/api/settings", { company_name: $("#setCompany").value, dispatcher_name: $("#setDispatcher").value });
      toast("Profile saved");
    } catch (e) { toast(e.message, "err"); }
  };
}

/* ================= GLOBAL ACTIONS ================= */
$("#btnAddCarrier").onclick = () => showCarrierForm();
$("#btnVerifyAll").onclick = () => verifyAll();

async function verifyAll() {
  const btn = $("#btnVerifyAll");
  const orig = btn.innerHTML;
  btn.disabled = true;
  btn.innerHTML = `<svg class="spin" viewBox="0 0 24 24"><path d="M21 12a9 9 0 1 1-6.22-8.56"/></svg> Verifying…`;
  try {
    let total = 0, more = true;
    while (more) {
      const r = await API.post("/api/carriers/verify-batch?limit=50");
      total += r.checked;
      more = r.checked === 50;
    }
    toast(total ? `Checked ${total} numbers` : "All numbers already verified");
    state.carriersLoaded = false;
    if (state.route === "carriers") renderCarriers();
    else if (state.route === "dashboard") renderDashboard();
  } catch (e) { toast(e.message, "err"); }
  finally { btn.disabled = false; btn.innerHTML = orig; }
}

let searchTimer;
$("#globalSearch").addEventListener("input", (e) => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => {
    state.filters.q = e.target.value.trim();
    state.carriersLoaded = false;
    if (state.route !== "carriers") location.hash = "#/carriers";
    else {
      loadCarriers(true).then(() => {
        $("#carrierRows").innerHTML = carrierRowsHTML(state.carriers);
        $("#carrierCount").textContent = state.carriers.length + " carriers";
      });
    }
  }, 280);
});

document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") { closeModal(); closeDrawer(); }
  if (e.key === "/" && document.activeElement.tagName !== "INPUT" && document.activeElement.tagName !== "TEXTAREA") {
    e.preventDefault(); $("#globalSearch").focus();
  }
});

/* ---------- boot ---------- */
(async function boot() {
  try {
    const s = await API.get("/api/settings");
    $("#verifyTitle").textContent = s.twilio_configured ? "Live verification on" : "Heuristic mode";
    $("#verifyText").textContent = s.twilio_configured
      ? "Twilio connected — live disconnect & carrier checks active."
      : "Format checks only. Add Twilio keys for live disconnect checks.";
    $("#twilioDot").className = "dot " + (s.twilio_configured ? "on" : "off");
  } catch {}
  navigate();
})();
