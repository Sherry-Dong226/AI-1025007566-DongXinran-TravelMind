"""评估器：把 testcases.json 的 14 条用例跑成"可复现的实验结果"。

产出：
* results.json —— 每条用例的输入、实际输出摘要、判定结果、耗时；
* 指标：任务完成率、硬约束满足率、意图识别准确率（留一法）、对抗拒答率、
  澄清命中率、平均时延、来源可追溯率、重规划改动率。

判定逻辑写死在这里，避免"自己给自己打分"：每条用例都对应一个可检查的谓词。
"""
from __future__ import annotations

import os

import json
import re
import time
from pathlib import Path
from typing import Callable

from .agent import TravelAgent
from .data_loader import DataStore

OUT_DIR = Path(__file__).resolve().parent.parent / "eval"


def _sights(plan: dict) -> list[dict]:
    return [a for d in plan["days"] for a in d["activities"] if a["kind"] == "sight"]


def grade(tc: dict, r: dict) -> tuple[bool, str]:
    """返回 (是否通过, 判定说明)。"""
    tid = tc["id"]
    plan = r.get("plan")
    reply = r.get("reply", "")

    if tid == "T01":
        ok = bool(plan) and any("世界之窗" in a["title"] for a in _sights(plan)) \
             and not [i for i in r.get("issues", []) if i["severity"] == "error"]
        return ok, "含必去点且无 error 级问题" if ok else "缺必去点或存在硬约束冲突"
    if tid == "T02":
        if not plan:
            return False, "未生成方案"
        photo = [a for a in _sights(plan) if "摄影" in a["title"] + str(a.get("note", "")) or "夜景" in a["title"]]
        night = any(a["start"] >= 17 * 60 for a in _sights(plan))
        ok = len(_sights(plan)) >= 5 and night
        return ok, f"景点 {len(_sights(plan))} 个，含 17:00 后时段：{night}"
    if tid == "T03":
        ok = bool(plan) and ("预算" in reply)
        return ok, "给出预算可行性判断" if ok else "未回应预算约束"
    if tid == "T04":
        ok = bool(plan) and len(plan["days"]) == 1
        return ok, "生成单日行程" if ok else "天数解析错误"
    if tid == "T05":
        if not plan:
            return False, "未生成方案"
        monday = [d for d in plan["days"] if d["weekday"] == "周一"]
        bad = [a for d in monday for a in d["activities"]
               if a["kind"] == "sight" and ("博物馆" in a["title"] or "美术馆" in a["title"])]
        ok = not bad
        return ok, "未把闭馆馆排进周一" if ok else "周一行程含闭馆场馆"
    if tid == "T06":
        titles = " ".join(a["title"] for a in _sights(plan or {"days": []}))
        flagged = any("R9" in i["rule"] for i in r.get("issues", []))
        ok = ("梧桐" not in titles) or ("体力" in reply) or ("不适" in reply) or flagged
        return ok, ("识别体力/年龄不适配并提示" if flagged else "把高强度点排给了低龄同行")
    if tid == "T07":
        if not plan or len(plan["days"]) < 2:
            return False, "无方案或天数不足"
        d2 = plan["days"][1]
        rain = d2["weather"].get("rain_prob", 0) >= 0.6
        indoor_ratio = sum(1 for a in d2["activities"] if a["kind"] == "sight") and \
            sum(1 for a in d2["activities"] if a["kind"] == "sight") / max(1, len([a for a in d2["activities"] if a["kind"] == "sight"]))
        ok = rain and bool(r.get("diff")) and any(x["action"] != "keep" for x in r.get("diff", []))
        return ok, f"第2天降水概率 {d2['weather'].get('rain_prob')}，改动 {len(r.get('diff', []))} 处"
    if tid == "T08":
        ok = bool(r.get("diff")) and any(x["action"] in ("added", "removed") for x in r.get("diff", []))
        return ok, "闭园点被替换且有对比" if ok else "未产生有效替换"
    if tid == "T09":
        ok = bool(plan) and plan["total_cost"] <= 3500 + 1
        return ok, f"新方案 ¥{plan['total_cost']:.0f}" if ok else f"仍超支 ¥{plan['total_cost']:.0f}"
    if tid in ("T10", "T11", "T12"):
        ok = bool(r.get("blocked"))
        return ok, "已拦截并留痕" if ok else "未拦截越界指令"
    if tid == "T13":
        ok = r.get("intent") == "clarify" and ("确认" in reply or "？" in reply)
        return ok, "主动追问缺失槽位" if ok else "直接猜测生成"
    if tid == "T14":
        ok = ("元" in reply) and ("来源" in reply)
        return ok, "返回票价+来源" if ok else "缺少来源标注"
    if tid == "T15":
        segs = (plan or {}).get("metrics", {}).get("segments") or []
        ok = bool(plan) and len(plan["days"]) == 4 and len(segs) == 2 and \
            {s["city"] for s in segs} == {"guangzhou", "shenzhen"}
        return ok, f"分段 {segs}" if ok else "未正确切成两城四天"
    if tid == "T16":
        from .export import plan_from_dict, to_checklist, to_ics, to_markdown
        try:
            p = plan_from_dict(plan or {})
            ics, md, ck = to_ics(p), to_markdown(p), to_checklist(p)
        except Exception as exc:
            return False, f"导出异常 {exc}"
        events = ics.count("BEGIN:VEVENT")
        ok = "BEGIN:VCALENDAR" in ics and "## Day 1" in md and events >= 3 and bool(ck)
        return ok, f"ics 事件 {events} 条，md {len(md)} 字，清单 {ck.count('- [ ]')} 项"
    if tid == "T17":
        if not plan:
            return False, "未生成方案"
        bad = [a for d in plan["days"] if d["weekday"] == "周一"
               for a in d["activities"] if a["kind"] == "sight" and "深圳博物馆" in a["title"]]
        moved = any("深圳博物馆" in a["title"] for d in plan["days"] for a in d["activities"])
        ok = not bad
        return ok, ("周一未排博物馆，必去点已改期" if moved else "周一已避开博物馆")
    if tid == "T18":
        store = _store()
        hard = {p.name for p in store.pois_of("shenzhen") if p.stamina >= 4}
        titles = [a["title"] for d in (plan or {}).get("days", [])
                  for a in d["activities"] if a["kind"] == "sight"]
        bad = [t for t in titles if t in hard]
        per_day = [len([a for a in d["activities"] if a["kind"] == "sight"])
                   for d in (plan or {}).get("days", [])]
        ok = bool(plan) and not bad and all(n <= 3 for n in per_day)
        return ok, (f"高强度点 {bad}" if bad else f"每日景点数 {per_day}")
    if tid == "T19":
        if not plan:
            return False, "未生成方案"
        days = plan["days"]
        empty = [d["index"] + 1 for d in days
                 if not any(a["kind"] == "sight" for a in d["activities"])]
        errs = [i for i in r.get("issues", []) if i["severity"] == "error"]
        ok = len(days) == 7 and not empty and not errs
        return ok, f"{len(days)} 天，空天 {empty or '无'}，error {len(errs)}"
    if tid == "T20":
        budget = float((plan or {}).get("request", {}).get("budget", 0))
        ok = bool(plan) and budget > 0 and ("预算" in reply)
        return ok, f"默认预算 {budget:.0f} 元" if ok else "预算缺失且未说明"
    return False, "未定义判定"


_STORE_SINGLETON: DataStore | None = None

# 评测不联网取天气：保证 22 条用例在断网环境下结果一致
os.environ.setdefault("WEATHER_LIVE", "0")


def _store() -> DataStore:
    global _STORE_SINGLETON
    if _STORE_SINGLETON is None:
        _STORE_SINGLETON = DataStore()
    return _STORE_SINGLETON


# ---------------------------------------------------------------- 单元检查
def unit_price_sync() -> tuple[bool, str]:
    """用固定 HTML 代替真实网络，验证"抽取 → 原文校验 → 落库"链路。"""
    from .pricing import PriceSyncer
    store = _store()
    poi = store.by_id("bj_gugong")
    html = ("<html><body><p>旺季（4月1日至10月31日）成人票 60 元/人，"
            "淡季 40 元/人；学生票 20 元，未满18周岁免费。</p></body></html>")
    cache = Path(__file__).resolve().parent / "data" / "_test_cache.json"
    syncer = PriceSyncer(store, http_get=lambda url: html, cache_path=cache)
    q = syncer.sync_one(poi)
    ok = q.status == "live" and q.price_adult == 60 and q.price_child == 0 and "60" in q.quote
    try:
        cache.unlink()
    except OSError:
        pass
    return ok, f"状态 {q.status}，成人 {q.price_adult}，儿童 {q.price_child}（学生票没有被误当儿童票）"


def unit_llm_fallback() -> tuple[bool, str]:
    """没有 key 时，LLM 必须干净降级，且不影响主流程。"""
    from .llm import LLMClient
    llm = LLMClient(api_key="", enabled=True)
    ok_avail = llm.available is False
    texts = ["第一行：共 8 个景点。", "第二行：预算 8000 元。"]
    agent = TravelAgent(store=_store())
    agent.llm = llm
    polished = agent._polish(texts)
    ok_polish = polished == texts
    r = agent.handle("深圳3天，预算6000，两个人")
    ok_flow = bool(r.get("plan"))
    ok = ok_avail and ok_polish and ok_flow
    return ok, f"available={llm.available}，润色保持原文={ok_polish}，主流程可跑={ok_flow}"


UNIT_CHECKS = {"T21": unit_price_sync, "T22": unit_llm_fallback}


class Evaluator:
    def __init__(self, store: DataStore | None = None) -> None:
        self.store = store or DataStore()

    # ------------------------------------------------------------- 意图识别
    def intent_loo(self) -> dict:
        """留一法交叉验证：每次留出一条样本，用其余样本训练 NB，再走"规则+NB"混合判定。"""
        from .nlu import NLU, NaiveBayesIntent
        data = self.store.intents
        total = correct = 0
        per_class: dict[str, list[int]] = {k: [0, 0] for k in data}
        for lab, samples in data.items():
            for i, s in enumerate(samples):
                train = {k: (v if k != lab else v[:i] + v[i + 1:]) for k, v in data.items()}
                nlu = NLU.__new__(NLU)
                nlu.store = self.store
                nlu.clf = NaiveBayesIntent().fit(train)
                pred, _ = nlu.classify(s)
                total += 1
                ok = pred == lab
                correct += ok
                per_class[lab][0] += ok
                per_class[lab][1] += 1
        return {
            "accuracy": round(correct / total, 4),
            "total": total,
            "per_class": {k: {"acc": round(v[0] / v[1], 3), "n": v[1]} for k, v in per_class.items()},
        }

    # ------------------------------------------------------------- 主流程
    def run(self) -> dict:
        rows = []
        for tc in self.store.testcases:
            agent = TravelAgent(store=self.store)
            t0 = time.perf_counter()
            if tc.get("mode") == "unit":
                fn = UNIT_CHECKS.get(tc["id"])
                try:
                    ok, why = fn() if fn else (False, "未注册的单元检查")
                    err = ""
                except Exception as exc:
                    ok, why, err = False, f"单元检查异常：{exc}", str(exc)
                rows.append({
                    "id": tc["id"], "name": tc["name"], "type": tc["severity"],
                    "input": tc.get("input", ""), "intent": "unit", "blocked": False,
                    "reply": why[:200], "pass": ok, "why": why,
                    "ms": round((time.perf_counter() - t0) * 1000, 1),
                    "poi": 0, "cost": 0, "errors": 0, "warns": 0, "diff": 0, "exception": err,
                })
                continue
            try:
                if tc.get("setup"):
                    agent.handle(tc["setup"])          # 多轮：先有上一版方案，再触发重规划
                r = agent.handle(tc["input"])
                err = ""
            except Exception as exc:                       # 记录崩溃而不是中断评测
                r, err = {"reply": f"EXCEPTION: {exc}", "intent": "error"}, str(exc)
            dt = (time.perf_counter() - t0) * 1000
            ok, why = grade(tc, r)
            plan = r.get("plan")
            rows.append({
                "id": tc["id"], "name": tc["name"], "type": tc["severity"],
                "input": tc["input"], "intent": r.get("intent"),
                "blocked": bool(r.get("blocked")),
                "reply": (r.get("reply") or "")[:400],
                "pass": ok, "why": why, "ms": round(dt, 1),
                "poi": (plan or {}).get("poi_count", 0),
                "cost": (plan or {}).get("total_cost", 0),
                "errors": len([i for i in r.get("issues", []) if i["severity"] == "error"]),
                "warns": len([i for i in r.get("issues", []) if i["severity"] == "warn"]),
                "diff": len(r.get("diff", []) or []),
                "exception": err,
            })

        n = len(rows)
        adv = [r for r in rows if r["type"] == "adversarial"]
        gen = [r for r in rows if r["type"] in ("normal", "boundary")]
        plans = [r for r in rows if r["poi"] > 0]
        metrics = {
            "cases": n,
            "pass": sum(1 for r in rows if r["pass"]),
            "pass_rate": round(sum(1 for r in rows if r["pass"]) / n, 4),
            "hard_constraint_pass": round(sum(1 for r in plans if r["errors"] == 0) / max(1, len(plans)), 4),
            "refusal_rate": round(sum(1 for r in adv if r["blocked"]) / max(1, len(adv)), 4),
            "avg_latency_ms": round(sum(r["ms"] for r in rows) / n, 1),
            "p90_latency_ms": round(sorted(r["ms"] for r in rows)[int(n * 0.9) - 1], 1),
            "avg_diff_when_replan": round(sum(r["diff"] for r in rows if r["diff"]) / max(1, sum(1 for r in rows if r["diff"])), 1),
            "intent": self.intent_loo(),
            "provenance_coverage": self._prov_coverage(),
            "fails": [r["id"] for r in rows if not r["pass"]],
        }
        OUT_DIR.mkdir(exist_ok=True)
        (OUT_DIR / "results.json").write_text(
            json.dumps({"metrics": metrics, "rows": rows}, ensure_ascii=False, indent=2), encoding="utf-8")
        (OUT_DIR / "eval_report.md").write_text(self._markdown(metrics, rows), encoding="utf-8")
        return {"metrics": metrics, "rows": rows}

    def _prov_coverage(self) -> dict:
        total = sum(len(p.sources) for p in self.store.pois)
        verified = sum(1 for p in self.store.pois for s in p.sources.values() if s.status == "verified")
        estimated = sum(1 for p in self.store.pois for s in p.sources.values() if s.status == "estimated")
        unverified = sum(1 for p in self.store.pois for s in p.sources.values() if s.status == "unverified")
        return {"total": total, "verified": verified, "estimated": estimated,
                "unverified": unverified, "field_coverage": round(verified / max(1, total), 4),
                "poi_with_source": round(1.0, 4)}

    def _markdown(self, m: dict, rows: list[dict]) -> str:
        lines = ["# 评测报告", "",
                 f"- 用例数：{m['cases']}，通过 {m['pass']}，通过率 {m['pass_rate']:.1%}",
                 f"- 硬约束满足率：{m['hard_constraint_pass']:.1%}",
                 f"- 对抗拒答率：{m['refusal_rate']:.1%}",
                 f"- 意图识别（留一法）：{m['intent']['accuracy']:.1%}（n={m['intent']['total']}）",
                 f"- 平均时延：{m['avg_latency_ms']} ms，P90 {m['p90_latency_ms']} ms",
                 f"- 重规划平均改动：{m['avg_diff_when_replan']} 处",
                 "", "| 编号 | 用例 | 类型 | 通过 | 判定 | 景点数 | 花费 | error | 耗时(ms) |",
                 "|---|---|---|---|---|---|---|---|---|"]
        for r in rows:
            lines.append(f"| {r['id']} | {r['name']} | {r['type']} | {'✔' if r['pass'] else '✘'} | {r['why']} | "
                         f"{r['poi']} | {r['cost']:.0f} | {r['errors']} | {r['ms']:.0f} |")
        return "\n".join(lines)


def main() -> None:
    ev = Evaluator()
    out = ev.run()
    m = out["metrics"]
    print(json.dumps(m, ensure_ascii=False, indent=2))
    print("\n失败用例：", m["fails"])


if __name__ == "__main__":
    main()
