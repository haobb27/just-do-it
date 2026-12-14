"""Team-only moderation gate using PBKDF2-HMAC-SHA256 or env TEAM_ADMIN_KEY."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets

from fastapi import Request
from pydantic import BaseModel, Field

from app.config import Settings
from app.errors import AppError

TEAM_HEADER = "X-Team-Key"
PBKDF2_ITERATIONS = 120_000


class TeamKeyPayload(BaseModel):
    key: str = Field(min_length=4, max_length=200)


class TeamKeyChangePayload(BaseModel):
    old_key: str = Field(min_length=4, max_length=200)
    new_key: str = Field(min_length=4, max_length=200)


def _read_saved_hash(settings: Settings) -> dict | None:
    path = settings.team_key_file
    if path is None or not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("salt"), str) and isinstance(data.get("digest"), str):
            return data
    except (OSError, ValueError):
        return None
    return None


def is_team_configured(settings: Settings) -> bool:
    if settings.team_admin_key.get_secret_value().strip():
        return True
    return _read_saved_hash(settings) is not None


def check_team_key_value(settings: Settings, candidate: str) -> bool:
    cand = candidate.strip()
    if not cand:
        return False
    env_key = settings.team_admin_key.get_secret_value().strip()
    if env_key:
        return hmac.compare_digest(env_key.encode("utf-8"), cand.encode("utf-8"))
    saved = _read_saved_hash(settings)
    if not saved:
        return False
    try:
        salt = bytes.fromhex(saved["salt"])
        expected = bytes.fromhex(saved["digest"])
    except ValueError:
        return False
    computed = hashlib.pbkdf2_hmac("sha256", cand.encode("utf-8"), salt, PBKDF2_ITERATIONS)
    return hmac.compare_digest(expected, computed)


def team_status(request: Request, settings: Settings) -> dict:
    configured = is_team_configured(settings)
    supplied = (request.headers.get(TEAM_HEADER) or "").strip()
    unlocked = check_team_key_value(settings, supplied) if configured else False
    return {
        "configured": configured,
        "unlocked": unlocked,
    }


def setup_team_key(request: Request, settings: Settings, body: TeamKeyPayload) -> dict:
    if is_team_configured(settings):
        raise AppError("TEAM_ALREADY_CONFIGURED", "团队口令已设置，请直接输入口令解锁。", 409)
    client_host = (request.client.host if request.client else "").lower()
    if client_host not in {"127.0.0.1", "::1", "localhost", "testclient"}:
        raise AppError("TEAM_SETUP_FORBIDDEN", "仅允许在本机首次设置团队口令，或由管理员在环境变量配置 TEAM_ADMIN_KEY。", 403)
    path = settings.team_key_file
    if path is None:
        raise AppError("TEAM_SETUP_UNAVAILABLE", "当前环境未开启本地口令存储，请配置 TEAM_ADMIN_KEY。", 503)
    raw = body.key.strip()
    if len(raw) < 4:
        raise AppError("TEAM_KEY_TOO_SHORT", "团队口令至少需要 4 个字符。", 422)
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", raw.encode("utf-8"), salt, PBKDF2_ITERATIONS)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"salt": salt.hex(), "digest": digest.hex()}, indent=2),
        encoding="utf-8",
    )
    return {"configured": True, "unlocked": True}


def verify_team_key(settings: Settings, body: TeamKeyPayload) -> dict:
    if not is_team_configured(settings):
        raise AppError("TEAM_NOT_CONFIGURED", "尚未设置团队口令，请先初始化口令。", 409)
    if not check_team_key_value(settings, body.key):
        raise AppError("TEAM_AUTH_INVALID", "团队口令不正确。", 401)
    return {"configured": True, "unlocked": True}


def change_team_key(settings: Settings, body: TeamKeyChangePayload) -> dict:
    if not is_team_configured(settings):
        raise AppError("TEAM_NOT_CONFIGURED", "尚未设置团队口令。", 409)
    if not check_team_key_value(settings, body.old_key):
        raise AppError("TEAM_AUTH_INVALID", "原口令不正确，未修改。", 401)
    if settings.team_admin_key.get_secret_value().strip():
        raise AppError("TEAM_KEY_ENV_LOCKED", "当前口令由服务端环境变量 TEAM_ADMIN_KEY 托管，请在环境变量中修改。", 409)
    path = settings.team_key_file
    if path is None:
        raise AppError("TEAM_SETUP_UNAVAILABLE", "当前环境不支持本地修改口令。", 503)
    new_raw = body.new_key.strip()
    if len(new_raw) < 4:
        raise AppError("TEAM_KEY_TOO_SHORT", "新口令至少需要 4 个字符。", 422)
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", new_raw.encode("utf-8"), salt, PBKDF2_ITERATIONS)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"salt": salt.hex(), "digest": digest.hex()}, indent=2),
        encoding="utf-8",
    )
    return {"configured": True, "unlocked": True, "changed": True}


def require_team_if_configured(request: Request, settings: Settings) -> None:
    """Enforce X-Team-Key on internal review/moderation/admin endpoints.

    In public-open deployments (`FUTURELENS_PUBLIC_OPEN=1`), admin mutations are ALWAYS locked
    until `TEAM_ADMIN_KEY` is configured and supplied via `X-Team-Key`.
    """
    if not is_team_configured(settings):
        if os.environ.get("FUTURELENS_PUBLIC_OPEN") == "1":
            raise AppError(
                "TEAM_AUTH_REQUIRED",
                "公网公开模式下此管理操作已锁定，请管理员在服务端配置 TEAM_ADMIN_KEY 后解锁。",
                403,
            )
        return
    supplied = (request.headers.get(TEAM_HEADER) or "").strip()
    if not check_team_key_value(settings, supplied):
        raise AppError("TEAM_AUTH_REQUIRED", "此功能仅限内部团队访问，请先验证团队口令。", 401)
