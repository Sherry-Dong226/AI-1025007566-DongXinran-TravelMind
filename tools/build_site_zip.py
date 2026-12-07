# -*- coding: utf-8 -*-
"""打包一个"拖到 Netlify 就能用"的静态站点。

原理：本项目后端是纯标准库 Python，用 Pyodide 把整个 travelmind 包塞进浏览器，
前端仍是同一套 HTML/CSS/JS，只是把 /api/* 的 fetch 转给浏览器里的 Python。
Netlify Drop 只托管静态文件，所以这是"无服务器也能交互"的唯一做法。

产物：
    dist/site/               可直接拖拽的站点目录
    dist/行知TravelMind_网站.zip   ← 拖这个到 app.netlify.com/drop
"""
from __future__ import annotations

import shutil
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
DIST = ROOT.parent / "dist"
SITE = DIST / "site"

CACHE = "5"          # 改一次加一，避免浏览器拿到旧的 app.js

BOOT_JS = r"""
/* 把 /api/* 的 fetch 转给浏览器里的 Python（Pyodide） */
(() => {
  const CDNS = [
    "https://cdn.jsdelivr.net/pyodide/v0.26.4/full/",
    "https://unpkg.com/pyodide@0.26.4/",
  ];
  const bar = document.createElement("div");
  bar.innerHTML = "正在把 Python 求解器载入浏览器（首次约 5–10 秒，之后走缓存）…";
  bar.style.cssText = "position:fixed;left:50%;bottom:18px;transform:translateX(-50%);z-index:999;" +
    "padding:9px 16px;border-radius:999px;font:12.5px/1.6 system-ui;background:rgba(9,16,14,.94);" +
    "color:#9FD8CC;border:1px solid rgba(53,194,174,.45);max-width:90vw;text-align:center";
  const addBar = () => document.body && document.body.appendChild(bar);
  if (document.body) addBar(); else document.addEventListener("DOMContentLoaded", addBar);

  const PY_BOOT = [
    "import json",
    "from travelmind.server import Handler, _meta, DEMOS",
    "_run = Handler._run",
    "",
    "def api(path, payload_json):",
    "    p = json.loads(payload_json or '{}')",
    "    if path.startswith('/api/meta'):",
    "        return json.dumps(_meta(), ensure_ascii=False)",
    "    if path.startswith('/api/llm/status'):",
    "        return json.dumps({'llm': {'available': False, 'model': '浏览器内运行'},",
    "                           'price': {'live': 0, 'cached_pois': 0, 'ttl_hours': 24}}, ensure_ascii=False)",
    "    if path.startswith('/api/demo'):",
    "        name = path.split('name=')[-1] if 'name=' in path else 'family'",
    "        return json.dumps(_run(DEMOS.get(name, DEMOS['family'])), ensure_ascii=False)",
    "    if path.startswith('/api/chat'):",
    "        return json.dumps(_run([p.get('text', '')]), ensure_ascii=False)",
    "    if path.startswith('/api/export'):",
    "        from travelmind.export import plan_from_dict, to_checklist, to_ics, to_markdown",
    "        plan = plan_from_dict(p.get('plan') or {})",
    "        body = {'ics': to_ics, 'md': to_markdown, 'checklist': to_checklist}[p.get('fmt', 'md')](plan)",
    "        return json.dumps({'body': body}, ensure_ascii=False)",
    "    if path.startswith('/api/price/sync'):",
    "        return json.dumps({'error': '静态版不联网抓取；实时价格请在本机运行时使用'}, ensure_ascii=False)",
    "    return json.dumps({'error': 'unknown endpoint'}, ensure_ascii=False)",
    "",
  ].join("\n");

  async function pickCdn() {
    for (const base of CDNS) {
      try {
        await new Promise((res, rej) => {
          const s = document.createElement("script");
          s.src = base + "pyodide.js";
          s.onload = res;
          s.onerror = () => rej(new Error(base));
          document.head.appendChild(s);
        });
        if (window.loadPyodide) return base;
      } catch (e) { /* 换下一个 CDN */ }
    }
    throw new Error("Pyodide CDN 均不可达");
  }

  async function load() {
    const base = await pickCdn();
    const py = await window.loadPyodide({ indexURL: base });
    await py.loadPackage(["ssl"]);                 // urllib 依赖 ssl
    const buf = new Uint8Array(await (await fetch("tm.zip")).arrayBuffer());
    py.FS.writeFile("/tmp/tm.zip", buf);
    await py.runPythonAsync([
      "import sys, zipfile",
      "zipfile.ZipFile('/tmp/tm.zip').extractall('/home/pyodide')",
      "sys.path.insert(0, '/home/pyodide')",
    ].join("\n"));
    await py.runPythonAsync(PY_BOOT);
    window.__TM_API = py.globals.get("api");
  }

  /* ---------------- 高德 Web Key（同样只存在本机 localStorage） ---------------- */
  const AMAP_KEY_STORE = "tm_amap_key";
  const AMAP_SEC_STORE = "tm_amap_sec";
  const getAmapKey = () => (localStorage.getItem(AMAP_KEY_STORE) || "").trim();
  const getAmapSec = () => (localStorage.getItem(AMAP_SEC_STORE) || "").trim();

  function mountAmapButton() {
    const host = document.getElementById("topmeta");
    if (!host) return;
    const b = document.createElement("button");
    b.style.cssText = "padding:5px 11px;border-radius:999px;font-size:11.5px;cursor:pointer;" +
      "background:rgba(255,255,255,.03);border:1px solid #223029;color:#93A69E";
    const paint = () => {
      const on = !!getAmapKey();
      b.textContent = on ? "高德底图（本机）" : "配置高德";
      b.style.color = on ? "#5CD8C5" : "#93A69E";
      b.style.borderColor = on ? "rgba(53,194,174,.55)" : "#223029";
    };
    b.onclick = () => {
      const k = prompt("填入高德 Web 端 Key（只存本机 localStorage；留空清除）。\n申请：console.amap.com → 应用管理 → 新建 Web 端 Key", getAmapKey());
      if (k === null) return;
      localStorage.setItem(AMAP_KEY_STORE, k.trim());
      const s = prompt("（可选）安全密钥 securityJsCode，没有就留空：", getAmapSec());
      if (s !== null) localStorage.setItem(AMAP_SEC_STORE, s.trim());
      paint();
      if (k.trim()) location.reload();
    };
    host.appendChild(b);
    paint();
  }
  if (document.body) mountAmapButton(); else document.addEventListener("DOMContentLoaded", mountAmapButton);

  /* ---------------- 浏览器直连 DeepSeek（Key 只存在本机 localStorage） ---------------- */
  const KEY_STORE = "tm_llm_key";
  const MODEL = "deepseek-chat";
  const getKey = () => (localStorage.getItem(KEY_STORE) || "").trim();
  const digits = (s) => (String(s).match(/\\d+/g) || []).join(",");

  async function dsChat(messages, { temperature = 0.4, max_tokens = 600 } = {}) {
    const key = getKey();
    if (!key) throw new Error("no key");
    const r = await realFetch("https://api.deepseek.com/chat/completions", {
      method: "POST",
      headers: { "Content-Type": "application/json", Authorization: "Bearer " + key },
      body: JSON.stringify({ model: MODEL, messages, temperature, max_tokens, stream: false }),
    });
    if (!r.ok) throw new Error("HTTP " + r.status);
    const d = await r.json();
    return (d.choices && d.choices[0] && d.choices[0].message.content || "").trim();
  }

  window.TM_LLM = {
    get available() { return !!getKey(); },
    model: MODEL,
    setKey(k) { k ? localStorage.setItem(KEY_STORE, k.trim()) : localStorage.removeItem(KEY_STORE); },
    async polish(text) {
      if (!text || !getKey()) return text;
      try {
        const sys = "你是中文编辑。把下面的行程说明改得更口语、更自然，但必须满足：" +
          "1) 不得新增或修改任何数字、金额、时间、地名；2) 不得添加原文没有的承诺；" +
          "3) 长度与原文相近；4) 直接输出正文，不要解释。";
        const out = await dsChat([{ role: "system", content: sys }, { role: "user", content: text }],
                                 { temperature: 0.4, max_tokens: 700 });
        // 数字集合必须完全一致，否则退回原句
        return (out && digits(out) === digits(text)) ? out : text;
      } catch (e) {
        return text;
      }
    },
  };

  function mountLlmButton() {
    const host = document.getElementById("topmeta");
    if (!host) return;
    const b = document.createElement("button");
    b.id = "llm-btn";
    b.style.cssText = "padding:5px 11px;border-radius:999px;font-size:11.5px;cursor:pointer;" +
      "background:rgba(255,255,255,.03);border:1px solid #223029;color:#93A69E";
    const paint = () => {
      b.textContent = window.TM_LLM.available ? "LLM " + MODEL + "（本机）" : "配置 LLM";
      b.style.color = window.TM_LLM.available ? "#5CD8C5" : "#93A69E";
      b.style.borderColor = window.TM_LLM.available ? "rgba(53,194,174,.55)" : "#223029";
    };
    b.onclick = () => {
      const cur = getKey();
      const v = prompt("填入 DeepSeek API Key（只保存在你这台浏览器的 localStorage，不会上传到任何服务器；留空则清除）：", cur ? cur.slice(0, 8) + "..." : "");
      if (v === null) return;
      window.TM_LLM.setKey(v.trim());
      paint();
    };
    host.appendChild(b);
    paint();
  }
  if (document.body) mountLlmButton(); else document.addEventListener("DOMContentLoaded", mountLlmButton);

  window.TM_READY = load().then(() => {
    bar.innerHTML = "✔ 已在本机浏览器内启动完整求解器（无需服务器）";
    setTimeout(() => bar.remove(), 2500);
  }).catch((e) => {
    bar.innerHTML = "✖ 启动失败：" + e.message + "　可改用仓库里的 启动.bat 在本机运行";
    bar.style.borderColor = "#A8322A";
    bar.style.color = "#E37F76";
  });

  const realFetch = window.fetch.bind(window);
  window.fetch = async (url, opts = {}) => {
    const u = String(url);
    if (!u.startsWith("/api/")) return realFetch(url, opts);
    // /api/meta：把本机配置的高德 Key 注入进去，前端据此决定是否加载真底图
    if (u.startsWith("/api/meta")) {
      await window.TM_READY;
      let body;
      try {
        body = window.__TM_API(u, "{}");
      } catch (e) {
        body = JSON.stringify({ error: "python: " + e.message });
      }
      try {
        const d = JSON.parse(body);
        d.amap = { enabled: !!getAmapKey(), key: getAmapKey(), security_code: getAmapSec(), version: "2.0" };
        body = JSON.stringify(d);
      } catch (e) { /* 原样返回 */ }
      return { ok: true, status: 200, json: async () => JSON.parse(body), text: async () => body };
    }
    // 状态接口直接由前端回答：Key 存在与否只有浏览器知道
    if (u.startsWith("/api/llm/status")) {
      const body = JSON.stringify({
        llm: { available: window.TM_LLM.available, model: window.TM_LLM.model },
        price: { live: 0, cached_pois: 0, ttl_hours: 24 },
      });
      return { ok: true, status: 200, json: async () => JSON.parse(body), text: async () => body };
    }
    await window.TM_READY;
    let text;
    try {
      text = window.__TM_API(u, opts.body ? String(opts.body) : "{}");
    } catch (e) {
      text = JSON.stringify({ error: "python: " + e.message });
    }
    if (u.includes("/api/export")) {
      try { text = JSON.parse(text).body || text; } catch (e) { /* 保底 */ }
    }
    // /api/chat：若配置了 Key，用 DeepSeek 把回复润色一遍（数字不一致会自动退回原文）
    if (u.startsWith("/api/chat") && window.TM_LLM.available) {
      try {
        const d = JSON.parse(text);
        if (d && d.reply) {
          d.reply_raw = d.reply;
          d.reply = await window.TM_LLM.polish(d.reply);
          d.llm_polished = d.reply !== d.reply_raw;
          text = JSON.stringify(d);
        }
      } catch (e) { /* 保持原文 */ }
    }
    return { ok: true, status: 200, json: async () => JSON.parse(text), text: async () => text };
  };
})();
"""


def build() -> Path:
    if SITE.exists():
        shutil.rmtree(SITE)
    (SITE / "img" / "cities").mkdir(parents=True)

    # 前端：样式与脚本改成相对路径，并加版本号绕开缓存
    shutil.copy2(WEB / "style.css", SITE / "style.css")
    appjs = (WEB / "app.js").read_text(encoding="utf-8").replace("/img/cities/", "img/cities/")
    (SITE / "app.js").write_text(appjs, encoding="utf-8")

    for f in (WEB / "img" / "cities").glob("*.jpg"):
        shutil.copy2(f, SITE / "img" / "cities" / f.name)

    html = (WEB / "index.html").read_text(encoding="utf-8")
    html = html.replace('href="/style.css"', f'href="style.css?v={CACHE}"')
    html = html.replace('<script src="/app.js"></script>',
                        f'<script src="boot.js?v={CACHE}"></script>\n<script src="app.js?v={CACHE}"></script>')
    html = html.replace("行知 TravelMind · 多约束旅游规划智能体",
                        "行知 TravelMind · 在线体验版")
    html = html.replace("多约束旅游规划智能体 · 十二城 · 来源可核验",
                        "浏览器内运行 · 十二城 · 来源可核验（实时抓价/大模型需本机运行）")
    (SITE / "index.html").write_text(html, encoding="utf-8")
    (SITE / "boot.js").write_text(BOOT_JS, encoding="utf-8")

    # Python 包 + 数据
    with zipfile.ZipFile(SITE / "tm.zip", "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for f in sorted((ROOT / "travelmind").rglob("*.py")):
            z.write(f, f.relative_to(ROOT).as_posix())
        for f in sorted((ROOT / "travelmind" / "data").glob("*.json")):
            z.write(f, f.relative_to(ROOT).as_posix())

    (SITE / "README.txt").write_text(
        "行知 TravelMind 在线体验版\n"
        "========================\n\n"
        "这是一个纯静态站点：Python 求解器由 Pyodide 在浏览器里运行，\n"
        "因此可以托管在任何静态空间（Netlify / Vercel / GitHub Pages / 对象存储）。\n\n"
        "能做什么：改需求、生成行程、12 条约束校验、预算蒙特卡洛、\n"
        "雨天/闭馆/预算重排、来源核验、导出 ics/md、高德导航、12 城切换。\n"
        "不能做什么：实时抓取票价（浏览器跨域限制）、调用大模型（密钥不能放进公开页）。\n\n"
        "本地预览：把本目录用任意静态服务器打开即可，例如\n"
        "    python -m http.server 8080\n",
        encoding="utf-8")

    # 打包
    DIST.mkdir(parents=True, exist_ok=True)
    zip_path = DIST / "行知TravelMind_网站.zip"
    if zip_path.exists():
        zip_path.unlink()
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for f in sorted(SITE.rglob("*")):
            if f.is_file():
                z.write(f, f.relative_to(SITE).as_posix())
    return zip_path


if __name__ == "__main__":
    p = build()
    size = p.stat().st_size / 1024 / 1024
    files = len([f for f in SITE.rglob("*") if f.is_file()])
    print(f"site -> {SITE}  ({files} 个文件)")
    print(f"zip  -> {p}  ({size:.2f} MB)")
