"""Окно настройки для Mac. Для интерфейса подходит любой Python 3 с Tk."""

import json
import subprocess
import sys
import tkinter as tk
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tkinter import ttk

ROOT = Path(__file__).resolve().parents[1]


def backend(action, values=None):
    call = subprocess.run(
        [str(ROOT / ".venv/bin/python"), "-m", "scripts.cli", "configure", action],
        cwd=ROOT,
        text=True,
        encoding="utf-8",
        input=json.dumps(values or {}),
        capture_output=True,
        timeout=65,
        check=False,
    )
    return call.returncode, call.stdout.strip() or "Не удалось выполнить проверку."


def main():
    window = tk.Tk()
    window.title("Настройка ассистента")
    window.resizable(False, False)
    panel = ttk.Frame(window, padding=(26, 22, 26, 18))
    panel.grid()
    panel.columnconfigure(0, weight=1)
    ttk.Label(panel, text="AI-ассистент студента", font=("Helvetica", 21, "bold")).grid(
        row=0, column=0, sticky="w"
    )
    ttk.Label(panel, text="Можно сохранить только токен и вернуться к API позже.").grid(
        row=1, column=0, sticky="w", pady=(4, 12)
    )
    labels, entries = {}, {}
    fields = [
        ("BOT_TOKEN", "Токен Telegram из @BotFather"),
        ("LLM_BASE_URL", "Базовый HTTPS-адрес API"),
        ("LLM_MODEL", "Идентификатор модели"),
        ("LLM_API_KEY", "Ключ API"),
    ]
    for i, (key, caption) in enumerate(fields):
        secret = key in ("BOT_TOKEN", "LLM_API_KEY")
        labels[key] = ttk.Label(panel, text=caption)
        labels[key].grid(row=2 + 2 * i, column=0, sticky="w", pady=(8, 3))
        field = ttk.Entry(panel, width=52, show="•" if secret else "", exportselection=False)
        field.grid(row=3 + 2 * i, column=0, sticky="ew")
        entries[key] = field
    ttk.Label(
        panel,
        text="Секреты сохраняются в .env на Mac. Пустое поле оставляет прежнее значение.",
        wraplength=430,
    ).grid(row=10, column=0, sticky="w", pady=(14, 6))
    actions = ttk.Frame(panel)
    actions.grid(row=11, column=0, sticky="ew", pady=(8, 8))
    note = tk.StringVar()
    ttk.Label(panel, textvariable=note, wraplength=440, justify="left").grid(
        row=12, column=0, sticky="w"
    )

    def refresh():
        code, raw = backend("status")
        if code:
            note.set("Не удалось прочитать настройки.")
            return
        state = json.loads(raw)
        for key, name in (("LLM_BASE_URL", "url"), ("LLM_MODEL", "model")):
            entries[key].delete(0, tk.END)
            entries[key].insert(0, state[name])
        for key, name in (("BOT_TOKEN", "token"), ("LLM_API_KEY", "key")):
            labels[key].configure(
                text=dict(fields)[key] + ("   ·   сохранён" if state[name] else "")
            )

    worker = ThreadPoolExecutor(max_workers=1)

    def done(future):
        if not future.done():
            window.after(100, done, future)
            return
        for field in entries.values():
            field.configure(state="normal")
        try:
            code, msg = future.result()
            note.set(msg)
            if not code:
                for key in ("BOT_TOKEN", "LLM_API_KEY"):
                    entries[key].delete(0, tk.END)
                refresh()
        except (OSError, ValueError, subprocess.SubprocessError):
            note.set("Не удалось завершить настройку. Проверьте сеть и окружение.")
        finally:
            for widget in (*actions.winfo_children(), *entries.values()):
                widget.configure(state="normal")

    def send(values, test):
        result = (0, "Заполните поле токена.")
        if any(values.values()):
            result = backend("save", values)
        if test and not result[0]:
            return backend("check")
        return result

    def submit(test):
        values = {k: entry.get() for k, entry in entries.items()}
        for widget in (*actions.winfo_children(), *entries.values()):
            widget.configure(state="disabled")
        note.set("Проверяю подключения…" if test else "Сохраняю…")
        done(worker.submit(send, values, test))

    ttk.Button(actions, text="Сохранить", command=lambda: submit(False)).pack(side="left")
    ttk.Button(actions, text="Сохранить и проверить", command=lambda: submit(True)).pack(
        side="left", padx=6
    )
    ttk.Button(actions, text="Закрыть", command=window.destroy).pack(side="right")
    note.set("Проверка обращается к Telegram и отправляет один тестовый запрос в API.")
    refresh()
    entries["BOT_TOKEN"].focus_set()
    window.bind("<Escape>", lambda event: window.destroy())
    window.lift()
    window.mainloop()


if __name__ == "__main__":
    try:
        main()
    except (tk.TclError, OSError, ValueError, subprocess.SubprocessError):
        sys.exit(1)
