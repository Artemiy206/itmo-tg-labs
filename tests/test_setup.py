import os
import shutil
import stat
import subprocess
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.config import ConfigError, Settings
from app.llm import Reply
from scripts import setup
from scripts.server_env import prepare
from scripts.setup import public, read, save

TOKEN = "123456789:fictional-token"
VALUES = {
    "BOT_TOKEN": TOKEN,
    "LLM_BASE_URL": "https://api.example.org/openai/v1/chat/completions",
    "LLM_MODEL": "provider/model:free",
    "LLM_API_KEY": "fictional-key",
}


def test_token_then_provider(tmp_path):
    path = tmp_path / ".env"
    save(path, {"BOT_TOKEN": TOKEN})
    initial = read(path)
    assert initial["BOT_TOKEN"] == TOKEN
    assert public(path) == {"token": True, "key": False, "url": "", "model": ""}
    save(path, {**VALUES, "BOT_TOKEN": ""})
    cfg = Settings.load(path, environ={})
    assert cfg.bot_token == TOKEN
    assert cfg.postgres_password == initial["POSTGRES_PASSWORD"]
    assert cfg.llm_base_url == "https://api.example.org/openai/v1"
    assert cfg.llm_api_key == "fictional-key"
    assert TOKEN not in str(public(path))
    assert cfg.llm_api_key not in str(public(path))
    assert cfg.llm_api_key not in repr(cfg)
    if os.name == "posix":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600


@pytest.mark.parametrize(
    "change",
    [
        {"BOT_TOKEN": "bad-token"},
        {"BOT_TOKEN": "123:token\nKEY=bad"},
        {"LLM_BASE_URL": "http://example.org"},
        {"LLM_BASE_URL": "https://other.example.org/v1"},
        {"LLM_BASE_URL": "https://user:pass@example.org/v1", "LLM_API_KEY": "new"},
        {"LLM_API_KEY": TOKEN},
    ],
)
def test_invalid_or_changed_host_preserves_old_config(tmp_path, change):
    path = tmp_path / ".env"
    save(path, VALUES)
    original = path.read_bytes()
    with pytest.raises(ConfigError) as error:
        save(path, change)
    assert path.read_bytes() == original
    assert TOKEN not in str(error.value)
    assert "fictional-key" not in str(error.value)


def test_partial_provider_is_not_saved(tmp_path):
    path = tmp_path / ".env"
    with pytest.raises(ConfigError, match="LLM_API_KEY"):
        save(path, {**VALUES, "LLM_API_KEY": ""})
    assert not path.exists()


async def test_check_with_or_without_model(tmp_path, monkeypatch):
    path = tmp_path / ".env"
    save(path, {"BOT_TOKEN": TOKEN})
    bot = MagicMock()
    bot.get_me = AsyncMock()
    bot.get_webhook_info = AsyncMock(return_value=MagicMock(url=""))
    bot.session.close = AsyncMock()
    monkeypatch.setattr(setup, "create_bot", lambda cfg: bot)
    call = AsyncMock(return_value=Reply("OK"))
    monkeypatch.setattr(setup.Client, "complete", call)
    assert await setup.check(path) == "Telegram доступен. Данные API пока не заполнены."
    call.assert_not_awaited()
    save(path, VALUES)
    assert await setup.check(path) == "Telegram доступен. Модель ответила."
    call.assert_awaited_once()
    bot.get_me.side_effect = ValueError(TOKEN)
    call.side_effect = RuntimeError("fictional-key")
    result = await setup.check(path)
    assert "токен" in result and "API" in result
    assert TOKEN not in result and "fictional-key" not in result
    assert bot.session.close.await_count == 3


def test_server_env_uses_own_db_password(tmp_path):
    path = tmp_path / ".env"
    save(path, VALUES)
    target = prepare(tmp_path)
    server = read(target)
    assert server["POSTGRES_PASSWORD"] != read(path)["POSTGRES_PASSWORD"]
    assert server["BOT_TOKEN"] == TOKEN
    assert server["LLM_API_KEY"] == "fictional-key"
    assert "POSTGRES_HOST" not in server
    save(path, {"LLM_API_KEY": "changed"})
    assert prepare(tmp_path) == target
    assert read(target)["POSTGRES_PASSWORD"] == server["POSTGRES_PASSWORD"]
    assert read(target)["LLM_API_KEY"] == "changed"
    if os.name == "posix":
        assert stat.S_IMODE(target.stat().st_mode) == 0o600


@pytest.mark.skipif(os.name != "posix" or not shutil.which("docker"), reason="Linux/macOS Docker")
def test_server_compose_does_not_print_credentials(tmp_path):
    root = Path(__file__).resolve().parents[1]
    (tmp_path / "scripts").mkdir()
    shutil.copy(root / "scripts/server.sh", tmp_path / "scripts")
    shutil.copy(root / "compose.yaml", tmp_path)
    save(tmp_path / ".env", VALUES)
    prepare(tmp_path)
    result = subprocess.run(
        ["bash", "scripts/server.sh", "check"], cwd=tmp_path, capture_output=True, text=True
    )
    assert result.returncode == 0
    assert not result.stdout
    assert "fictional-key" not in result.stderr and TOKEN not in result.stderr


async def test_failure_does_not_block_polling(tmp_path, monkeypatch):
    path = tmp_path / ".env"
    save(path, VALUES)
    bot = MagicMock()
    bot.get_me = AsyncMock()
    bot.get_webhook_info = AsyncMock(return_value=MagicMock(url=""))
    bot.session.close = AsyncMock()
    monkeypatch.setattr(setup, "create_bot", lambda cfg: bot)
    session = MagicMock()
    session.__aenter__.return_value = MagicMock()
    response = session.__aenter__.return_value.post.return_value.__aenter__.return_value
    response.status = 429
    response.headers = {}
    response.json.return_value = {"error": "fictional-key"}
    monkeypatch.setattr(setup, "ClientSession", lambda: session)
    ready, message = await setup.check_services(path)
    assert ready and "HTTP 429" in message and "fictional-key" not in message
    bot.get_webhook_info.return_value.url = "https://example.org"
    assert not (await setup.check_services(path))[0]
