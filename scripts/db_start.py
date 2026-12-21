"""Локальный запуск PostgreSQL. Вывод Docker может содержать секреты."""

import os
import tempfile

from scripts.common import CommandError


def docker_failure(stderr):
    text = stderr.lower()
    for markers, reason in [
        (
            ("error getting credentials", "docker-credential-", "error storing credentials"),
            "credentials",
        ),
        (
            ("port is already allocated", "address already in use", "ports are not available"),
            "port",
        ),
        (("no space left", "disk full"), "disk"),
        (("toomanyrequests", "too many requests", "rate limit"), "quota"),
        (("unauthorized", "denied: requested access", "authentication required"), "auth"),
        (("x509:", "certificate signed"), "tls"),
        (("no such host", "server misbehaving", "temporary failure in name resolution"), "dns"),
        (
            (
                "timeout",
                "timed out",
                "connection refused",
                "connection reset",
                "unexpected eof",
                "network is unreachable",
            ),
            "network",
        ),
        (("unhealthy", "exited (", "failed to start"), "health"),
        (("permission denied", "operation not permitted"), "permission"),
        (("conflict", "already in use"), "conflict"),
        (("manifest unknown", "no matching manifest"), "image"),
        (("failed to resolve reference", "failed to pull", "pull access denied"), "pull"),
    ]:
        if any(marker in text for marker in markers):
            return reason
    return "unknown"


HINTS = {
    "credentials": "Не сработал менеджер учётных данных Docker.",
    "port": "Порт PostgreSQL занят или недоступен.",
    "disk": "Закончилось место на диске Docker.",
    "quota": "Реестр ограничил частоту скачивания образов.",
    "auth": "Реестр не разрешил скачать образ.",
    "tls": "Docker не смог проверить TLS-сертификат.",
    "dns": "В Docker не работает разрешение имени хоста.",
    "network": "Соединение прервано или превышено время ожидания.",
    "health": "Контейнер PostgreSQL не прошёл проверку готовности.",
    "permission": "Операционная система отклонила доступ Docker.",
    "conflict": "Конфликт имён ресурсов Docker.",
    "image": "Образ не найден для этой платформы.",
    "pull": "Не удалось загрузить образ PostgreSQL.",
    "unknown": "Неизвестная ошибка Docker.",
}


def start_database(compose, root, env, run_command):
    def execute(args, label, environment):
        run_command(
            args,
            label=label,
            timeout=600,
            cwd=root,
            env=environment,
            diagnose=lambda msg: HINTS[docker_failure(msg)],
        )

    up = [*compose, "up", "-d", "--wait", "--wait-timeout", "90"]
    try:
        execute([*up, "db"], "PostgreSQL", env)
    except CommandError as exc:
        if HINTS["credentials"] not in str(exc):
            raise
        # Используем тот же локальный сокет. Не меняем ~/.docker и не читаем ключи.
        host = run_command(
            ["docker", "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"],
            label="Адрес локального Docker",
        ).strip()
        if not host.startswith("unix:///") or os.getenv("DOCKER_HOST") not in (None, host):
            raise
        print(
            "Ошибка менеджера паролей Docker. Скачиваю публичный образ PostgreSQL отдельно.",
            flush=True,
        )
        clean = {k: v for k, v in os.environ.items() if k in {"HOME", "PATH", "TMPDIR", "LANG"}}
        with tempfile.TemporaryDirectory() as folder:
            execute(
                [
                    "docker",
                    "--config",
                    folder,
                    "--host",
                    host,
                    "pull",
                    "docker.io/library/postgres:16-bookworm",
                ],
                "Скачивание PostgreSQL",
                clean,
            )
        execute([*up, "--pull", "never", "db"], "Запуск PostgreSQL", env)
