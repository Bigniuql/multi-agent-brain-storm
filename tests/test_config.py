from __future__ import annotations

import pytest

from brainstorm.config import ConfigError, load_config


def _write(tmp_path, data):
    import yaml

    path = tmp_path / "cfg.yaml"
    path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    return path


def test_rejects_duplicate_agent_ids(tmp_path):
    data = {
        "providers": {"mock": {"type": "mock"}},
        "agents": [
            {"id": "a", "name": "A", "provider": "mock", "model": "m"},
            {"id": "a", "name": "B", "provider": "mock", "model": "m"},
        ],
    }
    with pytest.raises(ConfigError, match="重复的 id"):
        load_config(_write(tmp_path, data))


def test_rejects_unknown_provider(tmp_path):
    data = {
        "providers": {"mock": {"type": "mock"}},
        "agents": [{"id": "a", "name": "A", "provider": "nope", "model": "m"}],
    }
    with pytest.raises(ConfigError, match="未定义的 provider"):
        load_config(_write(tmp_path, data))


def test_rejects_bad_mode(tmp_path):
    data = {
        "defaults": {"mode": "debate"},
        "providers": {"mock": {"type": "mock"}},
        "agents": [{"id": "a", "name": "A", "provider": "mock", "model": "m"}],
    }
    with pytest.raises(ConfigError, match="mode"):
        load_config(_write(tmp_path, data))


def test_unresolved_env_marks_provider_not_ready(tmp_path, monkeypatch):
    monkeypatch.delenv("MISSING_KEY", raising=False)
    data = {
        "providers": {
            "mock": {"type": "mock"},
            "remote": {
                "type": "openai",
                "base_url": "https://example.com/v1",
                "api_key": "${MISSING_KEY}",
            },
        },
        "agents": [{"id": "a", "name": "A", "provider": "remote", "model": "m"}],
    }
    config = load_config(_write(tmp_path, data))
    assert config.providers["remote"].ready is False
    assert config.providers["remote"].api_key == ""


def test_env_expansion_and_defaults(tmp_path, monkeypatch):
    monkeypatch.setenv("DEMO_KEY", "sk-test")
    data = {
        "defaults": {"moderator_id": "a", "max_rounds": 2},
        "providers": {
            "mock": {"type": "mock"},
            "remote": {
                "type": "openai",
                "base_url": "https://example.com/v1/",
                "api_key": "${DEMO_KEY}",
            },
        },
        "agents": [{"id": "a", "name": "A", "provider": "remote", "model": "m"}],
    }
    config = load_config(_write(tmp_path, data))
    assert config.providers["remote"].api_key == "sk-test"
    assert config.providers["remote"].base_url == "https://example.com/v1"
    assert config.defaults.max_rounds == 2
    assert config.db_path.name == "brain-storm.db"
