from __future__ import annotations

from types import SimpleNamespace

import pytest

from brainstorm.config import load_config
from brainstorm.orchestrator import format_transcript, parse_decision, pick_mentions, run_conversation
from brainstorm.providers import Chunk, ModelGateway

CONFIG = {
    "defaults": {"moderator_id": "mod", "max_turns": 3, "history_limit": 20},
    "providers": {"mock": {"type": "mock"}},
    "agents": [
        {"id": "mod", "name": "主持", "role": "主持人", "provider": "mock", "model": "m-mod"},
        {"id": "a", "name": "甲", "role": "产品经理", "provider": "mock", "model": "m-a"},
        {"id": "b", "name": "乙", "role": "架构师", "provider": "mock", "model": "m-b"},
    ],
}


class StaticConfig:
    def __init__(self, config):
        self._config = config

    def get(self):
        return self._config


class StubGateway:
    """按顺序返回主持人决定，用来测试总结陈词的触发条件。"""

    def __init__(self, decisions):
        self.decisions = list(decisions)
        self.decision_calls = 0

    async def complete(self, config, agent, messages, *, purpose="chat"):
        assert purpose == "decision"
        value = self.decisions[self.decision_calls]
        self.decision_calls += 1
        return value

    async def stream(self, config, agent, messages, *, purpose="chat"):
        is_summary = "总结" in messages[0]["content"]
        text = "总结：共识是……；分歧是……；下一步是……。" if is_summary else "我的观点。"
        for char in text:
            yield Chunk(text=char)


@pytest.fixture
def config(tmp_path):
    import yaml

    path = tmp_path / "cfg.yaml"
    path.write_text(yaml.safe_dump(CONFIG, allow_unicode=True), encoding="utf-8")
    return load_config(path)


async def collect(events):
    return [event async for event in events]


def make_session(mode, **extra):
    base = {"mode": mode, "max_rounds": 1, "max_turns": 3, "max_per_agent": 2, "moderator_id": "mod"}
    base.update(extra)
    return SimpleNamespace(**base)


def test_parse_decision_accepts_json_fence():
    raw = '推理过程...\n```json\n{"next": "a", "reason": "补充视角"}\n```'
    decision = parse_decision(raw, {"a", "b"})
    assert (decision.next_id, decision.reason, decision.valid) == ("a", "补充视角", True)


def test_parse_decision_stops_on_null_or_garbage():
    decision = parse_decision('{"next": null, "reason": "够了"}', {"a"})
    assert decision.next_id is None
    assert decision.reason == "够了"
    assert decision.valid is True

    decision = parse_decision("我觉得应该让甲说", {"a"})
    assert decision.next_id is None
    assert "无法解析" in decision.reason
    assert decision.valid is False


def test_parse_decision_rejects_unknown_speaker():
    decision = parse_decision('{"next": "ghost"}', {"a"})
    assert decision.next_id is None
    assert decision.valid is False
    assert "不在本轮候选" in decision.reason


def test_transcript_marks_previous_summary():
    history = [
        {"role": "user", "content": "第一问"},
        {"role": "agent", "agent_name": "阿蓝", "kind": "summary", "content": "上一轮结论"},
        {"role": "user", "content": "追问"},
    ]
    text = format_transcript(history, 10)
    assert "【上一轮总结｜阿蓝】上一轮结论" in text
    assert text.index("【用户】追问") > text.index("上一轮总结")


def test_pick_mentions_keeps_text_order():
    agents = [
        SimpleNamespace(id="a", name="阿岚"),
        SimpleNamespace(id="b", name="老K"),
    ]
    assert [agent.id for agent in pick_mentions("@老K 和 @阿岚 都说说", agents)] == ["b", "a"]


async def test_round_robin_uses_each_agents_own_model(config, tmp_path):
    gateway = ModelGateway(StaticConfig(config))
    agents = [config.get_agent("a"), config.get_agent("b")]
    history = [{"role": "user", "content": "怎么提升留存？"}]
    events = await collect(
        run_conversation(
            session=make_session("round_robin"),
            participants=agents,
            moderator=config.get_agent("mod"),
            history=history,
            config=config,
            gateway=gateway,
        )
    )
    ends = [event for event in events if event["type"] == "turn_end"]
    assert [event["agent"]["id"] for event in ends] == ["a", "b"]
    assert [event["model"] for event in ends] == ["m-a", "m-b"]
    assert all(event["content"] for event in ends)


async def test_mention_mode_only_invites_named_agent(config):
    gateway = ModelGateway(StaticConfig(config))
    agents = [config.get_agent("a"), config.get_agent("b")]
    history = [{"role": "user", "content": "@乙 你怎么看？"}]
    events = await collect(
        run_conversation(
            session=make_session("mention"),
            participants=agents,
            moderator=config.get_agent("mod"),
            history=history,
            config=config,
            gateway=gateway,
        )
    )
    ends = [event for event in events if event["type"] == "turn_end"]
    assert [event["agent"]["id"] for event in ends] == ["b"]


async def test_mention_mode_without_target_reports_notice(config):
    gateway = ModelGateway(StaticConfig(config))
    events = await collect(
        run_conversation(
            session=make_session("mention"),
            participants=[config.get_agent("a")],
            moderator=None,
            history=[{"role": "user", "content": "大家好"}],
            config=config,
            gateway=gateway,
        )
    )
    assert events[0]["type"] == "notice"
    assert not [event for event in events if event["type"] == "turn_end"]


async def test_moderator_mode_stops_at_max_turns(config):
    gateway = ModelGateway(StaticConfig(config))
    events = await collect(
        run_conversation(
            session=make_session("moderator", max_per_agent=1),
            participants=[config.get_agent("a"), config.get_agent("b")],
            moderator=config.get_agent("mod"),
            history=[{"role": "user", "content": "聊聊路线图"}],
            config=config,
            gateway=gateway,
        )
    )
    routes = [event for event in events if event["type"] == "route"]
    ends = [event for event in events if event["type"] == "turn_end"]
    discussion = [event for event in ends if not event.get("closing")]
    assert len(routes) == 2
    assert len(discussion) == 2
    assert all(route["next"] is not None for route in routes)
    # 达到每人 1 次的上限后主持人补一轮总结
    assert ends[-1].get("closing") is True
    assert ends[-1]["agent"]["id"] == "mod"
    notices = [event for event in events if event["type"] == "notice"]
    assert notices and "每人最多 1 次" in notices[0]["text"]


async def test_moderator_summarizes_when_discussion_converges(config):
    gateway = StubGateway(
        [
            '{"next": "a", "reason": "先听甲"}',
            '{"next": "b", "reason": "乙还没发言"}',
            '{"next": null, "reason": "没有新的观点或不认同"}',
        ]
    )
    events = await collect(
        run_conversation(
            session=make_session("moderator", max_per_agent=2),
            participants=[config.get_agent("a"), config.get_agent("b")],
            moderator=config.get_agent("mod"),
            history=[{"role": "user", "content": "聊聊路线图"}],
            config=config,
            gateway=gateway,
        )
    )
    ends = [event for event in events if event["type"] == "turn_end"]
    assert [event["agent"]["id"] for event in ends] == ["a", "b", "mod"]
    summary = ends[-1]
    assert summary.get("closing") is True
    assert summary["content"].startswith("总结")
    notices = [event for event in events if event["type"] == "notice"]
    assert notices and "总结陈词" in notices[0]["text"]


async def test_moderator_forces_unspoken_members_before_stopping(config):
    gateway = StubGateway(['{"next": null, "reason": "想结束"}', '{"next": null, "reason": "还是想结束"}'])
    events = await collect(
        run_conversation(
            session=make_session("moderator", max_per_agent=1),
            participants=[config.get_agent("a"), config.get_agent("b")],
            moderator=config.get_agent("mod"),
            history=[{"role": "user", "content": "聊聊路线图"}],
            config=config,
            gateway=gateway,
        )
    )
    routes = [event for event in events if event["type"] == "route"]
    discussion = [
        event for event in events if event["type"] == "turn_end" and not event.get("closing")
    ]
    # 主持人两次想结束，但还有未发言成员，必须让两位都表达一次
    assert len(routes) == 2
    assert all("未发言" in route["reason"] for route in routes)
    assert [event["agent"]["id"] for event in discussion] == ["a", "b"]


async def test_moderator_prioritizes_mentioned_agent(config):
    gateway = StubGateway(['{"next": "a", "reason": "主持人选择"}'])
    events = await collect(
        run_conversation(
            session=make_session("moderator", max_per_agent=1),
            participants=[config.get_agent("a"), config.get_agent("b")],
            moderator=config.get_agent("mod"),
            history=[{"role": "user", "content": "@乙 你先说"}],
            config=config,
            gateway=gateway,
        )
    )
    routes = [event for event in events if event["type"] == "route"]
    discussion = [
        event for event in events if event["type"] == "turn_end" and not event.get("closing")
    ]
    assert routes[0]["next"]["id"] == "b"
    assert "点名" in routes[0]["reason"]
    assert [event["agent"]["id"] for event in discussion] == ["b", "a"]


async def test_moderator_skips_summary_when_decision_invalid(config):
    gateway = StubGateway(['{"next": "a", "reason": "先听甲"}', "not json"])
    events = await collect(
        run_conversation(
            session=make_session("moderator", max_per_agent=2),
            participants=[config.get_agent("a")],
            moderator=config.get_agent("mod"),
            history=[{"role": "user", "content": "聊聊路线图"}],
            config=config,
            gateway=gateway,
        )
    )
    ends = [event for event in events if event["type"] == "turn_end"]
    assert [event["agent"]["id"] for event in ends] == ["a"]
    assert not [event for event in events if event.get("closing")]
