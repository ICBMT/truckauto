/* ================= TruckAuto SPA v2 ================= */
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
  filters: { q: "", status: "", availability: "", risk_tier: "", truck_type: "", state: "", sort: "activation" },
  providers: [],
  selectedProvider: "simulated",
  activeJob: null,
  pollTimer: null,
  harvestedStates: [],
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
const fmtDate = (d) => d ? new Date(d).toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" }) : "—";
const relTime = (d) => {
  if (!d) return "never";
  const diff = (Date.now() - new Date(d).getTime()) / 1000;
  if (diff < 0) return "just now";
  if (diff < 60) return "just now";
  if (diff < 3600) return Math.floor(diff / 60) + "m ago";
  if (diff < 86400) return Math.floor(diff / 3600) + "h ago";
  if (diff < 604800) return Math.floor(diff / 86400) + "d ago";
  return fmtDate(d);
};
const initials = (n) => (n || "?").split(" ").filter(Boolean).map((w) => w[0]).slice(0, 2).join("").toUpperCase();

function meterClass(v) { return v >= 65 ? "m-good" : v >= 35 ? "m-mid" : "m-bad"; }
function meterRow(label, value, hint) {
  return `<div class="meter-row" title="${esc(hint || "")}">
      <span class="m-label">${label}</span>
      <span class="meter-track ${meterClass(value)}"><i style="width:${Math.max(2, Math.min(100, value))}%"></i></span>
      <span class="m-val">${value}</span>
    </div>`;
}

const activationCell = (v) => `<div style="display:flex;align-items:center;gap:7px">
    <span class="meter-track ${meterClass(v)}" style="width:52px"><i style="width:${Math.max(2, Math.min(100, v))}%"></i></span>
    <span style="font-size:12px;font-weight:700;font-variant-numeric:tabular-nums">${v}</span>
  </div>`;

const TIER_INFO = {
  callable: { cls: "callable", label: "Call now", short: "Call now" },
  caution: { cls: "caution", label: "Worth a call", short: "Worth a call" },
  stale: { cls: "stale", label: "Long shot", short: "Long shot" },
  dead: { cls: "dead", label: "Don't dial", short: "Don't dial" },
  unknown: { cls: "unknown", label: "Unscored", short: "Unscored" },
};
function tierPill(tier, short = false) {
  const t = TIER_INFO[tier] || TIER_INFO.unknown;
  return `<span class="tier ${t.cls}"><span class="tdot"></span>${short ? t.short : t.label}</span>`;
}

const LINE_LABEL = {
  mobile: "Mobile", landline: "Landline", fixed_or_mobile: "Mobile/landline",
  voip: "VoIP", toll_free: "Toll-free", premium: "Premium", personal: "Personal",
  uan: "IVR", pager: "Pager", voicemail: "Voicemail", shared_cost: "Shared cost", unknown: "Unknown",
};
const lineLabel = (t) => LINE_LABEL[t] || "Unknown";

const SOURCE_LABEL = { fmcsa: "FMCSA", census_csv: "Census CSV", simulated: "Simulated", csv_import: "Imported", manual: "Manual", seed_demo: "Simulated" };
function srcBadge(source) {
  const key = source === "seed_demo" ? "simulated" : source;
  return `<span class="src-badge ${esc(key)}">${esc(SOURCE_LABEL[source] || source || "?")}</span>`;
}

const loadStatusPill = (s) => {
  const map = { available: ["amber", "Available"], assigned: ["blue", "Assigned"], in_transit: ["purple", "In transit"], delivered: ["green", "Delivered"], cancelled: ["red", "Cancelled"] };
  const [cls, label] = map[s] || ["gray", s];
  return `<span class="pill ${cls}">${label}</span>`;
};
const outcomePill = (o) => {
  const map = {
    answered: ["green", "Answered"], voicemail: ["amber", "Voicemail"], no_answer: ["red", "No answer"],
    busy: ["amber", "Busy"], callback_requested: ["purple", "Callback"], disconnected: ["red", "Disconnected"],
    wrong_number: ["red", "Wrong number"],
  };
  const [cls, label] = map[o] || ["gray", o];
  return `<span class="pill ${cls}"><span class="pdot"></span>${label}</span>`;
};
const availPill = (a) => {
  const map = { available: ["green", "Available"], on_load: ["blue", "On load"], home_time: ["amber", "Home time"], unavailable: ["gray", "Unavailable"] };
  const [cls, label] = map[a] || ["gray", a];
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

function closeDrawer() {
  $("#drawer").classList.remove("open");
  $("#drawerScrim").classList.remove("open");
}
window.closeDrawer = closeDrawer;
$("#drawerScrim").addEventListener("click", closeDrawer);
$("#drawerClose").addEventListener("click", closeDrawer);

/* ================= ROUTER ================= */
const ROUTES = {
  dashboard: { title: "Dashboard", sub: "Harvest health and contactability at a glance", render: renderDashboard },
  harvest: { title: "Harvest", sub: "Pull carrier records continuously from a live source", render: renderHarvest },
  carriers: { title: "Carriers", sub: "Scored contacts — activation risk and answer odds", render: renderCarriers },
  loads: { title: "Loads", sub: "Available freight and carrier assignments", render: renderLoads },
  calls: { title: "Call Log", sub: "Every outcome retrains your answer-rate model", render: renderCalls },
  import: { title: "Import Data", sub: "Bring in your own carrier list via CSV", render: renderImport },
  settings: { title: "Settings", sub: "Data sources, engine tuning and company profile", render: renderSettings },
};

function stopPolling() {
  if (state.pollTimer) { clearInterval(state.pollTimer); state.pollTimer = null; }
}

async function navigate() {
  const hash = location.hash.replace(/^#\/?/, "") || "dashboard";
  const route = ROUTES[hash] ? hash : "dashboard";
  state.route = route;
  stopPolling();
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
  const [stats, top, recent, breakdown] = await Promise.all([
    API.get("/api/dashboard/stats"),
    API.get("/api/dashboard/top-carriers?limit=7"),
    API.get("/api/dashboard/recent-calls?limit=8"),
    API.get("/api/dashboard/risk-breakdown"),
  ]);
  $("#navCarrierCount").textContent = stats.total_carriers;

  const total = stats.total_carriers || 1;
  const pct = (n) => Math.round((n / total) * 100);
  const dist = [
    { k: "callable", n: stats.callable_count, c: "#22c55e" },
    { k: "caution", n: stats.caution_count, c: "#f59e0b" },
    { k: "stale", n: stats.stale_count, c: "#f97316" },
    { k: "dead", n: stats.dead_count, c: "#ef4444" },
  ];

  $("#view").innerHTML = `
    <div class="stat-grid">
      <div class="stat">
        <div class="s-top"><span class="s-label">Carriers on file</span><span class="s-ico"><svg viewBox="0 0 24 24"><path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/></svg></span></div>
        <div class="s-val">${stats.total_carriers}</div>
        <div class="s-sub">${stats.active_carriers} active · ${stats.available_now} available now</div>
      </div>
      <div class="stat">
        <div class="s-top"><span class="s-label">Call now</span><span class="s-ico" style="color:#4ade80"><svg viewBox="0 0 24 24"><path d="M22 16.92v3a2 2 0 0 1-2.18 2 19.79 19.79 0 0 1-8.63-3.07 19.5 19.5 0 0 1-6-6 19.79 19.79 0 0 1-3.07-8.67A2 2 0 0 1 4.11 2h3a2 2 0 0 1 2 1.72c.13.96.36 1.9.7 2.81a2 2 0 0 1-.45 2.11L8.09 9.91a16 16 0 0 0 6 6l1.27-1.27a2 2 0 0 1 2.11-.45c.9.34 1.85.57 2.81.7A2 2 0 0 1 22 16.92Z"/></svg></span></div>
        <div class="s-val" style="color:#4ade80">${stats.callable_count}</div>
        <div class="s-sub">${pct(stats.callable_count)}% of your list</div>
      </div>
      <div class="stat">
        <div class="s-top"><span class="s-label">Don't dial</span><span class="s-ico" style="color:#f87171"><svg viewBox="0 0 24 24"><path d="M12 2 2 22h20L12 2Z"/><path d="M12 9v5M12 18h.01"/></svg></span></div>
        <div class="s-val" style="color:#f87171">${stats.dead_count}</div>
        <div class="s-sub">${pct(stats.dead_count)}% dead or disconnected</div>
      </div>
      <div class="stat">
        <div class="s-top"><span class="s-label">Avg activation</span><span class="s-ico"><svg viewBox="0 0 24 24"><path d="M22 12h-4l-3 9L9 3l-3 9H2"/></svg></span></div>
        <div class="s-val">${stats.avg_activation}<span style="font-size:14px;color:var(--muted-2)">%</span></div>
        <div class="s-sub">likelihood numbers are still live</div>
      </div>
      <div class="stat">
        <div class="s-top"><span class="s-label">Answer rate</span><span class="s-ico"><svg viewBox="0 0 24 24"><path d="M3 3v18h18"/><path d="m19 9-5 5-4-4-3 3"/></svg></span></div>
        <div class="s-val">${stats.answer_rate}<span style="font-size:14px;color:var(--muted-2)">%</span></div>
        <div class="s-sub">${stats.total_calls} calls logged</div>
      </div>
    </div>

    <div class="grid-2">
      <div class="card">
        <div class="card-head">
          <div><h3>Risk distribution</h3><p>Where your ${stats.total_carriers} carriers sit right now</p></div>
          <button class="btn ghost sm" onclick="location.hash='#/carriers'">Work the list</button>
        </div>
        <div class="card-body">
          <div class="dist">
            ${dist.map((d) => `<i style="width:${pct(d.n)}%;background:${d.c}"></i>`).join("")}
          </div>
          <div class="dist-key" style="margin-bottom:16px">
            ${dist.map((d) => `<span><i style="background:${d.c}"></i>${TIER_INFO[d.k].label} · ${d.n}</span>`).join("")}
          </div>
          <div class="split-2">
            ${Object.entries(breakdown.lines).filter(([k]) => k !== "unknown" && k !== "none").slice(0, 4).map(([k, v]) =>
              `<div class="mini-stat"><strong>${v}</strong><span>${esc(lineLabel(k))} lines</span></div>`).join("")}
          </div>
        </div>
      </div>

      <div class="card">
        <div class="card-head"><div><h3>Best calls right now</h3><p>Highest joint probability of a human answering</p></div></div>
        <div class="card-body flush">
          ${top.length ? `<div class="mini-list">${top.map((c) => `
            <div class="mini-row" style="cursor:pointer" onclick="openCarrier(${c.id})">
              <div class="avatar">${esc(initials(c.driver_name))}</div>
              <div class="m-info">
                <strong>${esc(c.driver_name)}</strong>
                <span>${esc(c.truck_type)} · ${esc(c.home_base_state || "—")} · ${esc(c.phone)}</span>
              </div>
              <div class="m-right">${tierPill(c.risk_tier, true)}<div style="margin-top:4px;font-size:11px;color:var(--muted-2)">answers ${c.answerability_score}%</div></div>
            </div>`).join("")}</div>`
            : `<div class="empty"><h4>No carriers yet</h4><p>Head to Harvest and start pulling records.</p></div>`}
        </div>
      </div>
    </div>

    <div class="card" style="margin-top:16px">
      <div class="card-head"><div><h3>Recent activity</h3><p>Latest call outcomes</p></div></div>
      <div class="card-body flush">
        ${recent.length ? `<div class="mini-list">${recent.map((r) => `
          <div class="mini-row" style="cursor:pointer" onclick="openCarrier(${r.carrier_id})">
            <div class="tl-dot" style="background:${r.outcome === "answered" ? "#22c55e" : r.outcome === "voicemail" ? "#f59e0b" : r.outcome === "callback_requested" ? "#a78bfa" : "#ef4444"}"></div>
            <div class="m-info"><strong>${esc(r.driver_name)}</strong><span>${esc(r.outcome.replace(/_/g, " "))} · ${relTime(r.called_at)}</span></div>
            <div class="m-right mono" style="font-size:11.5px;color:var(--muted-2)">${esc(r.phone)}</div>
          </div>`).join("")}</div>`
          : `<div class="empty"><h4>No calls logged</h4><p>Log outcomes from a carrier's detail panel.</p></div>`}
      </div>
    </div>
  `;
}

/* ================= HARVEST ================= */
async function renderHarvest() {
  const [providers, jobs, hstats] = await Promise.all([
    API.get("/api/fetch/providers"),
    API.get("/api/fetch/jobs?limit=8"),
    API.get("/api/fetch/stats"),
  ]);
  state.providers = providers;

  if (!providers.find((p) => p.name === state.selectedProvider && p.available)) {
    const firstOk = providers.find((p) => p.available);
    if (firstOk) state.selectedProvider = firstOk.name;
  }
  const sel = providers.find((p) => p.name === state.selectedProvider) || providers[0];

  const running = jobs.find((j) => j.running);
  if (running) state.activeJob = running;

  const fmt = (n) => (n || 0).toLocaleString();

  $("#view").innerHTML = `
    <div class="harvest-top">
      <div class="card">
        <div class="card-head"><div><h3>Data source</h3><p>Where the next batch of carriers comes from</p></div></div>
        <div class="card-body">
          <div class="prov-list" id="provList">
            ${providers.map((p) => {
              const icon = p.name === "fmcsa" ? "🏛" : p.name === "census_csv" ? "📄" : "🧪";
              return `<div class="prov ${p.name === state.selectedProvider ? "selected" : ""} ${p.available ? "" : "disabled"}"
                        data-prov="${esc(p.name)}" data-available="${p.available}">
                  <div class="p-ico">${icon}</div>
                  <div class="p-body">
                    <strong>${esc(p.label)}${p.requires_key ? ' <span class="src-badge">key</span>' : ""}${p.name === "simulated" ? ' <span class="src-badge simulated">demo</span>' : ""}</strong>
                    <p>${esc(p.description)}</p>
                    ${!p.available ? `<div class="p-reason">⚠ ${esc(p.reason)}</div>` : ""}
                  </div>
                  <div class="p-check"></div>
                </div>`;
            }).join("")}
          </div>
        </div>
      </div>

      <div class="card">
        <div class="card-head"><div><h3>Run settings</h3><p>How far and how long to keep pulling</p></div></div>
        <div class="card-body">
          <div class="form-grid">
            <div class="field">
              <label>Stop after N carriers</label>
              <input id="hTarget" type="number" min="1" placeholder="Blank = until stopped" />
            </div>
            <div class="field">
              <label>Mode</label>
              <select id="hMode">
                <option value="harvest">Harvest new records</option>
                <option value="refresh">Refresh existing</option>
              </select>
            </div>
            <div class="field full">
              <label>Limit to states <span style="color:#5b6678;font-weight:400">(optional)</span></label>
              <div class="chip-select" id="stateChips">
                ${STATES.map((s) => `<span class="chip-sel ${state.harvestedStates.includes(s) ? "on" : ""}" data-st="${s}">${s}</span>`).join("")}
              </div>
            </div>
            <div class="field full">
              <label class="toggle">
                <input type="checkbox" id="hContinuous" />
                <span class="track"></span>
                <span>Keep running continuously — loop the source and pick up registry changes</span>
              </label>
            </div>
            <div class="field full">
              <label class="toggle">
                <input type="checkbox" id="hRequirePhone" checked />
                <span class="track"></span>
                <span>Only keep records that have a phone number</span>
              </label>
            </div>
          </div>
          <div style="display:flex;gap:9px;margin-top:16px">
            <button class="btn primary" id="btnStartHarvest" style="flex:1;justify-content:center" ${sel && sel.available ? "" : "disabled"}>
              <svg viewBox="0 0 24 24"><path d="m5 3 14 9-14 9V3Z"/></svg> Start harvest
            </button>
            <button class="btn ghost" id="btnStopHarvest" style="display:none">Stop</button>
          </div>
        </div>
      </div>
    </div>

    <div class="card job-live" id="liveJobCard" style="margin-top:16px;display:none">
      <div class="card-head">
        <div style="display:flex;align-items:center;gap:10px">
          <span class="live-dot"></span>
          <div><h3 id="jobTitle">Harvest running</h3><p id="jobNote">Starting…</p></div>
        </div>
        <button class="btn ghost sm" id="btnStopLive">Stop</button>
      </div>
      <div class="card-body">
        <div class="progress-wrap ${0 ? "" : "indeterminate"}" id="jobProgress"><i style="width:0%"></i></div>
        <div class="job-counts" id="jobCounts"></div>
        <div class="console" id="jobLog" style="margin-top:14px">Waiting for output…</div>
      </div>
    </div>

    <div class="grid-2" style="margin-top:16px">
      <div class="card">
        <div class="card-head"><div><h3>Recent runs</h3><p>Every harvest, with what it produced</p></div></div>
        <div class="table-wrap">
          <table>
            <thead><tr><th>Source</th><th>Mode</th><th>Status</th><th>New</th><th>Refreshed</th><th>Scanned</th><th></th></tr></thead>
            <tbody>
              ${jobs.length ? jobs.map((j) => `
                <tr onclick="loadJobIntoPanel(${j.id})">
                  <td class="td-name">${esc(SOURCE_LABEL[j.provider] || j.provider)}<small>${relTime(j.created_at)}</small></td>
                  <td style="color:var(--muted-2)">${esc(j.mode)}</td>
                  <td>${jobStatusPill(j.status)}</td>
                  <td class="mono" style="color:#4ade80">+${fmt(j.created_count)}</td>
                  <td class="mono">${fmt(j.updated_count)}</td>
                  <td class="mono" style="color:var(--muted-2)">${fmt(j.found)}</td>
                  <td class="td-actions">${j.running ? '<span class="live-dot"></span>' : ""}</td>
                </tr>`).join("")
              : `<tr><td colspan="7"><div class="empty"><h4>No harvests yet</h4><p>Pick a source above and start your first run.</p></div></td></tr>`}
            </tbody>
          </table>
        </div>
      </div>

      <div class="card">
        <div class="card-head"><div><h3>What you've collected</h3><p>By source and by risk tier</p></div></div>
        <div class="card-body">
          <div class="kv" style="grid-template-columns:120px 1fr;margin-bottom:14px">
            <dt>Total carriers</dt><dd>${fmt(hstats.total)}</dd>
            ${Object.entries(hstats.sources).map(([k, v]) => `<dt>${esc(SOURCE_LABEL[k] || k)}</dt><dd>${fmt(v)}</dd>`).join("")}
          </div>
          <div class="dist" style="margin-bottom:10px">
            ${["callable", "caution", "stale", "dead"].map((k) => {
              const n = hstats.tiers[k] || 0;
              const c = { callable: "#22c55e", caution: "#f59e0b", stale: "#f97316", dead: "#ef4444" }[k];
              return `<i style="width:${(n / (hstats.total || 1)) * 100}%;background:${c}"></i>`;
            }).join("")}
          </div>
          <div class="dist-key">
            ${["callable", "caution", "stale", "dead"].map((k) => {
              const c = { callable: "#22c55e", caution: "#f59e0b", stale: "#f97316", dead: "#ef4444" }[k];
              return `<span><i style="background:${c}"></i>${TIER_INFO[k].label} · ${hstats.tiers[k] || 0}</span>`;
            }).join("")}
          </div>
          <button class="btn ghost sm" style="margin-top:18px;width:100%;justify-content:center" onclick="rescoreAll()">
            Re-score everything with current data
          </button>
        </div>
      </div>
    </div>
  `;

  // provider selection
  $$("#provList .prov").forEach((el) => {
    el.onclick = () => {
      if (el.dataset.available !== "true") return toast("This source isn't configured yet", "err");
      state.selectedProvider = el.dataset.prov;
      $$("#provList .prov").forEach((p) => p.classList.toggle("selected", p === el));
      const p = state.providers.find((x) => x.name === state.selectedProvider);
      $("#btnStartHarvest").disabled = !(p && p.available);
    };
  });

  // state chips
  $$("#stateChips .chip-sel").forEach((chip) => {
    chip.onclick = () => {
      const s = chip.dataset.st;
      chip.classList.toggle("on");
      state.harvestedStates = $$("#stateChips .chip-sel.on").map((c) => c.dataset.st);
    };
  });

  $("#btnStartHarvest").onclick = startHarvest;
  $("#btnStopHarvest").onclick = () => state.activeJob && stopJob(state.activeJob.id);
  $("#btnStopLive").onclick = () => state.activeJob && stopJob(state.activeJob.id);

  if (state.activeJob && state.activeJob.running) {
    showJobPanel(state.activeJob);
    beginPolling(state.activeJob.id);
  }
}

function jobStatusPill(status) {
  const map = {
    running: ["green", "Running"], queued: ["amber", "Queued"], stopping: ["amber", "Stopping"],
    stopped: ["gray", "Stopped"], done: ["blue", "Complete"], error: ["red", "Failed"],
  };
  const [cls, label] = map[status] || ["gray", status];
  return `<span class="pill ${cls}">${label}</span>`;
}

async function startHarvest() {
  const targetRaw = $("#hTarget").value.trim();
  const payload = {
    provider: state.selectedProvider,
    mode: $("#hMode").value,
    target_count: targetRaw ? Number(targetRaw) : null,
    continuous: $("#hContinuous").checked,
    states: state.harvestedStates,
    require_phone: $("#hRequirePhone").checked,
  };
  try {
    const job = await API.post("/api/fetch/jobs", payload);
    state.activeJob = job;
    showJobPanel(job);
    beginPolling(job.id);
    toast(`Harvest started — ${SOURCE_LABEL[job.provider] || job.provider}`);
  } catch (e) {
    toast(e.message, "err");
  }
}
window.startHarvest = startHarvest;

function showJobPanel(job) {
  $("#liveJobCard").style.display = "";
  $("#jobTitle").textContent = `${SOURCE_LABEL[job.provider] || job.provider} · ${job.mode === "refresh" ? "refresh" : "harvest"}`;
  $("#jobNote").textContent = job.progress_note || "Running…";
  $("#btnStopLive").style.display = job.running ? "" : "none";
  renderJobCounters(job);
  if (job.log) $("#jobLog").textContent = job.log;
}

function renderJobCounters(job) {
  const pctDone = job.target_count ? Math.min(100, ((job.created_count + job.updated_count) / job.target_count) * 100) : 0;
  const bar = $("#jobProgress");
  if (bar) {
    if (job.target_count) {
      bar.classList.remove("indeterminate");
      bar.querySelector("i").style.width = pctDone + "%";
    } else {
      bar.classList.add("indeterminate");
    }
  }
  const c = $("#jobCounts");
  if (c) {
    c.innerHTML = `
      <div class="jc"><strong>${(job.found || 0).toLocaleString()}</strong><span>scanned</span></div>
      <div class="jc"><strong style="color:#4ade80">${(job.created_count || 0).toLocaleString()}</strong><span>new</span></div>
      <div class="jc"><strong style="color:#60a5fa">${(job.updated_count || 0).toLocaleString()}</strong><span>refreshed</span></div>
      <div class="jc"><strong style="color:var(--muted-2)">${(job.skipped || 0).toLocaleString()}</strong><span>skipped</span></div>
      <div class="jc"><strong style="color:${job.error_count ? "#f87171" : "var(--muted-2)"}">${(job.error_count || 0).toLocaleString()}</strong><span>errors</span></div>`;
  }
}

function beginPolling(jobId) {
  stopPolling();
  state.pollTimer = setInterval(async () => {
    try {
      const job = await API.get(`/api/fetch/jobs/${jobId}`);
      state.activeJob = job;
      showJobPanel(job);
      const log = $("#jobLog");
      if (log) {
        const atBottom = log.scrollHeight - log.scrollTop - log.clientHeight < 40;
        log.textContent = job.log || "Waiting for output…";
        if (atBottom) log.scrollTop = log.scrollHeight;
      }
      if (!job.running && job.status !== "queued") {
        stopPolling();
        $("#btnStopLive").style.display = "none";
        $("#jobNote").textContent = job.progress_note || "Finished";
        toast(`Harvest ${job.status}: ${job.created_count} new carriers`, job.status === "error" ? "err" : "ok");
        state.carriersLoaded = false;
        if (state.route === "harvest") setTimeout(() => renderHarvest(), 900);
        else await refreshNavBadge();
      }
    } catch (e) { stopPolling(); }
  }, 900);
}

async function stopJob(id) {
  try {
    const job = await API.post(`/api/fetch/jobs/${id}/stop`);
    state.activeJob = job;
    showJobPanel(job);
    toast("Stopping…", "info");
  } catch (e) { toast(e.message, "err"); }
}
window.stopJob = stopJob;

async function loadJobIntoPanel(id) {
  try {
    const job = await API.get(`/api/fetch/jobs/${id}`);
    if (job.running) { state.activeJob = job; showJobPanel(job); beginPolling(job.id); return; }
    openModal(`Harvest ${job.id} · ${SOURCE_LABEL[job.provider] || job.provider}`, `
      <div class="kv" style="grid-template-columns:130px 1fr;margin-bottom:14px">
        <dt>Status</dt><dd>${jobStatusPill(job.status)}</dd>
        <dt>Mode</dt><dd>${esc(job.mode)}</dd>
        <dt>Scanned</dt><dd>${(job.found || 0).toLocaleString()}</dd>
        <dt>New carriers</dt><dd>${(job.created_count || 0).toLocaleString()}</dd>
        <dt>Refreshed</dt><dd>${(job.updated_count || 0).toLocaleString()}</dd>
        <dt>Skipped</dt><dd>${(job.skipped || 0).toLocaleString()}</dd>
        <dt>Errors</dt><dd>${(job.error_count || 0).toLocaleString()}</dd>
        <dt>Started</dt><dd>${job.started_at ? new Date(job.started_at).toLocaleString() : "—"}</dd>
        <dt>Finished</dt><dd>${job.finished_at ? new Date(job.finished_at).toLocaleString() : "—"}</dd>
      </div>
      <div class="console" style="height:220px">${esc(job.log || "No log output")}</div>
    `);
  } catch (e) { toast(e.message, "err"); }
}
window.loadJobIntoPanel = loadJobIntoPanel;

async function rescoreAll() {
  try {
    const r = await API.post("/api/fetch/rescore");
    toast(`Re-scored ${r.scored} carriers`);
    state.carriersLoaded = false;
    setTimeout(() => { if (state.route === "harvest") renderHarvest(); else navigate(); }, 400);
  } catch (e) { toast(e.message, "err"); }
}
window.rescoreAll = rescoreAll;

/* ================= CARRIERS ================= */
async function loadCarriers(force = false) {
  if (state.carriersLoaded && !force) return state.carriers;
  const f = state.filters;
  const qs = new URLSearchParams();
  Object.entries(f).forEach(([k, v]) => { if (v) qs.set(k, v); });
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
        <select class="select" id="fTier">${opt([["", "Any tier"], ["callable", "Call now"], ["caution", "Worth a call"], ["stale", "Long shot"], ["dead", "Don't dial"]], f.risk_tier)}</select>
        <select class="select" id="fAvail">${opt([["", "Any availability"], ["available", "Available"], ["on_load", "On load"], ["home_time", "Home time"], ["unavailable", "Unavailable"]], f.availability)}</select>
        <select class="select" id="fTruck">${opt([["", "Any equipment"], ...TRUCKS.map((t) => [t, t])], f.truck_type)}</select>
        <select class="select" id="fState">${opt([["", "Any state"], ...STATES.map((s) => [s, s])], f.state)}</select>
        <select class="select" id="fSort">${opt([["activation", "Sort: activation"], ["answerability", "Sort: answer odds"], ["company", "Sort: company health"], ["recent", "Sort: recently checked"], ["name", "Sort: name"]], f.sort)}</select>
        <div class="spacer"></div>
        <span class="count-chip" id="carrierCount">${state.carriers.length}</span>
        <a class="btn ghost sm" href="/api/carriers/export.csv">Export</a>
      </div>
      <div class="table-wrap">
        <table>
          <thead><tr>
            <th>Carrier</th><th>Phone</th><th>Activation</th><th>Answers</th><th>Tier</th><th>Garage</th><th></th>
          </tr></thead>
          <tbody id="carrierRows">${carrierRowsHTML(state.carriers)}</tbody>
        </table>
      </div>
      <div class="legend">
        <span><i style="background:#22c55e"></i> Call now — live number, healthy company</span>
        <span><i style="background:#f59e0b"></i> Worth a call — expect voicemail</span>
        <span><i style="background:#f97316"></i> Long shot</span>
        <span><i style="background:#ef4444"></i> Don't dial</span>
      </div>
    </div>
  `;

  const refresh = async () => {
    f.q = $("#globalSearch").value.trim();
    await loadCarriers(true);
    $("#carrierRows").innerHTML = carrierRowsHTML(state.carriers);
    $("#carrierCount").textContent = state.carriers.length;
  };
  ["fTier:risk_tier", "fAvail:availability", "fTruck:truck_type", "fState:state", "fSort:sort"].forEach((pair) => {
    const [id, key] = pair.split(":");
    $("#" + id).addEventListener("change", () => { f[key] = $("#" + id).value; refresh(); });
  });
}

function carrierRowsHTML(list) {
  if (!list.length) return `<tr><td colspan="7"><div class="empty"><h4>No carriers match</h4><p>Clear your filters, or run a harvest to pull records.</p></div></td></tr>`;
  return list.map((c) => `
    <tr onclick="openCarrier(${c.id})">
      <td class="td-name">
        <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap">
          <span>${esc(c.driver_name)}</span>${srcBadge(c.source)}
        </div>
        <small>${esc(c.company_name || "—")}${c.mc_number ? " · " + esc(c.mc_number) : ""}</small>
      </td>
      <td>
        <div class="mono">${esc(c.phone || "—")}</div>
        <small style="color:var(--muted-2);font-size:11px">${esc(lineLabel(c.phone_type))}</small>
      </td>
      <td>${activationCell(c.activation_probability)}</td>
      <td><span style="font-weight:700;font-variant-numeric:tabular-nums">${c.answerability_score}<span style="font-size:11px;color:var(--muted-2)">%</span></span></td>
      <td>${tierPill(c.risk_tier, true)}</td>
      <td style="color:var(--muted-2);font-size:12px">${esc(c.home_base_city || "—")}${c.home_base_state ? ", " + esc(c.home_base_state) : ""}</td>
      <td class="td-actions"><a class="btn ghost sm" href="${telHref(c)}" onclick="event.stopPropagation()">Call</a></td>
    </tr>`).join("");
}

/* ---------- carrier drawer ---------- */
async function openCarrier(id) {
  let c, risk;
  try {
    [c, risk] = await Promise.all([API.get("/api/carriers/" + id), API.get("/api/carriers/" + id + "/risk")]);
  } catch (e) { return toast(e.message, "err"); }

  $("#drawerName").textContent = c.driver_name;
  $("#drawerCompany").textContent = c.company_name || "Independent";

  const r = risk.risk;
  const a = risk.phone_analysis;
  const statusColor = { answered: "#22c55e", voicemail: "#f59e0b", no_answer: "#ef4444", callback_requested: "#a78bfa", disconnected: "#ef4444", busy: "#f59e0b", wrong_number: "#ef4444" };

  const factorsHTML = r.factors.slice().sort((x, y) => x.impact - y.impact).map((f) => `
    <div class="factor">
      <span class="f-impact ${f.impact < 0 ? "neg" : f.impact > 0 ? "pos" : "zero"}">${f.impact > 0 ? "+" : ""}${f.impact}</span>
      <div class="f-body"><strong>${esc(f.label)}</strong><span>${esc(f.detail)}</span></div>
    </div>`).join("");

  $("#drawerBody").innerHTML = `
    <div class="verify-box">
      <div class="vb-top">
        <div>
          <div style="font-size:11px;color:var(--muted-2);letter-spacing:.4px;text-transform:uppercase;font-weight:700;margin-bottom:3px">Dial decision</div>
          <div style="font-size:20px;font-weight:800;letter-spacing:-.5px">${esc(r.tier_label)}</div>
        </div>
        ${tierPill(r.tier)}
      </div>
      <div class="phone-big" style="margin:12px 0 4px">${esc(c.phone || "No phone on file")}</div>
      <div style="font-size:11.5px;color:var(--muted-2);margin-bottom:14px">
        ${esc(lineLabel(c.phone_type))}${a.region_state ? " · " + esc(a.region_state) + " area code" : ""}${a.carrier_name ? " · " + esc(a.carrier_name) : ""}
      </div>
      <div class="meters">
        ${meterRow("Company alive", r.company_alive, "Is the carrier still operating?")}
        ${meterRow("Number active", r.activation, "Probability the number still belongs to this carrier")}
        ${meterRow("Answers phone", r.answerability, "Joint probability a human picks up")}
      </div>
      <div class="vb-detail" style="margin-top:12px">${esc(r.tier_detail)} <span style="color:#5b6678">· confidence ${r.confidence}%</span></div>
      <div class="vb-actions">
        <a class="btn primary sm" href="${telHref(c)}">Call now</a>
        <button class="btn ghost sm" onclick="verifyCarrier(${c.id})">Re-check</button>
      </div>
    </div>

    ${a.issues.length ? `<div class="banner warn" style="margin-bottom:16px"><svg viewBox="0 0 24 24"><path d="M12 2 2 22h20L12 2Z"/><path d="M12 9v5M12 18h.01"/></svg><div><strong>Structural problem:</strong> ${esc(a.issues[0])}</div></div>` : ""}

    <div class="d-sec">
      <h4>Why this score</h4>
      <div class="factors">${factorsHTML || '<p style="font-size:12px;color:var(--muted-2)">No factors recorded.</p>'}</div>
    </div>

    <div class="d-sec">
      <h4>Log a call outcome</h4>
      <div class="call-actions">
        ${[["answered", "Answered"], ["voicemail", "Voicemail"], ["no_answer", "No answer"], ["callback_requested", "Call back"], ["busy", "Busy"], ["disconnected", "Disconnected"], ["wrong_number", "Wrong #"]].map(([v, l]) =>
          `<button class="btn ghost sm" onclick="logCall(${c.id},'${v}')">${l}</button>`).join("")}
      </div>
    </div>

    <div class="d-sec">
      <h4>Carrier record</h4>
      <dl class="kv">
        <dt>DOT / MC</dt><dd>${esc(c.dot_number || "—")} / ${esc(c.mc_number || "—")}</dd>
        <dt>Authority</dt><dd>${authorityText(c.authority_status)}</dd>
        <dt>MCS-150</dt><dd>${esc(c.mcs150_date || "—")}</dd>
        <dt>Out of service</dt><dd>${c.oos_date ? `<span style="color:#f87171">${esc(c.oos_date)}</span>` : "—"}</dd>
        <dt>Fleet</dt><dd>${c.power_units || 0} power units · ${c.drivers || 0} drivers</dd>
        <dt>Equipment</dt><dd>${esc(c.truck_type)}${c.equipment ? " · " + esc(c.equipment) : ""}</dd>
        <dt>Garage</dt><dd>${esc(c.home_base_city || "—")}${c.home_base_state ? ", " + esc(c.home_base_state) : ""}</dd>
        <dt>Email</dt><dd>${esc(c.email || "—")}</dd>
        <dt>Availability</dt><dd>${availPill(c.availability)}</dd>
        <dt>Source</dt><dd>${srcBadge(c.source)} ${esc(c.source_detail || "")}</dd>
        <dt>Checked</dt><dd>${relTime(c.last_verified_at)}</dd>
        <dt>Loads hauled</dt><dd>${c.total_loads}</dd>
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

  try {
    const all = await API.get("/api/calls?limit=500");
    const mine = all.filter((x) => x.carrier_id === c.id).slice(0, 12);
    $("#drawerCalls").innerHTML = mine.length
      ? mine.map((x) => `<div class="tl-item"><div class="tl-dot" style="background:${statusColor[x.outcome] || "#647084"}"></div>
          <div class="tl-body"><strong>${esc(x.outcome.replace(/_/g, " "))}</strong><span>${relTime(x.called_at)}${x.duration_sec ? " · " + x.duration_sec + "s" : ""}</span>
          ${x.notes ? `<small>${esc(x.notes)}</small>` : ""}</div></div>`).join("")
      : `<p style="font-size:12px;color:var(--muted-2)">No calls logged yet.</p>`;
  } catch {}
}
window.openCarrier = openCarrier;

function authorityText(v) {
  const s = String(v || "").toUpperCase();
  if (!s) return `<span style="color:var(--muted-2)">Unknown</span>`;
  if (s === "Y" || s === "ACTIVE") return `<span style="color:#4ade80">Active</span>`;
  if (s === "N" || s === "INACTIVE") return `<span style="color:#fbbf24">Inactive</span>`;
  if (s === "X" || s === "REVOKED") return `<span style="color:#f87171">Revoked / out of service</span>`;
  return esc(v);
}

async function verifyCarrier(id) {
  try {
    const v = await API.post(`/api/carriers/${id}/verify`);
    toast(`Re-checked — ${v.risk_tier.replace(/_/g, " ")} (${v.answerability_score}%)`);
    state.carriersLoaded = false;
    openCarrier(id);
    if (state.route === "carriers") renderCarriers();
  } catch (e) { toast(e.message, "err"); }
}
window.verifyCarrier = verifyCarrier;

async function logCall(carrierId, outcome) {
  let notes = "";
  if (["answered", "callback_requested"].includes(outcome)) {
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
function showCarrierForm(carrier = null) {
  const c = carrier || {};
  const opt = (arr, cur) => arr.map((v) => `<option value="${v}" ${cur === v ? "selected" : ""}>${v}</option>`).join("");
  openModal(carrier ? "Edit carrier" : "Add carrier", `
    <div class="form-grid">
      <div class="field full"><label>Driver / contact name *</label><input id="fmName" value="${esc(c.driver_name || "")}" placeholder="Marcus Bell" /></div>
      <div class="field"><label>Company</label><input id="fmCompany" value="${esc(c.company_name || "")}" placeholder="Ironline Logistics" /></div>
      <div class="field"><label>Phone *</label><input id="fmPhone" value="${esc(c.phone || "")}" placeholder="(214) 555-0142" /></div>
      <div class="field"><label>Email</label><input id="fmEmail" value="${esc(c.email || "")}" placeholder="driver@company.com" /></div>
      <div class="field"><label>DOT number</label><input id="fmDOT" value="${esc(c.dot_number || "")}" placeholder="1234567" /></div>
      <div class="field"><label>MC number</label><input id="fmMC" value="${esc(c.mc_number || "")}" placeholder="MC123456" /></div>
      <div class="field"><label>Authority status</label><select id="fmAuth">${opt([["", "Unknown"], ["Y", "Active"], ["N", "Inactive"], ["X", "Revoked"]], c.authority_status || "")}</select></div>
      <div class="field"><label>MCS-150 date</label><input id="fmMcs" type="date" value="${esc(c.mcs150_date || "")}" /></div>
      <div class="field"><label>Power units</label><input id="fmUnits" type="number" value="${c.power_units || 0}" /></div>
      <div class="field"><label>Drivers</label><input id="fmDrivers" type="number" value="${c.drivers || 0}" /></div>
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
      authority_status: $("#fmAuth").value,
      mcs150_date: $("#fmMcs").value,
      power_units: Number($("#fmUnits").value) || 0,
      drivers: Number($("#fmDrivers").value) || 0,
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
      toast(carrier ? "Carrier updated" : "Carrier added and scored");
      if (state.route === "carriers") renderCarriers();
      else if (state.route === "dashboard") renderDashboard();
      if (carrier) openCarrier(carrier.id);
    } catch (e) { toast(e.message, "err"); }
  };
}
window.showCarrierForm = showCarrierForm;

async function editCarrier(id) {
  try { showCarrierForm(await API.get("/api/carriers/" + id)); } catch (e) { toast(e.message, "err"); }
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
let LOADS_BY_ID = {};

async function renderLoads() {
  const [loads, carriers] = await Promise.all([API.get("/api/loads"), API.get("/api/carriers?limit=500")]);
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
      load_number: $("#ldNum").value.trim(), broker: $("#ldBroker").value.trim(),
      origin: $("#ldOrigin").value.trim(), destination: $("#ldDest").value.trim(),
      pickup_date: $("#ldPickup").value, delivery_date: $("#ldDelivery").value,
      equipment: $("#ldEquip").value, weight: $("#ldWeight").value.trim(),
      rate: Number($("#ldRate").value) || 0, miles: Number($("#ldMiles").value) || 0,
      commodity: $("#ldCommodity").value.trim(),
    };
    if (!payload.load_number) return toast("Load number is required", "err");
    try { await API.post("/api/loads", payload); closeModal(); toast("Load posted"); renderLoads(); }
    catch (e) { toast(e.message, "err"); }
  };
}
window.showLoadForm = showLoadForm;

async function assignLoad(loadId) {
  const load = LOADS_BY_ID[loadId] || {};
  let carriers = await API.get(`/api/loads/match?equipment=${encodeURIComponent(load.equipment || "")}`);
  if (!carriers.length) carriers = await API.get("/api/carriers?limit=100&risk_tier=callable");
  const rows = carriers.map((c) => `
    <div class="mini-row" style="cursor:pointer;border:1px solid var(--line-soft);border-radius:10px;margin-bottom:7px" onclick="doAssign(${loadId}, ${c.id})">
      <div class="avatar">${esc(initials(c.driver_name))}</div>
      <div class="m-info"><strong>${esc(c.driver_name)}</strong><span>${esc(c.truck_type)} · ${esc(c.home_base_city || "")}${c.home_base_state ? ", " + esc(c.home_base_state) : ""} · ${esc(c.phone)}</span></div>
      <div class="m-right">${tierPill(c.risk_tier, true)}</div>
    </div>`).join("");
  openModal(`Assign load ${load.load_number || ""}`, rows || `<div class="empty"><h4>No matching carriers</h4><p>Run a harvest or widen the equipment filter.</p></div>`);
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
      <svg viewBox="0 0 24 24"><path d="M12 2 2 22h20L12 2Z"/><path d="M12 9v5M12 18h.01"/></svg>
      <div><strong>Import only data you have a lawful basis to contact.</strong> Your own book of business, referrals, opt-ins, or published business lines. US cold-calls to mobile numbers without consent carry statutory damages of $500–$1,500 per call under the TCPA. Scrub against the National DNC Registry before any outbound campaign.</div>
    </div>

    <div class="grid-2">
      <div class="card">
        <div class="card-head"><div><h3>Import carriers from CSV</h3><p>Headers auto-detected — every number is scored on arrival</p></div></div>
        <div class="card-body">
          <div class="dropzone" id="dropzone">
            <svg viewBox="0 0 24 24"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><path d="m17 8-5-5-5 5"/><path d="M12 3v12"/></svg>
            <h4>Drop a CSV here, or click to browse</h4>
            <p>Registry columns like authority_status and mcs150_date sharpen the risk model</p>
            <input type="file" id="csvFile" accept=".csv" style="display:none" />
          </div>
          <div id="importResult" style="margin-top:16px"></div>
        </div>
      </div>

      <div class="card">
        <div class="card-head"><div><h3>Columns we read</h3><p>Only a name or phone is required</p></div></div>
        <div class="card-body">
          <table style="font-size:12.5px">
            <thead><tr><th>Column</th><th>Aliases</th></tr></thead>
            <tbody>
              <tr><td class="mono">driver_name</td><td style="color:var(--muted-2)">driver, name, contact</td></tr>
              <tr><td class="mono">company_name</td><td style="color:var(--muted-2)">company, carrier</td></tr>
              <tr><td class="mono">phone</td><td style="color:var(--muted-2)">phone_number, mobile, cell</td></tr>
              <tr><td class="mono">dot_number</td><td style="color:var(--muted-2)">dot, usdot</td></tr>
              <tr><td class="mono">mc_number</td><td style="color:var(--muted-2)">mc, mc#</td></tr>
              <tr><td class="mono">authority_status</td><td style="color:var(--muted-2)">allowed_to_operate</td></tr>
              <tr><td class="mono">mcs150_date</td><td style="color:var(--muted-2)">mcs_150_date</td></tr>
              <tr><td class="mono">power_units</td><td style="color:var(--muted-2)">trucks, units</td></tr>
              <tr><td class="mono">home_base_state</td><td style="color:var(--muted-2)">state</td></tr>
            </tbody>
          </table>
          <a class="btn ghost sm" style="margin-top:14px" href="data:text/csv;charset=utf-8,driver_name,company_name,phone,dot_number,mc_number,authority_status,mcs150_date,power_units,home_base_state%0AMarcus%20Bell,Ironline%20Logistics,(214)%20486-7123,1234567,MC123456,Y,2026-04-01,1,TX%0A" download="carrier-template.csv">Download template</a>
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
        ${data.skipped_duplicates} skipped (duplicate number or blank row). Every number was analysed and scored.</div>
      </div>`;
    toast(`Imported ${data.created} carriers`);
    state.carriersLoaded = false;
  } catch (e) {
    $("#importResult").innerHTML = `<div class="banner warn" style="margin:0"><div>${esc(e.message)}</div></div>`;
    toast(e.message, "err");
  }
}

/* ================= SETTINGS ================= */
async function renderSettings() {
  const s = await API.get("/api/settings");

  $("#view").innerHTML = `
    <div class="banner">
      <svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="10"/><path d="M12 16v-4M12 8h.01"/></svg>
      <div><strong>No paid APIs, no per-lookup cost.</strong> Everything in the risk engine runs offline and deterministically: NANP structure validation, line-type classification, carrier-registry health, number-age decay and your own call history. Nothing is sent to a third party.</div>
    </div>

    <div class="grid-2">
      <div class="card">
        <div class="card-head">
          <div><h3>FMCSA live registry</h3><p>Free public API — business phone numbers, authority status, census dates</p></div>
          <span class="pill ${s.fmcsa_key_set ? "green" : "amber"}"><span class="pdot"></span>${s.fmcsa_key_set ? "Key configured" : "No key"}</span>
        </div>
        <div class="card-body">
          <p style="font-size:12.5px;color:var(--muted-2);line-height:1.65;margin-bottom:14px">
            The FMCSA publishes the motor carrier census for free. It is the only authoritative,
            lawful source of carrier contact data — and it includes the registry fields that make the
            risk engine sharp: operating authority, out-of-service dates, MCS-150 filing dates and fleet size.
          </p>
          <div class="form-grid">
            <div class="field full"><label>FMCSA_WEBKEY</label>
              <input value="${s.fmcsa_key_set ? "•••••••• configured" : ""}" placeholder="not set — add to .env" disabled /></div>
            <div class="field full"><label>API base URL</label><input value="${esc(s.fmcsa_base_url)}" disabled /></div>
          </div>
          <ol style="font-size:12px;color:var(--muted-2);line-height:1.8;margin:14px 0 0 16px">
            <li>Register at <span class="mono">mobile.fmcsa.dot.gov/QCDevsite</span> — free, instant</li>
            <li>Add <span class="mono">FMCSA_WEBKEY=your-key</span> to <span class="mono">.env</span></li>
            <li>Restart, then start a harvest from the Harvest page</li>
          </ol>
        </div>
      </div>

      <div class="card">
        <div class="card-head"><div><h3>Census CSV files</h3><p>Bulk source with no API key required</p></div></div>
        <div class="card-body">
          <p style="font-size:12.5px;color:var(--muted-2);line-height:1.65;margin-bottom:12px">
            Drop any carrier census extract into <span class="mono">${esc(s.census_dir)}/</span> and it appears
            as a source on the Harvest page. Column names are matched case-insensitively against the
            FMCSA census naming and common variants.
          </p>
          ${s.census_files.length
            ? `<div class="kv" style="grid-template-columns:1fr auto">${s.census_files.map((f) => `<dt class="mono">${esc(f)}</dt><dd style="color:#4ade80">ready</dd>`).join("")}</div>`
            : `<div class="empty" style="padding:24px 10px"><h4>No files yet</h4><p>Upload a .csv into ${esc(s.census_dir)}/ on the server.</p></div>`}
          <div style="margin-top:16px;padding-top:16px;border-top:1px solid var(--line-soft)">
            <div class="kv" style="font-size:12.5px">
              <dt>Automation</dt><dd>${s.automation_enabled ? '<span style="color:#4ade80">On</span> — re-scores every 6h' : '<span style="color:var(--muted-2)">Off</span>'}</dd>
              <dt>Scoring</dt><dd>Offline · deterministic · free</dd>
              <dt>Version</dt><dd>2.0.0</dd>
            </div>
          </div>
        </div>
      </div>
    </div>

    <div class="card" style="margin-top:16px">
      <div class="card-head"><div><h3>How the score is built</h3><p>Every factor is explainable — click any carrier to see its own breakdown</p></div></div>
      <div class="card-body">
        <div class="grid-2" style="margin-top:0">
          <div>
            <h4 style="font-size:11px;letter-spacing:.7px;text-transform:uppercase;color:var(--muted-2);margin-bottom:10px">Company alive</h4>
            <div class="factors">
              <div class="factor"><span class="f-impact neg">-65</span><div class="f-body"><strong>Authority revoked</strong><span>Cannot legally haul. Almost always a dead company.</span></div></div>
              <div class="factor"><span class="f-impact neg">-40</span><div class="f-body"><strong>Authority inactive</strong><span>Not currently authorized to operate.</span></div></div>
              <div class="factor"><span class="f-impact neg">-30</span><div class="f-body"><strong>Out of service</strong><span>Placed OOS by FMCSA. Most never return.</span></div></div>
              <div class="factor"><span class="f-impact neg">-45</span><div class="f-body"><strong>Stale MCS-150</strong><span>Mandatory every 24 months. Years behind = dormant or defunct.</span></div></div>
            </div>
          </div>
          <div>
            <h4 style="font-size:11px;letter-spacing:.7px;text-transform:uppercase;color:var(--muted-2);margin-bottom:10px">Number still active</h4>
            <div class="factors">
              <div class="factor"><span class="f-impact neg">-100</span><div class="f-body"><strong>Structurally impossible</strong><span>Fictional 555-01XX, N11 exchange, test range, bad prefix.</span></div></div>
              <div class="factor"><span class="f-impact neg">-26</span><div class="f-body"><strong>Shared number</strong><span>Listed on 3+ carriers — a dispatch service, not the driver.</span></div></div>
              <div class="factor"><span class="f-impact neg">-16</span><div class="f-body"><strong>Area-code mismatch</strong><span>Number serves a different market than the carrier's base.</span></div></div>
              <div class="factor"><span class="f-impact neg">-45</span><div class="f-body"><strong>Disconnect reported</strong><span>You called it and it was dead. Ground truth wins.</span></div></div>
            </div>
          </div>
        </div>
      </div>
    </div>

    <div class="card" style="margin-top:16px">
      <div class="card-head"><div><h3>Dispatch profile</h3><p>Shown across the workspace</p></div></div>
      <div class="card-body">
        <div class="form-grid">
          <div class="field"><label>Company name</label><input id="setCompany" value="${esc(s.company_name)}" /></div>
          <div class="field"><label>Dispatcher name</label><input id="setDispatcher" value="${esc(s.dispatcher_name)}" /></div>
        </div>
        <div style="display:flex;gap:8px;margin-top:16px">
          <button class="btn primary" id="saveSettings">Save profile</button>
          <button class="btn ghost" onclick="rescoreAll()">Re-score everything</button>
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

/* ================= GLOBAL ================= */
$("#btnAddCarrier").onclick = () => showCarrierForm();
$("#btnRescore").onclick = async () => {
  const btn = $("#btnRescore");
  const orig = btn.innerHTML;
  btn.disabled = true;
  btn.innerHTML = `<svg class="spin" viewBox="0 0 24 24"><path d="M21 12a9 9 0 1 1-2.64-6.36"/><path d="M21 3v5h-5"/></svg> Scoring…`;
  try {
    const r = await API.post("/api/fetch/rescore");
    toast(`Re-scored ${r.scored} carriers`);
    state.carriersLoaded = false;
    navigate();
  } catch (e) { toast(e.message, "err"); }
  finally { btn.disabled = false; btn.innerHTML = orig; }
};

let searchTimer;
$("#globalSearch").addEventListener("input", (e) => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => {
    state.filters.q = e.target.value.trim();
    state.carriersLoaded = false;
    if (state.route !== "carriers") location.hash = "#/carriers";
    else loadCarriers(true).then(() => {
      const rows = $("#carrierRows");
      if (rows) rows.innerHTML = carrierRowsHTML(state.carriers);
      const cnt = $("#carrierCount");
      if (cnt) cnt.textContent = state.carriers.length;
    });
  }, 280);
});

document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") { closeModal(); closeDrawer(); }
  if (e.key === "/" && !["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement.tagName)) {
    e.preventDefault(); $("#globalSearch").focus();
  }
});

async function refreshNavBadge() {
  try {
    const s = await API.get("/api/dashboard/stats");
    $("#navCarrierCount").textContent = s.total_carriers;
    const badge = $("#navHarvestBadge");
    const jobs = await API.get("/api/fetch/jobs?limit=5");
    const live = jobs.some((j) => j.running);
    badge.style.display = live ? "" : "none";
    if (live) badge.textContent = "live";
  } catch {}
}

async function syncSidebar() {
  try {
    const s = await API.get("/api/settings");
    const p = await API.get("/api/fetch/providers");
    const live = p.find((x) => x.name === "fmcsa" && x.available);
    $("#verifyTitle").textContent = live ? "Live FMCSA source" : "Offline engine";
    $("#verifyText").textContent = live
      ? "Pulling from the FMCSA census. Rows are real registry data."
      : "Risk engine runs locally on any data you import. Add an FMCSA key for live pulls.";
    $("#verifyDot").className = "dot " + (live ? "on" : "off");
  } catch {}
}

/* ---------- boot ---------- */
(async function boot() {
  syncSidebar();
  refreshNavBadge();
  navigate();
  setInterval(() => { if (!state.activeJob || !state.activeJob.running) refreshNavBadge(); }, 15000);
})();
