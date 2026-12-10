/* Core active flow-based constraints: single-MTU map and period statistics.
   Data is built by scripts/build.py into docs/data/. */
(() => {
  "use strict";
  const CORE = ["AT", "BE", "CZ", "DE", "FR", "HR", "HU", "NL", "PL", "RO", "SI", "SK"]; // order of prices in month files
  const NAMES = { AT: "Austria", BE: "Belgium", CZ: "Czechia", DE_LU: "Germany–Luxembourg", FR: "France", HR: "Croatia",
    HU: "Hungary", NL: "Netherlands", PL: "Poland", RO: "Romania", SI: "Slovenia", SK: "Slovakia", CH: "Switzerland" };
  const zoneOfPrice = (z) => (z === "DE" ? "DE_LU" : z);
  const short = (z) => String(z || "").replace("_", "-");
  const MID = "#efefef";
  const CHEAP = [MID, "#cce3fd", "#84b9f3", "#338ced", "#1b64be", "#0e3d7e"];
  const DEAR = [MID, "#fbd3d3", "#f4a3a3", "#ec6b6b", "#d63a3b", "#9e2223"];
  const HEAT = ["#f9d38c", "#f4a44f", "#e46e2b", "#c23b1f", "#8a1c10"];
  const dark = matchMedia && matchMedia("(prefers-color-scheme: dark)").matches;
  const css = (v) => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
  const $ = (s) => document.querySelector(s);
  const TZ = "Europe/Brussels";

  const state = { mode: "mtu", mtu: null, period: "all", zone: "", group: "el", rank: "h", sel: null };
  let META, ELS, CNECS, DAILY, GEO, CONTEXT, map, zoneLayer, drawLayer, labelLayer, chart;
  const zoneShapes = {}, labelPts = {}, months = {};

  // ---------- formatting ----------
  const fmt = (v, d = 0) => (v == null || isNaN(v) ? "–" : Number(v).toLocaleString("en-GB", { minimumFractionDigits: d, maximumFractionDigits: d }));
  const eur = (v, d = 1) => (v == null || isNaN(v) ? "–" : `${v < 0 ? "−" : ""}€${fmt(Math.abs(v), d)}`);
  const signedEur = (v) => (v == null || isNaN(v) ? "–" : `${v > 0 ? "+" : v < 0 ? "−" : ""}€${fmt(Math.abs(v), 1)}`);
  const pct = (x) => `${fmt(x * 100, x < 0.1 ? 1 : 0)}%`;
  const localDay = (iso) => new Date(iso).toLocaleDateString("sv-SE", { timeZone: TZ });
  const localTime = (iso) => new Date(iso).toLocaleTimeString("en-GB", { timeZone: TZ, hour: "2-digit", minute: "2-digit" });
  const localFull = (iso) => new Date(iso).toLocaleString("en-GB", { timeZone: TZ, day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });
  const fmtDate = (d) => new Date(d + "T12:00:00").toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });
  const fmtMonth = (ym) => new Date(ym + "-15T12:00:00").toLocaleDateString("en-GB", { month: "long", year: "numeric" });
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

  function hex(h) { const n = parseInt(h.slice(1), 16); return [n >> 16, (n >> 8) & 255, n & 255]; }
  function mix(a, b, t) { const A = hex(a), B = hex(b); return "#" + A.map((x, i) => Math.round(x + (B[i] - x) * t).toString(16).padStart(2, "0")).join(""); }
  function ramp(arr, t) { t = Math.max(0, Math.min(1, t)); const x = t * (arr.length - 1), i = Math.min(arr.length - 2, Math.floor(x)); return mix(arr[i], arr[i + 1], x - i); }
  const priceColor = (v, max) => ramp(v >= 0 ? DEAR : CHEAP, Math.abs(v) / max);
  const spT = (sp) => Math.log10(1 + Math.max(0, sp)) / Math.log10(1 + 500);
  const spColor = (sp) => ramp(HEAT, spT(sp));
  function niceMax(v) { if (v <= 0) return 1; const p = 10 ** Math.floor(Math.log10(v)); for (const m of [1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10]) if (m * p >= v) return m * p; return 10 * p; }

  // ---------- data ----------
  const get = (u) => fetch(u, { cache: "no-cache" }).then((r) => { if (!r.ok) throw new Error(`${u}: ${r.status}`); return r.json(); });
  function loadMonth(m) { if (!months[m]) months[m] = get(`data/mtu/${m}.json`).catch(() => null); return months[m]; }
  const cnecEl = (c) => CNECS[c][0];
  const elLabel = (e) => `${e.tso} · ${e.name}`;

  // ---------- URL state ----------
  function readHash() {
    const h = new URLSearchParams(location.hash.slice(1));
    if (h.get("m") === "stats") state.mode = "stats";
    for (const k of ["mtu", "period", "zone", "group", "rank"]) if (h.get(k)) state[k] = h.get(k);
    if (h.get("sel")) state.sel = h.get("sel");
  }
  function writeHash() {
    const h = new URLSearchParams();
    h.set("m", state.mode);
    if (state.mode === "mtu" && state.mtu) h.set("mtu", state.mtu);
    if (state.mode === "stats") {
      h.set("period", state.period);
      if (state.zone) h.set("zone", state.zone);
      if (state.group !== "el") h.set("group", state.group);
      if (state.rank !== "h") h.set("rank", state.rank);
      if (state.sel) h.set("sel", state.sel);
    }
    history.replaceState(null, "", "#" + h.toString());
  }

  // ---------- map ----------
  function buildMap() {
    map = L.map("map", { zoomSnap: 0.25, minZoom: 4, maxZoom: 11, maxBounds: [[30, -20], [66, 45]] });
    map.attributionControl.addAttribution("Borders: Natural Earth · Substations: © OpenStreetMap contributors");
    if (CONTEXT) L.geoJSON(CONTEXT, { interactive: false, style: { weight: 0.8, color: css("--surface"), fillColor: css("--land"), fillOpacity: 1 } }).addTo(map);
    zoneLayer = L.geoJSON(GEO, {
      style: () => ({ weight: 1, color: dark ? "#191919" : "#ffffff", fillOpacity: 0.75, fillColor: MID }),
      onEachFeature: (f, layer) => { zoneShapes[f.properties.zone] = layer; labelPts[f.properties.zone] = f.properties.label; },
    }).addTo(map);
    map.fitBounds(zoneLayer.getBounds(), { padding: [10, 10] });
    map.createPane("cnecs"); map.getPane("cnecs").style.zIndex = 450;
    map.createPane("zlabels"); map.getPane("zlabels").style.zIndex = 440;
    labelLayer = L.layerGroup().addTo(map);
    drawLayer = L.layerGroup().addTo(map);
  }

  function resetZones(colorFn, labelFn, lightFn) {
    labelLayer.clearLayers();
    for (const [z, layer] of Object.entries(zoneShapes)) {
      layer.setStyle({ fillColor: colorFn ? colorFn(z) : MID, fillOpacity: colorFn ? 0.75 : 0.35 });
      layer.unbindTooltip();
      if (labelFn) {
        const t = labelFn(z);
        if (t) L.marker(labelPts[z], { pane: "zlabels", interactive: false, icon: L.divIcon({ className: "", iconSize: [0, 0],
          html: `<div class="zone-label${lightFn && lightFn(z) ? " light" : ""}">${short(z)}<br><span class="val">${t}</span></div>` }) }).addTo(labelLayer);
      }
    }
  }

  function drawElement(e, { color, weight, tooltip, onClick, highlight }) {
    const approx = e.loc !== "osm";
    const opts = { pane: "cnecs", color, weight, opacity: 0.95, lineCap: "round" };
    let layer;
    if (e.geo.length >= 2) {
      layer = L.polyline(e.geo, { ...opts, dashArray: approx ? "6 6" : null });
      if (highlight) L.polyline(e.geo, { pane: "cnecs", color: css("--text"), weight: weight + 5, opacity: 0.35 }).addTo(drawLayer);
    } else {
      const r = Math.max(5, weight * 1.2);
      layer = L.circleMarker(e.geo[0], { ...opts, radius: r, weight: approx ? 2 : 1.5, fillColor: color, fillOpacity: approx ? 0.25 : 0.85,
        color: approx ? color : css("--surface"), dashArray: approx ? "3 3" : null });
      if (highlight) L.circleMarker(e.geo[0], { pane: "cnecs", radius: r + 5, color: css("--text"), weight: 2, fill: false }).addTo(drawLayer);
    }
    if (tooltip) layer.bindTooltip(tooltip, { sticky: true });
    if (onClick) layer.on("click", onClick);
    layer.addTo(drawLayer);
    return layer;
  }

  function legend(html) { $("#legend").innerHTML = html; $("#legend").hidden = !html; }
  function spLegend(title) {
    return `<div>${title}</div><div class="bar" style="background:linear-gradient(90deg,${HEAT.join(",")})"></div>
      <div class="ticks"><span>€0</span><span>€20</span><span>€100</span><span>€500+</span></div>`;
  }

  // ---------- single MTU ----------
  let mtuList = [];   // MTUs of the loaded month
  async function showMtu(iso) {
    if (!iso) iso = META.lastMtu;
    const m = localDay(iso).slice(0, 7);
    const data = await loadMonth(m);
    if (!data) { $("#mtu-title").textContent = "No data for this month"; return; }
    let i = data.t.indexOf(iso);
    if (i < 0) { // nearest MTU in the month
      const tt = Date.parse(iso); i = 0;
      data.t.forEach((t, k) => { if (Math.abs(Date.parse(t) - tt) < Math.abs(Date.parse(data.t[i]) - tt)) i = k; });
    }
    state.mtu = data.t[i];
    mtuList = data.t;
    // controls
    const day = localDay(state.mtu);
    $("#mtu-day").value = day;
    const sameDay = data.t.map((t, k) => [t, k]).filter(([t]) => localDay(t) === day);
    $("#mtu-time").innerHTML = sameDay.map(([t]) => `<option value="${t}">${localTime(t)}</option>`).join("");
    $("#mtu-time").value = state.mtu;
    renderMtu(data, i);
    writeHash();
  }
  async function stepMtu(dir) {
    const i = mtuList.indexOf(state.mtu);
    if (i + dir >= 0 && i + dir < mtuList.length) return showMtu(mtuList[i + dir]);
    const ms = META.months, mi = ms.indexOf(localDay(state.mtu).slice(0, 7)) + dir;
    if (mi < 0 || mi >= ms.length) return;
    const d = await loadMonth(ms[mi]);
    if (d && d.t.length) showMtu(dir > 0 ? d.t[0] : d.t[d.t.length - 1]);
  }

  function renderMtu(data, i) {
    const p = data.p[i], rows = data.a[i], pa = data.pa ? data.pa[i] : null;
    const absVals = pa ? pa.filter((v) => v != null) : [];
    const coreAvg = absVals.length ? absVals.reduce((s, v) => s + v, 0) / absVals.length : null;
    const pmax = niceMax(Math.max(5, ...p.filter((v) => v != null).map(Math.abs)));
    resetZones((z) => { const k = CORE.indexOf(z === "DE_LU" ? "DE" : z); return k >= 0 && p[k] != null ? priceColor(p[k], pmax) : "#cccccc"; },
      (z) => {
        const k = CORE.indexOf(z === "DE_LU" ? "DE" : z);
        if (k < 0 || p[k] == null) return "";
        return pa && pa[k] != null ? `${eur(pa[k])}<br><span class="rel">${signedEur(p[k])}</span>` : signedEur(p[k]);
      },
      (z) => { const k = CORE.indexOf(z === "DE_LU" ? "DE" : z); return k >= 0 && p[k] != null && Math.abs(p[k]) / pmax > 0.6; });
    drawLayer.clearLayers();
    // one drawing per element (several contingencies of the same element can be active together)
    const byEl = new Map();
    for (const r of rows) { const el = cnecEl(r[0]); if (!byEl.has(el) || byEl.get(el)[1] < r[1]) byEl.set(el, r); }
    const drawn = [...byEl.entries()].sort((a, b) => a[1][1] - b[1][1]);
    for (const [el, r] of drawn) {
      const e = ELS[el], sp = r[1];
      drawElement(e, { color: spColor(sp), weight: 3 + 7 * spT(sp),
        tooltip: `<b>${esc(elLabel(e))}</b><br>Shadow price ${eur(sp, 2)}/MW<br>${esc(CNECS[r[0]][1])}` });
    }
    $("#mtu-title").textContent = `Active constraints · ${localFull(state.mtu)}`;
    const hub = (k) => (k == null ? "" : short(META.hubCodes[k]));
    const sumSp = rows.reduce((s, r) => s + r[1], 0);
    $("#mtu-stats").innerHTML = `
      <div class="stat"><div class="k">Core average price</div><div class="v">${coreAvg != null ? eur(coreAvg) : "–"}</div><div class="k">mean of 12 zones</div></div>
      <div class="stat"><div class="k">Active CNECs</div><div class="v">${rows.length}</div></div>
      <div class="stat"><div class="k">Core price spread (max − min)</div><div class="v">${eur(data.cs[i])}</div></div>
      <div class="stat"><div class="k">Sum of shadow prices</div><div class="v">${eur(sumSp, 0)}</div></div>`;
    $("#mtu-table").innerHTML = `<thead><tr><th>CNEC</th><th>Shadow price</th><th>RAM / Fmax</th><th>Zone pair · spread</th></tr></thead><tbody>` +
      rows.map((r) => {
        const c = CNECS[r[0]], e = ELS[c[0]];
        return `<tr data-el="${c[0]}"><td class="name">${esc(e.tso)} · ${esc(e.name)} ${e.loc !== "osm" ? `<span class="pill approx">${e.loc === "virtual" ? "virtual" : "approx."}</span>` : ""}
          <span class="sub2">${esc(c[1])} · ${esc(c[2])}${r[4] != null ? ` · max z2z PTDF ${fmt(r[4] * 100, 1)}%` : ""}</span></td>
          <td>${eur(r[1], 2)}</td><td>${fmt(r[2])} / ${fmt(r[3])}</td>
          <td>${hub(r[5])} → ${hub(r[6])}<span class="sub2">${r[7] != null ? signedEur(r[7]) : "–"}</span></td></tr>`;
      }).join("") + "</tbody>";
    $("#mtu-table").querySelectorAll("tbody tr").forEach((tr) => tr.addEventListener("click", () => {
      const e = ELS[+tr.dataset.el]; const b = L.latLngBounds(e.geo); map.fitBounds(b.pad(1.5), { maxZoom: 8 });
    }));
    legend(`<div>Zone colour: price vs Core average (€/MWh)</div>
      <div class="hint">Labels: day-ahead price, and difference to the Core average</div>
      <div class="bar" style="background:linear-gradient(90deg,${[...CHEAP].reverse().concat(DEAR.slice(1)).join(",")})"></div>
      <div class="ticks"><span>−€${fmt(pmax)}</span><span>0</span><span>+€${fmt(pmax)}</span></div>
      <div style="margin-top:8px"></div>${spLegend("Shadow price (€/MW)")}`);
  }

  // ---------- periods ----------
  function resolvePeriod(p) {
    const days = DAILY.days, n = days.length;
    let i0 = 0, i1 = n - 1, label = "All time";
    const first = (d) => days.findIndex((x) => x >= d);
    const last = (d) => { for (let i = n - 1; i >= 0; i--) if (days[i] <= d) return i; return -1; };
    if (p.startsWith("last")) { const k = +p.slice(4); i0 = Math.max(0, n - k); label = `Last ${k === 365 ? "12 months" : k + " days"}`; }
    else if (p.startsWith("y")) { const y = p.slice(1); i0 = first(`${y}-01-01`); i1 = last(`${y}-12-31`); label = y; }
    else if (p.startsWith("m")) { const m = p.slice(1); i0 = first(`${m}-01`); i1 = last(`${m}-31`); label = fmtMonth(m); }
    else if (p.startsWith("c")) { const [a, b] = p.slice(1).split("_"); i0 = first(a); i1 = last(b); label = "Custom"; }
    if (i0 < 0 || i1 < 0 || i1 < i0) { i0 = 0; i1 = n - 1; label = "All time"; }
    return { i0, i1, label, from: days[i0], to: days[i1], ndays: i1 - i0 + 1 };
  }
  function buildPeriodControls() {
    const ys = [...new Set(DAILY.days.map((d) => d.slice(0, 4)))];
    const ms = [...new Set(DAILY.days.map((d) => d.slice(0, 7)))].reverse();
    $("#year").insertAdjacentHTML("beforeend", ys.map((y) => `<option value="y${y}">${y}</option>`).join(""));
    $("#month").insertAdjacentHTML("beforeend", ms.map((m) => `<option value="m${m}">${fmtMonth(m)}</option>`).join(""));
    for (const id of ["#from", "#to"]) { $(id).min = DAILY.days[0]; $(id).max = DAILY.days[DAILY.days.length - 1]; }
    document.querySelectorAll("#quick .chip").forEach((b) => b.addEventListener("click", () => { state.period = b.dataset.p; state.sel = null; renderStats(); }));
    $("#year").addEventListener("change", (e) => { if (e.target.value) { state.period = e.target.value; state.sel = null; renderStats(); } });
    $("#month").addEventListener("change", (e) => { if (e.target.value) { state.period = e.target.value; state.sel = null; renderStats(); } });
    $("#apply").addEventListener("click", () => { const a = $("#from").value, b = $("#to").value; if (a && b) { state.period = `c${a < b ? a : b}_${a < b ? b : a}`; state.sel = null; renderStats(); } });
  }
  function syncPeriod(r) {
    const p = state.period;
    document.querySelectorAll("#quick .chip").forEach((b) => b.classList.toggle("on", b.dataset.p === p));
    $("#year").value = p.startsWith("y") ? p : ""; $("#month").value = p.startsWith("m") ? p : "";
    $("#from").value = r.from; $("#to").value = r.to; $("#apply").classList.toggle("on", p.startsWith("c"));
  }

  // ---------- statistics ----------
  function aggregate(r) {
    const byKey = new Map();
    let hoursTotal = 0;
    for (let d = r.i0; d <= r.i1; d++) {
      hoursTotal += DAILY.dayHours[d];
      for (const row of DAILY.rows[d]) {
        const [c, h, sp, mx, spr, sprn, cs] = row, el = cnecEl(c), e = ELS[el];
        if (state.zone && e.zone !== state.zone) continue;
        const key = state.group === "el" ? `e${el}` : `c${c}`;
        let a = byKey.get(key);
        if (!a) byKey.set(key, (a = { key, el, cnec: state.group === "el" ? null : c, h: 0, sp: 0, mx: 0, spr: 0, sprn: 0, cs: 0, days: 0 }));
        a.h += h; a.sp += sp; a.mx = Math.max(a.mx, mx); a.spr += spr; a.sprn += sprn; a.cs += cs; a.days++;
      }
    }
    const list = [...byKey.values()];
    const k = state.rank;
    list.sort((a, b) => (k === "h" ? b.h - a.h : k === "sp" ? b.sp - a.sp : b.mx - a.mx));
    return { list, hoursTotal };
  }

  function renderStats() {
    const r = resolvePeriod(state.period);
    syncPeriod(r);
    $("#range-label").textContent = `${r.label} · ${fmtDate(r.from)} – ${fmtDate(r.to)} · ${r.ndays.toLocaleString("en-GB")} delivery days`;
    const { list, hoursTotal } = aggregate(r);
    resetZones(state.zone ? (z) => (z === state.zone ? "#dcd6f7" : MID) : null, null);
    drawLayer.clearLayers();
    const top = list.slice(0, 80);
    const hmax = Math.max(1, ...top.map((a) => a.h));
    for (const a of [...top].reverse()) {
      const e = ELS[a.el], avg = a.sp / a.h;
      drawElement(e, { color: spColor(avg), weight: 2 + 10 * Math.sqrt(a.h / hmax), highlight: state.sel === a.key,
        tooltip: `<b>${esc(elLabel(e))}</b>${a.cnec != null ? `<br>${esc(CNECS[a.cnec][1])}` : ""}<br>Active ${fmt(a.h, 0)} h (${pct(a.h / hoursTotal)}) · avg ${eur(avg)}/MW`,
        onClick: () => { state.sel = a.key; renderStats(); } });
    }
    const totalH = list.reduce((s, a) => s + a.h, 0), totalSp = list.reduce((s, a) => s + a.sp, 0);
    $("#zone-stats").innerHTML = `
      <div class="stat"><div class="k">${state.group === "el" ? "Elements" : "CNECs"} active</div><div class="v">${fmt(list.length)}</div></div>
      <div class="stat"><div class="k">Active hours (sum)</div><div class="v">${fmt(totalH)}</div></div>
      <div class="stat"><div class="k">Avg shadow price</div><div class="v">${eur(totalH ? totalSp / totalH : null)}</div></div>`;
    const maxMetric = Math.max(1, ...list.slice(0, 60).map((a) => (state.rank === "h" ? a.h : state.rank === "sp" ? a.sp : a.mx)));
    $("#stats-table").innerHTML = `<thead><tr><th>#</th><th>${state.group === "el" ? "Network element" : "CNEC"}</th><th>Active</th><th>Avg / max SP</th><th>Avg spread</th></tr></thead><tbody>` +
      list.slice(0, 60).map((a, i) => {
        const e = ELS[a.el], metric = state.rank === "h" ? a.h : state.rank === "sp" ? a.sp : a.mx;
        return `<tr data-key="${a.key}" class="${state.sel === a.key ? "sel" : ""}"><td>${i + 1}</td>
          <td class="name">${esc(e.tso)} · ${esc(e.name)} ${e.loc !== "osm" ? `<span class="pill approx">${e.loc === "virtual" ? "virtual" : "approx."}</span>` : ""}
            <span class="sub2">${a.cnec != null ? esc(CNECS[a.cnec][1]) + " · " : ""}${short(e.zone)}</span>
            <span class="bar" style="width:${Math.round(60 * metric / maxMetric)}px"></span></td>
          <td>${fmt(a.h)} h<span class="sub2">${pct(a.h / hoursTotal)}</span></td>
          <td>${eur(a.sp / a.h)}<span class="sub2">max ${eur(a.mx, 0)}</span></td>
          <td>${a.sprn ? signedEur(a.spr / a.sprn) : "–"}<span class="sub2">Core ${eur(a.cs / a.h)}</span></td></tr>`;
      }).join("") + (list.length ? "" : `<tr><td colspan="5">No active constraints for this selection.</td></tr>`) + "</tbody>";
    $("#stats-table").querySelectorAll("tbody tr[data-key]").forEach((tr) => tr.addEventListener("click", () => { state.sel = tr.dataset.key; renderStats(); }));
    legend(spLegend("Average shadow price (€/MW)") + `<div class="hint">Width: active hours in the period</div>`);
    renderDetail(r, list, hoursTotal);
    writeHash();
  }

  // ---------- detail of one element / CNEC ----------
  let occToken = 0;
  async function renderDetail(r, list, hoursTotal) {
    const box = $("#detail");
    const a = list.find((x) => x.key === state.sel);
    if (!a) { box.hidden = true; return; }
    box.hidden = false;
    const e = ELS[a.el];
    const cnecSet = new Set(a.cnec != null ? [a.cnec] : CNECS.map((c, i) => (c[0] === a.el ? i : -1)).filter((i) => i >= 0));
    // contingencies breakdown and monthly activity from the daily file
    const byCont = new Map(), byMonth = new Map();
    for (let d = r.i0; d <= r.i1; d++) for (const row of DAILY.rows[d]) {
      if (!cnecSet.has(row[0])) continue;
      const k = `${CNECS[row[0]][1]} · ${CNECS[row[0]][2]}`;
      const c = byCont.get(k) || { h: 0, sp: 0 }; c.h += row[1]; c.sp += row[2]; byCont.set(k, c);
      const m = DAILY.days[d].slice(0, 7); const mm = byMonth.get(m) || { h: 0, sp: 0 }; mm.h += row[1]; mm.sp += row[2]; byMonth.set(m, mm);
    }
    box.innerHTML = `<button class="back link">✕ Close</button>
      <h2>${esc(e.tso)} · ${esc(e.name)}</h2>
      <p class="sub">${a.cnec != null ? esc(CNECS[a.cnec][1]) + " · " + esc(CNECS[a.cnec][2]) + " · " : ""}${NAMES[e.zone] || short(e.zone)} · ${e.loc === "osm" ? "located from OpenStreetMap" : e.loc === "virtual" ? "virtual constraint" : "approximate location"}</p>
      <div class="stats">
        <div class="stat"><div class="k">Active</div><div class="v">${fmt(a.h)} h</div><div class="k">${pct(a.h / hoursTotal)} of the period</div></div>
        <div class="stat"><div class="k">Shadow price avg / max</div><div class="v">${eur(a.sp / a.h)}</div><div class="k">max ${eur(a.mx, 0)} /MW</div></div>
        <div class="stat"><div class="k">Spread zone pair / Core</div><div class="v">${a.sprn ? signedEur(a.spr / a.sprn) : "–"}</div><div class="k">Core max−min ${eur(a.cs / a.h)}</div></div>
      </div>
      <h3>Active hours per month</h3>
      <div class="chart-box"><canvas id="detail-chart"></canvas></div>
      ${a.cnec == null ? `<h3 style="margin-top:10px">Contingencies</h3><div class="table-wrap" style="max-height:180px"><table><thead><tr><th>Contingency · direction</th><th>Hours</th><th>Avg SP</th></tr></thead><tbody>
        ${[...byCont.entries()].sort((x, y) => y[1].h - x[1].h).map(([k, c]) => `<tr><td class="name">${esc(k)}</td><td>${fmt(c.h)}</td><td>${eur(c.sp / c.h)}</td></tr>`).join("")}</tbody></table></div>` : ""}
      <h3 style="margin-top:10px">Occurrences (most recent first)</h3>
      <div class="occ"><table id="occ-table"><thead><tr><th>MTU</th><th>SP</th><th>RAM</th><th>Pair spread</th><th>Core</th></tr></thead><tbody></tbody></table></div>
      <button class="chip more" id="occ-more">Load more</button>`;
    box.querySelector(".back").addEventListener("click", () => { state.sel = null; renderStats(); });
    // chart
    const labels = [...byMonth.keys()].sort();
    if (chart) chart.destroy();
    chart = new Chart($("#detail-chart"), {
      type: "bar",
      data: { labels, datasets: [{ data: labels.map((m) => Math.round(byMonth.get(m).h)), backgroundColor: css("--accent"), borderRadius: 3, maxBarThickness: 18 }] },
      options: { responsive: true, maintainAspectRatio: false, animation: false, plugins: { legend: { display: false },
        tooltip: { callbacks: { title: (it) => fmtMonth(it[0].label), label: (it) => { const mm = byMonth.get(it.label); return `${fmt(mm.h)} h active · avg ${eur(mm.sp / mm.h)}/MW`; } } } },
        scales: { x: { grid: { display: false }, ticks: { color: css("--text-2"), maxTicksLimit: 8, callback: function (v) { const l = this.getLabelForValue(v); return l.slice(2).replace("-", "/"); } } },
          y: { grid: { color: css("--border") }, ticks: { color: css("--text-2") } } } },
    });
    // occurrences: walk months backwards from the end of the period
    const token = ++occToken;
    const ms = META.months.filter((m) => m >= r.from.slice(0, 7) && m <= r.to.slice(0, 7)).reverse();
    let mi = 0, shown = 0;
    const hub = (k) => (k == null ? "" : short(META.hubCodes[k]));
    const tbody = $("#occ-table tbody");
    async function more() {
      let added = 0;
      while (mi < ms.length && added < 50) {
        const d = await loadMonth(ms[mi++]);
        if (token !== occToken) return;
        if (!d) continue;
        for (let i = d.t.length - 1; i >= 0; i--) {
          const day = localDay(d.t[i]); if (day < r.from || day > r.to) continue;
          for (const row of d.a[i]) if (cnecSet.has(row[0])) {
            tbody.insertAdjacentHTML("beforeend", `<tr data-t="${d.t[i]}"><td class="name">${localFull(d.t[i])}<span class="sub2">${esc(CNECS[row[0]][1])}</span></td>
              <td>${eur(row[1], 1)}</td><td>${fmt(row[2])}</td><td>${row[7] != null ? signedEur(row[7]) : "–"}<span class="sub2">${hub(row[5])}→${hub(row[6])}</span></td><td>${eur(d.cs[i])}</td></tr>`);
            added++; shown++;
          }
        }
      }
      $("#occ-more").hidden = mi >= ms.length;
      if (!shown) tbody.innerHTML = `<tr><td colspan="5">No occurrences found.</td></tr>`;
    }
    $("#occ-more").addEventListener("click", more);
    tbody.addEventListener("click", (ev) => { const tr = ev.target.closest("tr[data-t]"); if (tr) { setMode("mtu"); showMtu(tr.dataset.t); } });
    more();
  }

  // ---------- modes ----------
  function setMode(m) {
    state.mode = m;
    document.body.classList.toggle("mode-mtu", m === "mtu");
    document.body.classList.toggle("mode-stats", m === "stats");
    document.querySelectorAll(".views button").forEach((b) => b.classList.toggle("on", b.dataset.mode === m));
    if (m === "mtu") { $("#range-label").textContent = `Data ${fmtDate(META.days[0])} – ${fmtDate(META.days[1])} · click a row to zoom to it`; showMtu(state.mtu); }
    else renderStats();
    setTimeout(() => map.invalidateSize(), 50);
  }

  function buildControls() {
    document.querySelectorAll(".views button").forEach((b) => b.addEventListener("click", () => setMode(b.dataset.mode)));
    $("#mtu-day").min = META.days[0]; $("#mtu-day").max = META.days[1];
    $("#mtu-day").addEventListener("change", async (e) => {
      const d = e.target.value; if (!d) return;
      const hhmm = state.mtu ? localTime(state.mtu) : null;
      const data = await loadMonth(d.slice(0, 7)); if (!data) return;
      const same = data.t.filter((t) => localDay(t) === d);
      if (same.length) showMtu(same.find((t) => localTime(t) === hhmm) || same[0]);
    });
    $("#mtu-time").addEventListener("change", (e) => showMtu(e.target.value));
    $("#mtu-prev").addEventListener("click", () => stepMtu(-1));
    $("#mtu-next").addEventListener("click", () => stepMtu(1));
    $("#mtu-latest").addEventListener("click", () => showMtu(META.lastMtu));
    const zones = [...new Set(ELS.map((e) => e.zone))].filter((z) => z && z !== "?").sort();
    $("#zone").insertAdjacentHTML("beforeend", zones.map((z) => `<option value="${z}">${NAMES[z] || short(z)}</option>`).join(""));
    $("#zone").value = state.zone; $("#group").value = state.group; $("#rank").value = state.rank;
    $("#zone").addEventListener("change", (e) => { state.zone = e.target.value; state.sel = null; renderStats(); });
    $("#group").addEventListener("change", (e) => { state.group = e.target.value; state.sel = null; renderStats(); });
    $("#rank").addEventListener("change", (e) => { state.rank = e.target.value; renderStats(); });
    buildPeriodControls();
  }

  async function init() {
    try {
      [META, ELS, CNECS, DAILY, GEO] = await Promise.all([get("data/meta.json"), get("data/elements.json"), get("data/cnecs.json"),
        get("data/daily.json"), get("data/core_zones.geojson")]);
      CONTEXT = await get("data/context.geojson").catch(() => null);
    } catch (err) {
      $("#range-label").textContent = `Could not load data (${err.message}). Has the GitHub Action run yet?`;
      return;
    }
    $("#generated").textContent = `Last update ${META.generated.replace("T", " ").replace("Z", " UTC")}.`;
    readHash();
    buildMap();
    buildControls();
    setMode(state.mode);
  }
  init();
})();
