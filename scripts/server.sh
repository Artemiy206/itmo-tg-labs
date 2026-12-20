#!/usr/bin/env bash
# Обычный Linux-сервер с Docker Compose. Не требует аккаунта Yandex Cloud.
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077
if [[ ! -f .env.server || -L .env.server ]]; then
    echo 'Настройки .env.server отсутствуют. См. инструкцию SERVER.md.' >&2
    exit 1
fi
chmod 600 .env.server
for key in BOT_TOKEN LLM_BASE_URL LLM_MODEL LLM_API_KEY POSTGRES_PASSWORD; do
    if ! grep -Eq "^${key}=.+" .env.server || grep -Fqx "${key}=''" .env.server; then
        echo "Заполните $key в .env.server" >&2
        exit 1
    fi
done
# Старт должен использовать настройки сервера, даже если в оболочке есть другие ключи.
unset BOT_TOKEN TELEGRAM_PROXY_URL LLM_BASE_URL LLM_MODEL LLM_API_KEY LLM_TIMEOUT
unset POSTGRES_PASSWORD POSTGRES_HOST POSTGRES_DB POSTGRES_PORT POSTGRES_USER
unset HEALTH_PORT LOG_LEVEL MAX_TOKENS HISTORY_MESSAGES CONTEXT_CHARS
compose=(docker compose)
if ! docker compose version >/dev/null 2>&1; then compose=(docker-compose); fi
compose+=(--project-name itmo-lab1 --env-file .env.server -f compose.yaml --profile cloud)
case "${1:-check}" in
    check) "${compose[@]}" config --quiet ;;
    up) "${compose[@]}" up -d --wait --wait-timeout 180 --build ;;
    status) "${compose[@]}" ps ;;
    stop) "${compose[@]}" stop ;;
    pause) "${compose[@]}" stop bot ;;
    health) "${compose[@]}" exec -T bot python -m app.healthcheck ;;
    *) echo "Действия: check, up, status, health, pause, stop" >&2; exit 2 ;;
esac
