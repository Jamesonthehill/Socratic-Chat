#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"
preview_dir="$(cd "${LOCAL_PREVIEW_DIR:-.}" && pwd)"
pg_bin=/opt/homebrew/opt/postgresql@17/bin
pg_data="$preview_dir/.local/postgres"
python="$preview_dir/.venv/bin/python"

if [[ ! -d "$pg_data" ]]; then
  echo "Local PostgreSQL is not initialized in $pg_data." >&2
  exit 1
fi
if [[ ! -x "$python" || ! -f platform_frontend/dist/index.html ]]; then
  echo "Install the local Python dependencies and build platform_frontend first." >&2
  exit 1
fi

if ! "$pg_bin/pg_ctl" -D "$pg_data" status >/dev/null 2>&1; then
  "$pg_bin/pg_ctl" -D "$pg_data" \
    -o '-h 127.0.0.1 -p 55433' -l "$preview_dir/.local/postgres.log" start
fi

# Always use the local preview database, even if .env points to a hosted database.
export DATABASE_URL=postgresql://geonwoolee@127.0.0.1:55433/braintutor_local
export FRONTEND_URL="${FRONTEND_URL:-http://127.0.0.1:8000/platform/}"
if [[ -f "$preview_dir/.env" ]]; then
  set -- --auth-env "$preview_dir/.env" "$@"
fi
exec "$python" scripts/run_local.py --socratic-only "$@"
