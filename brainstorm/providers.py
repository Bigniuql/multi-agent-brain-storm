"""模型网关：把 agent 的 provider/model 绑定翻译成实际的流式调用。

目前支持三类 provider：
- openai：任何 OpenAI 兼容的 /chat/completions 服务（OpenAI、DeepSeek、通义、Kimi、ollama、vLLM…）
- anthropic：Anthropic Messages 协议（Claude 官方 / 兼容反代），走 /v1/messages
- mock：本地确定性输出，用于零配置演示和测试，不访问网络
"""

from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass
from typing import AsyncIterator

import httpx

from .config import AgentConfig, AppConfig, ConfigStore, ProviderConfig


class ProviderError(RuntimeError):
    """模型调用失败。消息会展示到前端，因此绝不能包含 api key。"""


@dataclass
class Chunk:
    text: str = ""
    usage: dict | None = None


DECISION_MARKER = "候选发言者（JSON）:"
LAST_SPEAKER_MARKER = "上一轮发言者:"


def _extract_block(content: str, marker: str) -> str | None:
    for line in content.splitlines():
        idx = line.find(marker)
        if idx >= 0:
            return line[idx + len(marker) :].strip()
    return None


def _mock_decision(messages: list[dict]) -> str:
    content = messages[-1]["content"]
    raw_candidates = _extract_block(content, DECISION_MARKER)
    last_line = ""
    for line in content.splitlines():
        if line.startswith(LAST_SPEAKER_MARKER):
            last_line = line[len(LAST_SPEAKER_MARKER) :].strip()
    try:
        candidates = json.loads(raw_candidates or "[]")
    except json.JSONDecodeError:
        candidates = []
    if not isinstance(candidates, list) or not candidates:
        return json.dumps({"next": None, "reason": "没有可用的候选者"}, ensure_ascii=False)
    for item in candidates:
        if isinstance(item, dict) and item.get("name") != last_line and item.get("id"):
            return json.dumps(
                {"next": item["id"], "reason": f"{item.get('name')} 能补充一个尚未展开的视角"},
                ensure_ascii=False,
            )
    return json.dumps({"next": None, "reason": "所有视角都已覆盖，可以收敛了"}, ensure_ascii=False)


def _mock_angle(agent: AgentConfig) -> str:
    def pick(text: str) -> str | None:
        if "风险" in text or "反例" in text:
            return "方案最可能失败的触发条件"
        if "技术" in text or "架构" in text or "成本" in text:
            return "实现复杂度和长期维护成本"
        if "用户" in text or "产品" in text:
            return "用户场景和可验证的最小切口"
        return None

    # 先看人工填写的 description，再看提示词里的关键词；避免提示词中的反例干扰判断。
    return (
        pick(agent.description)
        or pick(agent.system_prompt)
        or ("讨论节奏和尚未被回答的核心问题" if agent.role == "主持人" else "一个与其他人不同的观察角度")
    )


def _mock_reply(agent: AgentConfig, messages: list[dict]) -> str:
    content = messages[-1]["content"] if messages else ""
    topic_match = re.search(r"会话主题：(.+)", content)
    topic = (topic_match.group(1).strip() if topic_match else "当前话题")[:60]
    return (
        f"（本地模拟 · {agent.model}）作为{agent.name}，我先从{_mock_angle(agent)}切入「{topic}」。\n\n"
        f"- 我同意问题本身值得做，但真正要确认的是：谁在什么场景下会反复遇到它。\n"
        f"- 如果只能验证一件事，我建议先做一个最小闭环，用真实反馈替代推测。\n"
        f"- 风险在于把假设当成结论；下一步应该把可证伪的判断单独列出来。"
    )


class ModelGateway:
    """按 agent 绑定调用不同 provider / model，并统一成文本流。"""

    def __init__(self, config_store: ConfigStore, client: httpx.AsyncClient | None = None):
        self._store = config_store
        self._client = client
        self._owns_client = client is None

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=httpx.Timeout(60, connect=10, write=20, pool=10))
        return self._client

    async def aclose(self) -> None:
        if self._client is not None and self._owns_client:
            await self._client.aclose()
            self._client = None

    @staticmethod
    def provider_for(config: AppConfig, agent: AgentConfig) -> ProviderConfig:
        provider = config.providers.get(agent.provider)
        if provider is None:
            raise ProviderError(f"成员「{agent.name}」引用了未定义的 provider：{agent.provider}")
        return provider

    def ensure_ready(self, config: AppConfig, agent: AgentConfig) -> ProviderConfig:
        provider = self.provider_for(config, agent)
        if not provider.ready:
            raise ProviderError(
                f"成员「{agent.name}」的 provider「{provider.name}」缺少 API Key，"
                f"请在 .env 中设置对应环境变量后重试。"
            )
        return provider

    def health(self, config: AppConfig) -> list[dict]:
        items = []
        for agent in config.agents:
            provider = config.providers.get(agent.provider)
            items.append(
                {
                    "id": agent.id,
                    "name": agent.name,
                    "provider": agent.provider,
                    "model": agent.model,
                    "ready": bool(provider and provider.ready),
                    "mock": bool(provider and provider.is_mock),
                }
            )
        return items

    async def stream(
        self, config: AppConfig, agent: AgentConfig, messages: list[dict], *, purpose: str = "chat"
    ) -> AsyncIterator[Chunk]:
        provider = self.ensure_ready(config, agent)
        if provider.is_mock:
            async for chunk in self._stream_mock(agent, provider, messages, purpose):
                yield chunk
            return
        if provider.type == "anthropic":
            async for chunk in self._stream_anthropic(agent, provider, messages):
                yield chunk
            return
        async for chunk in self._stream_openai(agent, provider, messages):
            yield chunk

    async def complete(self, config: AppConfig, agent: AgentConfig, messages: list[dict], *, purpose: str = "chat") -> str:
        parts: list[str] = []
        async for chunk in self.stream(config, agent, messages, purpose=purpose):
            if chunk.text:
                parts.append(chunk.text)
        return "".join(parts).strip()

    async def _stream_mock(
        self, agent: AgentConfig, provider: ProviderConfig, messages: list[dict], purpose: str
    ) -> AsyncIterator[Chunk]:
        text = _mock_decision(messages) if purpose == "decision" else _mock_reply(agent, messages)
        delay = provider.mock_delay
        for i in range(0, len(text), 4):
            if delay:
                await asyncio.sleep(delay)
            yield Chunk(text=text[i : i + 4])

    async def _stream_anthropic(
        self, agent: AgentConfig, provider: ProviderConfig, messages: list[dict]
    ) -> AsyncIterator[Chunk]:
        base = provider.base_url.rstrip("/")
        url = f"{base}/messages" if base.endswith("/v1") else f"{base}/v1/messages"
        system_parts = [m.get("content", "") for m in messages if m.get("role") == "system"]
        conversation = [
            {"role": m["role"], "content": m.get("content", "")}
            for m in messages
            if m.get("role") in ("user", "assistant") and m.get("content")
        ]
        payload: dict = {
            "model": agent.model,
            "max_tokens": agent.max_tokens or 2048,
            "messages": conversation,
            "stream": True,
        }
        if system_parts:
            payload["system"] = "\n\n".join(system_parts)
        if agent.temperature is not None:
            payload["temperature"] = agent.temperature
        headers = {
            "Content-Type": "application/json",
            "anthropic-version": "2023-06-01",
            "Authorization": f"Bearer {provider.api_key}",
            "x-api-key": provider.api_key,
        }

        client = self._get_client()
        try:
            async with client.stream(
                "POST", url, json=payload, headers=headers, timeout=provider.timeout
            ) as response:
                if response.status_code >= 400:
                    body = (await response.aread()).decode("utf-8", "replace").strip()
                    raise ProviderError(
                        f"调用「{agent.name}」的模型 {provider.name}/{agent.model} 失败"
                        f"（HTTP {response.status_code}）：{body[:400] or '无响应内容'}"
                    )
                input_tokens = 0
                async for line in response.aiter_lines():
                    line = line.strip()
                    if not line or line.startswith(":") or not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        obj = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    event_type = obj.get("type")
                    if event_type == "message_start":
                        usage = (obj.get("message") or {}).get("usage") or {}
                        input_tokens = int(usage.get("input_tokens") or 0)
                    elif event_type == "content_block_start":
                        block = obj.get("content_block") or {}
                        if block.get("type") == "text" and block.get("text"):
                            yield Chunk(text=block["text"])
                    elif event_type == "content_block_delta":
                        delta = obj.get("delta") or {}
                        if delta.get("type") == "text_delta":
                            text = delta.get("text") or ""
                            if text:
                                yield Chunk(text=text)
                    elif event_type == "message_delta":
                        usage = dict(obj.get("usage") or {})
                        usage.setdefault("input_tokens", input_tokens)
                        yield Chunk(usage=usage)
                    elif event_type == "error":
                        error = obj.get("error") or {}
                        raise ProviderError(
                            f"模型 {provider.name}/{agent.model} 返回错误：{str(error)[:300]}"
                        )
        except httpx.HTTPError as exc:
            raise ProviderError(
                f"连接模型 {provider.name}/{agent.model} 失败：{exc.__class__.__name__}。"
                f"请检查 base_url 与网络。"
            ) from exc

    async def _stream_openai(
        self, agent: AgentConfig, provider: ProviderConfig, messages: list[dict]
    ) -> AsyncIterator[Chunk]:
        url = f"{provider.base_url}/chat/completions"
        payload: dict = {
            "model": agent.model,
            "messages": messages,
            "stream": True,
        }
        if agent.temperature is not None:
            payload["temperature"] = agent.temperature
        if agent.max_tokens:
            payload["max_tokens"] = agent.max_tokens
        if provider.stream_usage:
            payload["stream_options"] = {"include_usage": True}
        headers = {"Content-Type": "application/json"}
        if provider.api_key:
            headers["Authorization"] = f"Bearer {provider.api_key}"

        client = self._get_client()
        try:
            async with client.stream(
                "POST", url, json=payload, headers=headers, timeout=provider.timeout
            ) as response:
                if response.status_code >= 400:
                    body = (await response.aread()).decode("utf-8", "replace").strip()
                    raise ProviderError(
                        f"调用「{agent.name}」的模型 {provider.name}/{agent.model} 失败"
                        f"（HTTP {response.status_code}）：{body[:400] or '无响应内容'}"
                    )
                async for line in response.aiter_lines():
                    line = line.strip()
                    if not line or line.startswith(":") or not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        obj = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    if obj.get("error"):
                        raise ProviderError(
                            f"模型 {provider.name}/{agent.model} 返回错误：{str(obj['error'])[:300]}"
                        )
                    usage = obj.get("usage")
                    choices = obj.get("choices") or []
                    text = ""
                    if choices:
                        delta = choices[0].get("delta") or {}
                        content = delta.get("content")
                        if isinstance(content, str):
                            text = content
                    if text or usage:
                        yield Chunk(text=text, usage=usage)
        except httpx.HTTPError as exc:
            raise ProviderError(
                f"连接模型 {provider.name}/{agent.model} 失败：{exc.__class__.__name__}。"
                f"请检查 base_url 与网络。"
            ) from exc
