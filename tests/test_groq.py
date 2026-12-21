from unittest.mock import MagicMock

import pytest

from app.config import ConfigError
from app.llm import ModelError
from scripts import groq
from scripts.setup import read, save


@pytest.mark.parametrize("status", [200, 401, 429])
async def test_switch(tmp_path, monkeypatch, status):
    path = tmp_path / ".env"
    save(
        path,
        {
            "BOT_TOKEN": "123:fictional",
            "LLM_BASE_URL": "https://example.org/v1",
            "LLM_MODEL": "test",
            "LLM_API_KEY": "old",
        },
    )
    before = read(path)
    context = MagicMock()
    session = context.__aenter__.return_value = MagicMock()
    response = session.post.return_value.__aenter__.return_value
    response.status = status
    response.headers = {}
    response.json.return_value = {"choices": [{"message": {"content": "OK"}}]}
    monkeypatch.setattr(groq, "ClientSession", lambda: context)
    with pytest.raises(ConfigError):
        await groq.switch(path, "old")
    session.post.assert_not_called()
    if status == 200:
        await groq.switch(path, "gsk_fake")
        assert read(path) == {
            **before,
            "LLM_BASE_URL": groq.URL,
            "LLM_API_KEY": "gsk_fake",
            "LLM_MODEL": groq.MODEL,
        }
    else:
        with pytest.raises(ModelError):
            await groq.switch(path, "gsk_fake")
        assert read(path) == before
    assert session.post.call_args.kwargs["json"]["reasoning_effort"] == "none"
    assert session.post.call_args.args[0] == groq.URL + "/chat/completions"


@pytest.mark.parametrize("delay, attempts", [("2", 2), ("45", 1), ("bad", 1)])
async def test_backoff(monkeypatch, delay, attempts):
    from unittest.mock import AsyncMock

    from app import llm

    sleep = AsyncMock()
    monkeypatch.setattr(llm.asyncio, "sleep", sleep)
    session = MagicMock()
    response = session.post.return_value.__aenter__.return_value
    response.status = 429
    response.headers = {
        "Retry-After": delay,
        "x-ratelimit-remaining-requests": "12",
        "x-ratelimit-remaining-tokens": "1",
    }
    response.json.return_value = {"error": {"message": "secret tokens per minute (TPM)"}}
    cfg = groq.Settings(
        bot_token="123:fictional",
        postgres_password="fake",
        llm_base_url=groq.URL,
        llm_model=groq.MODEL,
    )
    with pytest.raises(ModelError) as exc:
        await groq.Client(session, cfg).complete([], 0.3)
    assert session.post.call_count == attempts
    assert sleep.await_count == attempts - 1
    assert "secret" not in exc.value.detail and "secret" not in str(exc.value)
    assert "токенов в минуту" in exc.value.detail and "12" in exc.value.detail
