#!/usr/bin/env bash
set -euo pipefail

DB_HOST=${DB_HOST:-localhost}
DB_PORT=${DB_PORT:-5432}
DB_USER=${DB_USER:-postgres}
DB_PASSWORD=${DB_PASSWORD:-postgres}
DB_NAME=${DB_NAME:-flaky_gate}
DB_READY_TIMEOUT=${DB_READY_TIMEOUT:-60}

if [[ -z "$DB_PASSWORD" ]]; then
    echo "ERROR: DB_PASSWORD is not set" >&2
    exit 1
fi

retry=0
until python - <<'PY'
import os, sys
import psycopg2

try:
    conn = psycopg2.connect(
        host=os.getenv('DB_HOST'),
        port=os.getenv('DB_PORT'),
        user=os.getenv('DB_USER'),
        password=os.getenv('DB_PASSWORD'),
        dbname=os.getenv('DB_NAME'),
        connect_timeout=3,
    )
    conn.close()
except Exception as e:
    print(f"Connection failed: {e}", file=sys.stderr)
    sys.exit(1)
PY
do
  retry=$((retry + 1))
  if [ "$retry" -gt "$DB_READY_TIMEOUT" ]; then
    echo "ERROR: Postgres did not become ready after $DB_READY_TIMEOUT seconds." >&2
    exit 1
  fi
  echo "Waiting for Postgres (${DB_HOST}:${DB_PORT})... (${retry})"
  sleep $((retry < 10 ? retry : 10))
done

echo "Postgres is ready; running migrations."
alembic upgrade head || exit 1

echo "Starting app"
exec uvicorn app.main:app --host 0.0.0.0 --port 8000
