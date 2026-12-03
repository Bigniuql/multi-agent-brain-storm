from __future__ import annotations

import json

import httpx
import pytest
import yaml

from brainstorm.config import ConfigStore, load_config
from brainstorm.providers import ModelGateway, ProviderError

CONFIG = {
    "providers": {
        "remote": {
            "type": "openai",
            "base_url": "https://llm.example.com/v1/",
            "api_key": "sk-test",
            "stream_usage": True,
        }
    },
    "agents": [{"id": "a", "name": "甲", "provider": "remote", "model": "model-a", "temperature": 0.3}],
}


def make_config(tmp_path):
    path = tmp_path / "cfg.yaml"
    path.write_text(yaml.safe_dump(CONFIG, allow_unicode=True), encoding="utf-8")
    return load_config(path), ConfigStore(path)


async def test_openai_compatible_stream_uses_agent_model(tmp_path):
    config, store = make_config(tmp_path)
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://llm.example.com/v1/chat/completions"
        captured["payload"] = json.loads(request.content)
        captured["auth"] = request.headers.get("authorization")
        body = (
            'data: {"choices":[{"delta":{"content":"你"}}]}\n\n'
            'data: {"choices":[{"delta":{"content":"好"}}]}\n\n'
            'data: {"choices":[],"usage":{"prompt_tokens":3,"completion_tokens":2}}\n\n'
            "data: [DONE]\n\n"
        )
        return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    gateway = ModelGateway(store, client=client)
    try:
        chunks = [chunk async for chunk in gateway.stream(config, config.get_agent("a"), [{"role": "user", "content": "hi"}])]
    finally:
        await client.aclose()

    assert "".join(chunk.text for chunk in chunks) == "你好"
    assert chunks[-1].usage == {"prompt_tokens": 3, "completion_tokens": 2}
    assert captured["payload"]["model"] == "model-a"
    assert captured["payload"]["temperature"] == 0.3
    assert captured["payload"]["stream"] is True
    assert captured["payload"]["stream_options"] == {"include_usage": True}
    assert captured["auth"] == "Bearer sk-test"


async def test_provider_error_surfaces_status_and_hides_key(tmp_path):
    config, store = make_config(tmp_path)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": {"message": "invalid api key"}})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    gateway = ModelGateway(store, client=client)
    try:
        with pytest.raises(ProviderError) as excinfo:
            await gateway.complete(config, config.get_agent("a"), [{"role": "user", "content": "hi"}])
    finally:
        await client.aclose()

    message = str(excinfo.value)
    assert "HTTP 401" in message
    assert "invalid api key" in message
    assert "sk-test" not in message


async def test_missing_api_key_fails_fast(tmp_path, monkeypatch):
    monkeypatch.delenv("NO_SUCH_KEY", raising=False)
    data = {
        "providers": {
            "remote": {
                "type": "openai",
                "base_url": "https://llm.example.com/v1",
                "api_key": "${NO_SUCH_KEY}",
            }
        },
        "agents": [{"id": "a", "name": "甲", "provider": "remote", "model": "model-a"}],
    }
    path = tmp_path / "cfg.yaml"
    path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    config = load_config(path)
    gateway = ModelGateway(ConfigStore(path))
    with pytest.raises(ProviderError, match="缺少 API Key"):
        await gateway.complete(config, config.get_agent("a"), [{"role": "user", "content": "hi"}])


async def test_anthropic_messages_stream(tmp_path):
    data = {
        "providers": {
            "claude": {
                "type": "anthropic",
                "base_url": "https://claude.example.com/gateway",
                "api_key": "sk-claude",
            }
        },
        "agents": [
            {"id": "c", "name": "Claude", "provider": "claude", "model": "claude-opus", "temperature": 0.7}
        ],
    }
    path = tmp_path / "cfg.yaml"
    path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    config = load_config(path)
    store = ConfigStore(path)
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["payload"] = json.loads(request.content)
        captured["headers"] = dict(request.headers)
        body = (
            'event: message_start\n'
            'data: {"type":"message_start","message":{"usage":{"input_tokens":11}}}\n\n'
            'event: content_block_delta\n'
            'data: {"type":"content_block_delta","delta":{"type":"text_delta","text":"你"}}\n\n'
            'event: content_block_delta\n'
            'data: {"type":"content_block_delta","delta":{"type":"text_delta","text":"好"}}\n\n'
            'event: message_delta\n'
            'data: {"type":"message_delta","usage":{"output_tokens":2}}\n\n'
            'event: message_stop\n'
            'data: {"type":"message_stop"}\n\n'
        )
        return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    gateway = ModelGateway(store, client=client)
    try:
        chunks = [
            chunk
            async for chunk in gateway.stream(
                config,
                config.get_agent("c"),
                [{"role": "system", "content": "讨论规则"}, {"role": "user", "content": "hi"}],
            )
        ]
    finally:
        await client.aclose()

    assert "".join(chunk.text for chunk in chunks) == "你好"
    usage = [chunk.usage for chunk in chunks if chunk.usage][-1]
    assert usage["input_tokens"] == 11
    assert usage["output_tokens"] == 2
    assert captured["url"] == "https://claude.example.com/gateway/v1/messages"
    assert captured["payload"]["system"] == "讨论规则"
    assert captured["payload"]["messages"] == [{"role": "user", "content": "hi"}]
    assert captured["payload"]["max_tokens"] == 2048
    assert captured["payload"]["temperature"] == 0.7
    assert captured["payload"]["stream"] is True
    assert captured["headers"]["x-api-key"] == "sk-claude"

