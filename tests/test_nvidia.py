from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from typer.testing import CliRunner

from navya import cli
from navya.env_file import load_env_file
from navya.planner import PlanningError
from navya.planners.openai_compat import OpenAICompatibleModel


def test_env_file_fills_missing_values_only(tmp_path: Path) -> None:
    path = tmp_path / ".env"
    path.write_text(
        "# comment\n\nNAVYA_A=one\nNAVYA_B = 'two'\nexport NAVYA_C=\"three\"\nNAVYA_EMPTY=\nbroken line\n",
        encoding="utf-8",
    )
    env = {"NAVYA_A": "already"}
    assert load_env_file(path, env) == ["NAVYA_B", "NAVYA_C"]
    assert env == {"NAVYA_A": "already", "NAVYA_B": "two", "NAVYA_C": "three"}
    assert load_env_file(tmp_path / "missing.env", env) == []


class Post:
    def __init__(self, *replies) -> None:
        self.replies = list(replies)
        self.calls: list[tuple[str, dict, dict]] = []

    def __call__(self, url: str, payload: dict, headers: dict) -> dict:
        self.calls.append((url, json.loads(json.dumps(payload)), headers))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def chat(content: str) -> dict:
    return {"choices": [{"message": {"role": "assistant", "content": content}}]}


def model(post: Post) -> OpenAICompatibleModel:
    return OpenAICompatibleModel("nvidia/test", "nvapi-SECRET", "https://integrate.api.nvidia.com/v1", post=post)


def test_sends_an_openai_style_request() -> None:
    post = Post(chat('{"done": true, "answer": "hi", "steps": []}'))
    assert model(post).complete("sys", "user", schema={"type": "object"}) == (
        '{"done": true, "answer": "hi", "steps": []}'
    )
    url, payload, headers = post.calls[0]
    assert url == "https://integrate.api.nvidia.com/v1/chat/completions"
    assert headers["Authorization"] == "Bearer nvapi-SECRET"
    assert payload["model"] == "nvidia/test"
    assert payload["messages"] == [{"role": "system", "content": "sys"}, {"role": "user", "content": "user"}]
    assert payload["temperature"] == 0
    assert payload["response_format"] == {"type": "json_object"}


def test_strips_reasoning_and_surrounding_text() -> None:
    post = Post(chat('<think>let me plan {not json}</think>\nSure! {"done": true, "answer": "x", "steps": []} hope this helps'))
    assert json.loads(model(post).complete("s", "u"))["answer"] == "x"


def test_retries_without_json_mode_when_the_model_rejects_it() -> None:
    request = httpx.Request("POST", "https://integrate.api.nvidia.com/v1/chat/completions")
    rejected = httpx.HTTPStatusError("400", request=request, response=httpx.Response(400, request=request))
    post = Post(rejected, chat('{"done": true, "answer": "x", "steps": []}'))
    model(post).complete("s", "u")
    assert "response_format" not in post.calls[1][1]


def test_errors_never_contain_the_key() -> None:
    post = Post(ConnectionError("Bearer nvapi-SECRET refused"))
    with pytest.raises(PlanningError) as caught:
        model(post).complete("s", "u")
    assert "nvapi-SECRET" not in str(caught.value)


def test_requires_https() -> None:
    with pytest.raises(PlanningError, match="HTTPS"):
        OpenAICompatibleModel("m", "k", "http://integrate.api.nvidia.com/v1")


def test_nvidia_needs_opt_in_and_a_key(monkeypatch) -> None:
    for name in ("NAVYA_CLOUD_ENABLED", "NAVYA_NVIDIA_API_KEY", "NAVYA_CLOUD_SHARE_RESULTS"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(PlanningError, match="NAVYA_CLOUD_ENABLED"):
        OpenAICompatibleModel.nvidia_from_env(share_results=False)
    monkeypatch.setenv("NAVYA_CLOUD_ENABLED", "1")
    with pytest.raises(PlanningError, match="NAVYA_NVIDIA_API_KEY"):
        OpenAICompatibleModel.nvidia_from_env(share_results=False)
    monkeypatch.setenv("NAVYA_NVIDIA_API_KEY", "nvapi-x")
    with pytest.raises(PlanningError, match="NAVYA_CLOUD_SHARE_RESULTS"):
        OpenAICompatibleModel.nvidia_from_env(share_results=True)
    monkeypatch.setenv("NAVYA_CLOUD_SHARE_RESULTS", "1")
    built = OpenAICompatibleModel.nvidia_from_env(share_results=True)
    assert built.model == "nvidia/nemotron-3-ultra-550b-a55b"


def test_cli_chooses_nvidia_for_cloud_when_configured(monkeypatch) -> None:
    monkeypatch.setenv("NAVYA_CLOUD_PROVIDER", "nvidia")
    monkeypatch.setenv("NAVYA_CLOUD_ENABLED", "1")
    monkeypatch.setenv("NAVYA_CLOUD_SHARE_RESULTS", "1")
    monkeypatch.setenv("NAVYA_NVIDIA_API_KEY", "nvapi-x")
    for kind in ("cloud", "nvidia"):
        model = cli.make_model(kind, [])
        assert isinstance(getattr(model, "strong", model), OpenAICompatibleModel)


def test_doctor_reports_nvidia_without_the_key(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "ollama_models", lambda: None)
    monkeypatch.setenv("NAVYA_NVIDIA_API_KEY", "nvapi-TOPSECRET123")
    out = CliRunner().invoke(cli.app, ["doctor"]).stdout
    assert "NVIDIA" in out and "key set" in out
    assert "TOPSECRET" not in out


def test_cli_reads_the_env_file_in_the_current_folder(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("NAVYA_ENV_FILE")
    monkeypatch.setenv("NAVYA_NVIDIA_API_KEY", "")  # restored after the test
    monkeypatch.setattr(cli, "ollama_models", lambda: None)
    (tmp_path / ".env").write_text("NAVYA_NVIDIA_API_KEY=nvapi-fromfile\n", encoding="utf-8")
    out = CliRunner().invoke(cli.app, ["doctor"]).stdout
    assert "key set" in out
