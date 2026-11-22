import os
import subprocess
import sys
from pathlib import Path

from sqlalchemy.engine import make_url

ROOT = Path(__file__).resolve().parents[1]


def main():
    sys.path.insert(0, str(ROOT / "backend"))
    from app.config import Settings

    application_url = make_url(Settings().database_url)
    test_url = os.environ.get("TEST_DATABASE_URL")
    if not test_url:
        raise SystemExit(
            "Set TEST_DATABASE_URL to an existing, dedicated PostgreSQL database ending in _test."
        )
    parsed = make_url(test_url)
    if (
        parsed.database == application_url.database
        or not parsed.database
        or not parsed.database.endswith("_test")
    ):
        raise SystemExit("Refusing to run tests against a non-test database.")
    env = {
        **os.environ,
        "TEST_DATABASE_URL": test_url,
        "LLM_PROVIDER": "disabled",
        "LLM_API_KEY": "",
        "QODER_ACCESS_TOKEN": "",
    }
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=ROOT / "backend",
        env={**env, "DATABASE_URL": test_url},
        check=True,
    )
    subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "--junitxml=../.artifacts/backend-tests.xml",
            "--cov=app",
            "--cov-report=term-missing",
        ],
        cwd=ROOT / "backend",
        env=env,
        check=True,
    )


if __name__ == "__main__":
    main()
