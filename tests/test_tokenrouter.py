from unittest.mock import AsyncMock, Mock

import pytest

from app.config import ConfigError
from scripts import tokenrouter as tr
from scripts.setup import read, save


def test_key_only(tmp_path, monkeypatch):
    path = tmp_path / ".env"
    save(path, {"BOT_TOKEN": "123:fictional-token"})
    initial = read(path)
    monkeypatch.setattr(tr.sys.stdin, "isatty", lambda: True)
    ask = Mock(return_value="fictional-key")
    monkeypatch.setattr(tr.getpass, "getpass", ask)
    tr.configure(path)
    tr.configure(path)
    ask.assert_called_once()
    values = read(path)
    assert values["BOT_TOKEN"] == initial["BOT_TOKEN"]
    assert values["POSTGRES_PASSWORD"] == initial["POSTGRES_PASSWORD"]
    assert values["LLM_MODEL"] == "deepseek/deepseek-v4.1-flash-1214-free"
    assert values["LLM_BASE_URL"] == "https://api.tokenrouter.com/v1"
    assert values["LLM_API_KEY"] == "fictional-key"


def test_reject_other_provider(tmp_path):
    path = tmp_path / ".env"
    save(
        path,
        {
            "BOT_TOKEN": "123:fixture",
            "LLM_MODEL": "test",
            "LLM_BASE_URL": "https://example.org/v1",
            "LLM_API_KEY": "fake-key",
        },
    )
    original = path.read_bytes()
    with pytest.raises(ConfigError, match="другой провайдер"):
        tr.configure(path)
    assert path.read_bytes() == original


@pytest.mark.parametrize(
    ("ready", "message", "code"),
    [
        (True, "Telegram доступен. Модель ответила.", 0),
        (True, "Telegram доступен. HTTP 429.", 0),
        (False, "Telegram отклонил токен.", 1),
        (False, "Нужно отключить webhook.", 1),
    ],
)
def test_preflight(tmp_path, monkeypatch, ready, message, code):
    monkeypatch.setattr(tr, "ROOT", tmp_path)
    monkeypatch.setattr(tr, "configure", Mock())
    monkeypatch.setattr(tr, "check_services", AsyncMock(return_value=(ready, message)))
    assert tr.main() == code
