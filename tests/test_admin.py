from __future__ import annotations

import os

import yaml

AGENT = {
    "name": "新成员",
    "role": "讨论者",
    "description": "",
    "color": "#3b82f6",
    "provider": "mock",
    "model": "mock-new",
    "temperature": 0.5,
    "system_prompt": "第一行\n第二行",
    "enabled": True,
}


def test_snapshot_lists_everything_without_keys(client):
    data = client.get("/api/admin/config").json()
    assert [agent["id"] for agent in data["agents"]] == ["siyuan", "alan", "laok", "ciwei"]
    assert data["agents"][0]["default_moderator"] is True
    assert data["providers"] == [
        {
            "name": "mock",
            "type": "mock",
            "base_url": "",
            "timeout": 60.0,
            "key_set": False,
            "key_env": None,
            "ready": True,
            "used_by": ["思远", "阿岚", "老K", "刺猬"],
        }
    ]


def test_agent_create_update_delete_round_trip(client, config_path):
    created = client.post("/api/admin/agents", json=AGENT)
    assert created.status_code == 201
    agent = created.json()
    assert agent["name"] == "新成员" and agent["system_prompt"] == "第一行\n第二行"

    # 新成员立刻出现在前台，不需要重启
    assert agent["id"] in [item["id"] for item in client.get("/api/bootstrap").json()["agents"]]
    # 写回的文件仍是合法 YAML，多行提示词用块样式，并且留了首次保存前的备份
    text = config_path.read_text(encoding="utf-8")
    assert "system_prompt: |" in text
    assert yaml.safe_load(text)["agents"][-1]["id"] == agent["id"]
    assert config_path.with_name(config_path.name + ".bak").exists()

    updated = client.put(f"/api/admin/agents/{agent['id']}", json={**AGENT, "name": "改名了", "enabled": False})
    assert updated.status_code == 200 and updated.json()["name"] == "改名了"
    # 停用的成员不出现在前台，但管理界面仍能看到
    assert agent["id"] not in [item["id"] for item in client.get("/api/bootstrap").json()["agents"]]
    assert agent["id"] in [item["id"] for item in client.get("/api/admin/config").json()["agents"]]

    assert client.delete(f"/api/admin/agents/{agent['id']}").status_code == 204
    assert client.delete(f"/api/admin/agents/{agent['id']}").status_code == 404


def test_agent_rejects_unknown_provider_and_leaves_file_untouched(client, config_path):
    before = config_path.read_text(encoding="utf-8")
    response = client.post("/api/admin/agents", json={**AGENT, "provider": "ghost"})
    assert response.status_code == 400
    assert "ghost" in response.json()["detail"]
    assert config_path.read_text(encoding="utf-8") == before


def test_deleting_default_moderator_reassigns_it(client):
    assert client.delete("/api/admin/agents/siyuan").status_code == 204
    assert client.get("/api/bootstrap").json()["defaults"]["moderator_id"] == "alan"


def test_cannot_remove_or_disable_last_enabled_agent(client):
    for agent_id in ("siyuan", "alan", "laok"):
        assert client.delete(f"/api/admin/agents/{agent_id}").status_code == 204
    assert client.delete("/api/admin/agents/ciwei").status_code == 400
    current = client.get("/api/admin/config").json()["agents"][0]
    payload = {key: current[key] for key in AGENT} | {"enabled": False}
    assert client.put("/api/admin/agents/ciwei", json=payload).status_code == 400


def test_provider_key_goes_to_env_file_and_is_never_returned(client, config_path, tmp_path, monkeypatch):
    monkeypatch.delenv("BRAINSTORM_MY_GATEWAY_API_KEY", raising=False)
    body = {"name": "my-gateway", "type": "openai", "base_url": "https://example.test/v1/", "api_key": "sk-secret-123"}
    created = client.post("/api/admin/providers", json=body)
    assert created.status_code == 201
    provider = created.json()
    assert provider["key_set"] is True and provider["ready"] is True
    assert provider["key_env"] == "BRAINSTORM_MY_GATEWAY_API_KEY"
    assert provider["base_url"] == "https://example.test/v1"
    assert "sk-secret-123" not in created.text
    assert "sk-secret-123" not in client.get("/api/admin/config").text

    assert "sk-secret-123" not in config_path.read_text(encoding="utf-8")
    assert yaml.safe_load(config_path.read_text(encoding="utf-8"))["providers"]["my-gateway"]["api_key"] == (
        "${BRAINSTORM_MY_GATEWAY_API_KEY}"
    )
    assert "sk-secret-123" in (tmp_path / ".env").read_text(encoding="utf-8")
    assert os.environ["BRAINSTORM_MY_GATEWAY_API_KEY"] == "sk-secret-123"

    # 不带 api_key 的更新保留原来的 Key
    kept = client.put("/api/admin/providers/my-gateway", json={"type": "openai", "base_url": "https://example.test/v2"})
    assert kept.json()["key_set"] is True and kept.json()["base_url"] == "https://example.test/v2"
    monkeypatch.delenv("BRAINSTORM_MY_GATEWAY_API_KEY", raising=False)


def test_provider_validation_and_delete_rules(client):
    assert client.post("/api/admin/providers", json={"name": "mock", "type": "mock"}).status_code == 400  # 重名
    assert client.post("/api/admin/providers", json={"name": "bad name", "type": "mock"}).status_code == 422
    assert client.post("/api/admin/providers", json={"name": "empty", "type": "openai"}).status_code == 400  # 缺地址
    assert client.put("/api/admin/providers/ghost", json={"type": "mock"}).status_code == 404

    in_use = client.delete("/api/admin/providers/mock")
    assert in_use.status_code == 400 and "思远" in in_use.json()["detail"]

    assert client.post("/api/admin/providers", json={"name": "spare", "type": "mock"}).status_code == 201
    assert client.delete("/api/admin/providers/spare").status_code == 204


def test_provider_connection_test(client):
    ok = client.post("/api/admin/providers/mock/test", json={"model": "mock-anything"}).json()
    assert ok["ok"] is True and ok["reply"]

    client.post("/api/admin/providers", json={"name": "nokey", "type": "openai", "base_url": "https://example.test/v1"})
    failed = client.post("/api/admin/providers/nokey/test", json={"model": "x"}).json()
    assert failed["ok"] is False and "API Key" in failed["error"]
    assert client.post("/api/admin/providers/ghost/test", json={"model": "x"}).status_code == 404


def test_admin_rejects_requests_from_other_origins(client, config_path):
    before = config_path.read_text(encoding="utf-8")
    response = client.post("/api/admin/agents", json=AGENT, headers={"Origin": "https://evil.example"})
    assert response.status_code == 403
    assert client.get("/api/admin/config", headers={"Origin": "https://evil.example"}).status_code == 403
    assert config_path.read_text(encoding="utf-8") == before
    # 同源请求（浏览器从本页面发出）照常放行
    assert client.get("/api/admin/config", headers={"Origin": "http://testserver"}).status_code == 200
