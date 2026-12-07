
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
