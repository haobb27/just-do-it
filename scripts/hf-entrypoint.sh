#!/bin/sh
set -e

if [ -z "${DATABASE_URL:-}" ]; then
  echo "ERROR: DATABASE_URL is not set. Add your free Neon PostgreSQL connection string in Hugging Face Space Secrets." >&2
  exit 1
fi

# Normalize postgresql:// -> postgresql+psycopg:// for SQLAlchemy psycopg3 driver
case "$DATABASE_URL" in
  postgres://*)
    export DATABASE_URL="postgresql+psycopg://${DATABASE_URL#postgres://}"
    ;;
  postgresql://*)
    export DATABASE_URL="postgresql+psycopg://${DATABASE_URL#postgresql://}"
    ;;
esac

echo "[FutureLens] Running Alembic migrations..."
cd /app/backend
alembic upgrade head

echo "[FutureLens] Seeding verified global RSS sources (idempotent)..."
python -m app.seed

echo "[FutureLens] Starting FastAPI backend on 127.0.0.1:8000 (Visitor-BYOK mode)..."
uvicorn app.main:app --host 127.0.0.1 --port 8000 &
API_PID=$!

echo "[FutureLens] Waiting for backend health..."
for i in $(seq 1 30); do
  if python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2)" 2>/dev/null; then
    echo "[FutureLens] Backend healthy."
    break
  fi
  sleep 1
done

echo "[FutureLens] Starting Next.js standalone frontend on 0.0.0.0:${PORT:-7860}..."
cd /app/frontend
HOSTNAME=0.0.0.0 PORT="${PORT:-7860}" node server.js &
WEB_PID=$!

wait -n "$API_PID" "$WEB_PID"
EXIT_CODE=$?
kill "$API_PID" "$WEB_PID" 2>/dev/null || true
exit "$EXIT_CODE"
