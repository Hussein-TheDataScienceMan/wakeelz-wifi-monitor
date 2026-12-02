"use strict";
/* Wakeelz Wi-Fi Monitor dashboard. Talks to the local API on the same origin. */

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

async function api(path, opts = {}) {
  const r = await fetch("/api/" + path, {
    method: opts.method || "GET",
    headers: opts.body ? { "Content-Type": "application/json" } : undefined,
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.error || `Request failed (${r.status})`);
  return data;
}

/* ---------------- formatting ---------------- */
function fmtBytes(b) {
  if (b == null) return "–";
  const u = ["B", "KB", "MB", "GB", "TB"];
  let i = 0;
  while (b >= 1000 && i < u.length - 1) { b /= 1000; i++; }
  return `${b >= 100 || i === 0 ? Math.round(b) : b.toFixed(1)} ${u[i]}`;
}
function bytesParts(b) { const [n, u] = fmtBytes(b).split(" "); return `${n}<small>${u}</small>`; }
function fmtRate(bps) {
  if (bps == null) return ["–", ""];
  const m = bps / 1e6;
  if (m >= 10) return [m.toFixed(0), "Mbps"];
  if (m >= 1) return [m.toFixed(1), "Mbps"];
  const k = bps / 1e3;
  return [k >= 10 ? k.toFixed(0) : k.toFixed(1), "kbps"];
}
const rateHTML = (bps) => { const [n, u] = fmtRate(bps); return `${n}<small>${u}</small>`; };
const mbps = (v) => (v == null ? "–" : v >= 10 ? v.toFixed(0) : v >= 1 ? v.toFixed(1) : v.toFixed(2));
function fmtDur(s) {
  if (s == null) return "–";
  s = Math.max(0, Math.round(s));
  if (s < 60) return `${s} s`;
  const m = Math.floor(s / 60), h = Math.floor(m / 60), d = Math.floor(h / 24);
  if (d) return `${d} d ${h % 24} h`;
  if (h) return `${h} h ${m % 60} min`;
  return `${m} min`;
}
function ago(ts) {
  if (!ts) return "never";
  const s = Date.now() / 1000 - ts;
  if (s < 45) return "just now";
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  return new Date(ts * 1000).toLocaleDateString(undefined, { day: "numeric", month: "short" });
}
const clock = (ts) => new Date(ts * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
const dayLabel = (ts) => {
  const d = new Date(ts * 1000), t = new Date();
  const y = new Date(); y.setDate(t.getDate() - 1);
  if (d.toDateString() === t.toDateString()) return "Today";
  if (d.toDateString() === y.toDateString()) return "Yesterday";
  return d.toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long" });
};

/* ---------------- icons (one stroke family) ---------------- */
const ICON = {
  phone: '<rect x="7" y="2.5" width="10" height="19" rx="2"/><path d="M11 18.5h2"/>',
  laptop: '<rect x="4" y="5" width="16" height="11" rx="1.5"/><path d="M2 19h20"/>',
  computer: '<rect x="3" y="4" width="18" height="12" rx="1.5"/><path d="M9 20h6M12 16v4"/>',
  tv: '<rect x="2.5" y="5" width="19" height="12" rx="1.5"/><path d="M8 20h8"/>',
  tablet: '<rect x="5" y="2.5" width="14" height="19" rx="2"/><path d="M11 18.5h2"/>',
  console: '<path d="M7 8h10a4 4 0 0 1 4 4v1a3 3 0 0 1-5.3 2l-1-1H9.3l-1 1A3 3 0 0 1 3 13v-1a4 4 0 0 1 4-4z"/><path d="M8 11v2M7 12h2"/>',
  speaker: '<rect x="6" y="2.5" width="12" height="19" rx="2"/><circle cx="12" cy="14" r="3"/><path d="M12 7h.01"/>',
  camera: '<rect x="3" y="7" width="13" height="10" rx="1.5"/><path d="M16 11l5-3v8l-5-3"/>',
  printer: '<path d="M7 9V3h10v6"/><rect x="3" y="9" width="18" height="8" rx="1.5"/><path d="M7 14h10v7H7z"/>',
  unknown: '<rect x="4" y="4" width="16" height="16" rx="3"/><path d="M10 10a2 2 0 1 1 2.8 1.8c-.5.3-.8.7-.8 1.2M12 16h.01"/>',
  wifi: '<path d="M5 12.5a10 10 0 0 1 14 0M8.5 16a5 5 0 0 1 7 0"/><path d="M12 19.5h.01"/>',
  close: '<path d="M6 6l12 12M18 6L6 18"/>',
  shield: '<path d="M12 3l8 3v6c0 4.5-3.4 8.3-8 9-4.6-.7-8-4.5-8-9V6z"/>',
};
const icon = (k) => `<svg viewBox="0 0 24 24" aria-hidden="true">${ICON[k] || ICON.unknown}</svg>`;
const KIND_LABEL = { phone: "Phone", laptop: "Laptop", computer: "Computer", tv: "TV", tablet: "Tablet", console: "Game console", speaker: "Speaker", camera: "Camera", printer: "Printer", unknown: "Device" };
const bandLabel = (b) => (b === "5GHz" ? "5 GHz" : b === "2.4GHz" ? "2.4 GHz" : b || "–");

/* ---------------- explanation layer ---------------- */
const GLOSS = {
  latency: ["How long a message takes to reach the internet and come back.", "Lower is better. Under 40 ms feels instant; over 150 ms makes calls lag.", ["< 40 ms great", "40–80 good", "80–150 fair", "> 150 poor"]],
  jitter: ["How much the response time jumps around from one moment to the next.", "Steady is better. High jitter makes video calls and games stutter even when speed is fine.", ["< 10 ms great", "10–25 good", "> 25 shaky"]],
  loss: ["The share of test messages that never came back.", "Should be 0%. Even 2–3% makes calls break up and pages hang.", ["0% great", "< 3% okay", "> 3% bad"]],
  line: ["How quickly and reliably messages get from your home, over the phone line, to WE's first router outside your house.", "This is what the technician fixes. Any loss here means the line or WE's local equipment is at fault.", ["0% loss great", "< 2% okay", "> 5% unstable"]],
  sites: ["Ten popular websites are tried every 15 seconds. Each company is reached by its own route through WE's network.", "If some always work and others never do, the fault is in WE's routing to those companies, not in your home.", []],
  router: ["How quickly your laptop reaches the router over Wi-Fi.", "If this is slow but the internet number is fine, the problem is the Wi-Fi in your home, not your provider.", ["< 10 ms great", "10–50 ok", "> 50 weak Wi-Fi"]],
  dns: ["How long it takes to look up a website's address before loading it.", "Under 50 ms is normal. Slow lookups make every new website feel sluggish to start.", []],
  sync: ["The speed your router and the street cabinet agreed on over the phone line.", "This is the ceiling: no device in your home can go faster than this, whatever your plan says.", []],
  attainable: ["The fastest your line could physically carry with its current quality.", "If this is far above your sync speed, your plan or provider caps you. If it's close, the line itself is the limit.", []],
  snr: ["Signal-to-noise margin: how much stronger the signal is than the electrical noise on the line, beyond what's needed.", "A safety cushion. Higher is steadier. Below 6 dB the line may drop or retrain at random.", ["> 10 dB healthy", "6–10 ok", "< 6 weak"]],
  attenuation: ["How much the signal fades on its way along the copper wire, mostly from distance to the cabinet.", "Lower is better. It barely changes; a sudden jump can mean a bad joint or socket.", ["< 20 dB excellent", "20–30 good", "30–40 fair", "> 40 poor"]],
  crc: ["Chunks of data that arrived damaged and had to be thrown away.", "A few is normal. A number that keeps climbing points to noise or a bad cable or filter.", []],
  fec: ["Errors that the line fixed on its own using spare correction data.", "Harmless by itself. A fast-rising count means the line is working hard against noise.", []],
  retrains: ["How many times the router had to drop and re-establish the line connection.", "Each one is a short outage of about a minute. More than a couple a day means an unstable line.", []],
  uptime: ["How long the router has been connected to your provider without dropping.", "If this resets often, the connection is dropping even if you don't notice.", []],
  band: ["Your router broadcasts two Wi-Fi networks. 5 GHz is faster but reaches less far; 2.4 GHz reaches further but is slower and more crowded.", "Devices close to the router should prefer 5 GHz.", []],
  plate: ["The plate number is the last part of the device's address on your network (192.168.1.N).", "", []],
  mac: ["The device's hardware ID on the network.", "A 'private' address means the phone made up a random one for your Wi-Fi to protect its privacy. It may change if the phone forgets the network.", []],
};
let whyId = 0;
function why(key) {
  const id = "why-" + (++whyId);
  return `<button class="why" type="button" aria-expanded="false" aria-controls="${id}" data-why="${key}" title="What does this mean?">?</button>`;
}
function explainHTML(key) {
  const g = GLOSS[key];
  if (!g) return "";
  const scale = g[2].length ? `<div class="scale">${g[2].map((s) => `<span>${esc(s)}</span>`).join("")}</div>` : "";
  return `<b>${esc(g[0])}</b> ${esc(g[1])}${scale}`;
}
document.addEventListener("click", (e) => {
  const b = e.target.closest(".why");
  if (!b) return;
  e.stopPropagation();
  const open = b.getAttribute("aria-expanded") === "true";
  const existing = $("#" + b.getAttribute("aria-controls"));
  if (open && existing) { existing.remove(); b.setAttribute("aria-expanded", "false"); return; }
  const div = document.createElement("div");
  div.className = "explain";
  div.id = b.getAttribute("aria-controls");
  div.innerHTML = explainHTML(b.dataset.why);
  const m = b.closest(".metric");
  if (m) m.appendChild(div);
  else { const dt = b.closest("dt"); (dt ? dt.nextElementSibling : b.parentElement).insertAdjacentElement("afterend", div); }
  b.setAttribute("aria-expanded", "true");
});

function metric({ key, name, value, unit, verdict, cls }) {
  return `<div class="metric" data-key="${key}">
    <div class="metric-top"><span class="metric-name">${esc(name)} ${GLOSS[key] ? why(key) : ""}</span>
    <span class="metric-val">${value ?? "–"}${unit ? `<small>${unit}</small>` : ""}</span></div>
    ${verdict ? `<div class="metric-verdict ${cls || ""}">${esc(verdict)}</div>` : ""}
  </div>`;
}
/* keep open explanations open across refreshes */
function renderMetrics(el, html) {
  const open = $$(".why[aria-expanded='true']", el).map((b) => b.dataset.why);
  el.innerHTML = html;
  open.forEach((k) => $(`.why[data-why="${k}"]`, el)?.click());
}

const judge = {
  latency: (v) => v == null ? ["No reply", "v-bad"] : v < 40 ? ["Great", "v-ok"] : v < 80 ? ["Good", "v-ok"] : v < 150 ? ["Fair", "v-warn"] : ["Slow", "v-bad"],
  jitter: (v) => v == null ? ["", ""] : v < 10 ? ["Steady", "v-ok"] : v < 25 ? ["A little uneven", "v-warn"] : ["Shaky", "v-bad"],
  loss: (v) => v == null ? ["", ""] : v < 1 ? ["None lost", "v-ok"] : v < 3 ? ["A few lost", "v-warn"] : ["Many lost", "v-bad"],
  router: (v) => v == null ? ["Router not answering", "v-bad"] : v < 10 ? ["Strong Wi-Fi", "v-ok"] : v < 50 ? ["Okay Wi-Fi", "v-warn"] : ["Weak Wi-Fi", "v-bad"],
  dns: (v) => v == null ? ["Failing", "v-bad"] : v < 50 ? ["Quick", "v-ok"] : v < 150 ? ["A bit slow", "v-warn"] : ["Slow", "v-bad"],
  snr: (v) => v == null ? ["", ""] : v >= 10 ? ["Healthy", "v-ok"] : v >= 6 ? ["Okay", "v-warn"] : ["Weak", "v-bad"],
  att: (v) => v == null ? ["", ""] : v < 20 ? ["Excellent", "v-ok"] : v < 30 ? ["Good", "v-ok"] : v < 40 ? ["Fair", "v-warn"] : ["Poor", "v-bad"],
};

/* ---------------- charts (SVG, drawn from data) ---------------- */
function niceMax(v) {
  if (!(v > 0)) return 1;
  const p = Math.pow(10, Math.floor(Math.log10(v)));
  for (const m of [1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10]) if (m * p >= v) return m * p;
  return 10 * p;
}
const xFmt = (span) => (t) => {
  const d = new Date(t * 1000);
  if (span <= 86400 * 1.1) return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  return d.toLocaleDateString(undefined, { day: "numeric", month: "short" });
};

/**
 * series: [{name, color, pts:[[t, v]], area, dash}] ; stacked: stack the area series in order
 */
function lineChart(el, { series, from, to, yFmt = (v) => v, yUnit = "", stacked = false, empty = "No data yet", bars = null, yMin = 0 }) {
  const W = el.clientWidth || 600, H = el.clientHeight || 180;
  const pad = { l: 44, r: 10, t: 8, b: 22 };
  const iw = W - pad.l - pad.r, ih = H - pad.t - pad.b;
  const any = series.some((s) => s.pts.length);
  if (!any) { el.innerHTML = `<div class="chart-empty">${esc(empty)}</div>`; return; }
  // stacking
  let drawn = series;
  if (stacked) {
    const acc = new Map();
    drawn = series.map((s) => ({
      ...s, base: s.pts.map(([t]) => acc.get(t) || 0),
      pts: s.pts.map(([t, v]) => { const b = acc.get(t) || 0; acc.set(t, b + (v || 0)); return [t, b + (v || 0)]; }),
    }));
  }
  let max = 0;
  drawn.forEach((s) => s.pts.forEach(([, v]) => { if (v != null && v > max) max = v; }));
  max = niceMax(max * 1.08);
  const X = (t) => pad.l + ((t - from) / (to - from)) * iw;
  const Y = (v) => pad.t + ih - ((v - yMin) / (max - yMin)) * ih;
  const ticks = [0, .25, .5, .75, 1].map((f) => yMin + f * (max - yMin));
  const xf = xFmt(to - from);
  const xt = (iw < 420 ? [0, .5, 1] : [0, .25, .5, .75, 1]).map((f) => from + f * (to - from));
  const gap = (s) => (s.gap || Math.max(30, (to - from) / 120)) * 2.5;
  const path = (pts, g) => {
    let d = "", prev = null;
    for (const [t, v] of pts) {
      if (v == null) { prev = null; continue; }
      d += (prev == null || t - prev > g ? "M" : "L") + X(t).toFixed(1) + "," + Y(v).toFixed(1);
      prev = t;
    }
    return d;
  };
  const area = (s) => {
    const segs = [];
    let cur = [];
    s.pts.forEach(([t, v], i) => {
      if (v == null || (cur.length && t - cur[cur.length - 1][0] > gap(s))) { if (cur.length) segs.push(cur); cur = []; }
      if (v != null) cur.push([t, v, s.base ? s.base[i] : 0]);
    });
    if (cur.length) segs.push(cur);
    return segs.map((sg) => "M" + sg.map(([t, v]) => X(t).toFixed(1) + "," + Y(v).toFixed(1)).join("L") +
      "L" + sg.slice().reverse().map(([t, , b]) => X(t).toFixed(1) + "," + Y(b).toFixed(1)).join("L") + "Z").join("");
  };
  let svg = `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" role="img" aria-label="Chart">`;
  svg += `<g class="grid">${ticks.map((v) => `<line x1="${pad.l}" x2="${W - pad.r}" y1="${Y(v)}" y2="${Y(v)}"/>`).join("")}</g>`;
  svg += `<g class="axis">${ticks.map((v) => `<text x="${pad.l - 8}" y="${Y(v) + 4}" text-anchor="end">${yFmt(v)}</text>`).join("")}`;
  svg += xt.map((t, i) => `<text x="${X(t)}" y="${H - 5}" text-anchor="${i === 0 ? "start" : i === xt.length - 1 ? "end" : "middle"}">${xf(t)}</text>`).join("") + "</g>";
  if (bars) {
    const bw = Math.max(2, iw / ((to - from) / bars.step) - 1);
    svg += bars.pts.filter(([, v]) => v > 0).map(([t, v]) => {
      const h = Math.max(2, (v / 100) * ih);
      return `<rect x="${X(t) - bw / 2}" y="${pad.t + ih - h}" width="${bw}" height="${h}" fill="${bars.color}" opacity=".4"/>`;
    }).join("");
  }
  for (const s of [...drawn].reverse()) if (s.area) svg += `<path d="${area(s)}" fill="${s.color}" fill-opacity="${s.opacity ?? .22}"/>`;
  for (const s of drawn) svg += `<path d="${path(s.pts, gap(s))}" fill="none" stroke="${s.color}" stroke-width="1.8" stroke-linejoin="round" ${s.dash ? 'stroke-dasharray="4 4"' : ""}/>`;
  svg += `<line class="cross" y1="${pad.t}" y2="${pad.t + ih}" x1="0" x2="0"/></svg>`;
  el.innerHTML = svg;
  // hover
  const tip = document.createElement("div");
  tip.className = "tip"; tip.hidden = true;
  el.appendChild(tip);
  const cross = $(".cross", el);
  const svgEl = $("svg", el);
  svgEl.addEventListener("mousemove", (e) => {
    const r = svgEl.getBoundingClientRect();
    const x = ((e.clientX - r.left) / r.width) * W;
    const t = from + ((x - pad.l) / iw) * (to - from);
    const rows = series.map((s) => {
      let best = null;
      for (const p of s.pts) if (best == null || Math.abs(p[0] - t) < Math.abs(best[0] - t)) best = p;
      return { s, p: best };
    }).filter((r) => r.p);
    if (!rows.length) return;
    const tt = rows[0].p[0];
    if (Math.abs(tt - t) > (to - from) / 20) { tip.hidden = true; cross.classList.remove("on"); return; }
    cross.setAttribute("x1", X(tt)); cross.setAttribute("x2", X(tt)); cross.classList.add("on");
    tip.innerHTML = `<div class="tip-t">${new Date(tt * 1000).toLocaleString([], { weekday: "short", hour: "2-digit", minute: "2-digit" })}</div>` +
      rows.map(({ s, p }) => `<div class="tip-r"><span><i style="background:${s.color}"></i>${esc(s.name)}</span><b>${p[1] == null ? "–" : yFmt(p[1], true)}${p[1] == null ? "" : " " + yUnit}</b></div>`).join("") +
      (bars ? (() => { const b = bars.pts.find((p) => Math.abs(p[0] - tt) < bars.step); return b && b[1] > 0 ? `<div class="tip-r"><span><i style="background:${bars.color}"></i>${esc(bars.name)}</span><b>${b[1].toFixed(0)}%</b></div>` : ""; })() : "");
    tip.hidden = false;
    const px = (X(tt) / W) * r.width;
    tip.style.left = Math.min(px + 12, r.width - 170) + "px";
    tip.style.top = "6px";
  });
  svgEl.addEventListener("mouseleave", () => { tip.hidden = true; cross.classList.remove("on"); });
}

function barChart(el, days) {
  const W = el.clientWidth || 600, H = el.clientHeight || 180;
  const pad = { l: 44, r: 6, t: 8, b: 22 };
  const iw = W - pad.l - pad.r, ih = H - pad.t - pad.b;
  if (!days.some((d) => d.network > 0)) { el.innerHTML = `<div class="chart-empty">Daily totals appear here as the app keeps recording.</div>`; return; }
  const max = niceMax(Math.max(...days.map((d) => Math.max(d.network, d.laptop))) * 1.08);
  const bw = iw / days.length;
  const Y = (v) => pad.t + ih - (v / max) * ih;
  const ticks = [0, .5, 1].map((f) => f * max);
  let svg = `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" role="img" aria-label="Daily usage">`;
  svg += `<g class="grid">${ticks.map((v) => `<line x1="${pad.l}" x2="${W - pad.r}" y1="${Y(v)}" y2="${Y(v)}"/>`).join("")}</g>`;
  svg += `<g class="axis">${ticks.map((v) => `<text x="${pad.l - 8}" y="${Y(v) + 4}" text-anchor="end">${fmtBytes(v)}</text>`).join("")}`;
  days.forEach((d, i) => { if (i % 5 === 4 || i === days.length - 1) svg += `<text x="${pad.l + i * bw + bw / 2}" y="${H - 5}" text-anchor="middle">${new Date(d.day * 1000).toLocaleDateString(undefined, { day: "numeric", month: "short" })}</text>`; });
  svg += "</g>";
  days.forEach((d, i) => {
    const x = pad.l + i * bw + bw * .18, w = bw * .64;
    const lap = Math.min(d.laptop, d.network || d.laptop), oth = Math.max(0, (d.network || 0) - lap);
    if (lap > 0) svg += `<rect x="${x}" y="${Y(lap)}" width="${w}" height="${Y(0) - Y(lap)}" rx="2" fill="var(--s-laptop)"><title>${dayLabel(d.day)}: this laptop ${fmtBytes(lap)}</title></rect>`;
    if (oth > 0) svg += `<rect x="${x}" y="${Y(lap + oth)}" width="${w}" height="${Y(lap) - Y(lap + oth)}" rx="2" fill="var(--s-others)"><title>${dayLabel(d.day)}: everyone else ${fmtBytes(oth)}</title></rect>`;
  });
  el.innerHTML = svg + "</svg>";
}

/* ---------------- state + routing ---------------- */
const S = { view: "overview", summary: null, devices: [], filter: "all", sort: ["ip", 1], search: "", selected: null,
  usageRange: "1h", qRange: "1h", actKind: "all", splitDir: "down", confirmBlock: false, liveHist: [] };

function go(view) {
  const [v, arg] = view.split("/");
  view = v;
  if (view === "devices" && arg) S.selected = decodeURIComponent(arg);
  if (!document.getElementById("view-" + view)) view = "overview";
  S.view = view;
  $$(".view").forEach((v) => (v.hidden = v.id !== "view-" + view));
  $$(".nav a").forEach((a) => { if (a.dataset.view === view) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current"); });
  $("#main").scrollTop = 0;
  if (view === "settings") renderRouterSetup().catch(console.error);
  refreshView();
}
window.addEventListener("hashchange", () => go(location.hash.slice(1)));

function toast(msg, err = false) {
  const t = $("#toast");
  t.textContent = msg; t.className = "toast" + (err ? " err" : ""); t.hidden = false;
  clearTimeout(toast.h); toast.h = setTimeout(() => (t.hidden = true), 3800);
}

/* ---------------- summary / sign line ---------------- */
async function loadLiveHistory() {
  const t = await api("traffic?range=10m");
  const by = new Map();
  for (const [k, pts] of Object.entries(t.series)) for (const [ts, d, u] of pts) {
    const p = by.get(ts) || { t: ts, down: 0, up: 0, lap: null };
    if (k === "laptop") p.lap = d * 1e6; else { p.down += d * 1e6; p.up += u * 1e6; }
    by.set(ts, p);
  }
  S.liveHist = [...by.values()].sort((a, b) => a.t - b.t);
}
async function loadSummary() {
  const s = await api("summary");
  S.summary = s;
  const c = s.connection || {};
  const sign = $("#sign");
  sign.dataset.grade = s.paused ? "unknown" : c.grade;
  const TITLE = { offline: "No internet right now.", away: "Not on your home network.", partial: "Internet is partly working.", fair_busy: "Your line is full right now.", unknown: "Checking your connection…" };
  $("#sign-title").textContent = s.paused ? "Recording is paused." : (c.where === "busy" ? TITLE.fair_busy : TITLE[c.grade]) || (c.where === "line" ? "Your line is unstable." : c.where === "wifi" ? "Wi-Fi problem." : `Internet is ${c.label}.`);
  $("#sign-say").textContent = s.paused ? "Numbers below are from before you paused." : c.say || "";
  $("#fact-home").textContent = s.devices.online;
  $("#fact-active").textContent = s.devices.active;
  const ut = s.usage_today.network;
  $("#fact-today").textContent = fmtBytes(ut.down + ut.up);
  $("#nav-devices").textContent = s.devices.online || "";
  const r = s.router || {};
  const ban = $("#banner");
  if (r.router === "login_failed") { ban.className = "banner"; ban.textContent = /not set up/.test(r.router_error) ? "Set up your router in Settings to start." : `Can't log in to the router: ${r.router_error.replace(/\.$/, "")}. Check the password in Settings.`; ban.hidden = false; }
  else if (r.router === "error") { ban.className = "banner warn"; ban.textContent = `Couldn't read the router just now (${r.router_error}). Retrying automatically.`; ban.hidden = false; }
  else ban.hidden = true;
  const rec = $("#rec-toggle");
  rec.setAttribute("aria-pressed", s.paused ? "true" : "false");
  $("#rec-state").textContent = s.paused ? "Paused" : "Recording";
  $("#rec-sub").textContent = s.paused ? "Click to resume" : "Click to pause";
  const live = s.live?.series || {};
  if (live["2.4GHz"]?.ssid || live["5GHz"]?.ssid) $("#ssid-name").textContent = (live["5GHz"] || live["2.4GHz"]).ssid.replace(/\s*5GHz$/i, "");
  // extend the live chart with the newest reading
  if (s.live?.ts && s.live.ts > (S.liveHist.at(-1)?.t || 0) + 2) {
    const net = Object.entries(live).filter(([k]) => k !== "laptop").reduce((a, [, v]) => [a[0] + v.down_bps, a[1] + v.up_bps], [0, 0]);
    S.liveHist.push({ t: s.live.ts, down: net[0], up: net[1], lap: live.laptop?.down_bps ?? null });
    S.liveHist = S.liveHist.filter((p) => p.t > s.live.ts - 600);
  }
}
$("#rec-toggle").addEventListener("click", async () => {
  const paused = $("#rec-toggle").getAttribute("aria-pressed") !== "true";
  await api("settings", { method: "POST", body: { paused } });
  toast(paused ? "Recording paused. Nothing is collected until you resume." : "Recording resumed.");
  tick();
});

/* ---------------- overview ---------------- */
function plateState(d) {
  if (d.blocked) return d.online ? (d.active ? "lit blocked" : "idle blocked") : "away blocked";
  if (!d.online) return "away";
  return d.active ? "lit" : "idle";
}
const plateCode = (d) => (d.ip ? d.ip.split(".").pop() : "–");

function renderPlates() {
  const list = [...S.devices].sort((a, b) => (b.online - a.online) || (+plateCode(a) || 999) - (+plateCode(b) || 999));
  const el = $("#plates");
  if (!list.length) { el.innerHTML = `<p class="muted">Looking for devices on your network…</p>`; return; }
  el.innerHTML = list.map((d) => {
    const st = plateState(d);
    const sub = d.blocked ? `<span class="plate-tag">Internet blocked</span>` :
      d.online ? `${icon(d.kind)}${esc(KIND_LABEL[d.kind] || "Device")} · ${bandLabel(d.band)}` : `${icon(d.kind)}Away · seen ${ago(d.last_seen)}`;
    return `<button class="plate ${st}${d.is_this_laptop ? " self" : ""}" role="listitem" data-mac="${d.mac}"
      aria-label="${esc(d.name)}, ${st.includes("lit") ? "active now" : d.online ? "connected, idle" : "away"}">
      <span class="plate-code">${plateCode(d)}</span>
      <span class="plate-name">${esc(d.name)}</span>
      <span class="plate-meta">${sub}</span>
      <span class="plate-led" aria-hidden="true"></span></button>`;
  }).join("");
}
$("#plates").addEventListener("click", (e) => {
  const p = e.target.closest(".plate");
  if (!p) return;
  S.selected = p.dataset.mac;
  location.hash = "devices";
});

function renderOverview() {
  const s = S.summary;
  if (!s) return;
  renderPlates();
  const live = s.live?.series || {};
  const bands = Object.entries(live).filter(([k]) => k !== "laptop");
  const down = bands.reduce((a, [, v]) => a + v.down_bps, 0), up = bands.reduce((a, [, v]) => a + v.up_bps, 0);
  $("#now-down").innerHTML = bands.length ? rateHTML(down) : "–";
  $("#now-up").innerHTML = bands.length ? rateHTML(up) : "–";
  $("#now-age").textContent = s.live?.ts ? `updated ${Math.max(0, Math.round(s.now - s.live.ts))} s ago` : "";
  const lap = live.laptop ? live.laptop.down_bps + live.laptop.up_bps : 0;
  const total = down + up;
  const others = Math.max(0, total - lap);
  const rows = [
    ["This laptop", lap, "var(--s-laptop)"],
    ["Everyone else", others, "var(--s-others)"],
    ...bands.map(([k, v]) => [`${bandLabel(k)} Wi-Fi`, v.down_bps + v.up_bps, "var(--ink-3)"]),
  ];
  const mx = Math.max(total, 1);
  $("#now-split").innerHTML = `<div class="split-row split-cap"><span>Down + up</span></div>` + rows.map(([n, v, c]) => `<div class="split-row"><span>${n}</span><span class="split-bar"><i style="transform:scaleX(${Math.min(1, v / mx)});background:${c}"></i></span><b>${fmtRate(v).join(" ")}</b></div>`).join("");
  const h = S.liveHist;
  const now = s.live?.ts || Date.now() / 1000;
  lineChart($("#live-chart"), {
    from: now - 600, to: now, yFmt: (v) => mbps(v), yUnit: "Mbps", empty: "The live graph fills in over the next few minutes.",
    series: [
      { name: "Whole network", color: "var(--s-others)", area: true, pts: h.map((p) => [p.t, p.down / 1e6]), gap: 5 },
      { name: "This laptop", color: "var(--s-laptop)", pts: h.map((p) => [p.t, p.lap == null ? null : p.lap / 1e6]), gap: 5 },
    ],
  });
  const c = s.connection || {};
  renderMetrics($("#ov-quality"), qualityMetrics(c));
  $("#good-for").innerHTML = (s.suitable || []).map((g) => `<li class="${g.ok == null ? "" : g.ok ? "yes" : "no"}">${esc(g.what)}</li>`).join("");
  const u = s.usage_today;
  $("#ov-today").innerHTML = `
    <div class="today-total"><span class="big">${bytesParts(u.network.down + u.network.up)}</span><span class="muted">across your Wi-Fi since midnight</span></div>
    <div class="split">
      ${[["This laptop", u.laptop.down + u.laptop.up, "var(--s-laptop)"], ["Everyone else", u.others.down + u.others.up, "var(--s-others)"]].map(([n, v, c]) =>
        `<div class="split-row"><span>${n}</span><span class="split-bar"><i style="transform:scaleX(${Math.min(1, v / Math.max(1, u.network.down + u.network.up))});background:${c}"></i></span><b>${fmtBytes(v)}</b></div>`).join("")}
    </div>`;
}

function qualityMetrics(c) {
  const [lv, lc] = judge.latency(c.latency), [rv, rc] = judge.router(c.router_ms);
  const [pv, pc] = judge.loss(c.line_loss);
  const sites = c.sites || [];
  const dead = sites.filter((x) => x.ok_pct < 20).map((x) => x.site);
  const okN = sites.filter((x) => x.ok_pct >= 80).length;
  return [
    metric({ key: "router", name: "Wi-Fi to router", value: c.router_ms == null ? "–" : Math.round(c.router_ms), unit: c.router_ms == null ? "" : "ms", verdict: rv, cls: rc }),
    metric({ key: "line", name: "Your line to WE", value: c.line_loss == null ? "–" : c.line_loss, unit: c.line_loss == null ? "" : "% lost",
      verdict: c.line_loss == null ? "" : `${pv}${c.line_ms != null ? ` · ${Math.round(c.line_ms)} ms` : ""}`, cls: pc }),
    metric({ key: "sites", name: "Websites reachable", value: sites.length ? `${okN} / ${sites.length}` : "–", unit: "",
      verdict: dead.length ? `Not reachable: ${dead.join(", ")}` : sites.length ? "All reachable" : "", cls: dead.length ? "v-bad" : "v-ok" }),
    metric({ key: "latency", name: "Website response", value: c.latency == null ? "–" : Math.round(c.latency), unit: c.latency == null ? "" : "ms", verdict: lv, cls: lc }),
  ].join("");
}

/* ---------------- devices ---------------- */
async function loadDevices() { S.devices = await api("devices"); }
const sorters = {
  status: (d) => (d.blocked ? 3 : d.active ? 0 : d.online ? 1 : 2),
  name: (d) => d.name.toLowerCase(),
  ip: (d) => (d.ip ? d.ip.split(".").map((n) => n.padStart(3, "0")).join(".") : "zzz"),
  band: (d) => d.band || "",
  today: (d) => -d.online_today_s,
  seen: (d) => -(d.last_seen || 0),
};
function renderDevices() {
  const q = S.search.trim().toLowerCase();
  let list = S.devices.filter((d) => S.filter === "all" || (S.filter === "home" && d.online) || (S.filter === "away" && !d.online) || (S.filter === "blocked" && d.blocked));
  if (q) list = list.filter((d) => [d.name, d.hostname, d.ip, d.mac, d.vendor, d.alias].some((v) => (v || "").toLowerCase().includes(q)));
  const [k, dir] = S.sort;
  list.sort((a, b) => { const x = sorters[k](a), y = sorters[k](b); return (x < y ? -1 : x > y ? 1 : 0) * dir; });
  $("#dev-empty").hidden = list.length > 0;
  $("#dev-rows").innerHTML = list.map((d) => {
    const st = d.blocked ? ["blocked", "Blocked"] : d.active ? ["lit", "Active now"] : d.online ? ["on", "Connected"] : ["", "Away"];
    const sub = [d.vendor, d.private ? "private address" : "", d.is_this_laptop ? "this laptop" : ""].filter(Boolean).join(" · ") || (KIND_LABEL[d.kind] || "Device");
    return `<tr data-mac="${d.mac}" aria-selected="${S.selected === d.mac}" tabindex="0">
      <td><span class="status"><span class="led ${st[0]}"></span>${st[1]}</span></td>
      <td><div class="dev-cell"><span class="dev-ico">${icon(d.kind)}</span><div style="min-width:0"><div class="dev-name">${esc(d.name)}${d.trusted ? '<span class="chip">Known</span>' : ""}</div><div class="dev-sub">${esc(sub)}</div></div></div></td>
      <td>${esc(d.ip || "–")}</td>
      <td>${bandLabel(d.band)}</td>
      <td>${fmtDur(d.online_today_s)}</td>
      <td>${d.online ? (d.active ? "Now" : d.idle_s != null ? `active ${ago(Date.now() / 1000 - d.idle_s)}` : "Now") : ago(d.last_seen)}</td>
    </tr>`;
  }).join("");
  $$("#dev-table th").forEach((th) => th.setAttribute("aria-sort", th.dataset.sort === k ? (dir > 0 ? "ascending" : "descending") : "none"));
  if (S.selected) renderDrawer();
  else { $("#drawer").hidden = true; $(".dev-layout").classList.remove("open"); }
}
$("#dev-table thead").addEventListener("click", (e) => {
  const th = e.target.closest("th");
  if (!th) return;
  S.sort = [th.dataset.sort, S.sort[0] === th.dataset.sort ? -S.sort[1] : 1];
  renderDevices();
});
const pickRow = (e) => { const tr = e.target.closest("tr[data-mac]"); if (!tr) return; S.selected = tr.dataset.mac; S.confirmBlock = false; renderDevices(); };
$("#dev-rows").addEventListener("click", pickRow);
$("#dev-rows").addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); pickRow(e); } });
$("#dev-filter").addEventListener("click", (e) => { const b = e.target.closest("button"); if (!b) return; S.filter = b.dataset.f; $$("#dev-filter button").forEach((x) => x.setAttribute("aria-selected", x === b)); renderDevices(); });
$("#dev-search").addEventListener("input", (e) => { S.search = e.target.value; renderDevices(); });

let drawerFor = null, drawerData = null;
async function renderDrawer(force = false) {
  const mac = S.selected;
  const dr = $("#drawer");
  if (!mac) return;
  $(".dev-layout").classList.add("open");
  dr.hidden = false;
  if (drawerFor !== mac || force || !drawerData) {
    try { drawerData = await api("devices/" + encodeURIComponent(mac)); drawerFor = mac; }
    catch { S.selected = null; dr.hidden = true; return; }
  }
  const d = { ...drawerData, ...(S.devices.find((x) => x.mac === mac) || {}) };
  // The name/notes form is built once per device and never touched by refreshes,
  // so typing, dropdowns and checkboxes keep their unsaved values.
  const rebuild = force === "all" || dr.dataset.mac !== mac || !$("#dr-live", dr);
  const ss = d.ssdp || {};
  const status = d.blocked ? "Internet blocked" : d.active ? "Active now" : d.online ? "Connected, idle" : `Away since ${ago(d.last_seen)}`;
  // presence timeline, last 7 days
  const days = [];
  for (let i = 6; i >= 0; i--) { const t = new Date(); t.setHours(0, 0, 0, 0); t.setDate(t.getDate() - i); days.push(t.getTime() / 1000); }
  const tl = days.map((ds) => {
    const de = ds + 86400;
    const segs = (d.sessions || []).map((s) => [Math.max(s.start, ds), Math.min(s.end || Date.now() / 1000, de)]).filter(([a, b]) => b > a);
    return `<div class="tl-row"><span>${new Date(ds * 1000).toLocaleDateString(undefined, { weekday: "short" })}</span><span class="tl-bar">${segs.map(([a, b]) => `<i style="left:${((a - ds) / 864).toFixed(2)}%;width:${Math.max(.4, (b - a) / 864).toFixed(2)}%"></i>`).join("")}</span></div>`;
  }).join("");
  const blockUI = d.is_this_laptop
    ? `<p class="muted small">This is the laptop running Wakeelz Wi-Fi Monitor, so it can't block itself.</p>`
    : d.blocked
      ? `<p class="small" style="margin:0 0 10px;color:var(--ink-2)">This device is on your router's block list. It can stay on Wi-Fi but can't reach the internet.</p><button class="btn btn-light" data-act="unblock">Give internet access back</button>`
      : S.confirmBlock
        ? `<div class="confirm"><p><b>Block ${esc(d.name)} from the internet?</b> It keeps its Wi-Fi connection but every website and app on it stops working until you unblock it. The rule is saved on your router, so it stays even if this laptop is off.</p><div class="row"><button class="btn btn-solid-danger" data-act="block">Block internet</button><button class="btn btn-ghost" data-act="cancel">Cancel</button></div></div>`
        : `<button class="btn btn-danger" data-act="ask-block">${icon("shield")}Block internet for this device</button>`;
  const live = `
    <div class="dr-head"><span class="dev-ico">${icon(d.kind)}</span>
      <div class="dr-title"><h2>${esc(d.name)}</h2><p>${esc(status)}</p></div>
      <button class="btn btn-ghost dr-close" data-act="close" aria-label="Close details">${icon("close")}</button></div>
    <dl class="dl">
      <dt>Address ${why("plate")}</dt><dd>${esc(d.ip || "–")}</dd>
      <dt>Wi-Fi band ${why("band")}</dt><dd>${bandLabel(d.band)}</dd>
      <dt>Hardware ID ${why("mac")}</dt><dd><span class="mono">${esc(d.mac.toUpperCase())}</span>${d.private ? '<span class="chip">Private</span>' : ""}</dd>
      <dt>Maker</dt><dd>${esc(d.vendor || (d.private ? "Hidden (private address)" : "Unknown"))}</dd>
      <dt>Network name</dt><dd>${esc(d.hostname || "–")}</dd>
      ${ss.friendlyName || ss.modelName ? `<dt>Announces as</dt><dd>${esc([ss.friendlyName, ss.manufacturer, ss.modelName].filter(Boolean).join(" · "))}</dd>` : ""}
      <dt>Reply time</dt><dd>${d.ping_ms == null ? "–" : Math.round(d.ping_ms) + " ms"}</dd>
      <dt>First seen</dt><dd>${new Date(d.first_seen * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" })}</dd>
      <dt>Online today</dt><dd>${fmtDur(d.online_today_s)} <span class="muted">· ${fmtDur(d.week_online_s)} this week</span></dd>
      ${d.lease_expires ? `<dt>Address lease</dt><dd>renews in ${fmtDur(d.lease_expires - Date.now() / 1000)}</dd>` : ""}
    </dl>
    ${d.is_this_laptop && d.live ? `<p class="small" style="margin:0 0 8px;color:var(--ink-2)">Using ${fmtRate(d.live.down_bps).join(" ")} down · ${fmtRate(d.live.up_bps).join(" ")} up right now.</p>` : ""}
    <div class="dr-sec"><h3>Online, last 7 days</h3><div class="timeline">${tl}</div>
      <div class="tl-axis"><span></span><div><span>00</span><span>06</span><span>12</span><span>18</span><span>24</span></div></div></div>`;
  const bottom = `
    <div class="dr-sec"><h3>Internet access</h3>${blockUI}</div>
    <div class="dr-sec"><h3>History</h3><ul class="events">${(d.events || []).slice(0, 12).map((e) => `<li><time>${ago(e.ts) === "just now" ? clock(e.ts) : new Date(e.ts * 1000).toLocaleString([], { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })}</time><span>${esc(e.message)}</span></li>`).join("") || '<li class="muted">Nothing yet.</li>'}</ul></div>`;
  if (!rebuild) {
    // keep open "?" explanations open
    const open = $$("#dr-live .why[aria-expanded='true']", dr).map((b) => b.dataset.why);
    $("#dr-live", dr).innerHTML = live;
    open.forEach((k) => $(`#dr-live .why[data-why="${k}"]`, dr)?.click());
    $("#dr-bottom", dr).innerHTML = bottom;
    return;
  }
  dr.dataset.mac = mac;
  dr.innerHTML = `<div id="dr-live">${live}</div>
    <div class="dr-sec" id="dr-form"><h3>Name and notes</h3>
      <label class="field">Your name for it<input id="f-alias" value="${esc(d.alias || "")}" placeholder="${esc(d.hostname || "e.g. Living room TV")}" maxlength="40"></label>
      <label class="field">Type<select id="f-kind">${Object.entries(KIND_LABEL).map(([k, v]) => `<option value="${k}" ${k === d.kind ? "selected" : ""}>${v}</option>`).join("")}</select></label>
      <label class="field">Notes<textarea id="f-notes" placeholder="Whose is it?">${esc(d.notes || "")}</textarea></label>
      <label class="row small" style="margin-bottom:10px;color:var(--ink-2)"><input type="checkbox" id="f-trusted" ${d.trusted ? "checked" : ""}> I know this device</label>
      <div class="row"><button class="btn" data-act="save">Save</button><span class="muted small" id="f-dirty" hidden>Unsaved changes</span>${!d.online ? '<button class="btn btn-ghost" data-act="forget">Forget this device</button>' : ""}</div></div>
    <div id="dr-bottom">${bottom}</div>`;
}
// mark unsaved edits; Enter in the name field saves
$("#drawer").addEventListener("input", (e) => { if (e.target.closest("#dr-form")) $("#f-dirty").hidden = false; });
$("#drawer").addEventListener("change", (e) => { if (e.target.closest("#dr-form")) $("#f-dirty").hidden = false; });
$("#drawer").addEventListener("keydown", (e) => { if (e.key === "Enter" && e.target.id === "f-alias") { e.preventDefault(); $("#drawer [data-act='save']").click(); } });
$("#drawer").addEventListener("click", async (e) => {
  const b = e.target.closest("[data-act]");
  if (!b) return;
  const mac = S.selected;
  const act = b.dataset.act;
  try {
    if (act === "close") { S.selected = null; S.confirmBlock = false; renderDevices(); return; }
    if (act === "ask-block") { S.confirmBlock = true; renderDrawer(); return; }
    if (act === "cancel") { S.confirmBlock = false; renderDrawer(); return; }
    if (act === "save") {
      await api("devices/" + mac, { method: "POST", body: { alias: $("#f-alias").value.trim() || null, notes: $("#f-notes").value, kind: $("#f-kind").value, trusted: $("#f-trusted").checked } });
      document.activeElement.blur(); $("#f-dirty").hidden = true; toast("Saved."); await loadDevices(); renderDrawer(true); renderDevices(); return;
    }
    if (act === "forget") { await api("devices/" + mac, { method: "DELETE" }); S.selected = null; toast("Forgotten."); await loadDevices(); renderDevices(); return; }
    if (act === "block" || act === "unblock") {
      b.disabled = true; b.textContent = act === "block" ? "Blocking on the router…" : "Unblocking…";
      await api(`devices/${mac}/${act}`, { method: "POST" });
      S.confirmBlock = false;
      toast(act === "block" ? "Blocked. The device can no longer reach the internet." : "Unblocked. Internet access is back.");
      await loadDevices(); renderDrawer(true); renderDevices();
    }
  } catch (err) { toast(err.message, true); renderDrawer(true); }
});

/* ---------------- usage ---------------- */
async function renderUsage() {
  const [t, u] = await Promise.all([api("traffic?range=" + S.usageRange), api("usage?days=30")]);
  const now = Date.now() / 1000, from = t.since;
  const sr = t.series;
  const times = new Set();
  Object.entries(sr).forEach(([k, pts]) => k !== "laptop" && pts.forEach((p) => times.add(p[0])));
  const idx = (k) => new Map((sr[k] || []).map((p) => [p[0], p]));
  const b5 = idx("5GHz"), b24 = idx("2.4GHz"), lap = idx("laptop");
  const ts = [...times].sort((a, b) => a - b);
  const di = S.splitDir === "down" ? 1 : 2;
  const net = (tt) => (b5.get(tt)?.[di] || 0) + (b24.get(tt)?.[di] || 0);
  const lapPts = ts.map((tt) => [tt, Math.min(lap.get(tt)?.[di] || 0, net(tt))]);
  const othPts = ts.map((tt) => [tt, Math.max(0, net(tt) - (lap.get(tt)?.[di] || 0))]);
  const head = $("#h-split").parentElement;
  if (!$("#split-dir")) head.insertAdjacentHTML("beforeend", `<div class="seg" id="split-dir" role="tablist" aria-label="Direction"><button role="tab" data-d="down" aria-selected="true">Download</button><button role="tab" data-d="up">Upload</button></div>`);
  lineChart($("#split-chart"), { from, to: now, stacked: true, yFmt: (v) => mbps(v), yUnit: "Mbps", empty: "Usage graphs fill in as the app records. Leave it running for a while.",
    series: [{ name: "This laptop", color: "var(--s-laptop)", area: true, opacity: .45, pts: lapPts, gap: t.bucket }, { name: "Everyone else", color: "var(--s-others)", area: true, opacity: .35, pts: othPts, gap: t.bucket }] });
  lineChart($("#band-chart"), { from, to: now, yFmt: (v) => mbps(v), yUnit: "Mbps",
    series: [{ name: "5 GHz", color: "var(--s-b5)", area: true, pts: (sr["5GHz"] || []).map((p) => [p[0], p[1] + p[2]]), gap: t.bucket },
             { name: "2.4 GHz", color: "var(--s-b24)", area: true, pts: (sr["2.4GHz"] || []).map((p) => [p[0], p[1] + p[2]]), gap: t.bucket }] });
  barChart($("#daily-chart"), u.days);
  const tot = (x) => x.network.down + x.network.up;
  const avg7 = tot(u.week) / 7;
  $("#usage-totals").innerHTML = [
    ["Today", tot(u.today), `${fmtBytes(u.today.network.down)} down · ${fmtBytes(u.today.network.up)} up`],
    ["Last 7 days", tot(u.week), `about ${fmtBytes(avg7)} a day`],
    ["Last 30 days", tot(u.month), `${fmtBytes(u.month.laptop.down + u.month.laptop.up)} of it on this laptop`],
    ["Everyone else today", u.today.others.down + u.today.others.up, "all Wi-Fi devices except this laptop"],
  ].map(([n, v, p]) => `<div class="total"><span class="dir">${n}</span><span class="big">${bytesParts(v)}</span><p>${p}</p></div>`).join("");
}
$("#usage-range").addEventListener("click", (e) => { const b = e.target.closest("button"); if (!b) return; S.usageRange = b.dataset.r; $$("#usage-range button").forEach((x) => x.setAttribute("aria-selected", x === b)); renderUsage(); });
$("#view-usage").addEventListener("click", (e) => { const b = e.target.closest("#split-dir button"); if (!b) return; S.splitDir = b.dataset.d; $$("#split-dir button").forEach((x) => x.setAttribute("aria-selected", x === b)); renderUsage(); });

/* ---------------- internet ---------------- */
// connection verdict over time (same rules as the sign line, kept per minute)
const GRADE_VIEW = {
  excellent: { label: "Excellent", cls: "g-excellent" },
  good: { label: "Good", cls: "g-good" },
  fair: { label: "Slow or line full", cls: "g-fair" },
  partial: { label: "Some websites down", cls: "g-partial" },
  poor: { label: "Unstable", cls: "g-poor" },
  offline: { label: "No internet", cls: "g-offline" },
  unknown: { label: "Not enough data", cls: "g-none" },
  none: { label: "Not recorded", cls: "g-none" },
};
const WHERE_SAY = { wifi: "Wi-Fi", line: "the line to WE", provider: "beyond WE", "provider-route": "WE's routing", busy: "heavy use" };
const hhmm = (t, withDay) => new Date(t * 1000).toLocaleString([], withDay ? { weekday: "short", hour: "2-digit", minute: "2-digit" } : { hour: "2-digit", minute: "2-digit" });
async function renderGradeHistory() {
  const h = await api("grades?range=" + S.qRange);
  const span = h.until - h.since, multiDay = span > 86400;
  const at = (t) => ((t - h.since) / span) * 100;
  $("#gh-strip").innerHTML = h.segments.filter((s) => s.grade !== "none").map((s) => {
    const v = GRADE_VIEW[s.grade] || GRADE_VIEW.unknown;
    const why = s.where && WHERE_SAY[s.where] ? ` (${WHERE_SAY[s.where]})` : "";
    return `<i class="${v.cls}" style="left:${Math.max(0, at(s.from)).toFixed(3)}%;width:${Math.max(0.15, at(s.to) - Math.max(at(s.from), 0)).toFixed(3)}%"
      title="${esc(`${hhmm(s.from, multiDay)}–${hhmm(s.to, multiDay)} · ${v.label}${why} · ${fmtDur(s.to - s.from)}`)}"></i>`;
  }).join("");
  $("#gh-axis").innerHTML = [0, 0.25, 0.5, 0.75, 1].map((f) => `<span style="left:${f * 100}%">${hhmm(h.since + f * span, multiDay)}</span>`).join("");
  const T = h.totals, rec = Object.entries(T).filter(([g]) => g !== "none").reduce((a, [, s]) => a + s, 0);
  const order = ["excellent", "good", "fair", "partial", "poor", "offline", "unknown"];
  $("#gh-totals").innerHTML = order.filter((g) => T[g]).map((g) => `
    <li><span class="gh-key ${GRADE_VIEW[g].cls}"></span><span class="gh-name">${GRADE_VIEW[g].label}</span>
      <span class="gh-bar"><i class="${GRADE_VIEW[g].cls}" style="width:${((T[g] / rec) * 100).toFixed(1)}%"></i></span>
      <span class="gh-dur">${fmtDur(T[g])}</span><span class="gh-pct">${Math.round((T[g] / rec) * 100)}%</span></li>`).join("")
    + (T.none ? `<li class="gh-off"><span class="gh-key g-none"></span><span class="gh-name">Not recorded</span><span class="gh-bar"></span>
      <span class="gh-dur">${fmtDur(T.none)}</span><span class="gh-pct"></span></li>` : "");
  const goodShare = rec ? Math.round((((T.excellent || 0) + (T.good || 0)) / rec) * 100) : 0;
  const bad = h.segments.filter((s) => s.grade === "poor" || s.grade === "offline");
  const worst = bad.sort((a, b) => (b.to - b.from) - (a.to - a.from))[0];
  const rangeName = { "1h": "hour", "6h": "6 hours", "24h": "24 hours", "7d": "7 days" }[S.qRange];
  $("#gh-say").textContent = !rec ? "Nothing recorded in this period yet."
    : `Recorded ${fmtDur(rec)} of the last ${rangeName}. The connection was good or excellent ${goodShare}% of that time.`
      + (worst ? ` Longest bad stretch: ${fmtDur(worst.to - worst.from)} ${GRADE_VIEW[worst.grade].label.toLowerCase()}, from ${hhmm(worst.from, multiDay)}.` : " No unstable or offline stretches.");
  $("#gh-strip").setAttribute("aria-label", $("#gh-say").textContent);
}

async function renderInternet() {
  renderGradeHistory().catch(console.error);
  const q = await api("quality?range=" + S.qRange);
  const now = Date.now() / 1000, span = { "1h": 3600, "6h": 21600, "24h": 86400, "7d": 604800 }[S.qRange];
  lineChart($("#lat-chart"), {
    from: now - span, to: now, yFmt: (v) => Math.round(v), yUnit: "ms", empty: "Response times appear here within a minute.",
    bars: { name: "Lost on your line", color: "var(--bad)", step: q.bucket, pts: q.points.map((p) => [p.t, p.loss]) },
    series: [{ name: "Websites", color: "var(--s-laptop)", pts: q.points.map((p) => [p.t, p.latency]), gap: q.bucket },
             { name: "Your line to WE", color: "var(--light)", pts: q.points.map((p) => [p.t, p.line]), gap: q.bucket },
             { name: "Your router", color: "var(--s-router)", dash: true, pts: q.points.map((p) => [p.t, p.router]), gap: q.bucket }],
  });
  const w = q.window || {};
  renderMetrics($("#q-window"), qualityMetrics(w));
  renderSites();
  renderRestart();
  // speed test
  const running = S.summary?.speedtest_running;
  const last = q.speedtests.find((t) => !t.error);
  const lastErr = q.speedtests[0]?.error;
  const sync = q.line.at(-1);
  $("#speed").innerHTML = `
    <div class="speed-res">
      <div><span class="dir">Download</span><span class="big">${last ? mbps(last.down_mbps) : "–"}<small>Mbps</small></span></div>
      <div><span class="dir">Upload</span><span class="big">${last ? mbps(last.up_mbps) : "–"}<small>Mbps</small></span></div>
    </div>
    <p class="small" style="margin:0;color:var(--ink-2)">${last ? `Last test ${ago(last.ts)} · ping ${last.ping_ms} ms · jitter ${last.jitter_ms} ms.` : "No test run yet."}
      ${sync && last ? ` Your line allows up to ${(sync.down / 1000).toFixed(1)} Mbps, so this is ${Math.round((last.down_mbps / (sync.down / 1000)) * 100)}% of the line.` : ""}</p>
    ${lastErr && !running ? `<p class="small v-bad" style="margin:0">The last test failed: Cloudflare's test servers didn't answer.${(S.summary?.connection?.sites || []).some((x) => x.site === "Cloudflare" && x.ok_pct < 50) ? " Cloudflare is one of the sites your connection can't reach right now, so the test can't run until that's fixed." : ""}</p>` : ""}
    <div>${running ? `<button class="btn" disabled>Testing… about 20 seconds</button><div class="meter"><i></i></div>` : `<button class="btn btn-light" id="run-test">Run speed test</button>`}
    <p class="muted small" style="margin:8px 0 0">Downloads and uploads test data from Cloudflare for about 15 seconds (roughly 20–40 MB). Other people's usage at the same moment lowers the result.</p></div>
    ${q.speedtests.length ? `<ul class="speed-hist"><li class="head"><span>When</span><span>Down</span><span>Up</span><span>Ping</span></li>${q.speedtests.map((t) => `<li><span>${new Date(t.ts * 1000).toLocaleString([], { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })}</span>${t.error ? '<span class="v-bad" style="grid-column:span 3">failed</span>' : `<span>${mbps(t.down_mbps)}</span><span>${mbps(t.up_mbps)}</span><span>${t.ping_ms}</span>`}</li>`).join("")}</ul>` : ""}`;
  // line (not available when the app doesn't log in to the router)
  $("#h-line").closest("section").hidden = S.summary?.router_kind === "basic";
  $("#h-restart").closest("section").hidden = S.summary?.router_kind === "basic";
  const L = S.summary?.line || {};
  const cl = S.summary?.connection || {};
  $("#line-say").textContent = (L.say || "Waiting for the router.") + lineDiagnosis(L, cl);
  renderLadder(L);
  const [sv, sc] = judge.snr(L.snr_down), [av, ac] = judge.att(L.att_down);
  const r1 = (v) => (v == null ? "–" : (Math.round(v * 10) / 10).toString());
  renderMetrics($("#line-metrics"), [
    metric({ key: "sync", name: "Line speed (down / up)", value: L.down_kbps ? `${(L.down_kbps / 1000).toFixed(1)} / ${(L.up_kbps / 1000).toFixed(1)}` : "–", unit: "Mbps", verdict: "Your ceiling", cls: "v-none" }),
    metric({ key: "attainable", name: "Line could carry", value: L.down_max ? `${(L.down_max / 1000).toFixed(1)} / ${(L.up_max / 1000).toFixed(1)}` : "–", unit: "Mbps", verdict: L.down_max && L.down_kbps ? `Using ${Math.round((L.down_kbps / L.down_max) * 100)}% of what the copper allows` : "", cls: "v-none" }),
    metric({ key: "snr", name: "Noise margin (down / up)", value: `${r1(L.snr_down)} / ${r1(L.snr_up)}`, unit: "dB", verdict: sv, cls: sc }),
    metric({ key: "attenuation", name: "Signal loss (down / up)", value: `${r1(L.att_down)} / ${r1(L.att_up)}`, unit: "dB", verdict: av, cls: ac }),
    metric({ key: "crc", name: "Damaged data (down / up)", value: `${L.crc_down ?? "–"} / ${L.crc_up ?? "–"}`, unit: "", verdict: (L.crc_down || 0) + (L.crc_up || 0) === 0 ? "None" : "Some, watch if it climbs", cls: (L.crc_down || 0) + (L.crc_up || 0) === 0 ? "v-ok" : "v-warn" }),
    metric({ key: "retrains", name: "Line re-connections", value: L.retrains ?? "–", unit: "", verdict: (L.retrains || 0) <= 2 ? "Normal" : "Unstable line", cls: (L.retrains || 0) <= 2 ? "v-ok" : "v-warn" }),
    metric({ key: "fec", name: "Self-corrected errors", value: L.fec ?? "–", unit: "", verdict: "", cls: "" }),
    metric({ key: "uptime", name: "Connected to provider for", value: L.wan_up ? fmtDur(L.wan_uptime) : "Disconnected", unit: "", verdict: L.wan_up ? "" : "The router has no internet link", cls: L.wan_up ? "" : "v-bad" }),
  ].join(""));
  $("#outages").innerHTML = q.outages.length ? q.outages.slice(0, 8).map((o) => `<li><time>${new Date(o.ts * 1000).toLocaleString([], { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })}</time><span>${esc(o.message)}</span></li>`).join("") + (q.outages.length > 8 ? `<li><a class="link" href="#activity">See all ${q.outages.length} in Activity</a></li>` : "")
    : `<li class="muted">No outages or website problems in this period${S.summary?.connection?.grade === "offline" ? " that have ended yet. One is happening now." : "."}</li>`;
}
$("#q-range").addEventListener("click", (e) => { const b = e.target.closest("button"); if (!b) return; S.qRange = b.dataset.r; $$("#q-range button").forEach((x) => x.setAttribute("aria-selected", x === b)); renderInternet(); });
$("#speed").addEventListener("click", async (e) => {
  if (!e.target.closest("#run-test")) return;
  await api("speedtest", { method: "POST" });
  if (S.summary) S.summary.speedtest_running = true;
  renderInternet();
});

async function renderSites() {
  const r = await api("sites?range=" + (S.qRange === "7d" ? "24h" : S.qRange));
  const names = Object.keys(r.sites);
  const el = $("#sites");
  if (!names.length) { el.innerHTML = `<p class="muted">The first website checks appear within 15 seconds.</p>`; return; }
  const now = Date.now() / 1000, n = Math.min(120, Math.round((now - r.since) / r.bucket));
  const rows = names.map((name) => {
    const pts = r.sites[name];
    const ok = pts.reduce((a, p) => a + p[1], 0) / pts.length;
    const cur = r.now[name];
    const cells = new Map(pts.map((p) => [p[0], p]));
    let strip = "";
    for (let i = n - 1; i >= 0; i--) {
      const b = Math.floor((now - i * r.bucket) / r.bucket) * r.bucket;
      const p = cells.get(b);
      const cls = !p ? "none" : p[1] >= 80 ? "ok" : p[1] >= 20 ? "mid" : "bad";
      strip += `<i class="${cls}" title="${p ? new Date(b * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) + ": " + p[1] + "% reachable" : "no data"}"></i>`;
    }
    return { name, ok, cur, strip };
  }).sort((a, b) => a.ok - b.ok);
  el.innerHTML = rows.map((x) => `<div class="site">
      <span class="site-name"><span class="led ${x.cur === null || x.cur === undefined ? "blocked" : "on"}"></span>${esc(x.name)}</span>
      <span class="site-strip">${x.strip}</span>
      <span class="site-pct ${x.ok < 20 ? "v-bad" : x.ok < 80 ? "v-warn" : ""}">${Math.round(x.ok)}%</span>
      <span class="site-ms">${x.cur === null || x.cur === undefined ? "no answer" : Math.round(x.cur) + " ms"}</span></div>`).join("");
}

function renderRestart() {
  const r = (S.summary && S.summary.reboot) || { state: "idle" };
  const el = $("#restart");
  const away = S.summary && S.summary.connection && S.summary.connection.grade === "away";
  const st = {
    sent: "Restart sent. The router is going down…",
    waiting: "Waiting for the router and internet to come back (usually 2–5 minutes)…",
    settling: `Back online after ${Math.round(r.online || 0)} s. Measuring for 5 minutes to see if it helped…`,
    failed: "The router restarted but the internet hasn't come back after 10 minutes. Check the router's lights.",
    done: `Done. ${r.result || ""}`,
  }[r.state];
  if (S.confirmRestart) {
    el.innerHTML = `<div class="confirm"><p><b>Restart the router now?</b> Everyone in the house loses Wi-Fi and internet for about 2–5 minutes, this app included. The app will watch it come back and compare before and after.</p>
      <div class="row"><button class="btn btn-solid-danger" data-act="restart">Restart router</button><button class="btn btn-ghost" data-act="cancel-restart">Cancel</button></div></div>`;
    return;
  }
  const busy = ["sent", "waiting", "settling"].includes(r.state);
  el.innerHTML = `${st ? `<p class="small ${r.state === "failed" ? "v-bad" : ""}" style="margin:0 0 10px;color:var(--ink-2)">${esc(st)}</p>` : ""}
    ${busy ? `<div class="meter"><i></i></div>` : `<button class="btn" data-act="ask-restart" ${away ? "disabled" : ""}>Restart router</button>`}
    <p class="muted small" style="margin:10px 0 0">A restart re-connects the phone line and gets a fresh session from WE. It helps when the router itself has got stuck. It can't fix damaged wiring or a problem inside WE's network. For a "hard" restart, unplug the router's power for 30 seconds instead. That also clears the line chip's memory, but the app can't do that for you.</p>`;
}
$("#restart").addEventListener("click", async (e) => {
  const b = e.target.closest("[data-act]");
  if (!b) return;
  if (b.dataset.act === "ask-restart") S.confirmRestart = true;
  if (b.dataset.act === "cancel-restart") S.confirmRestart = false;
  if (b.dataset.act === "restart") {
    S.confirmRestart = false;
    try { await api("router/restart", { method: "POST" }); toast("Restart sent. Back in a few minutes."); await loadSummary(); }
    catch (err) { toast(err.message, true); }
  }
  renderRestart();
});
$("#save-report").addEventListener("click", async () => {
  try { const r = await api("report/save", { method: "POST", body: { hours: 24 } }); toast("Report saved and opened: " + r.path.split(/[\\/]/).pop()); }
  catch (err) { toast(err.message, true); }
});

// what the signal numbers can and can't explain, from the line's own error count and speeds
function lineDiagnosis(L, cl) {
  let t = "";
  const loss = cl.line_loss || 0;
  if (loss > 5 && cl.where !== "busy") {
    t += cl.crc_added > 0
      ? ` But ${Math.round(loss)}% of messages to WE are getting lost, and the line's error count rose by ${cl.crc_added} in the same few minutes: data is being damaged on the copper itself (a joint, the house wiring or electrical noise).`
      : cl.crc_added === 0
        ? ` But ${Math.round(loss)}% of messages to WE are getting lost while the line's error count hasn't moved. Your wire is delivering data cleanly, so they're lost past the street cabinet, inside WE's network.`
        : ` But ${Math.round(loss)}% of messages to WE are getting lost.`;
  }
  if (L.down_kbps && L.down_max && L.down_kbps < 0.85 * L.down_max && (L.snr_down || 0) >= 8) {
    t += ` Speed: the line connects at ${(L.down_kbps / 1000).toFixed(1)} Mbps but could carry ${(L.down_max / 1000).toFixed(1)} Mbps with ${L.snr_down.toFixed(1)} dB of margin to spare, so WE's settings are holding it back, not the wire. Ask WE to reset your port to your plan's profile.`;
  }
  return t;
}

function renderLadder(L) {
  const el = $("#ladder");
  const plan = L.plan_mbps || 0, can = (L.down_max || 0) / 1000, sync = (L.down_kbps || 0) / 1000;
  if (!sync) { el.innerHTML = ""; return; }
  const real = sync * 0.88; // after DSL/PPPoE overhead
  const top = Math.max(plan, can, sync);
  const bar = (label, v, cls, note) => `<div class="ladder-row"><span class="ladder-label">${label}</span>
    <span class="ladder-bar"><i class="${cls}" style="transform:scaleX(${(v / top).toFixed(3)})"></i></span>
    <b>${v.toFixed(1)} Mbps</b><span class="ladder-note">${note}</span></div>`;
  let why = [];
  if (plan && can < plan) why.push(`<b>The line itself is the first limit.</b> At its best, your copper line can only carry ${can.toFixed(1)} Mbps, less than the ${plan.toFixed(0)} Mbps you pay for. Its signal loss (${(L.att_down ?? 0).toFixed(1)} dB) says the cable to the street cabinet is short, and a short healthy line normally carries well over 50 Mbps. So something on the line is holding it back, like the damaged joints WE mentioned.`);
  if (sync < can * 0.9) why.push(`<b>WE's settings are the second limit.</b> Your router connected at ${sync.toFixed(1)} Mbps, below the ${can.toFixed(1)} Mbps the line could carry. That cap is set on WE's side (a "speed profile"). Providers often lower it automatically when a line keeps making errors, and it doesn't always go back up on its own. After the repair, ask the technician to reset your line profile to your ${plan ? plan.toFixed(0) + " Mbps " : ""}plan.`);
  if (!why.length && plan && sync >= plan * 0.95) why.push("Your line is connected at your full plan speed.");
  el.innerHTML = `<h3>${plan ? `Why you get ${Math.round(real)} instead of ${plan.toFixed(0)} Mbps` : "How fast your line can go"}</h3>
    ${plan ? bar("You pay for", plan, "l-plan", "your WE plan (change in Settings)") : ""}
    ${bar("Line could carry", can, "l-can", "the copper's best right now")}
    ${bar("Connected at", sync, "l-sync", "the real ceiling for every device")}
    ${bar("You actually get", real, "l-real", "after connection overhead, shared by everyone at home")}
    ${why.map((w) => `<p class="ladder-why">${w}</p>`).join("")}`;
}

/* ---------------- activity ---------------- */
const KIND_GROUP = { found: "devices", new_device: "devices", joined: "devices", left: "devices", internet: "internet", site: "internet", router: "internet", network: "internet", blocked: "blocks", unblocked: "blocks", app: "app" };
const KIND_LED = { new_device: "lit", found: "", joined: "on", left: "", internet: "blocked", site: "blocked", router: "lit", network: "", blocked: "blocked", unblocked: "on", app: "" };
const GROUPABLE = { internet: "internet", site: "site", joined: "presence", left: "presence" };
function groupRuns(es) {
  // es: newest first within one day. Merge neighbours of the same group into one row.
  const out = [];
  for (const e of es) {
    const g = GROUPABLE[e.kind];
    const last = out[out.length - 1];
    if (g && last && last.group === g) last.items.push(e);
    else out.push({ group: g, items: [e] });
  }
  return out;
}
function groupTitle(g) {
  const n = g.items.length, first = g.items[n - 1], last = g.items[0];
  const span = n > 1 ? ` · ${clock(first.ts)}–${clock(last.ts)}` : "";
  if (g.group === "internet") return `Internet dropped ${n} time${n > 1 ? "s" : ""}${span}`;
  if (g.group === "site") {
    const names = [...new Set(g.items.map((e) => e.message.split(" ")[0]))];
    return `${n} website change${n > 1 ? "s" : ""} (${names.slice(0, 5).join(", ")}${names.length > 5 ? "…" : ""})${span}`;
  }
  return `${n} devices came and went${span}`;
}
let actData = null;
async function renderActivity(more = false) {
  if (!more || !actData) actData = await api("events?limit=2000");
  const list = actData.events.filter((e) => S.actKind === "all" || KIND_GROUP[e.kind] === S.actKind);
  const days = new Map();
  list.forEach((e) => { const k = dayLabel(e.ts); if (!days.has(k)) days.set(k, []); days.get(k).push(e); });
  const shown = [...days].slice(0, S.actDays || 3);
  const note = actData.hidden_legacy && S.actKind !== "devices" && S.actKind !== "blocks"
    ? `<p class="muted small log-note">${actData.hidden_legacy} older "internet unreachable" alerts from before ${clock(actData.v2_since)} today are hidden. The first version's check pinged Google and Cloudflare, which WE couldn't reach, so most of them were false alarms.</p>` : "";
  const row = (e) => `<li><time>${clock(e.ts)}</time><span class="led ${KIND_LED[e.kind] || ""}"></span><span>${esc(e.message)}${e.kind === "new_device" ? '<span class="chip chip-light">New</span>' : ""}</span></li>`;
  $("#log").innerHTML = note + (shown.length ? shown.map(([day, es]) => {
    const runs = groupRuns(es);
    return `<section class="log-day"><h2>${day} <span class="muted small">${es.length} event${es.length > 1 ? "s" : ""}</span></h2><ul>${runs.map((g) =>
      g.items.length < 3 || !g.group ? g.items.map(row).join("")
        : `<li class="log-group"><details><summary><time>${clock(g.items[0].ts)}</time><span class="led ${KIND_LED[g.items[0].kind] || ""}"></span><span>${esc(groupTitle(g))}</span><span class="muted small">Show</span></summary><ul>${g.items.map(row).join("")}</ul></details></li>`
    ).join("")}</ul></section>`;
  }).join("") : `<p class="empty">Nothing here yet.</p>`) +
    (days.size > shown.length ? `<button class="btn" id="act-more" type="button">Show older days (${days.size - shown.length} more)</button>` : "");
}
$("#log").addEventListener("click", (e) => { if (e.target.closest("#act-more")) { S.actDays = (S.actDays || 3) + 7; renderActivity(true); } });
$("#act-filter").addEventListener("click", (e) => { const b = e.target.closest("button"); if (!b) return; S.actKind = b.dataset.k; $$("#act-filter button").forEach((x) => x.setAttribute("aria-selected", x === b)); renderActivity(); });

/* ---------------- settings ---------------- */
const READ_STATE = { ok: "good", warn: "worth a look", bad: "problem", info: "for reference", unknown: "can't judge" };
async function renderReadings() {
  const groups = await api("readings");
  $("#readings").innerHTML = groups.map((g, i) => `
    <section class="panel" aria-labelledby="h-rd-${i}">
      <div class="panel-head"><h2 id="h-rd-${i}">${esc(g.title)}</h2>
        <span class="muted small">${esc(g.source)}${g.ts ? ` · read ${new Date(g.ts * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" })}` : ""}</span></div>
      ${g.rows.length ? `<div class="table-wrap"><table class="table table-readings">
        <thead><tr><th scope="col">Reading</th><th scope="col">Value</th><th scope="col">What it means</th><th scope="col">Source field</th></tr></thead>
        <tbody>${g.rows.map((r) => `<tr>
          <th scope="row">${esc(r.name)}</th>
          <td class="rd-val${r.cls ? ` v-${r.cls}` : ""}">${esc(r.value)}${r.cls ? ` <span class="rd-state">${READ_STATE[r.cls]}</span>` : ""}</td>
          <td class="rd-means">${esc(r.means)}</td>
          <td class="mono rd-key">${esc(r.key)}</td></tr>`).join("")}</tbody></table></div>`
        : `<p class="muted small" style="margin:0">${esc(g.note || "No data yet.")}</p>`}
    </section>`).join("");
}

/* router login: built once per visit so typing is never wiped by the refresh */
async function renderRouterSetup() {
  const c = await api("router/config");
  const form = $("#router-setup");
  const opt = (v, n) => `<option value="${v}" ${c.type === v ? "selected" : ""}>${esc(n)}</option>`;
  form.innerHTML = `
    <div><h2>Router</h2>
      <p>The app reads your router to see devices, Wi-Fi traffic and the phone line. Full support: ZTE ZXHN H188A, the router WE gives most
      customers. Any other router works in basic mode (devices, internet quality, websites and speed tests; no line readings, blocking or restart).
      The login is saved only on this computer and is only ever sent to the router itself.</p></div>
    <div class="rs-grid">
      <label class="field">Router address<input id="rs-url" value="${esc(c.url)}" placeholder="192.168.1.1" spellcheck="false" required></label>
      <label class="field">Router type<select id="rs-type">${opt("auto", "Auto-detect")}${Object.entries(c.kinds).map(([k, n]) => opt(k, n)).join("")}</select></label>
      <label class="field">Username<input id="rs-user" value="${esc(c.user)}" placeholder="admin" spellcheck="false"></label>
      <label class="field">Password<input id="rs-pw" type="password" placeholder="${c.has_password ? "Saved. Leave empty to keep it" : "On the sticker under the router"}"></label>
    </div>
    <div class="rs-actions">
      <button type="button" class="btn" id="rs-test">Test connection</button>
      <button type="submit" class="btn btn-light" id="rs-save">Save and connect</button>
      <p class="rs-result" id="rs-result" role="status" aria-live="polite">${c.configured ? "" : "Enter your router's login to start."}</p>
    </div>`;
}
function routerBody() {
  return { url: $("#rs-url").value.trim(), type: $("#rs-type").value, user: $("#rs-user").value.trim(), password: $("#rs-pw").value };
}
async function routerSend(path) {
  const out = $("#rs-result");
  $$("#router-setup button").forEach((b) => (b.disabled = true));
  out.className = "rs-result";
  out.textContent = path === "router/test" ? "Checking the router…" : "Saving and connecting…";
  try {
    const r = await api(path, { method: "POST", body: routerBody() });
    if (!r.ok) throw new Error(r.error);
    out.classList.add("v-ok");
    out.textContent = `${r.model || r.kind_name}${r.kind === "basic" ? "." : " found."} ${r.note || ""}${path === "router/config" ? " Saved." : ""}`;
    if (path === "router/config") { $("#rs-pw").value = ""; tick(); }
  } catch (e) {
    out.classList.add("v-bad");
    out.textContent = e.message;
  } finally { $$("#router-setup button").forEach((b) => (b.disabled = false)); }
}
$("#router-setup").addEventListener("click", (e) => { if (e.target.id === "rs-test") routerSend("router/test"); });
$("#router-setup").addEventListener("submit", (e) => { e.preventDefault(); routerSend("router/config"); });

function updateCard(u) {
  const when = u.checked ? `Checked ${ago(u.checked)}.` : "Not checked yet.";
  let say, action = "";
  if (u.status === "downloading" || u.status === "installing") say = "Downloading and installing the update…";
  else if (u.status === "restarting") say = "Update installed. The app is restarting…";
  else if (u.available && u.can_install) {
    say = `Version ${esc(u.latest)} is ready. Installing takes about a minute; the app closes and opens again, and your history and settings stay.`;
    action = `<button class="btn btn-light" id="upd-install">Install update ${esc(u.latest)}</button>`;
  } else if (u.available) say = `Version ${esc(u.latest)} is out. This copy runs from source code, so update it with <span class="mono">git pull</span>.`;
  else if (u.error) say = esc(u.error);
  else say = u.latest ? "You have the latest version." : "No releases published yet.";
  return `<div class="set set-wide" id="upd"><div><h2>Updates</h2><p>Version ${esc(u.version)}. ${say} ${when}
      <a href="${esc(u.url || "#")}" target="_blank" rel="noopener">What's new</a></p></div>
    <div class="rs-actions">${action}<button class="btn" id="upd-check">Check now</button>
      <label class="upd-auto"><input type="checkbox" id="s-updcheck" ${u.enabled ? "checked" : ""}> Check automatically</label></div></div>`;
}

async function renderSettings() {
  const s = await api("settings");
  const upd = await api("update").catch(() => null);
  const sw = (id, on) => `<label class="switch"><input type="checkbox" id="${id}" ${on ? "checked" : ""}><span></span></label>`;
  const basic = s.router.router === "basic";
  const routerOk = s.router.router === "ok" || basic;
  $("#settings").innerHTML = `
    <div class="set"><div><h2>Record in the background</h2><p>Checks the router every 5 seconds and the internet every 10 seconds. Pause it whenever you like; nothing is collected while paused.</p></div>${sw("s-rec", !s.paused)}</div>
    <div class="set"><div><h2>Start when I log in</h2><p>Opens quietly in the tray when Windows starts, so the history has no gaps.</p></div>${sw("s-auto", s.autostart)}</div>
    <div class="set"><div><h2>Tell me when a new device joins</h2><p>A Windows notification the first time an unfamiliar device connects to your Wi-Fi.</p></div>${sw("s-notify", s.notify_new_devices)}</div>
    <div class="set"><div><h2>Your internet plan</h2><p>The download speed you pay WE for. Used to show how much of it you actually get.</p></div>
      <label class="plan"><input id="s-plan" type="number" min="0" max="1000" step="1" value="${s.plan_mbps || ""}" aria-label="Plan speed in Mbps"> Mbps</label></div>
    <div class="set"><div><h2>Automatic speed test</h2><p>Each test uses roughly 20–40 MB of data. Off by default.</p></div>
      <select id="s-speed" aria-label="Automatic speed test">${[[0, "Off"], [1, "Every hour"], [3, "Every 3 hours"], [6, "Every 6 hours"], [12, "Twice a day"], [24, "Once a day"]].map(([v, n]) => `<option value="${v}" ${+s.speedtest_every_h === v ? "selected" : ""}>${n}</option>`).join("")}</select></div>
    <div class="set set-wide"><div><h2>Router connection</h2><p>${basic ? "Basic mode: the app doesn't log in to this router." : routerOk ? "Connected and reading data." : esc(s.router.router_error || "Not connected yet.")}</p></div>
      <dl class="facts"><div><dt>Address</dt><dd>${esc(s.router.url.replace(/^https?:\/\//, ""))}</dd></div><div><dt>Status</dt><dd class="${routerOk ? "v-ok" : "v-bad"}">${basic ? "Basic mode" : routerOk ? "Connected" : "Problem"}</dd></div><div><dt>Last read</dt><dd>${s.router.last_poll ? ago(s.router.last_poll) : "–"}</dd></div><div><dt>This laptop</dt><dd class="mono" style="font-size:13px">${esc(s.this_mac.toUpperCase())}</dd></div></dl></div>
    ${upd ? updateCard(upd) : ""}
    <div class="set set-wide"><div><h2>What the monitor itself uses</h2><p>So you never have to wonder whether the monitor is what's slowing things down.</p></div>
      <dl class="facts"><div><dt>Memory</dt><dd>${s.app_ram_mb} MB</dd></div><div><dt>Processor</dt><dd>${s.app_cpu.toFixed(1)}%</dd></div><div><dt>History on disk</dt><dd>${s.db_mb} MB</dd></div><div><dt>Detailed history kept</dt><dd>7 days</dd></div></dl></div>
    <div class="set set-wide"><div><h2>About per-device speed</h2><p>Your router (ZTE H188A) only counts traffic per Wi-Fi band, so the app can show exact speed for this laptop and for the network as a whole, plus which devices are active right now, but not the exact speed of each other device. Per-device speed is possible later with a USB-to-Ethernet adapter plugged into the router's LAN port and the router's mirroring feature switched on.</p></div></div>`;
}
$("#settings").addEventListener("change", async (e) => {
  const id = e.target.id;
  const body = id === "s-updcheck" ? { update_check: e.target.checked } : id === "s-rec" ? { paused: !e.target.checked } : id === "s-auto" ? { autostart: e.target.checked } : id === "s-notify" ? { notify_new_devices: e.target.checked } : id === "s-speed" ? { speedtest_every_h: +e.target.value } : id === "s-plan" ? { plan_mbps: +e.target.value } : null;
  if (!body) return;
  try { await api("settings", { method: "POST", body }); toast("Saved."); tick(); } catch (err) { toast(err.message, true); }
});

$("#settings").addEventListener("click", async (e) => {
  if (e.target.id !== "upd-check" && e.target.id !== "upd-install") return;
  e.target.disabled = true;
  try {
    if (e.target.id === "upd-check") await api("update/check", { method: "POST", body: {} });
    else { toast("Downloading the update…"); await api("update/install", { method: "POST", body: {} }); }
  } catch (err) { toast(err.message, true); }
  renderSettings();
});

/* ---------------- loop ---------------- */
async function refreshView() {
  try {
    if (S.view === "overview") renderOverview();
    if (S.view === "devices") renderDevices();
    if (S.view === "usage") await renderUsage();
    if (S.view === "internet") await renderInternet();
    if (S.view === "readings") await renderReadings();
    if (S.view === "activity" && !$("#log details[open]")) await renderActivity();
    if (S.view === "settings" && !$("#settings").contains(document.activeElement)) await renderSettings();
  } catch (e) { console.error(e); }
}
let ticks = 0;
async function tick() {
  try {
    await Promise.all([loadSummary(), loadDevices()]);
    // heavier views refresh less often
    const heavy = ["usage", "internet", "readings", "activity", "settings"].includes(S.view);
    if (!heavy || ticks % 5 === 0) await refreshView();
  } catch (e) {
    $("#sign").dataset.grade = "offline";
    $("#sign-title").textContent = "The monitor's background service isn't answering.";
    $("#sign-say").textContent = "Restart Wakeelz Wi-Fi Monitor from the Start menu or tray.";
  }
  ticks++;
}
let resizeT;
window.addEventListener("resize", () => { clearTimeout(resizeT); resizeT = setTimeout(refreshView, 150); });
go(location.hash.slice(1) || "overview");
// first run (no router login yet): open Settings
api("update").then((u) => { if (u.available) toast(`Wakeelz Wi-Fi Monitor ${u.latest} is available. See Settings → Updates.`); }).catch(() => {});
api("router/config").then((c) => { if (!c.configured) { location.hash = "settings"; toast("Set up your router to start."); } }).catch(() => {});
loadLiveHistory().catch(() => {}).finally(tick);
setInterval(tick, 3000);
