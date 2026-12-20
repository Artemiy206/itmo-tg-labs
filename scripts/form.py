"""Окно настройки для Mac. Для интерфейса подходит любой Python 3 с Tk."""

import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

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


def clipboard_text(field):
    """Читаем буфер только по явной команде пользователя."""
    if sys.platform == "darwin":
        try:
            result = subprocess.run(
                ["/usr/bin/pbpaste", "-Prefer", "txt"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=2,
                check=False,
            )
            if result.returncode == 0 and result.stdout:
                return result.stdout
        except (OSError, UnicodeError, subprocess.SubprocessError):
            pass
    return field.clipboard_get()


def paste(field, note, *, replace=False):
    try:
        text = clipboard_text(field).strip()
    except Exception:
        note.set("Не удалось прочитать буфер. Скопируйте значение ещё раз.")
        return "break"
    if not text or not text.isprintable() or any(c.isspace() for c in text):
        note.set("Скопируйте одно значение без пробелов и переносов строки.")
        return "break"
    field.focus_set()
    if replace:
        start, end = 0, "end"
    elif field.selection_present():
        start, end = field.index("sel.first"), field.index("sel.last")
    else:
        start = end = field.index("insert")
    field.delete(start, end)
    field.insert(start, text)
    field.icursor(start + len(text))
    if replace:
        field.xview_moveto(1.0)
    note.set("Вставлено. Нажмите «Сохранить», когда закончите.")
    return "break"


def main():
    import tkinter as tk
    from tkinter import ttk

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
    note = tk.StringVar()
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
        row = ttk.Frame(panel)
        row.grid(row=3 + 2 * i, column=0, sticky="ew")
        row.columnconfigure(0, weight=1)
        field = ttk.Entry(row, width=43, show="•" if secret else "", exportselection=False)
        field.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        ttk.Button(
            row,
            text="Вставить",
            takefocus=False,
            command=lambda f=field: paste(f, note, replace=True),
        ).grid(row=0, column=1)
        field.bind("<<Paste>>", lambda event: paste(event.widget, note))
        field.bind("<Control-v>", lambda event: paste(event.widget, note))
        if sys.platform == "darwin":
            field.bind("<Command-v>", lambda event: paste(event.widget, note))
            field.bind(
                "<Command-KeyPress>",
                lambda event: (
                    paste(event.widget, note)
                    if event.char.lower() in ("м", "v")
                    or event.keysym.lower() in ("cyrillic_em", "v")
                    else None
                ),
            )
        entries[key] = field
    ttk.Label(
        panel,
        text="Секреты сохраняются в .env на Mac. Пустое поле оставляет прежнее значение.",
        wraplength=430,
    ).grid(row=10, column=0, sticky="w", pady=(14, 6))
    actions = ttk.Frame(panel)
    actions.grid(row=11, column=0, sticky="ew", pady=(8, 8))
    ttk.Label(panel, textvariable=note, wraplength=440, justify="left").grid(
        row=12, column=0, sticky="w"
    )

    def refresh(initial=False):
        code, raw = backend("status")
        if code:
            note.set("Не удалось прочитать настройки.")
            return
        state = json.loads(raw)
        for key, name in (("LLM_BASE_URL", "url"), ("LLM_MODEL", "model")):
            if initial:
                entries[key].insert(0, state[name])
        for key, name in (("BOT_TOKEN", "token"), ("LLM_API_KEY", "key")):
            labels[key].configure(
                text=dict(fields)[key] + ("   ·   сохранён" if state[name] else "")
            )

        if initial:
            for key, name in (
                ("BOT_TOKEN", "token"),
                ("LLM_BASE_URL", "url"),
                ("LLM_MODEL", "model"),
                ("LLM_API_KEY", "key"),
            ):
                if not state[name]:
                    entries[key].focus_set()
                    break
            else:
                entries["LLM_BASE_URL"].focus_set()

    worker = ThreadPoolExecutor(max_workers=1)

    def done(future, submitted):
        if not future.done():
            window.after(100, done, future, submitted)
            return
        try:
            code, msg = future.result()
            edited = any(entry.get() != submitted[k] for k, entry in entries.items())
            note.set(msg + (" Есть несохранённые изменения." if edited else ""))
            if not code:
                for key in ("BOT_TOKEN", "LLM_API_KEY"):
                    if entries[key].get() == submitted[key]:
                        entries[key].delete(0, tk.END)
                refresh()
        except (OSError, ValueError, subprocess.SubprocessError):
            note.set("Не удалось завершить настройку. Проверьте сеть и окружение.")
        finally:
            for widget in actions.winfo_children()[:2]:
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
        for widget in actions.winfo_children()[:2]:
            widget.configure(state="disabled")
        note.set("Проверяю подключения…" if test else "Сохраняю…")
        done(worker.submit(send, values, test), values)

    ttk.Button(actions, text="Сохранить", command=lambda: submit(False)).pack(side="left")
    ttk.Button(actions, text="Сохранить и проверить", command=lambda: submit(True)).pack(
        side="left", padx=6
    )
    ttk.Button(actions, text="Закрыть", command=window.destroy).pack(side="right")
    note.set("Проверка обращается к Telegram и отправляет один тестовый запрос в API.")
    refresh(initial=True)
    window.bind("<Escape>", lambda event: window.destroy())
    window.lift()
    window.mainloop()


if __name__ == "__main__":
    try:
        import tkinter as tk
    except ImportError:
        sys.exit(1)
    try:
        main()
    except (tk.TclError, OSError, ValueError, subprocess.SubprocessError):
        sys.exit(1)
