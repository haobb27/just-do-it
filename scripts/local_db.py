import argparse
import secrets
import shutil
import subprocess
from pathlib import Path

import psycopg
from psycopg import sql

ROOT = Path(__file__).resolve().parents[1]
LOCAL = ROOT / ".local"
NATIVE = LOCAL / "node_modules/@embedded-postgres/windows-x64/native"
PASSWORD = LOCAL / "pg-password"
RUNTIME_RECORD = LOCAL / "postgres-runtime-path"
PORT = 55432


def main():
    parser = argparse.ArgumentParser(
        description="Workspace-specific Windows PostgreSQL; Docker is the primary setup."
    )
    parser.add_argument("action", choices=["start", "stop", "status"])
    action = parser.parse_args().action
    if not NATIVE.exists():
        raise SystemExit(
            "Install binaries first: npm install --prefix .local @embedded-postgres/windows-x64@18.7.0-beta.19"
        )
    if RUNTIME_RECORD.exists():
        runtime = Path(RUNTIME_RECORD.read_text(encoding="utf-8").strip())
    elif action == "start":
        runtime = LOCAL / "postgres-runtime"
        runtime.mkdir()
        shutil.copytree(NATIVE, runtime / "native")
        RUNTIME_RECORD.write_text(str(runtime), encoding="utf-8")
    else:
        raise SystemExit("This project has no initialized PostgreSQL runtime.")
    binary = runtime / "native/bin"
    data = runtime / "data"

    def run(name, *args):
        subprocess.run([str(binary / f"{name}.exe"), *map(str, args)], check=True)

    if action in {"stop", "status"}:
        run("pg_ctl", "-D", data, *(["-m", "fast", "stop"] if action == "stop" else ["status"]))
        return
    if not data.exists():
        if (ROOT / ".env").exists():
            raise SystemExit(
                "An .env already exists; configure PostgreSQL manually rather than overwrite it."
            )
        password = secrets.token_urlsafe(24)
        PASSWORD.write_text(password, encoding="utf-8")
        temporary_password = runtime / "initial-password"
        temporary_password.write_text(password, encoding="utf-8")
        try:
            run(
                "initdb",
                "-D",
                data,
                "-U",
                "futurelens",
                "--pwfile",
                temporary_password,
                "--auth=scram-sha-256",
                "--encoding=UTF8",
                "--locale=C",
            )
        finally:
            temporary_password.unlink(missing_ok=True)
        (ROOT / ".env").write_text(
            f"DATABASE_URL=postgresql+psycopg://futurelens:{password}@127.0.0.1:{PORT}/futurelens\n"
            "LLM_PROVIDER=disabled\nLLM_BASE_URL=\nLLM_API_KEY=\nLLM_MODEL=\nALLOW_DEMO=true\n",
            encoding="utf-8",
        )
    state = subprocess.run([str(binary / "pg_ctl.exe"), "-D", str(data), "status"], capture_output=True)
    if state.returncode != 0:
        run(
            "pg_ctl",
            "-D",
            data,
            "-l",
            runtime / "postgres.log",
            "-o",
            f"-h 127.0.0.1 -p {PORT}",
            "-w",
            "start",
        )
    with psycopg.connect(
        host="127.0.0.1",
        port=PORT,
        user="futurelens",
        password=PASSWORD.read_text(encoding="utf-8"),
        dbname="postgres",
        autocommit=True,
    ) as connection:
        for database in ("futurelens", "futurelens_test"):
            if not connection.execute("SELECT 1 FROM pg_database WHERE datname=%s", (database,)).fetchone():
                connection.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database)))
    print(
        f"PostgreSQL ready on 127.0.0.1:{PORT}; runtime: {runtime}; credentials remain in ignored local files."
    )


if __name__ == "__main__":
    main()
