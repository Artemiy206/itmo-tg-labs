#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.pyenv/bin:$PATH:$HOME/.pyenv/shims"
if ! bash scripts/python.sh configure ready >/dev/null; then
    bash Setup.command
fi
if [[ ! -s .env ]]; then exit 0; fi
exec bash scripts/mac.sh
