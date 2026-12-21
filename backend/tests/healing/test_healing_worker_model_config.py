"""Healing worker model selection must be explicit before it opens Redis or calls an LLM."""

import asyncio
from pathlib import Path

import pytest
import yaml

from api.jobs import healing_worker


def test_llm_mode_uses_explicit_model_without_network(monkeypatch):
    monkeypatch.setenv("OPENAI_MODEL", "  configured-model  ")
    diagnosis, recovery = healing_worker.resolve_worker_judges(
        app_env="prod", judge_mode="llm", api_key="test-only-key",
        urlopen=lambda *_args, **_kwargs: pytest.fail("unexpected LLM call"),
    )
    assert callable(diagnosis) and callable(recovery)
    assert diagnosis.__closure__ is not None
    assert "configured-model" in [cell.cell_contents for cell in diagnosis.__closure__]


@pytest.mark.parametrize("model", [None, "", " \t "])
def test_llm_mode_rejects_missing_or_empty_model_before_network(monkeypatch, model):
    if model is None:
        monkeypatch.delenv("OPENAI_MODEL", raising=False)
    else:
        monkeypatch.setenv("OPENAI_MODEL", model)
    with pytest.raises(RuntimeError, match="OPENAI_MODEL"):
        healing_worker.resolve_worker_judges(
            app_env="prod", judge_mode="llm", api_key="test-only-key",
            urlopen=lambda *_args, **_kwargs: pytest.fail("unexpected LLM call"),
        )


def test_b1_starts_without_model_or_llm(monkeypatch):
    monkeypatch.setenv("HEALING_DECISION_MODE", "b1")
    monkeypatch.setenv("OPENAI_MODEL", "")
    monkeypatch.setattr(healing_worker, "resolve_worker_judges", lambda: pytest.fail("B1 loaded LLM"))

    class RedisReached(Exception):
        pass

    monkeypatch.setattr(healing_worker.Redis, "from_url", lambda *_args, **_kwargs: (_ for _ in ()).throw(RedisReached))
    with pytest.raises(RedisReached):
        asyncio.run(healing_worker.run_worker_forever())


def test_agent_worker_blocks_start_before_redis_without_model(monkeypatch):
    monkeypatch.setenv("HEALING_DECISION_MODE", "agent")
    monkeypatch.setenv("HEALING_JUDGE_MODE", "llm")
    monkeypatch.setenv("OPENAI_API_KEY", "test-only-key")
    monkeypatch.setenv("OPENAI_MODEL", "")
    monkeypatch.setattr(healing_worker.Redis, "from_url", lambda *_args, **_kwargs: pytest.fail("Redis opened"))
    with pytest.raises(RuntimeError, match="non-empty OPENAI_MODEL"):
        asyncio.run(healing_worker.run_worker_forever())


def test_compose_passes_model_and_example_names_it():
    root = Path(__file__).resolve().parents[3]
    compose = yaml.safe_load((root / "docker/compose/compose.yaml").read_text(encoding="utf-8"))
    env = compose["services"]["healing-worker"]["environment"]
    assert env["OPENAI_MODEL"] == "${OPENAI_MODEL:-}"
    assert env["HEALING_DECISION_MODE"] == "${HEALING_DECISION_MODE:-agent}"
    assert "OPENAI_MODEL=gpt-4o-mini" in (root / ".env.example").read_text(encoding="utf-8")
