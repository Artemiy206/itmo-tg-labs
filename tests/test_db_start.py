import subprocess
from unittest.mock import Mock

import pytest

from scripts.common import CommandError, run_command
from scripts.db_start import HINTS, start_database


@pytest.mark.parametrize(
    "reason,stderr",
    [
        ("port", "address already in use"),
        ("dns", "lookup registry: no such host"),
        ("health", "container unhealthy"),
        ("unknown", "unknown failure"),
    ],
)
def test_failure_redacted(tmp_path, monkeypatch, reason, stderr):
    runner = Mock(return_value=subprocess.CompletedProcess([], 1, "secret", stderr + " secret"))
    monkeypatch.setattr(subprocess, "run", runner)
    with pytest.raises(CommandError) as caught:
        start_database(["docker-compose"], tmp_path, {}, run_command)
    assert HINTS[reason] in str(caught.value)
    assert "secret" not in str(caught.value)
    runner.assert_called_once()


def test_pull_official_image_only_on_helper_error(tmp_path, monkeypatch):
    monkeypatch.delenv("DOCKER_HOST", raising=False)
    monkeypatch.setenv("BOT_TOKEN", "fictional")

    def reply(code=0, out="", err=""):
        return subprocess.CompletedProcess([], code, out, err)

    runner = Mock(
        side_effect=[
            reply(1, err="error getting credentials"),
            reply(out="unix:///tmp/docker.sock"),
            reply(),
            reply(),
        ]
    )
    monkeypatch.setattr(subprocess, "run", runner)
    start_database(["docker-compose"], tmp_path, {"BOT_TOKEN": "fictional"}, run_command)
    pull = runner.call_args_list[2]
    assert pull.args[0][-2:] == ["pull", "docker.io/library/postgres:16-bookworm"]
    assert "BOT_TOKEN" not in pull.kwargs["env"]
    assert runner.call_args.args[0][-3:] == ["--pull", "never", "db"]
