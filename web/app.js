/* 行知 TravelMind 前端：纯原生 JS，无构建依赖 */
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const DAY_COLORS = ["#35C2AE", "#E0A45C", "#86ADE4", "#E39BC4", "#A8D26A"];

let META = null;
let STATE = { result: null, tab: "plan", demo: null, sync: null, llm: null };

const fmt = (n) => (n === null || n === undefined ? "-" : Number(n).toLocaleString("zh-CN", { maximumFractionDigits: 0 }));
const hhmm = (m) => `${String(Math.floor(m / 60)).padStart(2, "0")}:${String(Math.round(m % 60)).padStart(2, "0")}`;
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

async function boot() {
  META = await (await fetch("/api/meta")).json();
  $("#topmeta").innerHTML = [
    `<span class="pill"><b>${META.cities.length}</b> 座城市</span>`,
    `<span class="pill"><b>${META.stats.pois}</b> 个 POI</span>`,
    `<span class="pill"><b>${META.tools.length}</b> 个工具</span>`,
    `<span class="pill">来源档案 <b>${META.provenance.total_fields}</b> 条 / 已核验 <b>${META.provenance.verified_fields}</b></span>`,
  ].join("");
  $("#footstat").textContent = `数据层：${META.stats.pois} 个 POI / ${META.cities.length} 城 · 规则 ${META.rules.length} 条 · 工具 ${META.tools.length} 个`;

  // LLM 与价格同步状态：拿不到就静默降级，不影响主流程
  try {
    const st = await (await fetch("/api/llm/status")).json();
    STATE.llm = st;
    const pill = (st.llm && st.llm.available)
      ? `<span class="pill">LLM <b>${esc(st.llm.model)}</b></span>`
      : `<span class="pill">LLM <b>未配置</b></span>`;
    const pr = st.price || {};
    const pricePill = `<span class="pill">实时价 <b>${pr.live || 0}</b> 条</span>`;
    $("#topmeta").insertAdjacentHTML("beforeend", pill + pricePill);
  } catch (e) { /* 忽略 */ }

  renderCityWall();

  const chips = [
    "深圳3天亲子游，预算8000，必去世界之窗",
    "深圳3天摄影线，拍日落和夜景，预算4500",
    "杭州3天，带爸妈，节奏慢，预算9000",
    "北京3天，看历史古迹和博物馆，预算7000",
    "成都2天，吃美食看熊猫，预算3500",
  ];
  $("#chips").innerHTML = chips.map((c) => `<button class="chip">${esc(c)}</button>`).join("");
  $$(".chip").forEach((b) => b.onclick = () => { $("#q").value = b.textContent; run(b.textContent); });

  // 配了 AMAP_KEY 才加载高德 JS API；没配就用示意图，功能不受影响
  if (META.amap && META.amap.enabled) {
    if (META.amap.security_code) {
      window._AMapSecurityConfig = { securityJsCode: META.amap.security_code };
    }
    if (!window.AMap) {
      await new Promise((resolve) => {
        const s = document.createElement("script");
        s.src = `https://webapi.amap.com/maps?v=2.0&key=${encodeURIComponent(META.amap.key)}`;
        s.onload = resolve;
        s.onerror = resolve;
        document.head.appendChild(s);
      });
    }
  }

  const params = new URLSearchParams(location.search);
  const demo = params.get("demo");
  if (demo) {
    await runDemo(demo);
    if (params.get("sync") === "1") { await syncPrices(); }
  } else {
    renderEmpty();
  }
}

/* ------------------------------- 城市墙 ------------------------------- */
// 每座城市配一张地标图（作者提供，说明见 img/cities/CREDITS.md）
const CITY_TAG = {
  beijing: "中国尊 · 天坛 · 胡同",
  shanghai: "外滩 · 陆家嘴",
  guangzhou: "广州塔 · 珠江夜景",
  shenzhen: "福田 CBD · 深圳湾",
  hongkong: "维多利亚港夜景",
  wuhan: "长江大桥 · 江汉关",
  changsha: "五一广场 · 夜宵",
  nanjing: "新街口 · 秦淮河",
  suzhou: "东方之门 · 园林",
  chengdu: "IFS · 春熙路",
  chongqing: "洪崖洞 · 山城夜景",
  hangzhou: "西湖 · 湖滨夜景",
};

const CITY_ORDER = ["beijing", "shanghai", "guangzhou", "shenzhen", "hongkong", "suzhou",
  "hangzhou", "nanjing", "chengdu", "wuhan", "changsha", "chongqing"];

function orderCities(list) {
  const rank = (code) => {
    const i = CITY_ORDER.indexOf(code);
    return i < 0 ? 99 : i;
  };
  return [...list].sort((a, b) => rank(a.code) - rank(b.code));
}

function renderCityWall() {
  const wall = $("#citywall");
  if (!wall || !META) return;
  wall.innerHTML = orderCities(META.cities).map((c) => `
    <div class="citycard" data-code="${c.code}" title="点击生成 ${esc(c.name)} 行程">
      <img src="/img/cities/${c.code}.jpg" alt="${esc(c.name)}地标" loading="lazy">
      <div class="cc-badge">${esc(c.short || "")}</div>
      <div class="cc-body">
        <div class="cc-name">${esc(c.name)}</div>
        <div class="cc-meta">${esc(CITY_TAG[c.code] || "")}</div>
      </div>
    </div>`).join("");
  wall.querySelectorAll(".citycard").forEach((el) => {
    el.onclick = () => pickCity(el.dataset.code);
  });
}

function highlightCity(code) {
  document.querySelectorAll(".citycard").forEach((el) => {
    el.classList.toggle("active", el.dataset.code === code);
  });
}

function pickCity(code) {
  const c = (META.cities || []).find((x) => x.code === code);
  if (!c) return;
  highlightCity(code);
  const q = `${c.name}3天，两个人，预算6000，想看有代表性的地方，节奏正常`;
  $("#q").value = q;
  run(q);
}

async function run(text) {
  const q = text || $("#q").value.trim();
  if (!q) return;
  syncInput(q);                       // 输入框与实际执行的请求保持一致
  setBusy(true);
  try {
    const r = await fetch("/api/chat", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text: q }),
    });
    const data = await r.json();
    apply(data);
  } finally { setBusy(false); }
}

async function runDemo(name) {
  setBusy(true);
  try {
    const data = await (await fetch(`/api/demo?name=${encodeURIComponent(name)}`)).json();
    // 多步 demo（例如雨天重排）取最后一步：当前方案就是由它触发的
    const steps = data.steps || [];
    const last = steps.length ? steps[steps.length - 1].input : "";
    syncInput(last || data.input || "");
    apply(data);
  } finally { setBusy(false); }
}

/* 把输入框同步成"这次真正提交的那句话"，截图和界面才不会自相矛盾 */
function syncInput(text) {
  const box = $("#q");
  if (box && text) box.value = text;
}

function setBusy(b) {
  $("#btn-run").disabled = b;
  $("#btn-run").textContent = b ? "求解中…" : "生成行程";
}

function apply(data) {
  STATE.result = data;
  renderReply(data);
  if (data.diff) STATE.tab = "diff";
  else STATE.tab = "plan";
  const qtab = new URLSearchParams(location.search).get("tab");
  if (qtab) STATE.tab = qtab;
  $$("#tabs button").forEach((b) => b.classList.toggle("active", b.dataset.tab === STATE.tab));
  renderView();
}

function renderReply(d) {
  const lines = String(d.reply || "").split("\n").filter(Boolean);
  const cls = (i) => (d.blocked ? "bad" : (i === lines.length - 1 && (d.issues || []).some((x) => x.severity === "error") ? "warn" : ""));
  $("#reply").innerHTML = `<div class="reply-line ${d.blocked ? "bad" : ""}"><div class="dot"></div><span style="font-weight:700">智能体</span></div>` +
    lines.map((l, i) => `<div class="reply-line ${cls(i)}"><div class="dot"></div><span>${esc(l)}</span></div>`).join("");
}

function renderEmpty() {
  $("#view").innerHTML = `<div style="color:#7E948C;padding:30px 6px">尚未生成行程。输入需求并点击「生成行程」，或点击左侧示例按钮。</div>`;
}

function renderView() {
  const d = STATE.result;
  if (!d || !d.plan) { renderEmpty(); return; }
  const fn = { plan: renderPlan, budget: renderBudget, prov: renderProv, diff: renderDiff, trace: renderTrace }[STATE.tab];
  $("#view").innerHTML = fn(d);
  const reqCity = (d.plan && d.plan.request) ? (d.plan.request.city || (d.plan.request.cities || [])[0]) : "";
  if (reqCity) highlightCity(reqCity);
  if (STATE.tab === "plan") {
    drawMaps(d);
    $$("[data-export]").forEach((b) => { b.onclick = () => exportFile(b.dataset.export); });
    const sb = $("#btn-sync");
    if (sb) sb.onclick = () => syncPrices();
    const wb = $("#btn-weather");
    if (wb) wb.onclick = () => refreshWeather();
  }
}

/* ------------------------------ 实时天气 ------------------------------ */
async function refreshWeather() {
  const d = STATE.result;
  const plan = d && d.plan;
  if (!plan) return;
  const req = plan.request || {};
  const start = req.start_date || (plan.days[0] && plan.days[0].day);
  const btn = $("#btn-weather");
  if (btn) { btn.disabled = true; btn.textContent = "取天气中…"; }
  try {
    // 多城时逐城取；单城就一次
    const cities = [...new Set((plan.days || []).flatMap((day) =>
      (day.activities || []).map((a) => (STATE.result.geo || {})[a.poi_id]).filter(Boolean).map((g) => g.city)))];
    if (!cities.length && req.city) cities.push(req.city);
    const byDate = {};
    let liveCity = 0;
    for (const code of cities) {
      const url = `/api/weather?city=${encodeURIComponent(code)}&start=${encodeURIComponent(start)}&days=${plan.days.length}`;
      const r = await (await fetch(url)).json();
      if (r.source === "live" && r.rows && r.rows.length) {
        liveCity += 1;
        r.rows.forEach((row) => { byDate[row.date] = row; });
      }
    }
    let hit = 0;
    plan.days.forEach((day) => {
      const row = byDate[day.day];
      if (!row) return;
      day.weather = { cond: row.cond, t_low: row.t_low, t_high: row.t_high,
                      rain_prob: row.rain_prob, source: "live" };
      hit += 1;
    });
    if (hit) {
      plan.metrics = { ...(plan.metrics || {}), weather_source: "live", weather_live_days: hit };
      renderView();
      alert(`已更新 ${hit} 天实时天气（Open-Meteo）。出发前一天再看一次更准。`);
    } else {
      alert("拿不到实时天气：可能超出 7 天预报范围，或网络不通。当前仍显示离线气候快照。");
    }
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = "刷新天气"; }
  }
}

/* ---------------------------- 实时价格同步 ---------------------------- */
async function syncPrices() {
  const plan = STATE.result && STATE.result.plan;
  if (!plan) return;
  const btn = $("#btn-sync");
  if (btn) { btn.disabled = true; btn.textContent = "同步中…"; }
  try {
    const res = await fetch("/api/price/sync", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ plan }),
    });
    const data = await res.json();
    if (data.error) { alert("同步失败：" + data.error); return; }
    STATE.sync = data.sync || null;
    STATE.result = { ...STATE.result, plan: data.plan, geo: data.geo, metrics: data.metrics };
    STATE.tab = "prov";
    $$("#tabs button").forEach((b) => b.classList.toggle("active", b.dataset.tab === "prov"));
    renderView();
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = "同步实时价格"; }
  }
}

/* ------------------------------- 行程单 ------------------------------- */
function renderPlan(d) {
  const p = d.plan, req = p.request;
  const city = (META.cities.find((c) => c.code === req.city) || {}).name || req.city;
  const prov = p.provenance_report || {};
  const kpis = [
    ["总花费 / 预算", `¥${fmt(p.total_cost)}<small>/ ${fmt(req.budget)}</small>`],
    ["景点数", `${p.poi_count}<small>个</small>`],
    ["在途时长", `${(p.metrics.active_minutes / 60).toFixed(1)}<small>小时</small>`],
    ["接驳时长", `${(p.metrics.travel_minutes / 60).toFixed(1)}<small>小时</small>`],
    ["来源覆盖", `${((prov.coverage || 0) * 100).toFixed(0)}<small>% 已核验</small>`],
  ];
  return `
  <div class="kpis">${kpis.map(([k, v]) => `<div class="kpi"><div class="k">${k}</div><div class="v">${v}</div></div>`).join("")}</div>
  <div class="exportbar">
    <button class="mini" data-export="ics">导出日历 .ics</button>
    <button class="mini" data-export="md">导出行程单 .md</button>
    <button class="mini" data-export="checklist">行前清单 .md</button>
    <button class="mini sync" id="btn-sync">同步实时价格</button>
    <button class="mini" id="btn-weather">刷新天气</button>
    <span class="hint">导航链接会唤起高德 App；导出的 .md 里也带链接</span>
  </div>
  <div id="maps"></div>
  <div class="days">${p.days.map((day, i) => renderDay(day, i)).join("")}</div>`;
}

/* ------------------------------ 高德链接 ------------------------------ */
// 零配置方案：高德 URI API 不需要 Key，点开就唤起 App / 网页地图
function amapMarker(p) {
  return `https://uri.amap.com/marker?position=${p.lon.toFixed(6)},${p.lat.toFixed(6)}`
    + `&name=${encodeURIComponent(p.name)}&coordinate=gaode&callnative=1&src=travelmind`;
}
function amapNav(from, to) {
  return `https://uri.amap.com/navigation?from=${from.lon.toFixed(6)},${from.lat.toFixed(6)},${encodeURIComponent(from.name)}`
    + `&to=${to.lon.toFixed(6)},${to.lat.toFixed(6)},${encodeURIComponent(to.name)}`
    + `&mode=car&policy=1&coordinate=gaode&callnative=1&src=travelmind`;
}
function amapRoute(pts) {
  if (!pts.length) return "";
  if (pts.length === 1) return amapMarker(pts[0]);
  const via = pts.slice(1, -1).map((p) => `${p.lon.toFixed(6)},${p.lat.toFixed(6)}`).join(";");
  const a = pts[0], b = pts[pts.length - 1];
  return `https://uri.amap.com/navigation?from=${a.lon.toFixed(6)},${a.lat.toFixed(6)},${encodeURIComponent(a.name)}`
    + `&to=${b.lon.toFixed(6)},${b.lat.toFixed(6)},${encodeURIComponent(b.name)}`
    + (via ? `&via=${via}` : "") + `&mode=car&policy=1&coordinate=gaode&callnative=1&src=travelmind`;
}

async function exportFile(fmt) {
  const plan = STATE.result && STATE.result.plan;
  if (!plan) return;
  const res = await fetch("/api/export", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ fmt, plan }),
  });
  const text = await res.text();
  const blob = new Blob([text], { type: fmt === "ics" ? "text/calendar;charset=utf-8" : "text/markdown;charset=utf-8" });
  const req = plan.request || {};
  const cityName = (META.cities.find((c) => c.code === req.city) || {}).name || "行程";
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = `行知_${cityName}_${req.start_date || ""}.${fmt === "ics" ? "ics" : "md"}`;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 2000);
}

function renderDay(day, i) {
  const acts = day.activities || [];
  const w = day.weather || {};
  const geo = (STATE.result && STATE.result.geo) || {};
  const cost = acts.reduce((s, a) => s + (a.cost || 0), 0);
  let prev = null;
  const rows = acts.map((a) => {
    const tags = [];
    const poi = a.kind === "sight" ? geo[a.poi_id] : null;
    if (a.kind === "sight") {
      if (a.flag) tags.push(`<span class="tag warn">${esc(a.flag)}</span>`);
      if (a.cost === 0) tags.push(`<span class="tag free">免费</span>`);
    }
    let nav = "";
    if (poi) {
      nav = prev
        ? `<a class="navlink" target="_blank" rel="noopener" href="${amapNav(prev, poi)}">导航</a>`
        : `<a class="navlink" target="_blank" rel="noopener" href="${amapMarker(poi)}">地图</a>`;
      prev = poi;
    }
    return `<div class="act ${a.kind}">
      <div class="t">${hhmm(a.start)}</div>
      <div class="rail"><div class="dot"></div></div>
      <div class="c">
        <div class="name">${esc(a.title)}${tags.join("")}</div>
        <div class="meta">
          <span>${hhmm(a.end)} 结束</span>
          ${a.travel_min ? `<span>接驳 ≈${a.travel_min}分·${esc(a.travel_mode)}</span>` : ""}
          ${a.cost ? `<span>¥${fmt(a.cost)}</span>` : ""}
          ${nav}
        </div>
      </div>
    </div>`;
  }).join("");
  const dayPois = acts.filter((a) => a.kind === "sight" && geo[a.poi_id]).map((a) => geo[a.poi_id]);
  const routeLink = dayPois.length >= 2
    ? `<a class="navlink" target="_blank" rel="noopener" href="${amapRoute(dayPois)}">本日路线</a>` : "";
  return `<div class="day">
    <div class="day-head">
      <div><div class="d1">Day ${i + 1} · ${day.weekday}</div><div class="d2">${day.day}</div></div>
      <div class="d2">${esc(w.cond || "")} ${w.t_high != null ? `${w.t_low}~${w.t_high}℃` : ""}${w.rain_prob != null ? ` · 降水${(w.rain_prob * 100).toFixed(0)}%` : ""}${w.source === "live" ? ` <span class="tag free">实时天气</span>` : ""} ${routeLink}</div>
    </div>
    <div class="day-body">${rows || '<div class="d2">当日无安排</div>'}
      <div class="meta" style="margin-top:8px;font-size:11.5px;color:#7E948C">当日门票 ¥${fmt(cost)} · 在途 ${(day.active_min / 60).toFixed(1)}h · 接驳 ${day.travel_min} 分</div>
    </div></div>`;
}

/* --------------------------------- 地图 --------------------------------- */
// 多城联游时每城单独一张图：两簇点硬挤在一张图上，标签会糊成一团
function drawMaps(d) {
  const host = $("#maps");
  if (!host) return;
  const geo = d.geo || {};
  const groups = new Map();
  (d.plan.days || []).forEach((day, di) => day.activities.forEach((a) => {
    if (a.kind !== "sight" || !geo[a.poi_id]) return;
    const g = geo[a.poi_id];
    const key = g.city || "__one__";
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push({ ...g, day: di });
  }));
  host.innerHTML = "";
  const cityName = (code) => (META.cities.find((c) => c.code === code) || {}).name || "";
  let amapIndex = 0;
  // ?map=svg 强制走示意图：多城同页时两张高德实例会互相抢瓦片，截图/离线场景用它更稳
  const forceSvg = new URLSearchParams(location.search).get("map") === "svg";
  for (const [code, pts] of groups.entries()) {
    const wrap = document.createElement("div");
    wrap.className = "mapwrap";
    // 右上角：一键到高德看这条路线（不需要 Key）
    const actions = document.createElement("div");
    actions.className = "map-actions";
    const one = pts.length === 1;
    actions.innerHTML = `<a target="_blank" rel="noopener" href="${one ? amapMarker(pts[0]) : amapRoute(pts)}">
      ${one ? "在高德看这个点" : "在高德看这条路线"}</a>`;
    wrap.appendChild(actions);
    if (!forceSvg && META.amap && META.amap.enabled && window.AMap) {
      const box = document.createElement("div");
      box.className = "amap-box";
      wrap.appendChild(box);
      host.appendChild(wrap);
      // 多城时同页会有多张地图，错峰创建：同步连开两个实例会吞掉后一张的瓦片请求
      const delay = amapIndex++ * 350;
      setTimeout(() => {
        try {
          renderAmap(box, pts);
        } catch (e) {
          box.remove();                     // 失败就退回示意图
          const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
          wrap.appendChild(svg);
          drawCityMap(svg, pts, cityName(code));
        }
      }, delay);
      continue;
    }
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    wrap.appendChild(svg);
    host.appendChild(wrap);
    drawCityMap(svg, pts, cityName(code));
  }
}

/* 配了 AMAP_KEY 才会走到这里：真底图 + 标记 + 折线 */
function renderAmap(box, pts) {
  const map = new window.AMap.Map(box, {
    zoom: 11,
    center: [pts[0].lon, pts[0].lat],
    viewMode: "2D",
  });
  const markers = pts.map((p, i) => new window.AMap.Marker({
    position: [p.lon, p.lat],
    title: p.name,
    label: {
      content: `<span style="display:inline-block;padding:2px 7px;border-radius:6px;` +
        `background:rgba(9,16,14,.86);color:#DCEBE4;font-size:11px;` +
        `border:1px solid rgba(53,194,174,.45);white-space:nowrap">${i + 1} ${p.name}</span>`,
      direction: "right",
    },
  }));
  map.add(markers);
  const line = new window.AMap.Polyline({
    path: pts.map((p) => [p.lon, p.lat]),
    strokeColor: "#0f766e",
    strokeWeight: 3,
    strokeStyle: "dashed",
    showDir: true,
  });
  map.add(line);
  map.setFitView(markers, false, [40, 40, 40, 40]);
}

function drawCityMap(svg, pts, cityLabel) {
  const W = 1000, H = 300;
  const padL = 64, padR = 148, padT = 34, padB = 30;
  const lats = pts.map((p) => p.lat), lons = pts.map((p) => p.lon);
  const minLat = Math.min(...lats), maxLat = Math.max(...lats);
  const minLon = Math.min(...lons), maxLon = Math.max(...lons);
  const spanLat = Math.max(0.03, maxLat - minLat), spanLon = Math.max(0.03, maxLon - minLon);
  const scale = Math.min((W - padL - padR) / spanLon, (H - padT - padB) / spanLat);
  const offX = padL + ((W - padL - padR) - spanLon * scale) / 2;
  const offY = padT + ((H - padT - padB) - spanLat * scale) / 2;
  const x = (lon) => offX + (lon - minLon) * scale;
  const y = (lat) => H - offY - (lat - minLat) * scale;

  let g = `<defs><pattern id="grid" width="40" height="40" patternUnits="userSpaceOnUse">
      <path d="M 40 0 L 0 0 0 40" fill="none" stroke="#1B2A24" stroke-width="1"/></pattern></defs>
    <rect width="${W}" height="${H}" fill="#0A1210"/><rect width="${W}" height="${H}" fill="url(#grid)"/>`;

  const days = [...new Set(pts.map((p) => p.day))].sort((a, b) => a - b);
  days.forEach((di) => {
    const seg = pts.filter((p) => p.day === di);
    if (seg.length < 2) return;
    const dpath = seg.map((p, i) => `${i ? "L" : "M"}${x(p.lon).toFixed(1)},${y(p.lat).toFixed(1)}`).join(" ");
    g += `<path d="${dpath}" fill="none" stroke="${DAY_COLORS[di % 5]}" stroke-width="2.2"
            stroke-dasharray="6 5" opacity=".7" stroke-linejoin="round"/>`;
  });

  const boxes = [];
  const hit = (b) => boxes.some((o) => !(b.x2 < o.x1 || b.x1 > o.x2 || b.y2 < o.y1 || b.y1 > o.y2));
  pts.forEach((p, i) => {
    const cx = x(p.lon), cy = y(p.lat);
    const color = DAY_COLORS[p.day % 5];
    const text = p.name.length > 10 ? p.name.slice(0, 10) + "…" : p.name;
    const w = text.length * 12 + 6;
    const cands = [
      { tx: cx + 16, ty: cy + 4, b: { x1: cx + 14, x2: cx + 16 + w, y1: cy - 10, y2: cy + 8 } },
      { tx: cx - 16 - w, ty: cy + 4, b: { x1: cx - 18 - w, x2: cx - 14, y1: cy - 10, y2: cy + 8 } },
      { tx: cx - w / 2, ty: cy - 18, b: { x1: cx - w / 2 - 4, x2: cx + w / 2 + 4, y1: cy - 30, y2: cy - 12 } },
      { tx: cx - w / 2, ty: cy + 26, b: { x1: cx - w / 2 - 4, x2: cx + w / 2 + 4, y1: cy + 18, y2: cy + 32 } },
    ];
    const pick = cands.find((c) => !hit(c.b)) || cands[3];
    boxes.push(pick.b);
    boxes.push({ x1: cx - 11, x2: cx + 11, y1: cy - 11, y2: cy + 11 });
    g += `<circle cx="${cx}" cy="${cy}" r="11" fill="#0F1A17" stroke="${color}" stroke-width="2.4"/>
          <text x="${cx}" y="${cy + 4}" text-anchor="middle" font-size="11" font-weight="700" fill="${color}">${i + 1}</text>
          <text x="${pick.tx}" y="${pick.ty}" font-size="11.5" fill="#E4F1EB"
                paint-order="stroke" stroke="#0A1210" stroke-width="3.4" stroke-linejoin="round">${esc(text)}</text>`;
  });

  g += `<text x="${padL - 24}" y="20" font-size="11.5" fill="#7E948C">${esc(cityLabel)} · 路线示意（非导航地图，坐标为人工整理 ±500m）</text>`;
  days.forEach((di, k) => {
    const lx = W - 104, ly = 46 + k * 20;
    g += `<rect x="${lx}" y="${ly - 7}" width="14" height="3" rx="1.5" fill="${DAY_COLORS[di % 5]}"/>
          <text x="${lx + 20}" y="${ly - 1}" font-size="11" fill="#3f5c57">Day ${di + 1}</text>`;
  });
  const kmPerPx = 111 / scale * 0.98;
  const barPx = Math.min(160, Math.max(50, 10 / kmPerPx));
  g += `<line x1="${padL - 24}" y1="${H - 16}" x2="${padL - 24 + barPx}" y2="${H - 16}" stroke="#8aa19c" stroke-width="2"/>
        <text x="${padL - 24}" y="${H - 22}" font-size="10.5" fill="#8aa19c">${(barPx * kmPerPx).toFixed(0)} km</text>`;
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  svg.style.width = "100%";
  svg.innerHTML = g;
}

/* --------------------------------- 预算 --------------------------------- */
function renderBudget(d) {
  const p = d.plan, sim = d.budget_sim || p.metrics.budget_sim || {};
  const total = Math.max(...p.budget.map((b) => b.amount), 1);
  const bars = p.budget.map((b) => `
    <div class="bar"><div>${esc(b.category)}</div>
      <div class="track"><div class="fill" style="width:${(b.amount / total * 100).toFixed(1)}%"></div></div>
      <div class="amt">¥${fmt(b.amount)}</div></div>`).join("");
  const rows = p.budget.map((b) => `<tr><td>${esc(b.category)}</td><td>${esc(b.item)}</td>
      <td class="num">¥${fmt(b.amount)}</td><td>${esc(b.basis)}</td><td>${esc(b.prov)}</td></tr>`).join("");
  const over = (sim.overrun_prob ?? 0) * 100;
  return `
  <div class="bars">${bars}</div>
  <div class="risk">
    <h4>不确定性：蒙特卡洛 4000 次模拟</h4>
    <p>点估计 <b>¥${fmt(sim.base)}</b> · 区间 <b>¥${fmt(sim.low)} – ¥${fmt(sim.high)}</b> · 中位数 ¥${fmt(sim.p50)} · P90 ¥${fmt(sim.p90)}</p>
    <p>超出预算概率 <b style="color:${over > 60 ? "#b91c1c" : over > 25 ? "#b45309" : "#15803d"}">${over.toFixed(0)}%</b>
       ${sim.budget ? `（预算 ¥${fmt(sim.budget)}，余量 ¥${fmt(sim.headroom)}）` : ""}</p>
    <p style="color:#7E948C">${esc(sim.note || "")}</p>
  </div>
  <table style="margin-top:14px"><thead><tr><th>类别</th><th>明细</th><th class="num">金额</th><th>计算依据</th><th>来源状态</th></tr></thead>
    <tbody>${rows}</tbody>
    <tfoot><tr class="total"><td colspan="2">合计</td><td class="num">¥${fmt(p.total_cost)}</td><td colspan="2">预算 ¥${fmt(p.request.budget)}</td></tr></tfoot>
  </table>`;
}

/* -------------------------------- 来源核验 ------------------------------- */
function renderProv(d) {
  const p = d.plan;
  const rows = [];
  p.days.forEach((day) => day.activities.forEach((a) => {
    if (a.kind === "sight") rows.push(a);
  }));
  const prov = p.provenance_report || {};
  const trs = rows.map((a) => {
    const isWarn = (a.flag || "").includes("未核实");
    return `<tr><td>${esc(a.title)}</td><td>Day ${p.days.findIndex((x) => x.activities.includes(a)) + 1}</td>
      <td class="num">¥${fmt(a.cost)}</td>
      <td><span class="badge ${isWarn ? "un" : "ok"}">${isWarn ? "⚠ 未核实" : (a.cost > 0 ? "✔ 已核验" : "免费")}</span></td>
      <td>${esc(a.flag || "—")}</td></tr>`;
  }).join("");
  const syncBlock = STATE.sync ? renderSyncBlock(STATE.sync) : "";
  return `
  ${syncBlock}
  <div class="risk" style="margin-bottom:12px">
    <h4>数据可信度总览</h4>
    <p>行程涉及 <b>${prov.fields}</b> 个票价/时间字段：已核验 <b>${prov.verified}</b> 个，未核实 <b>${prov.unverified}</b> 个，覆盖率 <b>${((prov.coverage || 0) * 100).toFixed(1)}%</b>。</p>
    <p style="color:#7E948C">${esc(prov.disclaimer || "")}</p>
  </div>
  <table><thead><tr><th>景点</th><th>日期</th><th class="num">当日门票</th><th>状态</th><th>标记</th></tr></thead><tbody>${trs}</tbody></table>
  <p style="margin-top:10px;font-size:12px;color:#7E948C">点「同步实时价格」会去抓景点官网/政府页面，抽到的价格必须能在页面原文里找到才落库；抓不到的保持 ⚠，不会拿推测值补。</p>`;
}

function renderSyncBlock(sync) {
  const rows = (sync.results || []).map((r) => {
    const badge = r.status === "live" ? `<span class="badge ok">◉ 实时</span>`
      : r.status === "expired" ? `<span class="badge un">◐ 已过期</span>`
        : `<span class="badge est">快照</span>`;
    return `<tr><td>${esc(r.name)}</td><td class="num">¥${fmt(r.price_adult)}</td><td>${badge}</td>
      <td>${esc(r.source_name || "")}</td><td>${esc((r.fetched_at || "").replace("T", " "))}</td>
      <td style="font-size:11.5px;color:#8a5a2b">${esc(r.error || "")}</td></tr>`;
  }).join("");
  const fr = sync.freshness || {};
  return `<div class="risk" style="margin-bottom:12px;border-color:#cfe3df;background:#f3fbf9">
    <h4>本次实时同步：成功 ${sync.live || 0} 条，失败 ${sync.failed || 0} 条</h4>
    <p>缓存 ${fr.cached_pois || 0} 个点位，有效期 ${fr.ttl_hours || 24} 小时；到期后自动降级为「已过期」，不会继续显示成实时价。</p>
    <table style="margin-top:8px"><thead><tr><th>景点</th><th class="num">成人价</th><th>状态</th><th>来源</th><th>抓取时间</th><th>说明</th></tr></thead>
      <tbody>${rows || '<tr><td colspan="6" style="color:#7E948C">没有可同步的点位（方案里都是免费景点，或来源未配置）</td></tr>'}</tbody></table>
  </div>`;
}

/* -------------------------------- 重规划对比 ------------------------------ */
function renderDiff(d) {
  if (!d.before) return `<div style="color:#7E948C;padding:24px 6px">本次没有重规划对比数据。点击左侧「雨天重排 / 闭馆重排 / 压缩预算」可触发。</div>`;
  const b = d.before, a = d.plan;
  const col = (plan, title) => `
    <div class="diffcol"><h4>${title} · v${plan.version} · ¥${fmt(plan.total_cost)}</h4>
      <div class="body">${plan.days.map((day, i) => `
        <div class="drow"><div class="a">D${i + 1}</div><div>${day.activities.filter((x) => x.kind === "sight").map((x) => esc(x.title)).join(" · ") || "—"}</div></div>`).join("")}
      </div></div>`;
  const rows = (d.diff || []).map((x) => `<div class="drow ${x.action}"><div class="a">${x.action_cn}</div>
      <div>第 ${x.day + 1} 天 · ${esc(x.title)} <span style="color:#7c8f8b">${esc(x.detail || "")}</span></div></div>`).join("");
  return `<div style="margin-bottom:12px;font-size:12.8px;color:#3f5c57">
      触发条件：<b>${esc((d.trigger || {}).detail || "")}</b></div>
    <div class="diffgrid">${col(b, "原方案")}${col(a, "新方案")}</div>
    <h4 style="margin:16px 0 6px;font-size:13px">改动清单</h4><div>${rows}</div>`;
}

/* --------------------------------- 轨迹 --------------------------------- */
function renderTrace(d) {
  const tr = d.trace || d.plan.trace || [];
  const rows = tr.map((s, i) => `<div class="tstep"><div class="n">${String(i + 1).padStart(2, "0")}</div>
      <div class="s">${esc(s.step)}</div><div class="d">${esc(s.detail || s.order || s.method || "")}</div></div>`).join("");
  const tools = META.tools.map((t) => `<span class="tag info">${esc(t.name)}</span>`).join(" ");
  return `<div style="margin-bottom:10px;font-size:12.5px;color:#3f5c57">已注册工具：${tools}</div>
    <div class="trace">${rows || '<div style="color:#7E948C">无轨迹</div>'}</div>`;
}

/* --------------------------------- 交互 --------------------------------- */
$$("#tabs button").forEach((b) => b.onclick = () => {
  STATE.tab = b.dataset.tab;
  $$("#tabs button").forEach((x) => x.classList.toggle("active", x === b));
  renderView();
});
$("#btn-run").onclick = () => run();
$$("[data-replan]").forEach((b) => b.onclick = () => run(b.dataset.replan));

boot();
