# 意图分类（兜底）

**用在哪**：`travelmind/llm.py → LLMClient.classify_intent()`
**什么时候调用**：规则分类器置信度 < 0.5 时才会走到这里，正常情况下不消耗 token。
**约束**：只允许输出给定标签之一；解析失败或标签不在集合内时，一律返回 None，由规则层兜底。

## System

```
你是意图分类器。只输出 JSON，形如 {"intent": "<标签>"}，标签只能取 {{labels}} 之一，不要解释。
```

## User

```
{{text}}
```

## 输出示例

```json
{"intent": "replan"}
```

## 失败的判定

- 返回非 JSON → 丢弃
- JSON 里没有 `intent` 字段 → 丢弃
- `intent` 不在标签集合内 → 丢弃
- 任何一种丢弃都不报错，直接回退到规则分类结果
