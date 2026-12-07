# -*- coding: utf-8 -*-
"""生成离线预览页 preview/index.html。

为什么要它：GitHub 上的仓库只有源码，评审老师/同学不可能为了看一眼界面就装 Python。
这个脚本把四个真实场景（亲子、摄影、雨天重排、双城联游）跑一遍，把结果连同前端样式
一起**内联**进一个 HTML 文件——双击就能看，不联网、不起服务。

数据全部来自 TravelAgent 的真实输出，不是手写的假数据。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from travelmind.agent import TravelAgent  # noqa: E402

WEB = ROOT / "web"
OUT = ROOT / "preview"
OUT.mkdir(exist_ok=True)

CITY_TEXT = "{name}3天，两个人，预算6000，想看有代表性的地方，节奏正常"
CITY_TAG = {
    "beijing": "中国尊 · 天坛 · 胡同", "shanghai": "外滩 · 陆家嘴", "guangzhou": "广州塔 · 珠江夜景",
    "shenzhen": "福田 CBD · 深圳湾", "hongkong": "维多利亚港夜景", "wuhan": "长江大桥 · 江汉关",
    "changsha": "五一广场 · 夜宵", "nanjing": "新街口 · 秦淮河", "suzhou": "东方之门 · 园林",
    "chengdu": "IFS · 春熙路", "chongqing": "洪崖洞 · 山城夜景", "hangzhou": "西湖 · 湖滨夜景",
}

SCENARIOS = [
    ("family", "亲子线", "12月5日到7日带6岁孩子去深圳玩3天，预算8000，想看海和动物，别太赶，必去世界之窗"),
    ("photo", "摄影线", "两个人去深圳3天，预算4500，喜欢摄影，要拍日落和城市夜景，节奏正常"),
    ("multi", "双城联游", "先去广州玩两天再去深圳玩两天，两个人，预算6000，喜欢美食和摄影"),
]

RAIN_STEPS = [
    "12月5日到7日带6岁孩子去深圳玩3天，预算8000，想看海和动物，别太赶，必去世界之窗",
    "第二天预报小到中雨，把行程改一下",
]


def geo_of(plan: dict) -> dict:
    """按城市聚合坐标，前端拿它画示意图。"""
    from travelmind.data_loader import DataStore
    store = DataStore()
    pts: dict[str, dict] = {}
    for d in plan["days"]:
        for a in d["activities"]:
            pid = a.get("poi_id")
            if a.get("kind") != "sight" or not pid:
                continue
            p = store.by_id(pid)
            if not p:
                continue
            pts.setdefault(p.city, []).append(
                {"id": pid, "name": p.name, "lat": p.lat, "lon": p.lon, "day": d["index"]})
    centers = {}
    index = {}
    for code, arr in pts.items():
        c = store.city(code)
        if c:
            centers[code] = {"name": c.name, "lat": c.lat, "lon": c.lon}
        for p in arr:
            index[p["id"]] = {"name": p["name"], "lat": p["lat"], "lon": p["lon"]}
    return {"points": pts, "centers": centers, "index": index}


def main() -> None:
    agent = TravelAgent()
    data = {"scenarios": [], "special": [], "generated_at": ""}
    for key, label, text in SCENARIOS:
        r = agent.handle(text)
        plan = r["plan"]
        data["special"].append({
            "key": key, "label": label, "input": text,
            "plan": plan, "geo": geo_of(plan),
            "budget": r.get("budget_sim"),
        })

    # 12 座城市各烤一份 3 天方案，供城市墙切换
    from travelmind.data_loader import DataStore
    store = DataStore()
    CITY_ORDER = ["beijing", "shanghai", "guangzhou", "shenzhen", "hongkong", "suzhou",
                  "hangzhou", "nanjing", "chengdu", "wuhan", "changsha", "chongqing"]
    ordered = sorted(store.cities.items(),
                     key=lambda kv: CITY_ORDER.index(kv[0]) if kv[0] in CITY_ORDER else 99)
    for code, city in ordered:
        name = getattr(city, "name", code)
        text = CITY_TEXT.format(name=name)
        r = agent.handle(text)
        data["scenarios"].append({
            "key": code, "label": name, "input": text, "kind": "city",
            "tag": CITY_TAG.get(code, ""), "img": f"img/cities/{code}.jpg",
            "plan": r["plan"], "geo": geo_of(r["plan"]), "budget": r.get("budget_sim"),
        })

    # 雨天重排：同一会话里跑两步，产出 before/diff
    agent.handle(RAIN_STEPS[0])
    r2 = agent.handle(RAIN_STEPS[1])
    data["rain"] = {
        "key": "rain", "label": "雨天重排", "input": RAIN_STEPS[1],
        "plan": r2["plan"], "before": r2["before"], "diff": r2["diff"],
        "trigger": r2.get("trigger"), "geo": geo_of(r2["plan"]),
        "budget": r2.get("budget_sim"),
    }
    from datetime import datetime
    data["generated_at"] = datetime.now().astimezone().isoformat(timespec="seconds")

    # 图片随页面一起发布（Pages 与本地双击都按相对路径取）
    import shutil
    src_img = WEB / "img" / "cities"
    dst_img = OUT / "img" / "cities"
    dst_img.mkdir(parents=True, exist_ok=True)
    for f in src_img.glob("*.jpg"):
        shutil.copy2(f, dst_img / f.name)
    if (src_img / "CREDITS.md").exists():
        shutil.copy2(src_img / "CREDITS.md", dst_img / "CREDITS.md")

    css = (WEB / "style.css").read_text(encoding="utf-8")
    html = TEMPLATE.replace("__CSS__", css).replace(
        "__DATA__", json.dumps(data, ensure_ascii=False))
    target = OUT / "index.html"
    target.write_text(html, encoding="utf-8")
    print("preview ->", target, f"{target.stat().st_size / 1024:.0f} KB")


TEMPLATE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>行知 TravelMind · 离线预览</title>
<style>
__CSS__
/* 预览页补充 */
.scen{display:flex;gap:8px;flex-wrap:wrap;margin:0 0 14px}
.scen button{border:1px solid var(--line);background:var(--panel-2);border-radius:999px;padding:6px 15px;font-size:12.5px;color:var(--sub)}
.scen button.active{background:rgba(53,194,174,.16);color:var(--jade-2);border-color:rgba(53,194,174,.55);font-weight:700}
.banner{background:rgba(53,194,174,.08);border:1px solid rgba(53,194,174,.28);border-radius:12px;padding:10px 14px;margin-bottom:14px;font-size:12.5px;color:#9FD8CC}
.banner b{color:#7FE7D6}
</style>
</head>
<body>
<header class="topbar">
  <div class="brand">
    <div class="logo">行</div>
    <div>
      <h1>行知 <span>TravelMind</span></h1>
      <p>离线预览页 · 数据由 <code>tools/build_preview.py</code> 真实跑出来</p>
    </div>
  </div>
  <div class="topmeta" id="topmeta"></div>
</header>

<main class="layout" style="grid-template-columns:minmax(0,1fr)">
  <section class="stage">
    <div class="citywall-head"><h2>选一座城市</h2><span>12 城 · 点卡片切换</span></div>
    <div class="citywall" id="citywall"></div>
    <div class="banner">
      这是 <b>静态快照</b>：四个场景的结果在构建时就跑好了，所以不需要后端、不联网。
      要看能对话、能重排、能同步实时价格的完整版，运行 <code>python -m travelmind.server --port 8765</code>。
    </div>
    <div class="scen" id="scen"></div>
    <div class="replycard" id="reply"></div>
    <nav class="tabs" id="tabs">
      <button data-tab="plan" class="active">行程单</button>
      <button data-tab="budget">预算与风险</button>
      <button data-tab="prov">来源核验</button>
      <button data-tab="diff">重规划对比</button>
    </nav>
    <div id="view" class="view"></div>
  </section>
</main>
<footer class="foot">
  <span>行知 TravelMind · 离线预览</span>
  <span id="footstat"></span>
</footer>

<script>
const DATA = __DATA__;
const $ = (s) => document.querySelector(s);
const $$ = (s) => [...document.querySelectorAll(s)];
const DAY_COLORS = ["#0f766e", "#b45309", "#1d4ed8", "#9d174d", "#4d7c0f"];
const fmt = (n) => (n === null || n === undefined ? "-" : Number(n).toLocaleString("zh-CN", {maximumFractionDigits: 0}));
const hhmm = (m) => `${String(Math.floor(m / 60)).padStart(2, "0")}:${String(Math.round(m % 60)).padStart(2, "0")}`;
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
// 高德 URI API：不需要 Key，点开就唤起 App / 网页地图
const amapMarker = (p) => `https://uri.amap.com/marker?position=${p.lon.toFixed(6)},${p.lat.toFixed(6)}&name=${encodeURIComponent(p.name)}&coordinate=gaode&callnative=1&src=travelmind`;
const amapNav = (a, b) => `https://uri.amap.com/navigation?from=${a.lon.toFixed(6)},${a.lat.toFixed(6)},${encodeURIComponent(a.name)}&to=${b.lon.toFixed(6)},${b.lat.toFixed(6)},${encodeURIComponent(b.name)}&mode=car&policy=1&coordinate=gaode&callnative=1&src=travelmind`;
const amapRoute = (pts) => {
  if (pts.length < 2) return amapMarker(pts[0]);
  const via = pts.slice(1, -1).map((p) => `${p.lon.toFixed(6)},${p.lat.toFixed(6)}`).join(";");
  const a = pts[0], b = pts[pts.length - 1];
  return `https://uri.amap.com/navigation?from=${a.lon.toFixed(6)},${a.lat.toFixed(6)},${encodeURIComponent(a.name)}&to=${b.lon.toFixed(6)},${b.lat.toFixed(6)},${encodeURIComponent(b.name)}${via ? `&via=${via}` : ""}&mode=car&policy=1&coordinate=gaode&callnative=1&src=travelmind`;
};

let CUR = DATA.scenarios[0], TAB = "plan";

function setCur(s) {
  CUR = s;
  TAB = "plan";
  $$("#tabs button").forEach((x) => x.classList.toggle("active", x.dataset.tab === "plan"));
  $$(".citycard").forEach((x) => x.classList.toggle("active", x.dataset.key === s.key));
  $$("#scen button").forEach((x) => x.classList.toggle("active", x.dataset.key === s.key));
  render();
}

function boot() {
  const cities = DATA.scenarios;
  const specials = [...DATA.special, DATA.rain];
  $("#citywall").innerHTML = cities.map((s) => `
    <div class="citycard" data-key="${s.key}">
      <img src="${s.img}" alt="${esc(s.label)}地标" loading="lazy">
      
      <div class="cc-body"><div class="cc-name">${esc(s.label)}</div>
      <div class="cc-meta">${esc(s.tag || "")}</div></div>
    </div>`).join("");
  $$(".citycard").forEach((el) => el.onclick = () => {
    const s = cities.find((x) => x.key === el.dataset.key);
    if (s) setCur(s);
  });
  $("#scen").innerHTML = specials.map((s) =>
    `<button data-key="${s.key}">${esc(s.label)}</button>`).join("");
  $$("#scen button").forEach((b) => b.onclick = () => {
    const s = specials.find((x) => x.key === b.dataset.key);
    if (s) setCur(s);
  });
  $$("#tabs button").forEach((b) => b.onclick = () => {
    TAB = b.dataset.tab;
    $$("#tabs button").forEach((x) => x.classList.toggle("active", x === b));
    render();
  });
  $("#topmeta").innerHTML = [
    `<span class="pill"><b>${cities.length}</b> 座城市</span>`,
    `<span class="pill">生成于 <b>${esc((DATA.generated_at || "").slice(0, 16))}</b></span>`,
  ].join("");
  $("#footstat").textContent = "静态快照，不含实时请求";
  render();
}

function render() {
  const p = CUR.plan;
  const req = p.request;
  const cityName = (c) => (c === "guangzhou" ? "广州" : c === "shenzhen" ? "深圳" : c === "beijing" ? "北京"
    : c === "hangzhou" ? "杭州" : c);
  const city = (req.cities && req.cities.length > 1) ? req.cities.map(cityName).join("→") : cityName(req.city);
  $("#reply").innerHTML = `
    <div class="reply-line"><div class="dot"></div><span style="font-weight:700">输入</span></div>
    <div class="reply-line"><div class="dot"></div><span>${esc(CUR.input)}</span></div>
    <div class="reply-line"><div class="dot"></div><span style="font-weight:700">输出</span></div>
    <div class="reply-line"><div class="dot"></div><span>${esc(city)} ${req.days} 天 · ${p.poi_count} 个景点 · 合计 ¥${fmt(p.total_cost)}（预算 ¥${fmt(req.budget)}）</span></div>`;
  $("#view").innerHTML = ({plan: renderPlan, budget: renderBudget, prov: renderProv, diff: renderDiff}[TAB])(p);
  if (TAB === "plan") drawMaps(p);
}

/* ---------- 行程单 ---------- */
function renderPlan(p) {
  const req = p.request, prov = p.provenance_report || {};
  const kpis = [
    ["总花费 / 预算", `¥${fmt(p.total_cost)}<small>/ ${fmt(req.budget)}</small>`],
    ["景点数", `${p.poi_count}<small>个</small>`],
    ["在途时长", `${(p.metrics.active_minutes / 60).toFixed(1)}<small>小时</small>`],
    ["接驳时长", `${(p.metrics.travel_minutes / 60).toFixed(1)}<small>小时</small>`],
    ["来源覆盖", `${((prov.coverage || 0) * 100).toFixed(0)}<small>% 已核验</small>`],
  ];
  return `<div class="kpis">${kpis.map(([k, v]) => `<div class="kpi"><div class="k">${k}</div><div class="v">${v}</div></div>`).join("")}</div>
    <div id="maps"></div>
    <div class="days">${p.days.map(renderDay).join("")}</div>`;
}

function renderDay(day, i) {
  const acts = day.activities || [], w = day.weather || {};
  const idx = (CUR.geo && CUR.geo.index) || {};
  const cost = acts.reduce((s, a) => s + (a.cost || 0), 0);
  let prev = null;
  const rows = acts.map((a) => {
    const tags = [];
    const poi = a.kind === "sight" ? idx[a.poi_id] : null;
    if (a.kind === "sight") {
      if (a.flag) tags.push(`<span class="tag warn">${esc(a.flag)}</span>`);
      if (a.cost === 0) tags.push(`<span class="tag free">免费</span>`);
    }
    let nav = "";
    if (poi) {
      nav = prev ? `<a class="navlink" target="_blank" href="${amapNav(prev, poi)}">导航</a>`
                 : `<a class="navlink" target="_blank" href="${amapMarker(poi)}">地图</a>`;
      prev = poi;
    }
    return `<div class="act ${a.kind}"><div class="t">${hhmm(a.start)}</div>
      <div class="rail"><div class="dot"></div></div>
      <div class="c"><div class="name">${esc(a.title)}${tags.join("")}</div>
      <div class="meta"><span>${hhmm(a.end)} 结束</span>
        ${a.travel_min ? `<span>接驳 ≈${a.travel_min}分·${esc(a.travel_mode)}</span>` : ""}
        ${a.cost ? `<span>¥${fmt(a.cost)}</span>` : ""}${nav}</div></div></div>`;
  }).join("");
  const dayPois = acts.filter((a) => a.kind === "sight" && idx[a.poi_id]).map((a) => idx[a.poi_id]);
  const routeLink = dayPois.length >= 2
    ? ` <a class="navlink" target="_blank" href="${amapRoute(dayPois)}">本日路线</a>` : "";
  return `<div class="day"><div class="day-head">
      <div><div class="d1">Day ${i + 1} · ${day.weekday}</div><div class="d2">${day.day}</div></div>
      <div class="d2">${esc(w.cond || "")} ${w.t_high != null ? `${w.t_low}~${w.t_high}℃` : ""}${routeLink}</div></div>
    <div class="day-body">${rows}
      <div class="meta" style="margin-top:8px;font-size:11.5px;color:#5d6f6b">当日门票 ¥${fmt(cost)} · 在途 ${(day.active_min / 60).toFixed(1)}h</div>
    </div></div>`;
}

/* ---------- 地图 ---------- */
function drawMaps(p) {
  const host = $("#maps");
  if (!host) return;
  host.innerHTML = "";
  const geo = CUR.geo || {points: {}, centers: {}};
  Object.entries(geo.points || {}).forEach(([code, pts]) => {
    if (!pts.length) return;
    const wrap = document.createElement("div");
    wrap.className = "mapwrap";
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    wrap.appendChild(svg);
    host.appendChild(wrap);
    drawCity(svg, pts, (geo.centers[code] || {}).name || code);
  });
}

function drawCity(svg, pts, label) {
  const W = 1000, H = 280, padL = 60, padR = 140, padT = 30, padB = 28;
  const lats = pts.map((p) => p.lat), lons = pts.map((p) => p.lon);
  const minLat = Math.min(...lats), maxLat = Math.max(...lats);
  const minLon = Math.min(...lons), maxLon = Math.max(...lons);
  const spanLat = Math.max(0.03, maxLat - minLat), spanLon = Math.max(0.03, maxLon - minLon);
  const scale = Math.min((W - padL - padR) / spanLon, (H - padT - padB) / spanLat);
  const offX = padL + ((W - padL - padR) - spanLon * scale) / 2;
  const offY = padT + ((H - padT - padB) - spanLat * scale) / 2;
  const x = (lon) => offX + (lon - minLon) * scale;
  const y = (lat) => H - offY - (lat - minLat) * scale;
  let g = `<rect width="${W}" height="${H}" fill="#0A1210"/>`;
  const days = [...new Set(pts.map((p) => p.day))].sort((a, b) => a - b);
  days.forEach((di) => {
    const seg = pts.filter((p) => p.day === di);
    if (seg.length < 2) return;
    g += `<path d="${seg.map((p, i) => `${i ? "L" : "M"}${x(p.lon)},${y(p.lat)}`).join(" ")}"
      fill="none" stroke="${DAY_COLORS[di % 5]}" stroke-width="2" stroke-dasharray="6 5" opacity=".7"/>`;
  });
  pts.forEach((p, i) => {
    const color = DAY_COLORS[p.day % 5];
    g += `<circle cx="${x(p.lon)}" cy="${y(p.lat)}" r="10" fill="#fff" stroke="${color}" stroke-width="2.2"/>
      <text x="${x(p.lon)}" y="${y(p.lat) + 4}" text-anchor="middle" font-size="10" font-weight="700" fill="${color}">${i + 1}</text>
      <text x="${x(p.lon) + 15}" y="${y(p.lat) + 4}" font-size="11" fill="#DCEBE4"
        paint-order="stroke" stroke="#0A1210" stroke-width="3">${esc(p.name.slice(0, 10))}</text>`;
  });
  g += `<text x="${padL - 20}" y="18" font-size="11.5" fill="#7E948C">${esc(label)} · 路线示意（非导航地图）</text>`;
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  svg.style.width = "100%";
  svg.innerHTML = g;
}

/* ---------- 预算 ---------- */
function renderBudget(p) {
  const b = CUR.budget || {};
  const max = Math.max(...p.budget.map((x) => x.amount), 1);
  const bars = p.budget.map((x) => `<div class="bar"><div>${esc(x.category)}</div>
    <div class="track"><div class="fill" style="width:${(x.amount / max * 100).toFixed(1)}%"></div></div>
    <div class="amt">¥${fmt(x.amount)}</div></div>`).join("");
  const rows = p.budget.map((x) => `<tr><td>${esc(x.category)}</td><td>${esc(x.item)}</td>
    <td class="num">¥${fmt(x.amount)}</td><td>${esc(x.basis)}</td><td>${esc(x.prov)}</td></tr>`).join("");
  return `<div class="bars">${bars}</div>
    <div class="risk"><h4>不确定性：蒙特卡洛</h4>
      <p>点估计 <b>¥${fmt(b.base)}</b> · 区间 <b>¥${fmt(b.low)} – ¥${fmt(b.high)}</b> · P90 ¥${fmt(b.p90)}</p>
      <p>超出预算概率 <b>${((b.overrun_prob || 0) * 100).toFixed(0)}%</b></p></div>
    <table style="margin-top:14px"><thead><tr><th>类别</th><th>明细</th><th class="num">金额</th><th>依据</th><th>来源状态</th></tr></thead>
      <tbody>${rows}</tbody></table>`;
}

/* ---------- 来源核验 ---------- */
function renderProv(p) {
  const prov = p.provenance_report || {};
  const rows = [];
  p.days.forEach((d) => d.activities.forEach((a) => { if (a.kind === "sight") rows.push([d.index + 1, a]); }));
  const trs = rows.map(([d, a]) => {
    const warn = (a.flag || "").includes("未核实");
    const badge = warn ? `<span class="badge un">⚠ 未核实</span>`
      : (a.cost > 0 ? `<span class="badge ok">✔ 已核验</span>` : `<span class="badge ok">免费</span>`);
    return `<tr><td>${esc(a.title)}</td><td>Day ${d}</td><td class="num">¥${fmt(a.cost)}</td><td>${badge}</td><td>${esc(a.flag || "—")}</td></tr>`;
  }).join("");
  return `<div class="risk" style="margin-bottom:12px"><h4>数据可信度总览</h4>
      <p>行程涉及 <b>${prov.fields}</b> 个票价/时间字段：已核验 <b>${prov.verified}</b>，未核实 <b>${prov.unverified}</b>，覆盖率 <b>${((prov.coverage || 0) * 100).toFixed(1)}%</b>。</p>
      <p style="color:#6b807c">${esc(prov.disclaimer || "")}</p></div>
    <table><thead><tr><th>景点</th><th>日期</th><th class="num">当日门票</th><th>状态</th><th>标记</th></tr></thead><tbody>${trs}</tbody></table>`;
}

/* ---------- 重规划对比 ---------- */
function renderDiff(p) {
  if (!CUR.before) return `<div style="color:#6b807c;padding:24px 6px">这个场景不是重规划。切到「雨天重排」看新旧对比。</div>`;
  const col = (plan, title) => `<div class="diffcol"><h4>${title} · v${plan.version} · ¥${fmt(plan.total_cost)}</h4>
    <div class="body">${plan.days.map((d, i) => `<div class="drow"><div class="a">D${i + 1}</div>
      <div>${d.activities.filter((x) => x.kind === "sight").map((x) => esc(x.title)).join(" · ") || "—"}</div></div>`).join("")}</div></div>`;
  const rows = (CUR.diff || []).map((x) => `<div class="drow ${x.action}"><div class="a">${x.action_cn}</div>
    <div>第 ${x.day + 1} 天 · ${esc(x.title)} <span style="color:#7c8f8b">${esc(x.detail || "")}</span></div></div>`).join("");
  return `<div style="margin-bottom:12px;font-size:12.8px;color:#3f5c57">触发条件：<b>${esc((CUR.trigger || {}).detail || "")}</b></div>
    <div class="diffgrid">${col(CUR.before, "原方案")}${col(p, "新方案")}</div>
    <h4 style="margin:16px 0 6px;font-size:13px">改动清单</h4>${rows}`;
}

boot();
</script>
</body>
</html>
"""

if __name__ == "__main__":
    main()
