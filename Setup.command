#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
umask 077
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.pyenv/bin:$PATH:$HOME/.pyenv/shims"
if [[ "${1:-}" == "--api" ]]; then
    exec bash scripts/python.sh configure api
fi
echo 'Подготовка формы. Секреты вводятся только на этом компьютере.'
bash scripts/python.sh configure status >/dev/null
for gui in python3 /Library/Frameworks/Python.framework/Versions/Current/bin/python3 .venv/bin/python; do
    if "$gui" -I -c 'import tkinter' >/dev/null 2>&1; then
        if "$gui" -I scripts/form.py; then exit 0; fi
        break
    fi
done
echo 'Окно недоступно. Можно ввести данные в терминале.'
bash scripts/python.sh configure terminal
