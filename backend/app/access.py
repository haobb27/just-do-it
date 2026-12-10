import base64
import binascii
import hashlib
import hmac
import re
from os import environ

from fastapi import Request

from app.config import Settings
from app.errors import AppError

LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "[::1]"}
LOOPBACK_PEERS = {"127.0.0.1", "::1", "::ffff:127.0.0.1"}
HOST_PATTERN = r"(\[[0-9a-fA-F:]+\]|[a-zA-Z0-9.-]+)(?::[0-9]{1,5})?"


def is_local_request(request: Request, host: str) -> bool:
    forwarded_host = re.fullmatch(HOST_PATTERN, request.headers.get("x-forwarded-host", host))
    forwarded_for = request.headers.get("x-forwarded-for", "127.0.0.1")
    return bool(
        request.client and request.client.host in LOOPBACK_PEERS
        and forwarded_host and forwarded_host[1].lower() in LOOPBACK_HOSTS
        and all(peer.strip() in LOOPBACK_PEERS for peer in forwarded_for.split(","))
        and "forwarded" not in request.headers and "cf-connecting-ip" not in request.headers
    )


def verify_access(request: Request, settings: Settings) -> None:
    host = request.headers.get("host", "")
    match = re.fullmatch(HOST_PATTERN, host)
    if environ.get("FUTURELENS_PUBLIC_OPEN") == "1":
        if not match:
            raise AppError("HOST_FORBIDDEN", "无效的访问域名。", 400)
        return
    local_mode = environ.get("FUTURELENS_LOCAL_DEV")
    local_peer = bool(request.client and request.client.host in LOOPBACK_PEERS)
    if local_mode == "1" or (
        local_mode != "0" and match and match[1].lower() in LOOPBACK_HOSTS and local_peer
    ):
        if not match or match[1].lower() not in LOOPBACK_HOSTS or not is_local_request(request, host):
            raise AppError("HOST_FORBIDDEN", "本机开发模式只接受回环地址访问。", 400)
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            origin = request.headers.get("origin")
            if origin is not None and origin not in {"http://localhost:3000", "http://127.0.0.1:3000"} and not (
                origin in settings.allowed_origins and re.fullmatch(r"http://(?:127\.0\.0\.1|localhost):[0-9]{1,5}", origin)
            ):
                raise AppError("ORIGIN_FORBIDDEN", "不允许该网页来源发起写入请求。", 403)
        return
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
