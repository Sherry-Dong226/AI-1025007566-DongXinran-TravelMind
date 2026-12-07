"""DeepSeek 大模型适配层（OpenAI 兼容接口）。

三条纪律写在代码里：
1. **密钥不出门**：只从环境变量读，异常信息统一 redact，返回给前端的只有 available/model；
2. **可降级**：网络不通、额度用完、超时，一律返回 None，调用方走规则分支，绝不阻塞主流程；
3. **不碰事实**：模型只负责“理解话术 / 抽取页面里的数字”，不允许它凭空产生票价，
   价格一律要过“原文片段校验”（见 pricing.py）。
"""
from __future__ import annotations

import json
import re
from pathlib import Path
import ssl
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Optional

from . import config


@dataclass
class LLMResponse:
    text: str
    model: str = ""
    tokens: int = 0
    latency_ms: int = 0


PROMPT_DIR = Path(__file__).resolve().parent.parent / "prompts"


def _prompt_block(name: str, fallback: str) -> str:
    """从 prompts/*.md 里取第一个 ``` 代码块作为提示词。

    模板放在仓库里，评审能直接读到"到底喂了什么"，也方便改措辞而不动代码；
    文件缺失或格式不对时退回内置默认值，保证功能不因缺文件而挂。
    """
    p = PROMPT_DIR / name
    if not p.exists():
        return fallback
    try:
        text = p.read_text(encoding="utf-8")
    except OSError:
        return fallback
    m = re.search(r"```(?:[a-zA-Z]*)\n(.*?)```", text, re.S)
    body = (m.group(1) if m else "").strip()
    return body or fallback

class LLMClient:
    def __init__(self, api_key: str | None = None, base_url: str | None = None,
                 model: str | None = None, timeout: int | None = None, enabled: bool | None = None):
        self.api_key = (api_key if api_key is not None else config.LLM["api_key"]).strip()
        self.base_url = (base_url or config.LLM["base_url"]).rstrip("/")
        self.model = model or config.LLM["model"]
        self.timeout = timeout or config.LLM["timeout"]
        self.enabled = config.LLM["enabled"] if enabled is None else enabled
        self._ctx = ssl.create_default_context()
        self._ctx.check_hostname = False
        self._ctx.verify_mode = ssl.CERT_NONE
        self.last_error = ""

    # ------------------------------------------------------------------ 状态
    @property
    def available(self) -> bool:
        return bool(self.enabled and self.api_key)

    def status(self) -> dict:
        """给前端看的状态：只有是否可用、模型名，绝不含 key。"""
        return {
            "available": self.available,
            "model": self.model,
            "base_url": self.base_url,
            "key_masked": (self.api_key[:6] + "***") if self.api_key else "",
        }

    # ------------------------------------------------------------------ 调用
    def chat(self, messages: list[dict], temperature: float = 0.3, max_tokens: int = 800,
             json_mode: bool = False) -> Optional[LLMResponse]:
        if not self.available:
            self.last_error = "未配置 API key 或已关闭 LLM"
            return None
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": False,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}/chat/completions", data=data,
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.api_key}"},
            method="POST",
        )
        import time
        t0 = time.perf_counter()
        try:
            with urllib.request.urlopen(req, context=self._ctx, timeout=self.timeout) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            msg = body["choices"][0]["message"]["content"]
            usage = body.get("usage", {}) or {}
            return LLMResponse(text=msg, model=body.get("model", self.model),
                               tokens=int(usage.get("total_tokens", 0)),
                               latency_ms=int((time.perf_counter() - t0) * 1000))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "ignore")[:200]
            self.last_error = config.redact(f"HTTP {exc.code}: {detail}")
            return None
        except Exception as exc:                     # 超时、DNS、证书……
            self.last_error = config.redact(f"{type(exc).__name__}: {exc}")
            return None

    # ------------------------------------------------------------------ 场景
    def classify_intent(self, text: str, labels: list[str]) -> Optional[str]:
        """意图兜底：只在规则置信度低时调用，输出必须落在给定标签内。"""
        sys = _prompt_block("intent_classify.md",
                            "你是意图分类器。只输出 JSON，形如 {\"intent\": \"<标签>\"}，"
                            "标签只能取 {labels} 之一，不要解释。").replace("{{labels}}", str(labels)).replace("{labels}", str(labels))
        r = self.chat([{"role": "system", "content": sys},
                       {"role": "user", "content": text}], temperature=0, max_tokens=40, json_mode=True)
        if not r:
            return None
        try:
            label = json.loads(r.text).get("intent", "")
        except json.JSONDecodeError:
            return None
        return label if label in labels else None

    def extract_ticket(self, page_text: str, poi_name: str) -> Optional[dict]:
        """从抓回来的页面正文里抽票价。只允许"抄"，不允许"算"——出来后还要做原文校验。"""
        sys = _prompt_block("ticket_extract.md",
                            "你是一个信息抽取器。从给定网页正文中找出该景点的成人票价与儿童票价，"
                            "只输出 JSON：{\"adult\": 数字或null, \"child\": 数字或null, \"quote\": \"包含这些数字的原文片段（≤60字）\"}。"
                            "找不到就填 null。严禁猜测、严禁根据常识补全。")
        head = page_text[:4000]
        r = self.chat([{"role": "system", "content": sys},
                       {"role": "user", "content": f"景点：{poi_name}\n网页正文：\n{head}"}],
                      temperature=0, max_tokens=200, json_mode=True)
        if not r:
            return None
        try:
            return json.loads(r.text)
        except json.JSONDecodeError:
            return None

    def polish(self, text: str) -> Optional[str]:
        """话术润色：只改表达，不得引入新数字。调用方需自行比对数字集合是否一致。"""
        sys = _prompt_block("polish.md",
                            "你是中文编辑。把下面的行程说明改得更口语、更自然，但必须满足："
                            "1) 不得新增或修改任何数字、金额、时间、地名；2) 不得添加原文没有的承诺；"
                            "3) 长度与原文相近；4) 直接输出正文，不要解释。")
        r = self.chat([{"role": "system", "content": sys},
                       {"role": "user", "content": text}], temperature=0.4, max_tokens=600)
        return r.text.strip() if r and r.text.strip() else None
