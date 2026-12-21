from unittest.mock import AsyncMock

import pytest

from scripts import check_api as api


@pytest.mark.parametrize(
    ("code", "body", "expected"),
    [
        (429, {"error": "concurrency private"}, "одновременных"),
        (403, {"error": "private"}, "запрещён"),
        (401, {"error": "invalid_api_key private"}, "отклонён"),
        (503, {"error": "no available channel private"}, "маршрута"),
        (200, {"choices": [{"message": {"content": "private"}}]}, "Получен текст"),
        (200, {"error": "private"}, "Нет ожидаемого"),
    ],
)
def test_classification(code, body, expected):
    result, ok = api.classify(code, body)
    assert expected in result and "private" not in result
    assert ok == ("choices" in body)


@pytest.mark.parametrize("status", [400, 401, 403, 422, 429, 503])
async def test_probe_limits(monkeypatch, status):
    data = {"LLM_BASE_URL": api.URL, "LLM_MODEL": api.MODEL, "LLM_API_KEY": "fictional"}
    monkeypatch.setattr(api, "read", lambda path: data)
    probe = AsyncMock(return_value=(f"HTTP {status}. Ошибка.", False))
    monkeypatch.setattr(api, "probe", probe)
    messages = []
    assert not await api.check(messages.append)
    assert probe.await_count == (2 if status in (400, 422) else 1)
    assert all(call.args[2]["model"] == api.MODEL for call in probe.await_args_list)
    assert "fictional" not in str(messages)
    data["LLM_BASE_URL"] = "https://example.org"
    probe.reset_mock()
    assert not await api.check(messages.append)
    probe.assert_not_awaited()
