#!/usr/bin/env bash
# Локальная демонстрация на Mac с Colima либо Docker Desktop и llama.cpp.
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ ! -x .venv/bin/python ]] && ! python3.12 --version >/dev/null 2>&1; then
    if command -v pyenv >/dev/null; then
        version="$(pyenv versions --bare | grep -E '^3\.12\.[0-9]+$' | tail -1 || true)"
        if [[ -n "$version" ]]; then export PYENV_VERSION="$version"; fi
    fi
    python3.12 --version || { echo "Установите Python 3.12."; exit 1; }
fi
if ! docker info >/dev/null 2>&1; then
    if command -v colima >/dev/null; then
        colima start
    else
        echo "Запустите Docker Desktop и повторите команду."
        exit 1
    fi
fi
if ! docker compose version >/dev/null 2>&1 && command -v docker-compose >/dev/null; then
    # Для Homebrew с отдельным Compose сохраняем текущий адрес Docker.
    endpoint="$(docker context inspect --format '{{.Endpoints.docker.Host}}')"
    export DOCKER_HOST="${DOCKER_HOST:-$endpoint}"
    export DOCKER_CONFIG="$PWD/.deploy/docker-cli"
    mkdir -p "$DOCKER_CONFIG/cli-plugins"
    ln -sfn "$(command -v docker-compose)" "$DOCKER_CONFIG/cli-plugins/docker-compose"
fi
server=""
cleanup() {
    if [[ -n "$server" ]]; then
        kill "$server" 2>/dev/null || true
        wait "$server" 2>/dev/null || true
    fi
}
trap cleanup EXIT
if [[ "${1:-}" != "--external" ]]; then
    model="${1:-$HOME/Models/bonsai-2.5/Ternary-Bonsai-2.5-27B-Q2_0.gguf}"
    [[ -f "$model" ]] || { echo "Передайте путь к GGUF или укажите --external для своего API."; exit 1; }
    command -v llama-server >/dev/null || { echo "Установите llama.cpp."; exit 1; }
    export LLM_BASE_URL=http://127.0.0.1:8081/v1
    export LLM_MODEL="$(basename "$model")"
    export LLM_API_KEY=local
    if [[ ! -e .env ]]; then
        (umask 077; printf "LLM_BASE_URL=%s\nLLM_MODEL=%s\nLLM_API_KEY=local\n" "$LLM_BASE_URL" "$LLM_MODEL" > .env)
    fi
    llama-server -m "$model" --alias "$LLM_MODEL" --host 127.0.0.1 --port 8081 \
        -c 16384 -np 1 --reasoning off --top-p 0.8 --top-k 20 --min-p 0 \
        --log-disable &
    server=$!
    for ((i=0;i<180;i++)); do
        kill -0 "$server" 2>/dev/null || { echo "Проверьте модель и порт 8081."; exit 1; }
        if curl --noproxy '*' -fsS --max-time 2 http://127.0.0.1:8081/health >/dev/null 2>&1; then
            break
        fi
        sleep 1
    done
    kill -0 "$server" 2>/dev/null && (( i < 180 )) || { echo "Модель не запустилась."; exit 1; }
    echo "Локальная модель готова. Для Telegram нужен токен от @BotFather."
fi
bash scripts/start.sh
