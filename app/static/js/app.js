/* ============================================================================
   TruckAuto 3.0 — front end
   No build step. Hash router, server-rendered HTML strings, one polling loop.
   ========================================================================== */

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

const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const state = {
  route: "dashboard",
  carriers: [],
  carriersLoaded: false,
  filters: { q: "", risk_tier: "", channel: "", state: "", truck_type: "", sort: "contactability", availability: "" },
  providers: [],
  selectedProvider: "dot_census",
  activeJob: null,
  pollTimer: null,
  harvestStates: [],
  settings: null,
};

const TRUCKS = ["Dry Van", "Reefer", "Flatbed", "Step Deck", "Tanker", "Power Only", "Hotshot", "Box Truck"];
const STATES = ["AL","AK","AZ","AR","CA","CO","CT","DE","FL","GA","HI","ID","IL","IN","IA","KS","KY","LA","ME","MD","MA","MI","MN","MS","MO","MT","NE","NV","NH","NJ","NM","NY","NC","ND","OH","OK","OR","PA","RI","SC","SD","TN","TX","UT","VT","VA","WA","WV","WI","WY"];

/* ------------------------------------------------------------------ helpers */
function toast(msg, kind = "ok") {
  const el = document.createElement("div");
  el.className = "toast " + (kind === "ok" ? "" : kind);
  el.textContent = msg;
  $("#toasts").appendChild(el);
  setTimeout(() => {
    el.style.opacity = "0";
    el.style.transition = "opacity .3s";
    setTimeout(() => el.remove(), 320);
  }, 3600);
}

const fmtDate = (d) => d ? new Date(d).toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" }) : "—";
const relTime = (d) => {
  if (!d) return "never";
  const diff = (Date.now() - new Date(d).getTime()) / 1000;
  if (diff < 60) return "just now";
  if (diff < 3600) return Math.floor(diff / 60) + "m ago";
  if (diff < 86400) return Math.floor(diff / 3600) + "h ago";
  if (diff < 604800) return Math.floor(diff / 86400) + "d ago";
  return fmtDate(d);
};
const n = (v) => Number(v || 0).toLocaleString();
const initials = (s) => (s || "?").split(" ").filter(Boolean).map((w) => w[0]).slice(0, 2).join("").toUpperCase();
const money = (v) => "$" + Math.round(v || 0).toLocaleString();

const barClass = (v) => (v >= 65 ? "ok" : v >= 35 ? "mid" : "low");
const barCell = (v) => `<span class="reach"><span class="bar ${barClass(v)}"><i style="width:${Math.max(2, Math.min(100, v))}%"></i></span><b>${v}</b></span>`;

const TIER = {
  callable: { cls: "callable", label: "Reach now" },
  caution: { cls: "caution", label: "Worth a try" },
  stale: { cls: "stale", label: "Long shot" },
  dead: { cls: "dead", label: "Don't contact" },
  unknown: { cls: "unknown", label: "Unscored" },
};
const tierPill = (t) => {
  const info = TIER[t] || TIER.unknown;
  return `<span class="tier ${info.cls}"><span class="tdot"></span>${info.label}</span>`;
};

const LINE = {
  mobile: "Mobile", landline: "Landline", fixed_or_mobile: "Mobile / landline",
  voip: "VoIP", toll_free: "Toll-free", premium: "Premium", personal: "Personal",
  uan: "IVR", pager: "Pager", voicemail: "Voicemail", shared_cost: "Shared cost",
  unknown: "Unknown",
};
const lineLabel = (t) => LINE[t] || "Unknown";

const EMAIL_STATUS = {
  deliverable: ["green", "Deliverable"],
  risky: ["amber", "Risky"],
  unknown: ["gray", "Unverified"],
  invalid: ["red", "Undeliverable"],
  none: ["gray", "No email"],
};

const SOURCE = { dot_census: "US DOT census", census_csv: "Census CSV", csv_import: "Imported", manual: "Manual", unknown: "?" };
const srcBadge = (s) => `<span class="src ${esc(s)}">${esc(SOURCE[s] || s || "?")}</span>`;

const chanBadge = (c) => c ? `<span class="chan ${esc(c)}">${esc(c)}</span>` : `<span class="chan">none</span>`;

const telHref = (c) => "tel:" + (c.phone_e164 || (c.phone || "").replace(/\D/g, ""));

/* ------------------------------------------------------------------- modal */
function openModal(title, body, foot) {
  $("#modalTitle").textContent = title;
  $("#modalBody").innerHTML = body;
  $("#modalFoot").innerHTML = foot || `<button class="btn ghost" onclick="closeModal()">Close</button>`;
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

/* ------------------------------------------------------------------ router */
const ROUTES = {
  dashboard: { title: "Dashboard", sub: "Carrier pipeline at a glance", render: renderDashboard },
  harvest: { title: "Harvest", sub: "Pull carrier records from the live federal registry", render: renderHarvest },
  carriers: { title: "Carriers", sub: "Every contact route, scored for reachability", render: renderCarriers },
  loads: { title: "Loads", sub: "Freight and carrier assignment", render: renderLoads },
  calls: { title: "Call Log", sub: "Outcomes that sharpen the model", render: renderCalls },
  import: { title: "Import", sub: "Bring in a carrier census or your own list", render: renderImport },
  settings: { title: "Settings", sub: "Data source, scoring and profile", render: renderSettings },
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
  $("#view").innerHTML = `
    <div style="display:flex;flex-direction:column;gap:12px">
      <div class="skeleton" style="height:74px"></div>
      <div class="skeleton" style="height:170px"></div>
    </div>`;
  try {
    await ROUTES[route].render();
  } catch (e) {
    $("#view").innerHTML = `<div class="empty"><h4>Couldn't load this page</h4><p>${esc(e.message)}</p></div>`;
  }
  window.scrollTo(0, 0);
}
window.addEventListener("hashchange", navigate);

/* =============================================================== DASHBOARD */
async function renderDashboard() {
  const [stats, top, recent, breakdown] = await Promise.all([
    API.get("/api/dashboard/stats"),
    API.get("/api/dashboard/top-carriers?limit=7"),
    API.get("/api/dashboard/recent-calls?limit=7"),
    API.get("/api/dashboard/risk-breakdown"),
  ]);

  if (stats.total_carriers === 0) {
    $("#view").innerHTML = emptyState();
    return;
  }

  const total = stats.total_carriers || 1;
  const pct = (v) => Math.round((v / total) * 100);
  const dist = [
    { k: "callable", v: stats.callable_count, c: "#34d399" },
    { k: "caution", v: stats.caution_count, c: "#f0a022" },
    { k: "stale", v: stats.stale_count, c: "#f97316" },
    { k: "dead", v: stats.dead_count, c: "#f87171" },
  ];

  const icon = (paths) => `<svg viewBox="0 0 24 24">${paths}</svg>`;

  $("#view").innerHTML = `
    <div class="stat-grid">
      <div class="stat">
        <div class="s-top"><span class="s-label">Carriers</span><span class="s-ico">${icon('<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/>')}</span></div>
        <div class="s-val">${n(stats.total_carriers)}</div>
        <div class="s-sub">${n(stats.available_now)} available now</div>
      </div>
      <div class="stat">
        <div class="s-top"><span class="s-label">Reachable now</span><span class="s-ico" style="color:var(--ok)">${icon('<path d="M22 11.08V12a10 10 0 1 1-5.93-9.14"/><path d="m9 11 3 3L22 4"/>')}</span></div>
        <div class="s-val" style="color:var(--ok)">${n(stats.callable_count)}</div>
        <div class="s-sub">${pct(stats.callable_count)}% of the list</div>
      </div>
      <div class="stat">
        <div class="s-top"><span class="s-label">Email deliverable</span><span class="s-ico" style="color:#c4b5fd">${icon('<path d="M4 4h16a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2Z"/><path d="m22 6-10 7L2 6"/>')}</span></div>
        <div class="s-val">${n(stats.email_live)}</div>
        <div class="s-sub">${n(stats.phone_reachable)} phone-reachable</div>
      </div>
      <div class="stat">
        <div class="s-top"><span class="s-label">Don't contact</span><span class="s-ico" style="color:var(--bad)">${icon('<path d="M12 2 2 22h20L12 2Z"/><path d="M12 9v5M12 18h.01"/>')}</span></div>
        <div class="s-val" style="color:var(--bad)">${n(stats.dead_count)}</div>
        <div class="s-sub">${pct(stats.dead_count)}% dead or gone</div>
      </div>
      <div class="stat">
        <div class="s-top"><span class="s-label">Avg reach</span><span class="s-ico">${icon('<path d="M22 12h-4l-3 9L9 3l-3 9H2"/>')}</span></div>
        <div class="s-val">${stats.avg_contactability}<span class="s-unit">%</span></div>
        <div class="s-sub">best-channel average</div>
      </div>
    </div>

    <div class="grid-2">
      <div class="card">
        <div class="card-head">
          <div><h3>Contactability distribution</h3><p>${n(stats.total_carriers)} carriers, scored across every channel</p></div>
          <button class="btn ghost sm" onclick="location.hash='#/carriers'">Work the list</button>
        </div>
        <div class="card-body">
          <div class="dist">${dist.map((d) => `<i style="width:${pct(d.v)}%;background:${d.c}"></i>`).join("")}</div>
          <div class="dist-key" style="margin-bottom:16px">
            ${dist.map((d) => `<span><i style="background:${d.c}"></i>${TIER[d.k].label} · ${d.v}</span>`).join("")}
          </div>
          <div class="split">
            ${Object.entries(breakdown.lines || {}).filter(([k]) => k && k !== "unknown" && k !== "none").slice(0, 4)
              .map(([k, v]) => `<div class="mini-stat"><strong>${n(v)}</strong><span>${esc(lineLabel(k))}</span></div>`).join("")}
            ${Object.entries(breakdown.tiers || {}).length ? "" : ""}
          </div>
        </div>
      </div>

      <div class="card">
        <div class="card-head"><div><h3>Best contacts right now</h3><p>Highest chance of reaching a human</p></div></div>
        <div class="card-body flush">
          ${top.length ? `<div class="mini-list">${top.map((c) => `
            <div class="mini-row" style="cursor:pointer" onclick="openCarrier(${c.id})">
              <div class="avatar">${esc(initials(c.driver_name))}</div>
              <div class="m-info">
                <strong>${esc(c.driver_name)}</strong>
                <span>${esc(c.home_base_state || "—")} · ${esc(c.phone || c.email || "no contact")}</span>
              </div>
              <div class="m-right">
                ${chanBadge(c.best_channel)}
                <div style="font-size:11px;color:var(--text-3);margin-top:3px">${c.contactability_score}% reach</div>
              </div>
            </div>`).join("")}</div>`
            : `<div class="empty"><h4>Nothing scored yet</h4><p>Run a harvest to populate the pipeline.</p></div>`}
        </div>
      </div>
    </div>

    <div class="card" style="margin-top:14px">
      <div class="card-head"><div><h3>Recent call outcomes</h3><p>Each one retrains the score for that number</p></div>
        <button class="btn ghost sm" onclick="location.hash='#/calls'">View all</button></div>
      <div class="card-body flush">
        ${recent.length ? `<div class="mini-list">${recent.map((r) => `
          <div class="mini-row" style="cursor:pointer" onclick="openCarrier(${r.carrier_id})">
            <span class="tl-dot" style="background:${outcomeColor(r.outcome)};width:8px;height:8px;border-radius:99px"></span>
            <div class="m-info"><strong>${esc(r.driver_name)}</strong><span>${esc(r.outcome.replace(/_/g, " "))} · ${relTime(r.called_at)}</span></div>
            <div class="m-right mono" style="color:var(--text-3);font-size:11.5px">${esc(r.phone)}</div>
          </div>`).join("")}</div>`
          : `<div class="empty"><h4>No calls logged</h4><p>Log outcomes from a carrier's detail panel to start learning.</p></div>`}
      </div>
    </div>
  `;
}

function outcomeColor(o) {
  return { answered: "#34d399", voicemail: "#f0a022", no_answer: "#f87171",
           callback_requested: "#c4b5fd", disconnected: "#f87171", busy: "#f0a022",
           wrong_number: "#f87171" }[o] || "#65738a";
}

function emptyState() {
  return `
    <div class="card">
      <div class="card-body" style="padding:44px 24px;text-align:center">
        <div style="width:46px;height:46px;border-radius:12px;background:var(--accent-soft);display:grid;place-items:center;margin:0 auto 16px">
          <svg viewBox="0 0 24 24" style="width:22px;height:22px;fill:none;stroke:var(--accent);stroke-width:1.9;stroke-linecap:round">
            <circle cx="12" cy="12" r="2.5"/><path d="M7.5 7.5a6.4 6.4 0 0 0 0 9M16.5 7.5a6.4 6.4 0 0 1 0 9"/>
          </svg>
        </div>
        <h3 style="font-size:16px;font-weight:650;margin-bottom:6px">Your pipeline is empty</h3>
        <p class="muted" style="font-size:12.8px;max-width:420px;margin:0 auto 20px;line-height:1.6">
          FMCSA's Company Census File is open federal data on the US DOT portal — no key, no signup.
          Start a harvest, or drop a census extract in. Every record is scored across phone and email
          the moment it lands.
        </p>
        <div class="row-flex" style="justify-content:center">
          <button class="btn primary" onclick="location.hash='#/harvest'">Open harvest</button>
          <button class="btn ghost" onclick="location.hash='#/settings'">Check the portal</button>
        </div>
      </div>
    </div>`;
}

/* ================================================================== HARVEST */
async function renderHarvest() {
  const [providers, jobs, hstats] = await Promise.all([
    API.get("/api/fetch/providers"),
    API.get("/api/fetch/jobs?limit=8"),
    API.get("/api/fetch/stats"),
  ]);
  state.providers = providers;

  if (!providers.find((p) => p.name === state.selectedProvider && p.available)) {
    const first = providers.find((p) => p.available);
    if (first) state.selectedProvider = first.name;
  }
  const sel = providers.find((p) => p.name === state.selectedProvider);

  const running = jobs.find((j) => j.running);
  if (running) state.activeJob = running;

  const provIcon = {
    dot_census: '<ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v6c0 1.7 3.6 3 8 3s8-1.3 8-3V5"/><path d="M4 11v6c0 1.7 3.6 3 8 3s8-1.3 8-3v-6"/>',
    census_csv: '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8Z"/><path d="M14 2v6h6"/><path d="M8 13h8M8 17h5"/>',
  };

  $("#view").innerHTML = `
    <div class="banner ok" style="margin-bottom:14px">
      <svg viewBox="0 0 24 24"><path d="M20 6 9 17l-5-5"/></svg>
      <div><strong>No key needed.</strong> FMCSA's Company Census File is open federal data on the
      US DOT portal, refreshed daily. A full sweep walks millions of registrations, so narrow it by
      state if you want results in minutes rather than hours.</div>
    </div>

    <div class="grid-2" style="margin-top:0">
      <div class="card">
        <div class="card-head"><div><h3>Data source</h3><p>Where the next batch comes from</p></div></div>
        <div class="card-body">
          <div class="prov-list" id="provList">
            ${providers.map((p) => `
              <div class="prov ${p.name === state.selectedProvider ? "selected" : ""} ${p.available ? "" : "disabled"}"
                   data-prov="${esc(p.name)}" data-available="${p.available}">
                <div class="p-ico"><svg viewBox="0 0 24 24">${provIcon[p.name] || ""}</svg></div>
                <div class="p-body">
                  <strong>${esc(p.label)}${p.requires_key ? ' <span class="src">key</span>' : ""}</strong>
                  <p>${esc(p.description)}</p>
                  ${!p.available ? `<div class="p-reason">${esc(p.reason)}</div>` : ""}
                </div>
                <div class="p-check"></div>
              </div>`).join("")}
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
              <label>Limit to states <span class="muted" style="font-weight:400">(optional)</span></label>
              <div class="chip-select" id="stateChips">
                ${STATES.map((s) => `<span class="chip-sel ${state.harvestStates.includes(s) ? "on" : ""}" data-st="${s}">${s}</span>`).join("")}
              </div>
            </div>
            <div class="field full">
              <label class="toggle">
                <input type="checkbox" id="hContinuous" />
                <span class="track"></span>
                <span class="label">Run continuously — loop the source for registry changes</span>
              </label>
            </div>
            <div class="field full">
              <label class="toggle">
                <input type="checkbox" id="hActiveOnly" checked />
                <span class="track"></span>
                <span class="label">Active registrations only — applied to the portal query</span>
              </label>
            </div>
            <div class="field full">
              <label class="toggle">
                <input type="checkbox" id="hRequireContact" checked />
                <span class="track"></span>
                <span class="label">Only keep records with a phone or email</span>
              </label>
            </div>
          </div>
          <div class="row-flex" style="margin-top:16px">
            <button class="btn primary" id="btnStart" style="flex:1" ${sel && sel.available ? "" : "disabled"}>
              <svg viewBox="0 0 24 24"><path d="m5 3 14 9-14 9V3Z"/></svg> Start harvest
            </button>
          </div>
        </div>
      </div>
    </div>

    <div class="card" id="liveCard" style="margin-top:14px;display:none">
      <div class="card-head">
        <div class="row-flex">
          <span class="live-dot"></span>
          <div><h3 id="jobTitle">Harvest running</h3><p id="jobNote">Starting…</p></div>
        </div>
        <button class="btn ghost sm" id="btnStopLive">Stop</button>
      </div>
      <div class="card-body">
        <div class="progress indet" id="jobProgress"><i style="width:34%"></i></div>
        <div class="job-counts" id="jobCounts"></div>
        <div class="console" id="jobLog" style="margin-top:12px">Waiting for output…</div>
      </div>
    </div>

    <div class="grid-2">
      <div class="card">
        <div class="card-head"><div><h3>Recent runs</h3><p>Every harvest and what it produced</p></div></div>
        <div class="table-wrap">
          <table>
            <thead><tr><th>Source</th><th>Mode</th><th>Status</th><th>New</th><th>Updated</th><th>Scanned</th></tr></thead>
            <tbody>
              ${jobs.length ? jobs.map((j) => `
                <tr onclick="openJob(${j.id})">
                  <td class="td-name">${esc(SOURCE[j.provider] || j.provider)}<small>${relTime(j.created_at)}</small></td>
                  <td class="muted">${esc(j.mode)}</td>
                  <td>${jobPill(j.status)}</td>
                  <td class="mono" style="color:var(--ok)">+${n(j.created_count)}</td>
                  <td class="mono">${n(j.updated_count)}</td>
                  <td class="mono muted">${n(j.found)}</td>
                </tr>`).join("")
              : `<tr><td colspan="6"><div class="empty"><h4>No runs yet</h4><p>Pick a source above and start your first harvest.</p></div></td></tr>`}
            </tbody>
          </table>
        </div>
      </div>

      <div class="card">
        <div class="card-head"><div><h3>Collected so far</h3><p>By source and by reachability tier</p></div></div>
        <div class="card-body">
          <dl class="kv" style="grid-template-columns:120px 1fr;margin-bottom:14px">
            <dt>Total carriers</dt><dd>${n(hstats.total)}</dd>
            ${Object.entries(hstats.sources || {}).map(([k, v]) => `<dt>${esc(SOURCE[k] || k)}</dt><dd>${n(v)}</dd>`).join("")}
          </dl>
          <div class="dist">
            ${["callable","caution","stale","dead"].map((k) => {
              const c = { callable: "#34d399", caution: "#f0a022", stale: "#f97316", dead: "#f87171" }[k];
              return `<i style="width:${((hstats.tiers[k] || 0) / (hstats.total || 1)) * 100}%;background:${c}"></i>`;
            }).join("")}
          </div>
          <div class="dist-key">
            ${["callable","caution","stale","dead"].map((k) => {
              const c = { callable: "#34d399", caution: "#f0a022", stale: "#f97316", dead: "#f87171" }[k];
              return `<span><i style="background:${c}"></i>${TIER[k].label} · ${hstats.tiers[k] || 0}</span>`;
            }).join("")}
          </div>
          <button class="btn ghost sm" style="margin-top:16px;width:100%" onclick="rescoreAll()">Re-score everything</button>
        </div>
      </div>
    </div>
  `;

  $$("#provList .prov").forEach((el) => {
    el.onclick = () => {
      if (el.dataset.available !== "true") return toast("This source isn't configured yet — see Settings", "err");
      state.selectedProvider = el.dataset.prov;
      $$("#provList .prov").forEach((p) => p.classList.toggle("selected", p === el));
      const p = state.providers.find((x) => x.name === state.selectedProvider);
      $("#btnStart").disabled = !(p && p.available);
    };
  });

  $$("#stateChips .chip-sel").forEach((chip) => {
    chip.onclick = () => {
      chip.classList.toggle("on");
      state.harvestStates = $$("#stateChips .chip-sel.on").map((c) => c.dataset.st);
    };
  });

  $("#btnStart").onclick = startHarvest;
  $("#btnStopLive").onclick = () => state.activeJob && stopJob(state.activeJob.id);

  if (state.activeJob && state.activeJob.running) {
    paintJob(state.activeJob);
    beginPolling(state.activeJob.id);
  }
}

function jobPill(status) {
  const map = { running: ["green","Running"], queued: ["amber","Queued"], stopping: ["amber","Stopping"],
                stopped: ["gray","Stopped"], done: ["blue","Complete"], error: ["red","Failed"] };
  const [cls, label] = map[status] || ["gray", status];
  return `<span class="pill ${cls}">${esc(label)}</span>`;
}

async function startHarvest() {
  const target = $("#hTarget").value.trim();
  try {
    const job = await API.post("/api/fetch/jobs", {
      provider: state.selectedProvider,
      mode: $("#hMode").value,
      target_count: target ? Number(target) : null,
      continuous: $("#hContinuous").checked,
      active_only: $("#hActiveOnly").checked,
      states: state.harvestStates,
      require_contact: $("#hRequireContact").checked,
    });
    state.activeJob = job;
    paintJob(job);
    beginPolling(job.id);
    toast(`Harvest started · ${SOURCE[job.provider] || job.provider}`);
  } catch (e) {
    toast(e.message, "err");
  }
}
window.startHarvest = startHarvest;

function paintJob(job) {
  const card = $("#liveCard");
  if (!card) return;
  card.style.display = "";
  $("#jobTitle").textContent = `${SOURCE[job.provider] || job.provider} · ${job.mode}`;
  $("#jobNote").textContent = job.progress_note || "Running…";
  $("#btnStopLive").style.display = job.running ? "" : "none";

  const prog = $("#jobProgress");
  if (job.target_count) {
    prog.classList.remove("indet");
    const done = (job.created_count || 0) + (job.updated_count || 0);
    prog.querySelector("i").style.width = Math.min(100, (done / job.target_count) * 100) + "%";
  } else {
    prog.classList.add("indet");
  }

  const counts = $("#jobCounts");
  if (counts) {
    counts.innerHTML = `
      <div class="jc"><strong>${n(job.found)}</strong><span>scanned</span></div>
      <div class="jc"><strong style="color:var(--ok)">${n(job.created_count)}</strong><span>new</span></div>
      <div class="jc"><strong style="color:var(--info)">${n(job.updated_count)}</strong><span>updated</span></div>
      <div class="jc"><strong class="muted">${n(job.skipped)}</strong><span>skipped</span></div>
      <div class="jc"><strong style="color:${job.error_count ? "var(--bad)" : "var(--text-3)"}">${n(job.error_count)}</strong><span>errors</span></div>`;
  }
  if (job.log) {
    const logEl = $("#jobLog");
    const atBottom = logEl.scrollHeight - logEl.scrollTop - logEl.clientHeight < 40;
    logEl.textContent = job.log;
    if (atBottom) logEl.scrollTop = logEl.scrollHeight;
  }
}

function beginPolling(jobId) {
  stopPolling();
  state.pollTimer = setInterval(async () => {
    try {
      const job = await API.get(`/api/fetch/jobs/${jobId}`);
      state.activeJob = job;
      paintJob(job);
      if (!job.running && job.status !== "queued") {
        stopPolling();
        $("#btnStopLive").style.display = "none";
        $("#jobNote").textContent = job.progress_note || "Finished";
        toast(`Harvest ${job.status} · ${job.created_count} new carriers`, job.status === "error" ? "err" : "ok");
        state.carriersLoaded = false;
        await refreshShell();
        if (state.route === "harvest") setTimeout(() => renderHarvest(), 900);
      }
    } catch { stopPolling(); }
  }, 900);
}

async function stopJob(id) {
  try {
    state.activeJob = await API.post(`/api/fetch/jobs/${id}/stop`);
    paintJob(state.activeJob);
    toast("Stopping…", "info");
  } catch (e) { toast(e.message, "err"); }
}
window.stopJob = stopJob;

async function openJob(id) {
  try {
    const job = await API.get(`/api/fetch/jobs/${id}`);
    if (job.running) { state.activeJob = job; paintJob(job); beginPolling(job.id); return; }
    openModal(`Run #${job.id} · ${SOURCE[job.provider] || job.provider}`, `
      <dl class="kv" style="grid-template-columns:110px 1fr;margin-bottom:14px">
        <dt>Status</dt><dd>${jobPill(job.status)}</dd>
        <dt>Mode</dt><dd>${esc(job.mode)}</dd>
        <dt>Scanned</dt><dd>${n(job.found)}</dd>
        <dt>New</dt><dd>${n(job.created_count)}</dd>
        <dt>Updated</dt><dd>${n(job.updated_count)}</dd>
        <dt>Skipped</dt><dd>${n(job.skipped)}</dd>
        <dt>Errors</dt><dd>${n(job.error_count)}</dd>
        <dt>Started</dt><dd>${job.started_at ? new Date(job.started_at).toLocaleString() : "—"}</dd>
        <dt>Finished</dt><dd>${job.finished_at ? new Date(job.finished_at).toLocaleString() : "—"}</dd>
      </dl>
      <div class="console">${esc(job.log || "No log output")}</div>
    `);
  } catch (e) { toast(e.message, "err"); }
}
window.openJob = openJob;

async function rescoreAll() {
  try {
    const r = await API.post("/api/fetch/rescore");
    toast(`Re-scored ${r.scored} carriers`);
    state.carriersLoaded = false;
    if (state.route === "harvest") renderHarvest(); else navigate();
  } catch (e) { toast(e.message, "err"); }
}
window.rescoreAll = rescoreAll;

/* ================================================================= CARRIERS */
async function loadCarriers(force = false) {
  if (state.carriersLoaded && !force) return state.carriers;
  const qs = new URLSearchParams();
  Object.entries(state.filters).forEach(([k, v]) => { if (v) qs.set(k, v); });
  state.carriers = await API.get("/api/carriers?" + qs.toString());
  state.carriersLoaded = true;
  return state.carriers;
}

async function renderCarriers() {
  await loadCarriers(true);
  const f = state.filters;
  const opt = (pairs, cur) => pairs.map(([v, l]) =>
    `<option value="${v}" ${cur === v ? "selected" : ""}>${l}</option>`).join("");

  $("#view").innerHTML = `
    <div class="card">
      <div class="toolbar">
        <select class="select" id="fTier">${opt([["","Any tier"],["callable","Reach now"],["caution","Worth a try"],["stale","Long shot"],["dead","Don't contact"]], f.risk_tier)}</select>
        <select class="select" id="fChan">${opt([["","Any channel"],["phone","Phone"],["email","Email"]], f.channel)}</select>
        <select class="select" id="fState">${opt([["","Any state"], ...STATES.map((s) => [s, s])], f.state)}</select>
        <select class="select" id="fTruck">${opt([["","Any equipment"], ...TRUCKS.map((t) => [t, t])], f.truck_type)}</select>
        <select class="select" id="fSort">${opt([["contactability","Sort: reachability"],["answerability","Sort: phone odds"],["company","Sort: company health"],["recent","Sort: recently checked"],["name","Sort: name"]], f.sort)}</select>
        <div class="spacer"></div>
        <span class="count-chip" id="carrierCount">${state.carriers.length}</span>
        <a class="btn ghost sm" href="/api/carriers/export.csv">Export</a>
      </div>
      <div class="table-wrap">
        <table>
          <thead><tr><th>Carrier</th><th>Contact route</th><th>Reach</th><th>Tier</th><th>Base</th><th></th></tr></thead>
          <tbody id="carrierRows">${carrierRows(state.carriers)}</tbody>
        </table>
      </div>
      <div class="legend">
        <span><i style="background:#34d399"></i>Reach now — live route, healthy company</span>
        <span><i style="background:#f0a022"></i>Worth a try</span>
        <span><i style="background:#f97316"></i>Long shot</span>
        <span><i style="background:#f87171"></i>Don't contact</span>
      </div>
    </div>
  `;

  const refresh = async () => {
    f.q = $("#globalSearch").value.trim();
    await loadCarriers(true);
    $("#carrierRows").innerHTML = carrierRows(state.carriers);
    $("#carrierCount").textContent = state.carriers.length;
  };
  [["fTier","risk_tier"],["fChan","channel"],["fState","state"],["fTruck","truck_type"],["fSort","sort"]]
    .forEach(([id, key]) => {
      $("#" + id).addEventListener("change", () => { f[key] = $("#" + id).value; refresh(); });
    });
}

function carrierRows(list) {
  if (!list.length) {
    return `<tr><td colspan="6"><div class="empty"><h4>No carriers match</h4>
      <p>Clear the filters, or run a harvest to pull records from the registry.</p></div></td></tr>`;
  }
  return list.map((c) => `
    <tr onclick="openCarrier(${c.id})">
      <td class="td-name">
        <div class="row-flex" style="gap:6px">
          <span>${esc(c.company_name || c.driver_name)}</span>${srcBadge(c.source)}
        </div>
        <small>${c.dot_number ? "DOT " + esc(c.dot_number) : ""}${c.mc_number ? (c.dot_number ? " · " : "") + esc(c.mc_number) : ""}</small>
      </td>
      <td>
        <div class="mono" style="font-size:11.8px">${esc(c.phone || "—")}</div>
        <div class="muted" style="font-size:11px;margin-top:1px">${c.email ? esc(c.email) : "no email"}</div>
      </td>
      <td>${barCell(c.contactability_score || 0)}</td>
      <td>${tierPill(c.risk_tier)}</td>
      <td class="muted" style="font-size:11.8px">${esc(c.home_base_state || "—")}</td>
      <td class="td-actions"><a class="btn ghost sm" href="${telHref(c)}" onclick="event.stopPropagation()">Call</a></td>
    </tr>`).join("");
}

/* ----------------------------------------------------------- carrier drawer */
async function openCarrier(id) {
  let c, risk;
  try {
    [c, risk] = await Promise.all([
      API.get("/api/carriers/" + id),
      API.get("/api/carriers/" + id + "/risk"),
    ]);
  } catch (e) { return toast(e.message, "err"); }

  $("#drawerName").textContent = c.company_name || c.driver_name;
  $("#drawerCompany").textContent = c.driver_name + (c.dot_number ? ` · DOT ${c.dot_number}` : "");

  const r = risk.risk;
  const pa = risk.phone_analysis;
  const ea = risk.email_analysis;
  const phoneDead = (pa.issues || []).length > 0;
  const phoneWins = r.best_channel === "phone";
  const emailWins = r.best_channel === "email";

  const emailPill = EMAIL_STATUS[c.email_status] || EMAIL_STATUS.unknown;

  const factors = (r.factors || []).slice().sort((a, b) => a.impact - b.impact).map((f) => `
    <div class="factor">
      <span class="f-impact ${f.impact < 0 ? "neg" : f.impact > 0 ? "pos" : "zero"}">${f.impact > 0 ? "+" : ""}${f.impact}</span>
      <div class="f-body"><strong>${esc(f.label)}</strong><span>${esc(f.detail)}</span></div>
    </div>`).join("");

  $("#drawerBody").innerHTML = `
    <div class="d-sec">
      <div class="row-flex" style="justify-content:space-between;margin-bottom:10px">
        <div>
          <div class="muted" style="font-size:10.5px;letter-spacing:.7px;text-transform:uppercase;font-weight:700">Contact decision</div>
          <div style="font-size:18px;font-weight:700;letter-spacing:-.4px;margin-top:1px">${esc(r.tier_label)}</div>
        </div>
        ${tierPill(r.tier)}
      </div>

      <div class="channels">
        <div class="chan-card ${phoneWins ? "winner" : ""} ${phoneDead ? "dead" : ""}">
          <div class="cc-top">
            <span class="cc-label">Phone</span>
            <span class="cc-score" style="color:${r.answerability >= 60 ? "var(--ok)" : r.answerability >= 35 ? "var(--warn)" : "var(--bad)"}">${r.answerability}%</span>
          </div>
          <div class="cc-value">${esc(c.phone || "none")}</div>
          <div class="muted" style="font-size:10.5px">${esc(lineLabel(c.phone_type))}</div>
          <div class="cc-note">${phoneDead ? "Structurally invalid — see below." : "Likelihood a human answers if dialled."}</div>
        </div>

        <div class="chan-card ${emailWins ? "winner" : ""} ${c.email_status === "invalid" || c.email_status === "none" ? "dead" : ""}">
          <div class="cc-top">
            <span class="cc-label">Email</span>
            <span class="cc-score" style="color:${c.email_score >= 60 ? "var(--ok)" : c.email_score >= 35 ? "var(--warn)" : "var(--bad)"}">${c.email_score || 0}%</span>
          </div>
          <div class="cc-value">${esc(c.email || "none")}</div>
          <div><span class="pill ${emailPill[0]}" style="font-size:10px">${emailPill[1]}</span></div>
          <div class="cc-note">${ea && ea.has_mx ? "Domain accepts mail (MX verified)." : ea && ea.has_mx === false ? "No mail exchanger — bounces." : "Deliverability unverified."}</div>
        </div>
      </div>

      <div class="row-flex" style="margin-top:11px">
        ${c.phone ? `<a class="btn primary sm" href="${telHref(c)}" style="flex:1">Call</a>` : ""}
        ${c.email ? `<a class="btn ghost sm" href="mailto:${esc(c.email)}" style="flex:1">Email</a>` : ""}
        <button class="btn ghost sm" onclick="recheck(${c.id})">Re-check</button>
      </div>
    </div>

    ${phoneDead ? `<div class="banner danger"><svg viewBox="0 0 24 24"><path d="M12 2 2 22h20L12 2Z"/><path d="M12 9v5M12 18h.01"/></svg>
      <div><strong>Phone rejected:</strong> ${esc(pa.issues[0])}</div></div>` : ""}
    ${ea && ea.issues && ea.issues.length ? `<div class="banner warn"><svg viewBox="0 0 24 24"><path d="M12 2 2 22h20L12 2Z"/><path d="M12 9v5M12 18h.01"/></svg>
      <div><strong>Email rejected:</strong> ${esc(ea.issues[0])}</div></div>` : ""}

    <div class="d-sec">
      <h4>Why this score</h4>
      <div class="factors">${factors || '<p class="tiny muted">No factors recorded.</p>'}</div>
    </div>

    <div class="d-sec">
      <h4>Log a call outcome</h4>
      <div class="split" style="grid-template-columns:1fr 1fr">
        ${[["answered","Answered"],["voicemail","Voicemail"],["no_answer","No answer"],["callback_requested","Call back"],["busy","Busy"],["disconnected","Disconnected"],["wrong_number","Wrong #"]]
          .map(([v, l]) => `<button class="btn ghost sm" onclick="logCall(${c.id},'${v}')">${l}</button>`).join("")}
      </div>
    </div>

    <div class="d-sec">
      <h4>Registry record</h4>
      <dl class="kv">
        <dt>DOT / MC</dt><dd>${esc(c.dot_number || "—")} / ${esc(c.mc_number || "—")}</dd>
        <dt>Authority</dt><dd>${authorityText(c.authority_status)}</dd>
        <dt>MCS-150</dt><dd>${esc(c.mcs150_date || "—")}</dd>
        <dt>Out of service</dt><dd>${c.oos_date ? `<span style="color:var(--bad)">${esc(c.oos_date)}</span>` : "—"}</dd>
        <dt>Fleet</dt><dd>${c.power_units || 0} power units · ${c.drivers || 0} drivers</dd>
        <dt>Equipment</dt><dd>${esc(c.truck_type || "—")}</dd>
        <dt>Garage</dt><dd>${esc([c.home_base_city, c.home_base_state].filter(Boolean).join(", ") || "—")}</dd>
        <dt>Source</dt><dd>${srcBadge(c.source)} <span class="tiny muted">${esc(c.source_detail || "")}</span></dd>
        <dt>Checked</dt><dd>${relTime(c.last_verified_at)}</dd>
      </dl>
    </div>

    <div class="d-sec">
      <h4>Call history</h4>
      <div class="timeline" id="drawerCalls"></div>
    </div>

    <div class="row-flex">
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
      ? mine.map((x) => `<div class="tl-item">
          <span class="tl-dot" style="background:${outcomeColor(x.outcome)}"></span>
          <div class="tl-body"><strong>${esc(x.outcome.replace(/_/g, " "))}</strong>
          <span>${relTime(x.called_at)}${x.duration_sec ? " · " + x.duration_sec + "s" : ""}</span>
          ${x.notes ? `<small>${esc(x.notes)}</small>` : ""}</div></div>`).join("")
      : `<p class="tiny muted">No calls logged yet.</p>`;
  } catch {}
}
window.openCarrier = openCarrier;

function authorityText(v) {
  const s = String(v || "").toUpperCase();
  if (!s) return `<span class="muted">Unknown</span>`;
  if (s === "Y" || s === "ACTIVE") return `<span style="color:var(--ok)">Active</span>`;
  if (s === "N" || s === "INACTIVE") return `<span style="color:var(--warn)">Inactive</span>`;
  if (s === "X" || s === "REVOKED") return `<span style="color:var(--bad)">Revoked / OOS</span>`;
  return esc(v);
}

async function recheck(id) {
  try {
    const v = await API.post(`/api/carriers/${id}/verify`);
    toast(`Re-checked · ${v.risk_tier} (${v.contactability || v.answerability_score}% reach)`);
    state.carriersLoaded = false;
    openCarrier(id);
    if (state.route === "carriers") renderCarriers();
  } catch (e) { toast(e.message, "err"); }
}
window.recheck = recheck;

async function logCall(carrierId, outcome) {
  let notes = "";
  if (["answered", "callback_requested"].includes(outcome)) {
    notes = prompt("Optional note (rate, lane, follow-up):", "") || "";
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

/* ------------------------------------------------------------- carrier form */
function showCarrierForm(carrier = null) {
  const c = carrier || {};
  const opt = (arr, cur) => arr.map((v) => `<option value="${v}" ${cur === v ? "selected" : ""}>${v}</option>`).join("");
  openModal(carrier ? "Edit carrier" : "Add carrier", `
    <div class="form-grid">
      <div class="field full"><label>Company / driver name *</label><input id="fmName" value="${esc(c.company_name || c.driver_name || "")}" placeholder="Ironline Haulage LLC" /></div>
      <div class="field"><label>Contact name</label><input id="fmDriver" value="${esc(c.driver_name || "")}" placeholder="Marcus Bell" /></div>
      <div class="field"><label>Phone</label><input id="fmPhone" value="${esc(c.phone || "")}" placeholder="(214) 428-7123" /></div>
      <div class="field full"><label>Email</label><input id="fmEmail" value="${esc(c.email || "")}" placeholder="dispatch@company.com" /></div>
      <div class="field"><label>DOT number</label><input id="fmDot" value="${esc(c.dot_number || "")}" placeholder="1234567" /></div>
      <div class="field"><label>MC number</label><input id="fmMc" value="${esc(c.mc_number || "")}" placeholder="MC123456" /></div>
      <div class="field"><label>Authority</label><select id="fmAuth">${opt([["","Unknown"],["Y","Active"],["N","Inactive"],["X","Revoked"]], c.authority_status || "")}</select></div>
      <div class="field"><label>MCS-150 date</label><input id="fmMcs" type="date" value="${esc(c.mcs150_date || "")}" /></div>
      <div class="field"><label>Power units</label><input id="fmUnits" type="number" min="0" value="${c.power_units || 0}" /></div>
      <div class="field"><label>Drivers</label><input id="fmDrivers" type="number" min="0" value="${c.drivers || 0}" /></div>
      <div class="field"><label>Equipment</label><select id="fmTruck">${opt(TRUCKS, c.truck_type || "Dry Van")}</select></div>
      <div class="field"><label>State</label><select id="fmState"><option value="">—</option>${opt(STATES, c.home_base_state)}</select></div>
      <div class="field"><label>City</label><input id="fmCity" value="${esc(c.home_base_city || "")}" /></div>
      <div class="field"><label>Availability</label><select id="fmAvail">${opt(["available","on_load","home_time","unavailable"], c.availability || "available")}</select></div>
      <div class="field full"><label>Notes</label><textarea id="fmNotes">${esc(c.notes || "")}</textarea></div>
    </div>
  `, `<button class="btn ghost" onclick="closeModal()">Cancel</button>
      <button class="btn primary" id="fmSave">${carrier ? "Save" : "Add carrier"}</button>`);

  $("#fmSave").onclick = async () => {
    const company = $("#fmName").value.trim();
    const driver = $("#fmDriver").value.trim();
    if (!company && !driver) return toast("A name is required", "err");
    const payload = {
      driver_name: driver || company,
      company_name: company || driver,
      phone: $("#fmPhone").value.trim(),
      email: $("#fmEmail").value.trim(),
      dot_number: $("#fmDot").value.trim(),
      mc_number: $("#fmMc").value.trim(),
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
  if (!confirm("Delete this carrier and its call history?")) return;
  try {
    await API.del("/api/carriers/" + id);
    closeDrawer(); closeModal();
    state.carriersLoaded = false;
    toast("Carrier deleted");
    if (state.route === "carriers") renderCarriers();
    else if (state.route === "dashboard") renderDashboard();
  } catch (e) { toast(e.message, "err"); }
}
window.deleteCarrier = deleteCarrier;

/* ==================================================================== LOADS */
let LOADS = {};

async function renderLoads() {
  const [loads, carriers] = await Promise.all([API.get("/api/loads"), API.get("/api/carriers?limit=500")]);
  const cmap = Object.fromEntries(carriers.map((c) => [c.id, c]));
  LOADS = Object.fromEntries(loads.map((l) => [l.id, l]));

  const loadPill = (s) => {
    const map = { available: ["amber","Available"], assigned: ["blue","Assigned"],
                  in_transit: ["purple","In transit"], delivered: ["green","Delivered"], cancelled: ["red","Cancelled"] };
    const [cls, label] = map[s] || ["gray", s];
    return `<span class="pill ${cls}">${esc(label)}</span>`;
  };

  $("#view").innerHTML = `
    <div class="card">
      <div class="toolbar">
        <span class="count-chip">${loads.length} loads</span>
        <div class="spacer"></div>
        <button class="btn primary sm" onclick="showLoadForm()">
          <svg viewBox="0 0 24 24"><path d="M12 5v14M5 12h14"/></svg> Post load
        </button>
      </div>
      <div class="table-wrap">
        <table>
          <thead><tr><th>Load</th><th>Lane</th><th>Pickup</th><th>Equipment</th><th>Rate</th><th>Status</th><th>Carrier</th><th></th></tr></thead>
          <tbody>
            ${loads.length ? loads.map((l) => {
              const c = l.carrier_id ? cmap[l.carrier_id] : null;
              return `<tr>
                <td class="td-name mono">${esc(l.load_number)}<small>${esc(l.broker || "")}</small></td>
                <td class="td-name">${esc(l.origin)} → ${esc(l.destination)}
                  <small>${l.miles ? l.miles + " mi" : ""}${l.weight ? " · " + esc(l.weight) : ""}</small></td>
                <td>${esc(l.pickup_date || "—")}</td>
                <td>${esc(l.equipment)}</td>
                <td class="td-name">${money(l.rate)}<small>${l.miles ? "$" + (l.rate / l.miles).toFixed(2) + "/mi" : ""}</small></td>
                <td>${loadPill(l.status)}</td>
                <td>${c ? `<span style="cursor:pointer" onclick="openCarrier(${c.id})">${esc(c.company_name || c.driver_name)}</span>
                     <small class="mono muted" style="display:block;font-size:11px">${esc(c.phone || c.email || "—")}</small>`
                   : `<span class="muted">—</span>`}</td>
                <td class="td-actions"><button class="btn ghost sm" onclick="assignLoad(${l.id})">${c ? "Reassign" : "Assign"}</button></td>
              </tr>`;
            }).join("")
            : `<tr><td colspan="8"><div class="empty"><h4>No loads posted</h4><p>Post your first load to start matching carriers.</p></div></td></tr>`}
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
      <div class="field"><label>Load number *</label><input id="ldNum" placeholder="TA-2041" /></div>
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
  `, `<button class="btn ghost" onclick="closeModal()">Cancel</button>
      <button class="btn primary" id="ldSave">Post load</button>`);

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

async function assignLoad(loadId) {
  const load = LOADS[loadId] || {};
  let list = await API.get(`/api/loads/match?equipment=${encodeURIComponent(load.equipment || "")}`);
  if (!list.length) list = await API.get("/api/carriers?limit=60&risk_tier=callable");
  const rows = list.map((c) => `
    <div class="mini-row" style="cursor:pointer;border:1px solid var(--line);border-radius:8px;margin-bottom:6px"
         onclick="doAssign(${loadId}, ${c.id})">
      <div class="avatar">${esc(initials(c.company_name || c.driver_name))}</div>
      <div class="m-info"><strong>${esc(c.company_name || c.driver_name)}</strong>
        <span>${esc(c.home_base_city || "")}${c.home_base_state ? ", " + esc(c.home_base_state) : ""} · ${esc(c.phone || c.email || "—")}</span></div>
      <div class="m-right">${tierPill(c.risk_tier)}</div>
    </div>`).join("");
  openModal(`Assign load ${load.load_number || ""}`,
    rows || `<div class="empty"><h4>No matching carriers</h4><p>Run a harvest or widen the equipment filter.</p></div>`);
}
window.assignLoad = assignLoad;

async function doAssign(loadId, carrierId) {
  try {
    await API.put("/api/loads/" + loadId, { carrier_id: carrierId, status: "assigned" });
    closeModal(); toast("Carrier assigned"); renderLoads();
  } catch (e) { toast(e.message, "err"); }
}
window.doAssign = doAssign;

/* ==================================================================== CALLS */
async function renderCalls() {
  const [calls, carriers] = await Promise.all([API.get("/api/calls"), API.get("/api/carriers?limit=500")]);
  const cmap = Object.fromEntries(carriers.map((c) => [c.id, c]));
  const answered = calls.filter((c) => c.outcome === "answered").length;
  const rate = calls.length ? Math.round((answered / calls.length) * 100) : 0;

  const outcomePill = (o) => {
    const map = { answered: ["green","Answered"], voicemail: ["amber","Voicemail"], no_answer: ["red","No answer"],
                  busy: ["amber","Busy"], callback_requested: ["purple","Callback"], disconnected: ["red","Disconnected"],
                  wrong_number: ["red","Wrong number"] };
    const [cls, label] = map[o] || ["gray", o];
    return `<span class="pill ${cls}">${esc(label)}</span>`;
  };

  $("#view").innerHTML = `
    <div class="stat-grid" style="margin-bottom:14px">
      <div class="stat"><div class="s-top"><span class="s-label">Calls logged</span></div><div class="s-val">${n(calls.length)}</div><div class="s-sub">all time</div></div>
      <div class="stat"><div class="s-top"><span class="s-label">Answer rate</span></div><div class="s-val" style="color:var(--ok)">${rate}<span class="s-unit">%</span></div><div class="s-sub">${answered} answered</div></div>
      <div class="stat"><div class="s-top"><span class="s-label">Voicemail</span></div><div class="s-val" style="color:var(--warn)">${n(calls.filter((c) => c.outcome === "voicemail").length)}</div><div class="s-sub">message left</div></div>
      <div class="stat"><div class="s-top"><span class="s-label">Callbacks</span></div><div class="s-val" style="color:#c4b5fd">${n(calls.filter((c) => c.outcome === "callback_requested").length)}</div><div class="s-sub">requested</div></div>
    </div>
    <div class="card">
      <div class="card-head"><div><h3>Call history</h3><p>Newest first — click a row to open the carrier</p></div>
        <button class="btn ghost sm" onclick="showQuickCall()">Log a call</button></div>
      <div class="table-wrap">
        <table>
          <thead><tr><th>Carrier</th><th>Phone</th><th>Outcome</th><th>Duration</th><th>Notes</th><th>When</th></tr></thead>
          <tbody>
            ${calls.length ? calls.map((c) => {
              const car = cmap[c.carrier_id];
              return `<tr onclick="openCarrier(${c.carrier_id})">
                <td class="td-name">${esc(car ? (car.company_name || car.driver_name) : "Deleted carrier")}</td>
                <td class="mono muted">${esc(car ? car.phone : "—")}</td>
                <td>${outcomePill(c.outcome)}</td>
                <td>${c.duration_sec ? c.duration_sec + "s" : "—"}</td>
                <td class="muted" style="max-width:220px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(c.notes || "—")}</td>
                <td class="muted" style="white-space:nowrap">${relTime(c.called_at)}</td>
              </tr>`;
            }).join("")
            : `<tr><td colspan="6"><div class="empty"><h4>No calls logged</h4><p>Open a carrier and tap an outcome to start training the model.</p></div></td></tr>`}
          </tbody>
        </table>
      </div>
    </div>
  `;
}

function showQuickCall() {
  API.get("/api/carriers?limit=500").then((carriers) => {
    if (!carriers.length) return toast("Add or harvest carriers first", "err");
    const opts = carriers.map((c) => `<option value="${c.id}">${esc(c.company_name || c.driver_name)} — ${esc(c.phone || c.email)}</option>`).join("");
    openModal("Log a call", `
      <div class="form-grid">
        <div class="field full"><label>Carrier</label><select id="qcCarrier">${opts}</select></div>
        <div class="field"><label>Outcome</label><select id="qcOutcome">
          <option value="answered">Answered</option><option value="voicemail">Voicemail</option>
          <option value="no_answer">No answer</option><option value="callback_requested">Callback requested</option>
          <option value="busy">Busy</option><option value="disconnected">Disconnected</option><option value="wrong_number">Wrong number</option>
        </select></div>
        <div class="field"><label>Duration (sec)</label><input id="qcDur" type="number" min="0" placeholder="0" /></div>
        <div class="field full"><label>Notes</label><textarea id="qcNotes" placeholder="Rate discussed, lane, follow-up…"></textarea></div>
      </div>
    `, `<button class="btn ghost" onclick="closeModal()">Cancel</button>
        <button class="btn primary" id="qcSave">Save</button>`);
    $("#qcSave").onclick = async () => {
      try {
        await API.post("/api/calls", {
          carrier_id: Number($("#qcCarrier").value),
          outcome: $("#qcOutcome").value,
          duration_sec: Number($("#qcDur").value) || 0,
          notes: $("#qcNotes").value.trim(),
        });
        closeModal(); toast("Call logged"); renderCalls();
      } catch (e) { toast(e.message, "err"); }
    };
  });
}
window.showQuickCall = showQuickCall;

/* =================================================================== IMPORT */
function renderImport() {
  $("#view").innerHTML = `
    <div class="grid-2" style="margin-top:0">
      <div class="card">
        <div class="card-head"><div><h3>Upload a census CSV</h3><p>Scored across phone and email on arrival</p></div></div>
        <div class="card-body">
          <div class="dropzone" id="dropzone">
            <svg viewBox="0 0 24 24"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><path d="m17 8-5-5-5 5"/><path d="M12 3v12"/></svg>
            <h4>Drop a CSV, or click to browse</h4>
            <p>FMCSA census extracts, your own book of business, referral lists</p>
            <input type="file" id="csvFile" accept=".csv" style="display:none" />
          </div>
          <div id="importResult" style="margin-top:14px"></div>
          <p class="tiny muted" style="margin-top:14px;line-height:1.6">
            For large registry extracts use <span class="mono-inline">data/census/</span> instead — the
            harvest engine streams those row by row without loading the file into memory.
          </p>
        </div>
      </div>

      <div class="card">
        <div class="card-head"><div><h3>Recognised columns</h3><p>Headers are matched case-insensitively</p></div></div>
        <div class="card-body">
          <table style="font-size:12.3px">
            <thead><tr><th>Column</th><th>Aliases</th></tr></thead>
            <tbody>
              <tr><td class="mono">LEGAL_NAME</td><td class="muted">company, company_name, carrier</td></tr>
              <tr><td class="mono">TELEPHONE</td><td class="muted">phone, phone_number, tel</td></tr>
              <tr><td class="mono">EMAIL</td><td class="muted">email_address</td></tr>
              <tr><td class="mono">DOT_NUMBER</td><td class="muted">dot, usdot</td></tr>
              <tr><td class="mono">MC_NUMBER</td><td class="muted">mc, docket</td></tr>
              <tr><td class="mono">ALLOWED_TO_OPERATE</td><td class="muted">authority_status</td></tr>
              <tr><td class="mono">MCS150_DATE</td><td class="muted">mcs_150_date</td></tr>
              <tr><td class="mono">POWER_UNITS</td><td class="muted">trucks, units</td></tr>
              <tr><td class="mono">PHY_STATE</td><td class="muted">state</td></tr>
            </tbody>
          </table>
          <a class="btn ghost sm" style="margin-top:14px" download="carrier-template.csv"
             href="data:text/csv;charset=utf-8,LEGAL_NAME,TELEPHONE,EMAIL,DOT_NUMBER,MC_NUMBER,ALLOWED_TO_OPERATE,MCS150_DATE,POWER_UNITS,PHY_STATE%0AIronline%20Haulage%20LLC,(214)%20428-7123,dispatch@ironline.com,1234567,MC123456,Y,2026-04-01,1,TX%0A">
             Download template</a>
        </div>
      </div>
    </div>

    <div class="banner warn" style="margin-top:14px">
      <svg viewBox="0 0 24 24"><path d="M12 2 2 22h20L12 2Z"/><path d="M12 9v5M12 18h.01"/></svg>
      <div><strong>Only import data you have a lawful basis to contact.</strong> Your own book of business,
      referrals, opt-ins, or published business lines from a public registry. US cold-calls to mobile numbers
      without consent carry statutory damages of $500–$1,500 per call under the TCPA. Scrub against the
      National DNC Registry before any outbound campaign.</div>
    </div>
  `;

  const dz = $("#dropzone"), input = $("#csvFile");
  dz.onclick = () => input.click();
  dz.ondragover = (e) => { e.preventDefault(); dz.classList.add("drag"); };
  dz.ondragleave = () => dz.classList.remove("drag");
  dz.ondrop = (e) => { e.preventDefault(); dz.classList.remove("drag"); if (e.dataTransfer.files[0]) uploadCSV(e.dataTransfer.files[0]); };
  input.onchange = () => { if (input.files[0]) uploadCSV(input.files[0]); };
}

async function uploadCSV(file) {
  const fd = new FormData();
  fd.append("file", file);
  $("#importResult").innerHTML = `<div class="skeleton" style="height:56px"></div>`;
  try {
    const res = await fetch("/api/carriers/import", { method: "POST", body: fd });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Import failed");
    $("#importResult").innerHTML = `
      <div class="banner ok" style="margin:0">
        <svg viewBox="0 0 24 24"><path d="M20 6 9 17l-5-5"/></svg>
        <div><strong>Imported ${data.created} of ${data.total} rows.</strong><br/>
        ${data.skipped_duplicates} skipped as duplicates or blank. Every row was scored.</div>
      </div>`;
    toast(`Imported ${data.created} carriers`);
    state.carriersLoaded = false;
    await refreshShell();
  } catch (e) {
    $("#importResult").innerHTML = `<div class="banner danger" style="margin:0"><div>${esc(e.message)}</div></div>`;
    toast(e.message, "err");
  }
}

/* ================================================================= SETTINGS */
async function renderSettings() {
  const [s, diag] = await Promise.all([
    API.get("/api/settings"),
    API.get("/api/fetch/dot/diagnose").catch(() => null),
  ]);

  const parsed = diag && diag.data_updated_at ? new Date(diag.data_updated_at) : null;
  const when = parsed && !Number.isNaN(parsed.getTime()) ? parsed : null;
  const ageHours = when ? Math.round((Date.now() - when.getTime()) / 3.6e6) : null;
  const fresh = ageHours !== null && ageHours <= 48;

  const diagRows = diag ? `
    <dl class="diag" style="margin-top:12px">
      <div class="diag-row"><dt>Status</dt><dd>${diag.ok
        ? '<span class="pill green">Reachable</span>'
        : `<span class="pill red">${esc(diag.error || "Unreachable")}</span>`}</dd></div>
      ${diag.latency_ms ? `<div class="diag-row"><dt>Round trip</dt><dd>${diag.latency_ms} ms</dd></div>` : ""}
      ${diag.records_active ? `<div class="diag-row"><dt>Active carriers</dt><dd>${Number(diag.records_active).toLocaleString()}</dd></div>` : ""}
      ${when ? `<div class="diag-row"><dt>File refreshed</dt><dd>${esc(relTime(when.toISOString()))}
        ${fresh ? '<span class="pill green" style="margin-left:6px">fresh</span>' : '<span class="pill amber" style="margin-left:6px">stale</span>'}</dd></div>` : ""}
      ${diag.sample_record ? `<div class="diag-row"><dt>Sample row</dt><dd>${esc(diag.sample_record.company)} · ${esc(diag.sample_record.state)}
        ${diag.sample_record.has_phone ? "· phone" : ""}${diag.sample_record.has_email ? " · email" : ""}</dd></div>` : ""}
      ${diag.hint ? `<div class="diag-row"><dt>Note</dt><dd style="color:var(--warn)">${esc(diag.hint)}</dd></div>` : ""}
    </dl>` : "";

  $("#view").innerHTML = `
    <div class="grid-2" style="margin-top:0">
      <div class="card">
        <div class="card-head">
          <div><h3>US DOT Open Data</h3><p>FMCSA Company Census File — open federal data</p></div>
          <span class="pill green">No key</span>
        </div>
        <div class="card-body">
          <p class="tiny muted" style="line-height:1.65;margin-bottom:12px">
            The Department of Transportation publishes FMCSA's Company Census File on its public
            portal. It rebuilds daily from a 24-hour-old MCMIS database and needs no registration,
            key or account — so there is nothing to configure here.
          </p>
          <div class="form-grid">
            <div class="field full"><label>Dataset</label><input value="${esc(s.dot_dataset_id)} — Company Census File" disabled /></div>
            <div class="field full"><label>Portal</label><input value="${esc(s.dot_base_url)}" disabled /></div>
          </div>
          ${diagRows}
          <div class="row-flex" style="margin-top:14px">
            <button class="btn ghost sm" onclick="navigate()">Re-test connection</button>
            <a class="btn ghost sm" href="${esc(s.dot_dataset_url)}" target="_blank" rel="noopener">Open dataset</a>
          </div>
          <p class="tiny muted" style="margin-top:14px;line-height:1.6">
            Unauthenticated reads are throttled by IP, so a sweep runs at one page per second and
            backs off automatically when the portal pushes back. A free Socrata app token in
            <span class="mono-inline">SOCRATA_APP_TOKEN</span> raises that ceiling and is never required.
          </p>
        </div>
      </div>

      <div class="card">
        <div class="card-head"><div><h3>Census CSV</h3><p>Bulk fallback — a file you already have</p></div></div>
        <div class="card-body">
          <p class="tiny muted" style="line-height:1.65;margin-bottom:12px">
            Drop a carrier census extract into <span class="mono-inline">${esc(s.census_dir)}/</span> and it
            appears as a source on the Harvest page. Files are streamed row by row, so a multi-gigabyte
            extract works without loading into memory.
          </p>
          ${s.census_files.length
            ? `<dl class="kv" style="grid-template-columns:1fr auto">${s.census_files.map((f) =>
                `<dt class="mono">${esc(f)}</dt><dd style="color:var(--ok)">ready</dd>`).join("")}</dl>`
            : `<div class="empty" style="padding:22px 8px"><h4>No files yet</h4>
                <p>Place a .csv in ${esc(s.census_dir)}/ on the server.</p></div>`}
          <div style="margin-top:16px;padding-top:14px;border-top:1px solid var(--line)">
            <dl class="kv" style="font-size:12.3px">
              <dt>Automation</dt><dd>${s.automation_enabled
                ? '<span style="color:var(--ok)">On</span> — periodic re-score'
                : '<span class="muted">Off</span>'}</dd>
              <dt>DNS checks</dt><dd>${s.enable_dns_checks ? "Enabled" : "Disabled"}</dd>
              <dt>Landlines</dt><dd>${s.accept_landlines ? "Accepted as a contact route" : "Excluded"}</dd>
            </dl>
          </div>
        </div>
      </div>
    </div>

    <div class="card" style="margin-top:14px">
      <div class="card-head"><div><h3>How a carrier is scored</h3><p>Open any carrier to see its own factor breakdown</p></div></div>
      <div class="card-body">
        <div class="grid-2" style="margin-top:0">
          <div>
            <h4 class="muted" style="font-size:10.5px;letter-spacing:.7px;text-transform:uppercase;font-weight:700;margin-bottom:9px">Company health</h4>
            <div class="factors">
              <div class="factor"><span class="f-impact neg">-65</span><div class="f-body"><strong>Authority revoked or out of service</strong><span>Cannot legally haul. Almost always a closed company.</span></div></div>
              <div class="factor"><span class="f-impact neg">-40</span><div class="f-body"><strong>Authority inactive</strong><span>Not currently authorised to operate.</span></div></div>
              <div class="factor"><span class="f-impact neg">-45</span><div class="f-body"><strong>Stale MCS-150</strong><span>Filings are mandatory every 24 months; years behind means dormant or defunct.</span></div></div>
              <div class="factor"><span class="f-impact pos">+8</span><div class="f-body"><strong>Single-truck operation</strong><span>The owner personally answers the phone.</span></div></div>
            </div>
          </div>
          <div>
            <h4 class="muted" style="font-size:10.5px;letter-spacing:.7px;text-transform:uppercase;font-weight:700;margin-bottom:9px">Contact route</h4>
            <div class="factors">
              <div class="factor"><span class="f-impact neg">-100</span><div class="f-body"><strong>Structurally impossible number</strong><span>Fictional 555-01XX, N11 exchange, test range, unassignable prefix.</span></div></div>
              <div class="factor"><span class="f-impact neg">-45</span><div class="f-body"><strong>Number age decay</strong><span>Reassignment follows exp(−λ·years), tuned per line class.</span></div></div>
              <div class="factor"><span class="f-impact neg">-26</span><div class="f-body"><strong>Shared number</strong><span>Listed on three or more carriers — a dispatch service, not the driver.</span></div></div>
              <div class="factor"><span class="f-impact neg">-70</span><div class="f-body"><strong>Email undeliverable</strong><span>No MX records, reserved TLD, or disposable provider.</span></div></div>
            </div>
          </div>
        </div>
      </div>
    </div>

    <div class="card" style="margin-top:14px">
      <div class="card-head"><div><h3>Dispatch profile</h3><p>Shown across the workspace</p></div></div>
      <div class="card-body">
        <div class="form-grid">
          <div class="field"><label>Company name</label><input id="setCompany" value="${esc(s.company_name)}" /></div>
          <div class="field"><label>Dispatcher name</label><input id="setDispatcher" value="${esc(s.dispatcher_name)}" /></div>
        </div>
        <div class="row-flex" style="margin-top:14px">
          <button class="btn primary" id="saveSettings">Save profile</button>
          <button class="btn ghost" onclick="rescoreAll()">Re-score everything</button>
        </div>
      </div>
    </div>
  `;

  $("#saveSettings").onclick = async () => {
    try {
      await API.put("/api/settings", {
        company_name: $("#setCompany").value,
        dispatcher_name: $("#setDispatcher").value,
      });
      toast("Profile saved");
    } catch (e) { toast(e.message, "err"); }
  };
}
window.renderSettings = renderSettings;

/* ================================================================== GLOBAL */
$("#btnAddCarrier").onclick = () => showCarrierForm();
$("#btnRescore").onclick = async () => {
  const btn = $("#btnRescore");
  const html = btn.innerHTML;
  btn.disabled = true;
  btn.innerHTML = `<svg class="spin" viewBox="0 0 24 24"><path d="M21 12a9 9 0 1 1-2.64-6.36"/><path d="M21 3v5h-5"/></svg> Scoring…`;
  try {
    const r = await API.post("/api/fetch/rescore");
    toast(`Re-scored ${r.scored} carriers`);
    state.carriersLoaded = false;
    navigate();
  } catch (e) { toast(e.message, "err"); }
  finally { btn.disabled = false; btn.innerHTML = html; }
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
      if (rows) rows.innerHTML = carrierRows(state.carriers);
      const count = $("#carrierCount");
      if (count) count.textContent = state.carriers.length;
    });
  }, 280);
});

document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") { closeModal(); closeDrawer(); }
  if (e.key === "/" && !["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement.tagName)) {
    e.preventDefault();
    $("#globalSearch").focus();
  }
});

async function refreshShell() {
  try {
    const [stats, jobs] = await Promise.all([
      API.get("/api/dashboard/stats"),
      API.get("/api/fetch/jobs?limit=5"),
    ]);
    $("#navCarrierCount").textContent = n(stats.total_carriers);
    const badge = $("#navHarvestBadge");
    const live = jobs.some((j) => j.running);
    badge.style.display = live ? "" : "none";
  } catch {}
}

async function syncSource() {
  try {
    const ds = await API.get("/api/fetch/dot/dataset");
    $("#sourceTitle").textContent = "US DOT open data";
    $("#sourceText").textContent = `FMCSA Company Census, rebuilt daily. No key required.`;
    $("#sourceDot").className = "dot on";
    if (ds && ds.dataset_id) {
      $("#sourceText").textContent =
        `Dataset ${ds.dataset_id} · FMCSA Company Census, rebuilt daily. No key required.`;
    }
  } catch {
    $("#sourceTitle").textContent = "Portal unreachable";
    $("#sourceText").textContent = "The DOT open data portal could not be reached.";
    $("#sourceDot").className = "dot off";
  }
}

(async function boot() {
  syncSource();
  refreshShell();
  navigate();
  setInterval(() => {
    if (!state.activeJob || !state.activeJob.running) refreshShell();
  }, 15000);
})();
