"""Opt-in local-only background worker LLM config (stored strictly in gitignored .local/llm_worker.json)."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, SecretStr

from app.config import Settings
from app.errors import AppError

_REPO_ROOT = Path(__file__).resolve().parents[3]
_DEFAULT_STORE_PATH = _REPO_ROOT / ".local" / "llm_worker.json"


class LocalWorkerConfigRequest(BaseModel):
    enabled: bool = True
    base_url: str = Field(min_length=4, max_length=300)
    api_key: str = Field(default="", max_length=400)
    model: str = Field(min_length=1, max_length=120)
    auto_translate: bool = True
    auto_analyze_top: bool = True


def _validate_base_url(raw: str) -> str:
    url = raw.strip().rstrip("/")
    parsed = urlsplit(url)
    if (
        parsed.username
        or parsed.password
        or not parsed.hostname
        or (
            parsed.scheme != "https"
            and not (parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1", "::1"})
        )
    ):
        raise AppError("LLM_CONFIG_INVALID", "模型 API 地址仅支持 HTTPS 或本机回环地址。", 422)
    return url


def _mask_key(raw: str) -> str:
    s = (raw or "").strip()
    if not s:
        return ""
    if len(s) <= 8:
        return "***"
    return f"{s[:3]}***{s[-4:]}"


def _read_raw(path: Path = _DEFAULT_STORE_PATH) -> dict[str, Any] | None:
    try:
        if not path.exists():
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def get_local_worker_status(path: Path = _DEFAULT_STORE_PATH) -> dict[str, Any]:
    data = _read_raw(path)
    if not data:
        return {
            "configured": False,
            "enabled": False,
            "base_url": "",
            "model": "",
            "key_masked": "",
            "auto_translate": True,
            "auto_analyze_top": True,
        }
    return {
        "configured": bool(data.get("base_url") and data.get("model")),
        "enabled": bool(data.get("enabled", False)),
        "base_url": str(data.get("base_url") or ""),
        "model": str(data.get("model") or ""),
        "key_masked": _mask_key(str(data.get("api_key") or "")),
        "auto_translate": bool(data.get("auto_translate", True)),
        "auto_analyze_top": bool(data.get("auto_analyze_top", True)),
    }


def save_local_worker_config(
    body: LocalWorkerConfigRequest,
    path: Path = _DEFAULT_STORE_PATH,
) -> dict[str, Any]:
    if os.environ.get("FUTURELENS_BYOK_ONLY") == "1":
        raise AppError(
            "LOCAL_WORKER_DISABLED_PUBLIC",
            "当前为公开分享模式，已禁用服务端托管密钥；请每位访客仅在自己浏览器中填入个人 API Key。",
            403,
        )
    base_url = _validate_base_url(body.base_url)
    existing = _read_raw(path) or {}
    api_key = body.api_key.strip() or str(existing.get("api_key") or "")
    parsed = urlsplit(base_url)
    is_local = parsed.hostname in {"localhost", "127.0.0.1", "::1"}
    if body.enabled and not is_local and not api_key:
        raise AppError("LLM_API_KEY_REQUIRED", "启用本机后台托管需要填写有效的 API Key。", 422)

    payload = {
        "enabled": bool(body.enabled),
        "base_url": base_url,
        "api_key": api_key,
        "model": body.model.strip(),
        "auto_translate": bool(body.auto_translate),
        "auto_analyze_top": bool(body.auto_analyze_top),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return get_local_worker_status(path)


def clear_local_worker_config(path: Path = _DEFAULT_STORE_PATH) -> dict[str, Any]:
    if os.environ.get("FUTURELENS_BYOK_ONLY") == "1":
        raise AppError(
            "LOCAL_WORKER_DISABLED_PUBLIC",
            "当前为公开分享模式，不支持修改服务端托管配置。",
            403,
        )
    try:
        if path.exists():
            path.unlink()
    except OSError:
        pass
    return get_local_worker_status(path)


def resolve_worker_llm_settings(
    base_settings: Settings,
    path: Path = _DEFAULT_STORE_PATH,
) -> tuple[Settings, dict[str, Any]]:
    """Return effective Settings for background auto-pipeline using opt-in local worker config if enabled."""
    if os.environ.get("FUTURELENS_BYOK_ONLY") == "1":
        return base_settings, {"auto_translate": False, "auto_analyze_top": False, "using_local_worker": False}
    data = _read_raw(path)
    if not data or not data.get("enabled") or not data.get("base_url") or not data.get("model"):
        return base_settings, {"auto_translate": True, "auto_analyze_top": False, "using_local_worker": False}

    effective = base_settings.model_copy(
        update={
            "llm_provider": "openai-compatible",
            "llm_base_url": str(data["base_url"]),
            "llm_api_key": SecretStr(str(data.get("api_key") or "")),
            "llm_model": str(data["model"]),
            "llm_max_tokens": max(base_settings.llm_max_tokens, 8192),
            "llm_timeout_seconds": max(base_settings.llm_timeout_seconds, 90.0),
        }
    )
    return effective, {
        "auto_translate": bool(data.get("auto_translate", True)),
        "auto_analyze_top": bool(data.get("auto_analyze_top", True)),
        "using_local_worker": True,
    }
