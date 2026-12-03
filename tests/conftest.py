from __future__ import annotations

import pytest
import yaml
from fastapi.testclient import TestClient

from brainstorm.server import create_app


def mock_config() -> dict:
    def agent(agent_id, name, role, model, color, temperature=0.7):
        return {
            "id": agent_id,
            "name": name,
            "role": role,
            "description": f"{role}描述",
            "color": color,
            "provider": "mock",
            "model": model,
            "temperature": temperature,
            "system_prompt": f"你是{name}，一名{role}。",
        }

    return {
        "defaults": {
            "mode": "moderator",
            "max_rounds": 1,
            "max_turns": 6,
            "moderator_id": "siyuan",
            "history_limit": 40,
        },
        "providers": {"mock": {"type": "mock"}},
        "agents": [
            agent("siyuan", "思远", "主持人", "mock-moderator", "#8b5cf6", 0.2),
            agent("alan", "阿岚", "产品经理", "mock-strategist", "#f59e0b"),
            agent("laok", "老K", "架构师", "mock-architect", "#14b8a6", 0.4),
            agent("ciwei", "刺猬", "批判者", "mock-critic", "#f43f5e", 0.8),
        ],
    }


@pytest.fixture
def config_path(tmp_path):
    path = tmp_path / "brain-storm.yaml"
    path.write_text(yaml.safe_dump(mock_config(), allow_unicode=True), encoding="utf-8")
    return path


@pytest.fixture
def client(config_path, tmp_path):
    # env_path 必须指到临时目录，否则保存 Key 的测试会写进项目真实的 .env
    app = create_app(config_path=config_path, db_path=tmp_path / "test.db", env_path=tmp_path / ".env")
    with TestClient(app) as test_client:
        yield test_client


def sse_events(text: str) -> list[tuple[str, dict]]:
    import json

    events = []
    for block in text.strip().split("\n\n"):
        name = None
        data: list[str] = []
        for line in block.splitlines():
            if line.startswith("event:"):
                name = line[6:].strip()
            elif line.startswith("data:"):
                data.append(line[5:].strip())
        if name and data:
            events.append((name, json.loads("\n".join(data))))
    return events


@pytest.fixture
def create_session(client):
    def _create(agent_ids=("alan", "laok", "ciwei"), mode="round_robin", **extra):
        payload = {"agent_ids": list(agent_ids), "mode": mode, **extra}
        if mode == "moderator":
            payload.setdefault("moderator_id", "siyuan")
        response = client.post("/api/sessions", json=payload)
        assert response.status_code == 201, response.text
        return response.json()["session"]

    return _create
