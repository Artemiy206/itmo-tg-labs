#!/usr/bin/env bash
# Внешний провайдер и локальная PostgreSQL.
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ "${1:-}" == "--external" ]]; then shift; fi
if [[ "${1:-up}" == "up" ]]; then
    bash scripts/python.sh configure ready
fi
if ! docker info >/dev/null 2>&1; then
    if command -v colima >/dev/null; then
        colima start
    else
        echo "Запустите Docker Desktop и повторите команду."
        exit 1
    fi
fi
bash scripts/start.sh "$@"
