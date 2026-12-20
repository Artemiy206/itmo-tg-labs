#!/usr/bin/env bash
set -euo pipefail
export PYTHONUTF8=1
script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
if ! python3.12 --version >/dev/null 2>&1 && command -v pyenv >/dev/null; then
    version="$(pyenv versions --bare | grep -E '^3\.12\.[0-9]+$' | tail -1 || true)"
    if [[ -n "$version" ]]; then export PYENV_VERSION="$version"; fi
fi
if [[ -x "$script_dir/../.venv/bin/python" ]]; then
    python_bin="$script_dir/../.venv/bin/python"
elif command -v python3.12 >/dev/null 2>&1; then
    python_bin=python3.12
elif command -v python3 >/dev/null 2>&1; then
    python_bin=python3
else
    echo 'Нужен Python 3.12. См. README.md.' >&2
    exit 1
fi
exec "$python_bin" "$script_dir/bootstrap.py" "$@"
