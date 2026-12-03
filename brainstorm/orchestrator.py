"""群聊编排：决定谁在什么时候发言，并为每个成员组装带上下文的 prompt。

三种模式：
- round_robin：所有参与者按顺序各发言 max_rounds 轮
- mention：只让用户在消息里 @ 到的成员发言
- moderator：由主持人模型根据讨论进程逐次点名，最多 max_turns 次
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, AsyncIterator, Sequence

from .config import AgentConfig, AppConfig
from .providers import ModelGateway, ProviderError


@dataclass(frozen=True)
class Decision:
    next_id: str | None
    reason: str
    valid: bool = True


def _field(message: Any, key: str, default: Any = "") -> Any:
    if isinstance(message, dict):
        return message.get(key, default)
    return getattr(message, key, default)


def agent_public(agent: AgentConfig) -> dict:
    return {
        "id": agent.id,
        "name": agent.name,
        "role": agent.role,
        "color": agent.color,
        "provider": agent.provider,
        "model": agent.model,
    }


def format_transcript(history: Sequence[Any], limit: int) -> str:
    """把历史消息渲染成带说话人标签的文本，作为其他成员看到的上下文。"""
    lines: list[str] = []
    for message in list(history)[-limit:]:
        content = str(_field(message, "content")).strip()
        if not content:
            continue
        if _field(message, "role") == "user":
            lines.append(f"【用户】{content}")
        elif _field(message, "kind") == "summary":
            lines.append(f"【上一轮总结｜{_field(message, 'agent_name') or '主持人'}】{content}")
        else:
            lines.append(f"【{_field(message, 'agent_name') or '成员'}】{content}")
    return "\n\n".join(lines) if lines else "（暂无历史发言）"


def _topic_of(history: Sequence[Any]) -> str:
    """用最近一次用户提问作为本轮主题；更早的上下文留在对话记录里。"""
    for message in reversed(list(history)):
        if _field(message, "role") == "user":
            text = str(_field(message, "content")).strip()
            if text:
                return text[:200]
    return "当前话题"


def build_agent_messages(agent: AgentConfig, topic: str, transcript: str) -> list[dict]:
    system = agent.system_prompt.strip()
    system += (
        "\n\n【群聊规则】\n"
        f"- 你正在一场多智能体头脑风暴群聊中。你的名字是「{agent.name}」，身份是{agent.role}。\n"
        "- 只代表你自己发言：不要模仿或替其他成员说话，不要在开头加「某某：」前缀。\n"
        "- 结合上文推进讨论，避免复述他人已说过的内容；有分歧时讲清理由。\n"
        "- 如果你确实没有新的观点或异议，可以直接说明，不必为了发言而重复。\n"
        "- 使用中文，简洁有力，必要时用短列表。"
    )
    user = (
        f"会话主题：{topic}\n\n"
        f"最近的对话记录：\n{transcript}\n\n"
        f"现在轮到你（{agent.name}）发言。请给出你新的、能推进讨论的观点。"
    )
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def pick_mentions(text: str, agents: Sequence[AgentConfig]) -> list[AgentConfig]:
    mentioned = [(text.find(f"@{agent.name}"), agent) for agent in agents if f"@{agent.name}" in text]
    return [agent for position, agent in sorted(mentioned, key=lambda item: item[0])]


def build_decision_messages(
    moderator: AgentConfig,
    candidates: Sequence[AgentConfig],
    transcript: str,
    last_speaker: str | None,
    spoken: dict[str, int] | None = None,
    max_per_agent: int = 2,
    require_unspoken: bool = False,
) -> list[dict]:
    spoken = spoken or {}
    payload = [
        {
            "id": a.id,
            "name": a.name,
            "role": a.role,
            "description": a.description,
            "spoken": spoken.get(a.id, 0),
            "limit": max_per_agent,
        }
        for a in candidates
    ]
    system = (
        f"你是头脑风暴群聊「{moderator.name}」的协调者，只负责决定下一位发言者，不要代替任何成员发言。"
    )
    unspoken_rule = (
        "- 候选列表里还有本轮尚未发言的成员，必须从中选择一位，不能输出 null。\n"
        if require_unspoken
        else ""
    )
    user = (
        f"最近的讨论：\n{transcript}\n\n"
        f"候选发言者（JSON）: {json.dumps(payload, ensure_ascii=False)}\n"
        f"上一轮发言者: {last_speaker or '无'}\n\n"
        "规则：\n"
        f"- 每位成员最多发言 {max_per_agent} 次；候选列表里只包含还没达到上限的人。\n"
        "- 选择最能补充新视角、推进讨论的候选者，避免连续两次由同一人发言。\n"
        f"{unspoken_rule}"
        "- 如果用户最新一条消息提出了新的问题、质疑或要求继续讨论，即使上文已有总结，也要继续点名，不能直接结束。\n"
        "- 只有当最新一轮讨论里没有人还有新的观点、也没有人提出新的不认同的点时，才输出 {\"next\": null, \"reason\": \"...\"} 结束讨论；之后系统会请你做总结陈词。\n"
        "- 只输出一个 JSON 对象：{\"next\": \"<候选者 id>\", \"reason\": \"一句话理由\"}。\n"
        "现在给出决定："
    )
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def parse_decision(raw: str, valid_ids: set[str]) -> Decision:
    """从主持人输出里提取 {"next": id|None, "reason": str}。解析失败时安全收束。"""
    text = raw.strip()
    match = re.search(r"\{.*\}", text, re.S)
    if match:
        text = match.group(0)
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return Decision(None, f"主持人输出无法解析为 JSON：{raw.strip()[:120]}", valid=False)
    if not isinstance(data, dict):
        return Decision(None, "主持人输出不是 JSON 对象", valid=False)
    reason = str(data.get("reason") or "").strip()
    next_id = data.get("next")
    if next_id is None:
        return Decision(None, reason or "主持人认为可以收束了")
    next_id = str(next_id)
    if next_id not in valid_ids:
        return Decision(None, f"主持人指定的成员不在本轮候选里：{next_id}", valid=False)
    return Decision(next_id, reason or "继续推进讨论")


def build_summary_messages(agent: AgentConfig, topic: str, transcript: str) -> list[dict]:
    system = (
        f"你是这场讨论的主持人「{agent.name}」。讨论已经结束，请为提出议题的人写一份能直接看懂的总结。\n"
        "写作要求：\n"
        "1. 第一行必须以「结论：」开头，用 1-2 句话直接回答议题，给出这场讨论最有价值的判断；"
        "如果没有形成明确结论，就写清楚卡在哪里、还缺什么信息。\n"
        "2. 接着写「最有价值的发现」：提炼 2-4 个具体观点、方案或判断，说明理由/依据，并注明主要来自哪位成员；"
        "不要只写“大家认为”，也不要复述讨论过程。\n"
        "3. 写「建议下一步」：1-3 条可执行动作，按优先级排列，说明做什么、如何验证是否有效。\n"
        "4. 最后简要列出「共识」「分歧与依据」「未验证假设」，只保留会影响结论的部分，没有就写「暂无」。\n"
        "只基于讨论记录，不新增事实，不编造数据。避免空话和套话，控制在 700 字以内，使用中文。"
    )
    user = f"会话主题：{topic}\n\n完整讨论记录：\n{transcript}\n\n请输出总结陈词。"
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


async def _speak(
    agent: AgentConfig,
    topic: str,
    history: Sequence[Any],
    config: AppConfig,
    gateway: ModelGateway,
    *,
    system_prompt: str | None = None,
    user_prompt: str | None = None,
    closing: bool = False,
) -> AsyncIterator[dict]:
    transcript = format_transcript(history, config.defaults.history_limit)
    if system_prompt is None:
        messages = build_agent_messages(agent, topic, transcript)
    else:
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt or f"会话主题：{topic}\n\n讨论记录：\n{transcript}"},
        ]
    start = {"type": "turn_start", "agent": agent_public(agent)}
    if closing:
        start["closing"] = True
    yield start
    parts: list[str] = []
    usage: dict | None = None
    try:
        async for chunk in gateway.stream(config, agent, messages):
            if chunk.usage:
                usage = chunk.usage
            if not chunk.text:
                continue
            parts.append(chunk.text)
            yield {"type": "delta", "agent_id": agent.id, "text": chunk.text}
    except ProviderError as exc:
        yield {"type": "error", "agent": agent_public(agent), "message": str(exc)}
        return
    content = "".join(parts).strip()
    if not content:
        yield {"type": "error", "agent": agent_public(agent), "message": "模型返回了空内容，已跳过本轮。"}
        return
    end = {
        "type": "turn_end",
        "agent": agent_public(agent),
        "content": content,
        "model": agent.model,
        "usage": usage,
    }
    if closing:
        end["closing"] = True
    yield end


async def run_conversation(
    *,
    session: Any,
    participants: Sequence[AgentConfig],
    moderator: AgentConfig | None,
    history: Sequence[Any],
    config: AppConfig,
    gateway: ModelGateway,
) -> AsyncIterator[dict]:
    """按会话模式产出事件流；调用方负责把 turn_end 落库。"""
    topic = _topic_of(history)
    history = list(history)
    last_speaker: str | None = None

    async def emit_turn(
        agent: AgentConfig,
        *,
        system_prompt: str | None = None,
        user_prompt: str | None = None,
        closing: bool = False,
    ):
        nonlocal last_speaker
        async for event in _speak(
            agent,
            topic,
            history,
            config,
            gateway,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            closing=closing,
        ):
            yield event
            if event["type"] == "turn_end":
                history.append(
                    {"role": "agent", "agent_id": agent.id, "agent_name": agent.name, "content": event["content"]}
                )
                if not closing:
                    last_speaker = agent.name
            elif event["type"] == "error":
                return

    mode = session.mode
    if mode == "round_robin":
        for _ in range(max(1, int(session.max_rounds))):
            for agent in participants:
                async for event in emit_turn(agent):
                    yield event
                    if event["type"] == "error":
                        return
        return

    if mode == "mention":
        targets = pick_mentions(history[-1]["content"] if isinstance(history[-1], dict) else _field(history[-1], "content"), participants)
        if not targets:
            names = "、".join(f"@{a.name}" for a in participants)
            yield {"type": "notice", "text": f"点名模式下没有匹配到成员。可用：{names}。"}
            return
        for agent in targets:
            async for event in emit_turn(agent):
                yield event
                if event["type"] == "error":
                    return
        return

    # moderator
    if moderator is None:
        yield {"type": "notice", "text": "当前会话没有可用的主持人，请检查 moderator_id 配置。"}
        return
    candidates = [a for a in participants if a.id != moderator.id]
    if not candidates:
        yield {"type": "notice", "text": "主持人之外没有可发言的成员，请至少添加一位参与者。"}
        return

    max_per_agent = max(1, int(getattr(session, "max_per_agent", 2)))
    last_user_index = max((i for i, m in enumerate(history) if _field(m, "role") == "user"), default=-1)
    spoken: dict[str, int] = {}
    for message in history[last_user_index + 1 :]:
        if _field(message, "role") == "agent" and _field(message, "kind") != "summary":
            agent_id = _field(message, "agent_id")
            if agent_id:
                spoken[agent_id] = spoken.get(agent_id, 0) + 1

    latest_user_text = next(
        (str(_field(m, "content")) for m in reversed(history) if _field(m, "role") == "user"), ""
    )
    turn_limit = max(1, len(candidates) * max_per_agent)
    spoke_count = 0
    stop_reason: str | None = None
    for turn_index in range(turn_limit):
        eligible = [a for a in candidates if spoken.get(a.id, 0) < max_per_agent]
        if not eligible:
            stop_reason = "all_capped"
            break
        unspoken = [a for a in eligible if spoken.get(a.id, 0) == 0]
        decision_pool = unspoken or eligible
        forced = pick_mentions(latest_user_text, eligible) if turn_index == 0 else []
        if forced:
            next_agent = forced[0]
            decision = Decision(next_agent.id, f"用户在消息里点名 {next_agent.name}")
        else:
            decision_messages = build_decision_messages(
                moderator,
                decision_pool,
                format_transcript(history, config.defaults.history_limit),
                last_speaker,
                spoken,
                max_per_agent,
                require_unspoken=bool(unspoken),
            )
            try:
                raw = await gateway.complete(config, moderator, decision_messages, purpose="decision")
            except ProviderError as exc:
                yield {"type": "error", "agent": agent_public(moderator), "message": str(exc)}
                return
            decision = parse_decision(raw, {a.id for a in decision_pool})
            next_agent = next((a for a in decision_pool if a.id == decision.next_id), None)
            if next_agent is None and unspoken:
                next_agent = unspoken[0]
                decision = Decision(next_agent.id, "本轮还有成员未发言，优先让其表达")
        yield {
            "type": "route",
            "moderator": agent_public(moderator),
            "next": agent_public(next_agent) if next_agent else None,
            "reason": decision.reason,
            "turn": turn_index + 1,
            "max_turns": turn_limit,
            "max_per_agent": max_per_agent,
        }
        if next_agent is None:
            stop_reason = "converged" if decision.valid else "invalid"
            break
        async for event in emit_turn(next_agent):
            yield event
            if event["type"] == "error":
                return
        spoken[next_agent.id] = spoken.get(next_agent.id, 0) + 1
        spoke_count += 1
    else:
        stop_reason = "cap"

    if stop_reason is None:
        stop_reason = "cap"
    if spoke_count == 0 or stop_reason == "invalid":
        return

    if stop_reason == "converged":
        yield {"type": "notice", "text": f"讨论已收敛，{moderator.name} 做总结陈词。"}
    elif stop_reason == "all_capped":
        yield {
            "type": "notice",
            "text": f"所有成员都达到每人 {max_per_agent} 次发言的上限，{moderator.name} 做总结陈词。",
        }
    else:
        yield {
            "type": "notice",
            "text": f"已达到发言上限（每人最多 {max_per_agent} 次），{moderator.name} 做总结陈词。",
        }

    summary_messages = build_summary_messages(
        moderator, topic, format_transcript(history, config.defaults.history_limit)
    )
    async for event in emit_turn(
        moderator,
        system_prompt=summary_messages[0]["content"],
        user_prompt=summary_messages[1]["content"],
        closing=True,
    ):
        yield event
        if event["type"] == "error":
            return
