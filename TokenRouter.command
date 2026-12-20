#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
umask 077
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.pyenv/bin:$PATH:$HOME/.pyenv/shims"
bash scripts/python.sh configure status >/dev/null
.venv/bin/python -m scripts.tokenrouter "$@"
exec bash scripts/mac.sh
