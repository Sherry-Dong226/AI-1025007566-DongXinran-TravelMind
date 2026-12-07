# -*- coding: utf-8 -*-
"""构建"浏览器内运行"的完整版页面（Pyodide）。

思路：本项目后端是纯标准库 Python，所以可以把整个 travelmind 包 + 数据
打成 zip，交给 Pyodide 在浏览器里跑——不需要服务器、不需要账号，
直接挂 GitHub Pages 就有永久地址。

产物：preview/app/（发布到 gh-pages 的 /app/ 路径）
    index.html   前端页面（与本地版同一套 UI）
    app.js       UI 逻辑（原样复用，靠 boot.js 里的 fetch 垫片接管 /api/*）
    style.css    样式（原样复用）
    img/cities/  城市图
    tm.zip       travelmind 包 + 数据
    boot.js      Pyodide 加载器 + Python 侧 API 桥
"""
from __future__ import annotations

import shutil
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
OUT = ROOT / "preview" / "app"

BOOT_JS = r"""
/* Pyodide 垫片：把 /api/* 的 fetch 转给浏览器里的 Python */
(() => {
  const CDN = "https://cdn.jsdelivr.net/pyodide/v0.26.4/full/";
  const status = document.createElement("div");
  status.id = "boot-status";
  status.innerHTML = "正在把 Python 运行时载入浏览器（首次约 5–10 秒）…";
  status.style.cssText = "position:fixed;left:50%;bottom:18px;transform:translateX(-50%);z-index:99;" +
    "padding:9px 16px;border-radius:999px;font:12.5px/1.6 system-ui;background:rgba(9,16,14,.92);" +
    "color:#9FD8CC;border:1px solid rgba(53,194,174,.45);box-shadow:0 12px 30px -12px #000";
  document.addEventListener("DOMContentLoaded", () => document.body.appendChild(status));

  const PY_BOOT = `
import json
from travelmind.server import Handler, _meta, DEMOS

_agent = Handler._run

def api(path, payload_json):
    p = json.loads(payload_json or "{}")
    if path.startswith("/api/meta"):
        return json.dumps(_meta(), ensure_ascii=False)
    if path.startswith("/api/llm/status"):
        return json.dumps({"llm": {"available": False, "model": "浏览器内运行"},
                           "price": {"live": 0, "cached_pois": 0, "ttl_hours": 24}},
                          ensure_ascii=False)
    if path.startswith("/api/demo"):
        name = path.split("name=")[-1] if "name=" in path else "family"
        steps = DEMOS.get(name, DEMOS["family"])
        return json.dumps(_agent(steps), ensure_ascii=False)
    if path.startswith("/api/chat"):
        return json.dumps(_agent([p.get("text", "")]), ensure_ascii=False)
    if path.startswith("/api/export"):
        from travelmind.export import plan_from_dict, to_checklist, to_ics, to_markdown
        plan = plan_from_dict(p.get("plan") or {})
        fmt = p.get("fmt", "md")
        body = {"ics": to_ics, "md": to_markdown, "checklist": to_checklist}[fmt](plan)
        return json.dumps({"body": body}, ensure_ascii=False)
    if path.startswith("/api/price/sync"):
        return json.dumps({"error": "浏览器版不联网抓取，实时价格请在本机运行时使用"}, ensure_ascii=False)
    return json.dumps({"error": "unknown endpoint"}, ensure_ascii=False)
`;

  async function load() {
    if (!window.loadPyodide) {
      await new Promise((res, rej) => {
        const s = document.createElement("script");
        s.src = CDN + "pyodide.js";
        s.onload = res;
        s.onerror = () => rej(new Error("Pyodide CDN 加载失败"));
        document.head.appendChild(s);
      });
    }
    const py = await window.loadPyodide({ indexURL: CDN });
    // Pyodide 默认不带 ssl，而 urllib 会 import 它；显式装上，否则 travelmind 导入即失败
    await py.loadPackage(["ssl"]);
    const buf = new Uint8Array(await (await fetch("tm.zip")).arrayBuffer());
    py.FS.writeFile("/tmp/tm.zip", buf);
    await py.runPythonAsync(`
import sys, zipfile
zipfile.ZipFile('/tmp/tm.zip').extractall('/home/pyodide')
sys.path.insert(0, '/home/pyodide')
`);
    await py.runPythonAsync(PY_BOOT);
    window.__TM_API = py.globals.get("api");
    return py;
  }

  window.TM_READY = load().then(() => {
    status.innerHTML = "✔ 已在浏览器内启动完整求解器（无服务器）";
    setTimeout(() => status.remove(), 2600);
    return true;
  }).catch((e) => {
    status.innerHTML = "✖ 启动失败：" + e.message + "（可双击仓库里的 启动.bat 本地运行）";
    status.style.borderColor = "#A8322A";
    status.style.color = "#E37F76";
    throw e;
  });

  const realFetch = window.fetch.bind(window);
  window.fetch = async (url, opts = {}) => {
    const u = String(url);
    if (!u.startsWith("/api/")) return realFetch(url, opts);
    await window.TM_READY;
    const payload = opts.body ? String(opts.body) : "{}";
    let text;
    try {
      text = window.__TM_API(u, payload);
    } catch (e) {
      text = JSON.stringify({ error: "python error: " + e.message });
    }
    if (u.includes("/api/export")) {
      const d = JSON.parse(text);
      text = d.body || text;
    }
    return {
      ok: true,
      status: 200,
      json: async () => JSON.parse(text),
      text: async () => text,
    };
  };
})();
"""


def build_zip() -> Path:
    target = OUT / "tm.zip"
    if target.exists():
        target.unlink()
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for f in sorted((ROOT / "travelmind").rglob("*.py")):
            z.write(f, f.relative_to(ROOT).as_posix())
        for f in sorted((ROOT / "travelmind" / "data").glob("*.json")):
            z.write(f, f.relative_to(ROOT).as_posix())
    return target


def main() -> None:
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True)
    (OUT / "img" / "cities").mkdir(parents=True)

    # 前端三件套原样复用
    for name in ("style.css", "app.js"):
        shutil.copy2(WEB / name, OUT / name)
    # app.js 里图片用的是绝对路径 /img/cities/…，在 /app/ 子目录下会 404，
    # 改成相对路径（app/img/cities 已经一起复制过去）
    appjs = (OUT / "app.js").read_text(encoding="utf-8")
    (OUT / "app.js").write_text(appjs.replace("/img/cities/", "img/cities/"), encoding="utf-8")
    for f in (WEB / "img" / "cities").glob("*.jpg"):
        shutil.copy2(f, OUT / "img" / "cities" / f.name)

    # 页面：把 boot.js 插到 app.js 之前
    html = (WEB / "index.html").read_text(encoding="utf-8")
    html = html.replace('<link rel="stylesheet" href="/style.css">', '<link rel="stylesheet" href="style.css">')
    html = html.replace('<script src="/app.js"></script>',
                        '<script src="boot.js"></script>\n<script src="app.js"></script>')
    html = html.replace("行知 TravelMind · 多约束旅游规划智能体",
                        "行知 TravelMind · 浏览器版（无需服务器）")
    html = html.replace("多约束旅游规划智能体 · 十二城 · 来源可核验",
                        "浏览器内运行 · 十二城 · 来源可核验（实时抓价/大模型需本地运行）")
    (OUT / "index.html").write_text(html, encoding="utf-8")
    (OUT / "boot.js").write_text(BOOT_JS, encoding="utf-8")

    z = build_zip()
    total = sum(f.stat().st_size for f in OUT.rglob("*") if f.is_file())
    print(f"static app -> {OUT}")
    print(f"  tm.zip {z.stat().st_size / 1024:.0f} KB, total {total / 1024 / 1024:.2f} MB")


if __name__ == "__main__":
    main()
