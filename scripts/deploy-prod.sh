#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

if [[ ! -f .env.prod ]]; then
  cp .env.prod.example .env.prod
  echo "Created .env.prod — edit secrets, then re-run."
  exit 1
fi

if docker compose version >/dev/null 2>&1; then
  DC=(docker compose)
elif command -v docker-compose >/dev/null 2>&1; then
  DC=(docker-compose)
else
  echo "ERROR: neither 'docker compose' nor 'docker-compose' is installed."
  exit 1
fi

HTTP_PORT_CFG="$(grep -E '^HTTP_PORT=' .env.prod 2>/dev/null | head -n1 | cut -d= -f2- || true)"
HTTP_PORT_CFG="${HTTP_PORT_CFG:-9080}"

if [[ "${1:-}" == "down" ]]; then
  "${DC[@]}" -f docker-compose.prod.yml --env-file .env.prod down
  exit 0
fi

echo "Building and starting production stack..."
"${DC[@]}" -f docker-compose.prod.yml --env-file .env.prod up -d --build

echo "Waiting for /api/health/ on 127.0.0.1:${HTTP_PORT_CFG} ..."
for i in $(seq 1 40); do
  if curl -fsS "http://127.0.0.1:${HTTP_PORT_CFG}/api/health/" >/dev/null 2>&1; then
    echo "CRM is up: http://127.0.0.1:${HTTP_PORT_CFG}/"
    exit 0
  fi
  sleep 3
done

echo "Health check timed out. Try: ${DC[*]} -f docker-compose.prod.yml --env-file .env.prod logs --tail=80"
exit 1
