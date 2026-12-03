from __future__ import annotations

from conftest import sse_events


def test_bootstrap_lists_agents_and_models(client):
    data = client.get("/api/bootstrap").json()
    assert [agent["id"] for agent in data["agents"]] == ["siyuan", "alan", "laok", "ciwei"]
    assert data["defaults"]["moderator_id"] == "siyuan"
    assert data["defaults"]["max_per_agent"] == 2
    assert {mode["id"] for mode in data["modes"]} == {"moderator", "mention"}
    assert all(item["mock"] and item["ready"] for item in data["health"])
    assert all(agent["system_prompt"] for agent in data["agents"])


def test_create_session_rejects_unknown_agent(client):
    response = client.post("/api/sessions", json={"agent_ids": ["ghost"]})
    assert response.status_code == 400


def test_round_robin_streams_and_persists(client, create_session):
    session = create_session()
    with client.stream("POST", f"/api/sessions/{session['id']}/chat", json={"content": "如何提升留存？"}) as resp:
        assert resp.status_code == 200
        events = sse_events("".join(resp.iter_text()))

    user_events = [data for name, data in events if name == "user_message"]
    turn_ends = [data for name, data in events if name == "turn_end"]
    assert len(user_events) == 1
    assert user_events[0]["content"] == "如何提升留存？"
    assert [item["agent"]["id"] for item in turn_ends] == ["alan", "laok", "ciwei"]
    assert [item["model"] for item in turn_ends] == ["mock-strategist", "mock-architect", "mock-critic"]
    assert all(item["message"]["content"] == item["content"] for item in turn_ends)

    detail = client.get(f"/api/sessions/{session['id']}").json()
    assert detail["session"]["title"] == "如何提升留存？"
    assert len(detail["messages"]) == 4
    assert [message["model"] for message in detail["messages"][1:]] == [
        "mock-strategist",
        "mock-architect",
        "mock-critic",
    ]


def test_mention_mode_replies_only_to_mentioned(client, create_session):
    session = create_session(mode="mention")
    with client.stream(
        "POST", f"/api/sessions/{session['id']}/chat", json={"content": "@老K 这个方案可行吗？"}
    ) as resp:
        events = sse_events("".join(resp.iter_text()))
    turn_ends = [data for name, data in events if name == "turn_end"]
    assert [item["agent"]["id"] for item in turn_ends] == ["laok"]

    with client.stream(
        "POST", f"/api/sessions/{session['id']}/chat", json={"content": "有人吗？"}
    ) as resp:
        events = sse_events("".join(resp.iter_text()))
    notices = [data for name, data in events if name == "notice"]
    assert notices and "没有匹配到成员" in notices[0]["text"]
    assert not [name for name, _ in events if name == "turn_end"]


def test_moderator_mode_routes_and_caps_turns(client, create_session):
    session = create_session(
        agent_ids=("alan", "laok", "ciwei"), mode="moderator", max_per_agent=1
    )
    assert session["max_per_agent"] == 1
    with client.stream(
        "POST", f"/api/sessions/{session['id']}/chat", json={"content": "我们要不要做 AI 搜索？"}
    ) as resp:
        events = sse_events("".join(resp.iter_text()))

    routes = [data for name, data in events if name == "route"]
    ended = [data["agent"]["id"] for name, data in events if name == "turn_end" and not data.get("closing")]
    summaries = [data for name, data in events if name == "turn_end" and data.get("closing")]
    assert [route["moderator"]["id"] for route in routes] == ["siyuan", "siyuan", "siyuan"]
    assert [route["next"]["id"] for route in routes] == ["alan", "laok", "ciwei"]
    assert ended == ["alan", "laok", "ciwei"]
    # 每人达到 1 次上限后主持人总结，并落库
    assert len(summaries) == 1
    assert summaries[0]["agent"]["id"] == "siyuan"

    detail = client.get(f"/api/sessions/{session['id']}").json()
    assert detail["messages"][-1]["kind"] == "summary"


def test_export_contains_models_and_content(client, create_session):
    session = create_session()
    with client.stream("POST", f"/api/sessions/{session['id']}/chat", json={"content": "做个实验"}) as resp:
        "".join(resp.iter_text())
    text = client.get(f"/api/sessions/{session['id']}/export").text
    assert text.startswith("# 做个实验")
    assert "mock-strategist" in text
    assert "## 用户" in text


def test_delete_session(client, create_session):
    session = create_session()
    assert client.delete(f"/api/sessions/{session['id']}").status_code == 200
    assert client.get(f"/api/sessions/{session['id']}").status_code == 404


def test_new_session_moderator_does_not_affect_existing(client, create_session):
    old = create_session(agent_ids=("alan", "laok"), mode="moderator", moderator_id="siyuan")
    new = create_session(agent_ids=("alan", "laok"), mode="moderator", moderator_id="ciwei")
    assert old["moderator_id"] == "siyuan"
    assert new["moderator_id"] == "ciwei"
    assert client.get(f"/api/sessions/{old['id']}").json()["session"]["moderator_id"] == "siyuan"


def test_moderator_honors_explicit_mention(client, create_session):
    session = create_session(mode="moderator", max_per_agent=1)
    with client.stream(
        "POST", f"/api/sessions/{session['id']}/chat", json={"content": "@老K 先说你的看法"}
    ) as resp:
        events = sse_events("".join(resp.iter_text()))
    discussion = [data for name, data in events if name == "turn_end" and not data.get("closing")]
    assert discussion[0]["agent"]["id"] == "laok"
    routes = [data for name, data in events if name == "route"]
    assert "点名" in routes[0]["reason"]


def test_session_status_and_summary_report(client, create_session):
    session = create_session(mode="moderator", max_per_agent=1)
    assert session["status"] == "idle"
    assert session["max_per_agent"] == 1
    assert client.get(f"/api/sessions/{session['id']}/report").status_code == 404

    with client.stream(
        "POST", f"/api/sessions/{session['id']}/chat", json={"content": "要不要做周报自动化？"}
    ) as resp:
        events = sse_events("".join(resp.iter_text()))
    assert [name for name, _ in events if name == "turn_end"]

    detail = client.get(f"/api/sessions/{session['id']}").json()
    assert detail["session"]["status"] == "done"
    assert detail["messages"][-1]["kind"] == "summary"

    report = client.get(f"/api/sessions/{session['id']}/report").json()
    assert report["session"]["status"] == "done"
    assert report["summary"]["kind"] == "summary"
    assert report["summary"]["content"]
    assert any(message["role"] == "user" for message in report["messages"])


def test_generate_summary_for_existing_session(client, create_session):
    session = create_session(mode="round_robin")
    with client.stream(
        "POST", f"/api/sessions/{session['id']}/chat", json={"content": "聊聊团队协作"}
    ) as resp:
        "".join(resp.iter_text())

    detail = client.get(f"/api/sessions/{session['id']}").json()
    assert not [message for message in detail["messages"] if message["kind"] == "summary"]

    generated = client.post(f"/api/sessions/{session['id']}/summary")
    assert generated.status_code == 200
    body = generated.json()
    assert body["generated"] is True
    assert body["summary"]["kind"] == "summary"
    assert body["summary"]["content"]

    # 幂等：已有总结时直接返回，不重复生成
    again = client.post(f"/api/sessions/{session['id']}/summary").json()
    assert again["generated"] is False

    report = client.get(f"/api/sessions/{session['id']}/report")
    assert report.status_code == 200
    assert report.json()["summary"]["content"] == body["summary"]["content"]

    # force=true 时用最新模板重新生成，追加一条新总结
    forced = client.post(f"/api/sessions/{session['id']}/summary?force=true")
    assert forced.status_code == 200
    assert forced.json()["generated"] is True
    detail = client.get(f"/api/sessions/{session['id']}").json()
    summaries = [message for message in detail["messages"] if message["kind"] == "summary"]
    assert len(summaries) == 2
    assert client.get(f"/api/sessions/{session['id']}/report").json()["summary"]["id"] == summaries[-1]["id"]


def test_followup_after_summary_starts_new_round(client, create_session):
    session = create_session(mode="moderator", max_per_agent=1)
    with client.stream(
        "POST", f"/api/sessions/{session['id']}/chat", json={"content": "第一问：要不要做周报？"}
    ) as resp:
        "".join(resp.iter_text())

    first = client.get(f"/api/sessions/{session['id']}").json()
    first_summaries = [message for message in first["messages"] if message["kind"] == "summary"]
    assert len(first_summaries) == 1

    with client.stream(
        "POST", f"/api/sessions/{session['id']}/chat", json={"content": "追问：如果是 10 人团队呢？"}
    ) as resp:
        events = sse_events("".join(resp.iter_text()))
    assert [data["agent"]["id"] for name, data in events if name == "turn_end" and not data.get("closing")]

    second = client.get(f"/api/sessions/{session['id']}").json()
    summaries = [message for message in second["messages"] if message["kind"] == "summary"]
    assert len(summaries) == 2
    assert second["session"]["status"] == "done"
    assert second["messages"][-1]["kind"] == "summary"

    # 报告页使用最新一轮的总结
    report = client.get(f"/api/sessions/{session['id']}/report").json()
    assert report["summary"]["id"] == summaries[-1]["id"]


def test_frontend_files_are_revalidated(client):
    # 页面、样式、脚本没有文件名哈希，必须每次回源校验，否则三者可能版本错位
    for path in ("/", "/static/app.js", "/static/styles.css"):
        response = client.get(path)
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-cache"
