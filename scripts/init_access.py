import argparse
import json
import os
import secrets
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import dotenv_values, set_key

ROOT = Path(__file__).resolve().parents[1]


def configure_access(root: Path, public_origin: str | None = None, check_only: bool = False) -> Path:
    path = root / ".env.access"
    hostname = None
    if public_origin:
        parsed = urlsplit(public_origin)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.port not in {None, 443}
            or parsed.path not in {"", "/"}
            or parsed.query
            or parsed.fragment
            or "*" in parsed.hostname
        ):
            raise ValueError("Public origin must be an exact HTTPS origin without credentials or a path")
        hostname = parsed.hostname.lower()
        public_origin = "https://" + hostname
    if not path.exists() and not check_only:
        values = {
            "DEMO_ACCESS_USERNAME": "futurelens",
            "DEMO_ACCESS_PASSWORD": secrets.token_urlsafe(36),
            "DEMO_ALLOWED_HOSTS": json.dumps(["localhost", "127.0.0.1", "[::1]", "backend"]),
            "ALLOWED_ORIGINS": json.dumps(["http://localhost:3000", "http://127.0.0.1:3000"]),
        }
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write("".join(f"{key}='{value}'\n" for key, value in values.items()))
    values = dotenv_values(path)
    username = values.get("DEMO_ACCESS_USERNAME") or ""
    password = values.get("DEMO_ACCESS_PASSWORD") or ""
    if not username or any(char in username for char in ":\r\n") or len(password) < 32:
        raise ValueError("Access credentials are missing or invalid; existing files were not replaced")
    for key, extra in (("DEMO_ALLOWED_HOSTS", hostname), ("ALLOWED_ORIGINS", public_origin)):
        entries = json.loads(values.get(key) or "[]")
        if not isinstance(entries, list) or not entries or not all(isinstance(item, str) for item in entries):
            raise ValueError("Access host/origin settings must be nonempty JSON string arrays")
        if extra and extra not in entries and not check_only:
            set_key(str(path), key, json.dumps([*entries, extra]), quote_mode="always")
    return path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--public-origin")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    try:
        path = configure_access(ROOT, args.public_origin, args.check)
    except (ValueError, OSError):
        raise SystemExit("Access setup failed. Check .env.access locally; no credentials were printed.")
    print(f"Access configuration ready: {path}. Credentials are not printed; existing .env is unchanged.")


if __name__ == "__main__":
    main()
