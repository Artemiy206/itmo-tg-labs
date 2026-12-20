from unittest.mock import Mock

import pytest

from scripts import form, setup


@pytest.mark.parametrize(
    "value",
    ["https://example.org/v1", "demo/model:free", "fake-test-key", "123:fictional-token"],
)
def test_paste_button_replaces_single_value(monkeypatch, value):
    field, note = Mock(), Mock()
    clipboard = Mock(return_value=Mock(returncode=0, stdout=value + "\n"))
    monkeypatch.setattr(form.sys, "platform", "darwin")
    monkeypatch.setattr(form.subprocess, "run", clipboard)
    assert form.paste(field, note, replace=True) == "break"
    field.delete.assert_called_once_with(0, "end")
    field.insert.assert_called_once_with(0, value)
    field.clipboard_get.assert_not_called()
    assert value not in str(note.set.call_args)


def test_paste_keyboard_replaces_selection(monkeypatch):
    field, note = Mock(), Mock()
    monkeypatch.setattr(form, "clipboard_text", lambda _: "abc")
    field.selection_present.return_value = True
    field.index.side_effect = [2, 5]
    assert form.paste(field, note) == "break"
    field.delete.assert_called_once_with(2, 5)
    field.insert.assert_called_once_with(2, "abc")
    field.icursor.assert_called_once_with(5)


def test_native_clipboard_fallback(monkeypatch):
    field, note = Mock(), Mock()
    monkeypatch.setattr(form.sys, "platform", "darwin")
    monkeypatch.setattr(form.subprocess, "run", Mock(side_effect=OSError()))
    field.clipboard_get.return_value = "example"
    field.selection_present.return_value = False
    field.index.return_value = 3
    assert form.paste(field, note) == "break"
    field.insert.assert_called_once_with(3, "example")


@pytest.mark.parametrize("value", ["", "  ", "secret\nsecond"])
def test_invalid_clipboard_preserves_value(monkeypatch, value):
    field, note = Mock(), Mock()
    monkeypatch.setattr(form, "clipboard_text", lambda _: value)
    assert form.paste(field, note, replace=True) == "break"
    field.delete.assert_not_called()
    field.insert.assert_not_called()
    assert "secret" not in str(note.set.call_args)


def test_api_terminal_keeps_token(tmp_path, monkeypatch):
    path = tmp_path / ".env"
    setup.save(path, {"BOT_TOKEN": "123:fictional-token"})
    monkeypatch.setattr(setup.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", Mock(side_effect=["https://example.org/v1", "demo"]))
    hidden = Mock(return_value="fake-key")
    monkeypatch.setattr(setup.getpass, "getpass", hidden)
    setup.terminal(path, api_only=True)
    hidden.assert_called_once()
    values = setup.read(path)
    assert values["BOT_TOKEN"] == "123:fictional-token"
    assert values["LLM_API_KEY"] == "fake-key"
