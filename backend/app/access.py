import base64
import binascii
import hashlib
import hmac
import re

from fastapi import Request

from app.config import Settings
from app.errors import AppError


def verify_access(request: Request, settings: Settings) -> None:
    host = request.headers.get("host", "")
    match = re.fullmatch(r"(\[[0-9a-fA-F:]+\]|[a-zA-Z0-9.-]+)(?::[0-9]{1,5})?", host)
    if not match or match[1].lower() not in settings.demo_allowed_hosts:
        raise AppError("HOST_FORBIDDEN", "不允许该访问域名。", 400)
    if request.url.path == "/health" and request.method in {"GET", "HEAD"}:
        return
    if not settings.demo_access_configured:
        raise AppError("ACCESS_NOT_CONFIGURED", "演示访问凭证未配置，服务拒绝访问。", 503)
    authorization = request.headers.get("authorization", "")
    scheme, _, token = authorization.partition(" ")
    supplied = b""
    if scheme.lower() == "basic" and len(token) <= 4096:
        try:
            supplied = base64.b64decode(token, validate=True)
            if base64.b64encode(supplied).decode("ascii") != token:
                supplied = b""
            supplied.decode("utf-8")
        except (binascii.Error, UnicodeDecodeError, ValueError):
            supplied = b""
    expected = (
        settings.demo_access_username + ":" + settings.demo_access_password.get_secret_value()
    ).encode("utf-8")
    if not hmac.compare_digest(hashlib.sha256(supplied).digest(), hashlib.sha256(expected).digest()):
        raise AppError("ACCESS_UNAUTHORIZED", "请输入有效的演示访问凭证。", 401)
