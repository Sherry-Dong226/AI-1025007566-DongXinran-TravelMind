"""配置：环境变量 + .env 文件。

只做一件事——把 `DEEPSEEK_API_KEY` 之类的配置读进来，并且保证**密钥永远不出现在日志、
异常和前端返回里**。整个项目不依赖 python-dotenv，解析 .env 只有十几行。
"""
from __future__ import annotations

import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = ROOT / ".env"


def load_env(path: Path | None = None) -> None:
    """把 .env 里的键值读进 os.environ（已存在的环境变量优先，方便临时覆盖）。"""
    p = Path(path or ENV_FILE)
    if not p.is_file():
        return
    for raw in p.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        k, v = k.strip(), v.strip().strip('"').strip("'")
        os.environ.setdefault(k, v)


load_env()


def get(key: str, default: str = "") -> str:
    return os.environ.get(key, default).strip()


def flag(key: str, default: bool = False) -> bool:
    v = get(key, "").lower()
    if not v:
        return default
    return v in ("1", "true", "yes", "on")


def redact(text: str) -> str:
    """把任何形如 sk-xxxx 的串替换掉，用于异常信息与日志。"""
    if not text:
        return text
    return re.sub(r"(sk-[A-Za-z0-9]{4})[A-Za-z0-9]+", r"\1***", text)


LLM = {
    "api_key": get("DEEPSEEK_API_KEY"),
    "base_url": get("DEEPSEEK_BASE_URL", "https://api.deepseek.com").rstrip("/"),
    "model": get("DEEPSEEK_MODEL", "deepseek-chat"),
    "enabled": flag("LLM_ENABLED", True),
    "timeout": int(get("LLM_TIMEOUT", "40") or 40),
}

PRICE = {
    "ttl_hours": int(get("PRICE_TTL_HOURS", "24") or 24),
    "timeout": int(get("PRICE_TIMEOUT", "12") or 12),
}
