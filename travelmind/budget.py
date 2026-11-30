"""不确定性处理：预算区间估计与蒙特卡洛超支概率。

课程知识点落点："不确定性推理"——用分布/区间表达"价格不确定"，输出的是
"超支概率 P(总花费 > 预算)"，而不是一个假装精确的数字。
"""
from __future__ import annotations

import random
from typing import Optional

from .models import BudgetLine, Plan, TripRequest

VARIANCE = {
    "门票": 0.20,
    "住宿": 0.15,
    "餐饮": 0.18,
    "大交通": 0.15,
    "市内交通": 0.25,
    "弹性预备金": 0.0,
}


def range_of(line: BudgetLine) -> tuple[float, float]:
    v = VARIANCE.get(line.category, 0.1)
    if "⚠" not in (line.prov or "") and "门票" in line.category:
        v = 0.05
    return line.amount * (1 - v), line.amount * (1 + v)


def summarize(plan: Plan, req: TripRequest, n: int = 4000, seed: int = 7) -> dict:
    rnd = random.Random(seed)
    categories: dict[str, float] = {}
    for b in plan.budget:
        categories[b.category] = categories.get(b.category, 0) + b.amount
    low = sum(range_of(b)[0] for b in plan.budget)
    high = sum(range_of(b)[1] for b in plan.budget)
    base = sum(b.amount for b in plan.budget)

    over = 0
    samples = []
    for _ in range(n):
        total = 0.0
        for b in plan.budget:
            lo, hi = range_of(b)
            if b.category == "弹性预备金":
                total += b.amount * rnd.uniform(0.5, 1.6)
                continue
            # 三角分布：以标价为众数，区间为上下界
            total += rnd.triangular(lo, hi, b.amount)
        samples.append(total)
        if total > req.budget:
            over += 1
    samples.sort()
    return {
        "base": round(base, 0),
        "low": round(low, 0),
        "high": round(high, 0),
        "p50": round(samples[len(samples) // 2], 0),
        "p90": round(samples[int(len(samples) * 0.9)], 0),
        "overrun_prob": round(over / n, 3),
        "by_category": {k: round(v, 0) for k, v in categories.items()},
        "budget": req.budget,
        "headroom": round(req.budget - base, 0),
        "note": "区间来自未核实价格的先验波动；P90 表示 90% 概率总花费不超过该值",
    }
