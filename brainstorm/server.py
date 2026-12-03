"""FastAPI 服务：REST + SSE 流式群聊。"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator, Literal
from urllib.parse import urlsplit

from dotenv import load_dotenv
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .config import AgentConfig, AppConfig, ConfigError, ConfigStore, MODES
from .config_admin import ConfigEditor, NotFound
from .orchestrator import agent_public, build_summary_messages, format_transcript, run_conversation
from .providers import ModelGateway, ProviderError
from .store import Message, Session, Store

PROJECT_DIR = Path(__file__).resolve().parent.parent
WEB_DIR = PROJECT_DIR / "web"
logger = logging.getLogger("brainstorm")


class NoCacheStaticFiles(StaticFiles):
    """前端没有构建步骤，文件名不带哈希。让浏览器每次带 ETag 回源校验，
    否则 index.html、styles.css、app.js 可能各自命中不同时期的缓存，页面和脚本对不上。"""

    async def get_response(self, path: str, scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache"
        return response


def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _agent_public(config: AppConfig, agent) -> dict:
    data = agent_public(agent)
    provider = config.providers.get(agent.provider)
    data.update(
        {
            "description": agent.description,
            "system_prompt": agent.system_prompt,
            "temperature": agent.temperature,
            "ready": bool(provider and provider.ready),
            "mock": bool(provider and provider.is_mock),
        }
    )
    return data


def _resolve_participants(config: AppConfig, session: Session) -> list:
    agents = []
    for agent_id in session.agent_ids:
        agent = config.get_agent(agent_id)
        if agent and agent.enabled:
            agents.append(agent)
    return agents


def _resolve_moderator(config: AppConfig, session: Session):
    candidate = session.moderator_id or config.defaults.moderator_id
    agent = config.get_agent(candidate) if candidate else None
    if agent and not agent.enabled:
        agent = None
    return agent


def _auto_title(content: str) -> str:
    text = " ".join(content.split())
    return text[:22] + ("…" if len(text) > 22 else "")


def _export_markdown(session: Session, messages: list[Message], config: AppConfig) -> str:
    mode_label = {"moderator": "主持人调度", "round_robin": "顺序轮询", "mention": "点名发言"}[session.mode]
    moderator = _resolve_moderator(config, session)
    lines = [f"# {session.title}", "", f"- 模式：{mode_label}"]
    if moderator:
        lines.append(f"- 主持人：{moderator.name}（{moderator.model}）")
    participants = _resolve_participants(config, session)
    lines.append("- 参与者：" + "、".join(f"{a.name}（{a.model}）" for a in participants))
    lines.append("")
    for message in messages:
        if message.role == "user":
            lines.append(f"## 用户\n\n{message.content}\n")
        else:
            suffix = "（总结）" if message.kind == "summary" else ""
            lines.append(f"### {message.agent_name} · {message.model}{suffix}\n\n{message.content}\n")
    return "\n".join(lines).strip() + "\n"


class CreateSessionIn(BaseModel):
    agent_ids: list[str] = Field(min_length=1)
    mode: str | None = None
    moderator_id: str | None = None
    title: str = ""
    max_rounds: int | None = Field(default=None, ge=1, le=5)
    max_turns: int | None = Field(default=None, ge=1, le=20)
    max_per_agent: int | None = Field(default=None, ge=1, le=8)


class ChatIn(BaseModel):
    content: str = Field(min_length=1, max_length=8000)


class RenameIn(BaseModel):
    title: str = Field(min_length=1, max_length=80)


class ProviderUpdateIn(BaseModel):
    type: Literal["openai", "anthropic", "mock"] = "openai"
    base_url: str = Field(default="", max_length=500)
    # 留空表示不修改已有的 Key
    api_key: str | None = Field(default=None, max_length=4000)
    timeout: float = Field(default=60, ge=1, le=600)


class ProviderCreateIn(ProviderUpdateIn):
    name: str = Field(pattern=r"^[A-Za-z0-9_-]{1,40}$")


class ProviderTestIn(BaseModel):
    model: str = Field(min_length=1, max_length=200)


class AgentIn(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    role: str = Field(default="讨论者", max_length=40)
    description: str = Field(default="", max_length=200)
    color: str = Field(default="#3b82f6", pattern=r"^#[0-9a-fA-F]{6}$")
    provider: str = Field(min_length=1, max_length=40)
    model: str = Field(min_length=1, max_length=200)
    temperature: float = Field(default=0.7, ge=0, le=2)
    max_tokens: int | None = Field(default=None, ge=1, le=200000)
    system_prompt: str = Field(default="", max_length=20000)
    enabled: bool = True
    default_moderator: bool = False


def _require_same_origin(request: Request) -> None:
    """改配置的接口只接受本页面发起的请求。

    服务没有登录，CORS 又对所有来源放开；不加这道检查的话，用户打开的任意网页都能
    悄悄把 provider 地址改成别人的服务器，下一次讨论就会把 API Key 发过去。
    """
    origin = request.headers.get("origin")
    if origin and urlsplit(origin).netloc != request.headers.get("host"):
        raise HTTPException(status_code=403, detail="只允许从本页面修改配置")


def create_app(
    config_path: str | Path | None = None,
    db_path: str | Path | None = None,
    gateway: ModelGateway | None = None,
    env_path: str | Path | None = None,
) -> FastAPI:
    env_file = Path(env_path).expanduser() if env_path else PROJECT_DIR / ".env"
    load_dotenv(env_file)
    path = Path(
        config_path or os.environ.get("BRAINSTORM_CONFIG") or PROJECT_DIR / "config" / "brain-storm.yaml"
    ).expanduser()
    config_store = ConfigStore(path, db_path)
    config = config_store.get()  # 启动即校验配置，配置错误直接失败并给出字段位置
    store = Store(db_path or config.db_path)
    model_gateway = gateway or ModelGateway(config_store)
    editor = ConfigEditor(config_store, env_file)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        yield
        await model_gateway.aclose()

    app = FastAPI(title="brain-storm", version="0.1.0", lifespan=lifespan)
    app.state.config_store = config_store
    app.state.store = store
    app.state.gateway = model_gateway

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    def current_config() -> AppConfig:
        try:
            return config_store.get()
        except ConfigError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @app.get("/api/bootstrap")
    def bootstrap() -> dict:
        cfg = current_config()
        return {
            "agents": [_agent_public(cfg, a) for a in cfg.agents if a.enabled],
            "defaults": {
                "mode": cfg.defaults.mode,
                "max_rounds": cfg.defaults.max_rounds,
                "max_turns": cfg.defaults.max_turns,
                "max_per_agent": cfg.defaults.max_per_agent,
                "moderator_id": cfg.defaults.moderator_id,
                "history_limit": cfg.defaults.history_limit,
            },
            "modes": [
                {"id": "moderator", "name": "自由讨论", "hint": "首轮每人发言一次，之后按上限自由点名"},
                {"id": "mention", "name": "点名发言", "hint": "只有被 @ 的成员会回复"},
            ],
            "health": model_gateway.health(cfg),
            "config_path": str(cfg.config_path),
        }

    @app.get("/api/health")
    def health() -> dict:
        cfg = current_config()
        return {"ok": True, "agents": model_gateway.health(cfg), "config_path": str(cfg.config_path)}

    # ---------- 成员与 provider 管理 ----------

    admin = APIRouter(prefix="/api/admin", dependencies=[Depends(_require_same_origin)])

    def edit(action):
        try:
            return action()
        except NotFound as exc:
            raise HTTPException(status_code=404, detail=f"不存在：{exc}") from exc
        except ConfigError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @admin.get("/config")
    def admin_config() -> dict:
        return edit(editor.snapshot)

    @admin.post("/providers", status_code=201)
    def create_provider(body: ProviderCreateIn) -> dict:
        return edit(lambda: editor.save_provider(body.name, body.model_dump(exclude={"name"}), create=True))

    @admin.put("/providers/{name}")
    def update_provider(name: str, body: ProviderUpdateIn) -> dict:
        return edit(lambda: editor.save_provider(name, body.model_dump(), create=False))

    @admin.delete("/providers/{name}", status_code=204)
    def delete_provider(name: str) -> None:
        edit(lambda: editor.delete_provider(name))

    @admin.post("/providers/{name}/test")
    async def test_provider(name: str, body: ProviderTestIn) -> dict:
        """用指定模型发一次最小请求，确认地址、Key、模型名三者能通。只测已保存的配置。"""
        cfg = current_config()
        if name not in cfg.providers:
            raise HTTPException(status_code=404, detail=f"不存在：{name}")
        probe = AgentConfig(
            id="_probe", name="连接测试", role="", color="#000000", provider=name, model=body.model, temperature=0, max_tokens=32
        )
        started = time.perf_counter()
        try:
            reply = await asyncio.wait_for(
                model_gateway.complete(cfg, probe, [{"role": "user", "content": "这是一次连接测试，请只回复：ok"}]),
                timeout=min(cfg.providers[name].timeout, 45),
            )
        except asyncio.TimeoutError:
            return {"ok": False, "error": "请求超时，没有在时限内收到回复"}
        except ProviderError as exc:
            return {"ok": False, "error": str(exc)}
        except Exception as exc:  # 网络层的各种异常都当作测试失败返回，而不是 500
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        return {"ok": True, "reply": reply[:120], "latency_ms": round((time.perf_counter() - started) * 1000)}

    @admin.post("/agents", status_code=201)
    def create_agent(body: AgentIn) -> dict:
        return edit(lambda: editor.save_agent(None, body.model_dump()))

    @admin.put("/agents/{agent_id}")
    def update_agent(agent_id: str, body: AgentIn) -> dict:
        return edit(lambda: editor.save_agent(agent_id, body.model_dump()))

    @admin.delete("/agents/{agent_id}", status_code=204)
    def delete_agent(agent_id: str) -> None:
        edit(lambda: editor.delete_agent(agent_id))

    app.include_router(admin)

    @app.get("/api/sessions")
    def list_sessions() -> dict:
        return {"sessions": [item.to_public() for item in store.list_sessions()]}

    @app.post("/api/sessions", status_code=201)
    def create_session(body: CreateSessionIn) -> dict:
        cfg = current_config()
        mode = body.mode or cfg.defaults.mode
        if mode not in MODES:
            raise HTTPException(status_code=400, detail=f"不支持的模式：{mode}")
        agents = {a.id: a for a in cfg.agents if a.enabled}
        unknown = [agent_id for agent_id in body.agent_ids if agent_id not in agents]
        if unknown:
            raise HTTPException(status_code=400, detail=f"未知或已禁用的成员：{', '.join(unknown)}")
        moderator_id = body.moderator_id or cfg.defaults.moderator_id
        if mode == "moderator":
            if not moderator_id or moderator_id not in agents:
                raise HTTPException(status_code=400, detail="自由讨论模式需要有效的 moderator_id")
            others = [i for i in body.agent_ids if i != moderator_id]
            if not others:
                raise HTTPException(status_code=400, detail="至少需要一位主持人以外的参与者")
            max_per_agent = body.max_per_agent or cfg.defaults.max_per_agent
            max_turns = body.max_turns or max(1, len(others) * max_per_agent)
        else:
            max_per_agent = body.max_per_agent or cfg.defaults.max_per_agent
            max_turns = body.max_turns or cfg.defaults.max_turns
        session = store.create_session(
            agent_ids=body.agent_ids,
            mode=mode,
            title=body.title,
            moderator_id=moderator_id,
            max_rounds=body.max_rounds or cfg.defaults.max_rounds,
            max_turns=max_turns,
            max_per_agent=max_per_agent,
        )
        return {"session": session.to_public()}

    @app.get("/api/sessions/{session_id}")
    def get_session(session_id: str) -> dict:
        cfg = current_config()
        session = store.get_session(session_id)
        if not session:
            raise HTTPException(status_code=404, detail="会话不存在")
        participants = _resolve_participants(cfg, session)
        moderator = _resolve_moderator(cfg, session)
        agents = {a.id: _agent_public(cfg, a) for a in participants}
        if moderator:
            agents[moderator.id] = _agent_public(cfg, moderator)
        return {
            "session": session.to_public(),
            "messages": [m.to_public() for m in store.get_messages(session_id)],
            "agents": list(agents.values()),
        }

    @app.patch("/api/sessions/{session_id}")
    def rename_session(session_id: str, body: RenameIn) -> dict:
        if not store.get_session(session_id):
            raise HTTPException(status_code=404, detail="会话不存在")
        store.rename_session(session_id, body.title)
        return {"ok": True}

    @app.delete("/api/sessions/{session_id}")
    def delete_session(session_id: str) -> dict:
        if not store.delete_session(session_id):
            raise HTTPException(status_code=404, detail="会话不存在")
        return {"ok": True}

    @app.get("/api/sessions/{session_id}/export")
    def export_session(session_id: str) -> PlainTextResponse:
        cfg = current_config()
        session = store.get_session(session_id)
        if not session:
            raise HTTPException(status_code=404, detail="会话不存在")
        body = _export_markdown(session, store.get_messages(session_id), cfg)
        filename = f"brain-storm-{session.id}.md"
        return PlainTextResponse(
            body,
            media_type="text/markdown; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    @app.get("/api/sessions/{session_id}/report")
    def get_report(session_id: str) -> dict:
        cfg = current_config()
        session = store.get_session(session_id)
        if not session:
            raise HTTPException(status_code=404, detail="会话不存在")
        messages = store.get_messages(session_id)
        summary = next((m for m in reversed(messages) if m.kind == "summary"), None)
        if summary is None:
            raise HTTPException(status_code=404, detail="这场讨论还没有总结报告")
        participants = _resolve_participants(cfg, session)
        moderator = _resolve_moderator(cfg, session)
        agents = {a.id: _agent_public(cfg, a) for a in participants}
        if moderator:
            agents[moderator.id] = _agent_public(cfg, moderator)
        return {
            "session": session.to_public(),
            "summary": summary.to_public(),
            "messages": [m.to_public() for m in messages],
            "agents": list(agents.values()),
        }

    @app.post("/api/sessions/{session_id}/summary")
    async def generate_summary(session_id: str, force: bool = False) -> dict:
        """为已结束但没有总结的会话补一份报告；force=true 时用最新模板重新生成。"""
        cfg = current_config()
        session = store.get_session(session_id)
        if not session:
            raise HTTPException(status_code=404, detail="会话不存在")
        messages = store.get_messages(session_id)
        existing = next((m for m in reversed(messages) if m.kind == "summary"), None)
        if existing is not None and not force:
            return {"summary": existing.to_public(), "generated": False}
        if not any(m.role == "agent" for m in messages):
            raise HTTPException(status_code=400, detail="这场会话还没有讨论内容")
        moderator = _resolve_moderator(cfg, session)
        if moderator is None:
            raise HTTPException(status_code=400, detail="没有可用的主持人，无法生成总结")

        topic = next((m.content for m in reversed(messages) if m.role == "user"), session.title)
        summary_messages = build_summary_messages(
            moderator, topic, format_transcript(messages, cfg.defaults.history_limit)
        )
        try:
            content = await model_gateway.complete(cfg, moderator, summary_messages)
        except ProviderError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        if not content:
            raise HTTPException(status_code=502, detail="主持人没有返回总结内容")

        saved = store.add_message(
            session_id,
            role="agent",
            content=content,
            agent_id=moderator.id,
            agent_name=moderator.name,
            model=moderator.model,
            kind="summary",
        )
        store.set_status(session_id, "done")
        return {"summary": saved.to_public(), "generated": True}

    @app.post("/api/sessions/{session_id}/chat")
    async def chat(session_id: str, body: ChatIn) -> StreamingResponse:
        cfg = current_config()
        session = store.get_session(session_id)
        if not session:
            raise HTTPException(status_code=404, detail="会话不存在")
        participants = _resolve_participants(cfg, session)
        if not participants:
            raise HTTPException(status_code=400, detail="会话中的成员都已不存在或被禁用，请检查配置")
        moderator = _resolve_moderator(cfg, session)

        user_message = store.add_message(session_id, role="user", content=body.content.strip())
        if session.title in ("", "新头脑风暴"):
            store.rename_session(session_id, _auto_title(body.content))
        store.set_status(session_id, "discussing")

        async def event_stream() -> AsyncIterator[str]:
            yield _sse("user_message", user_message.to_public())
            history = store.get_messages(session_id)
            try:
                async for event in run_conversation(
                    session=session,
                    participants=participants,
                    moderator=moderator,
                    history=history,
                    config=cfg,
                    gateway=model_gateway,
                ):
                    if event["type"] == "turn_end":
                        agent = event["agent"]
                        saved = store.add_message(
                            session_id,
                            role="agent",
                            content=event["content"],
                            agent_id=agent["id"],
                            agent_name=agent["name"],
                            model=agent["model"],
                            kind="summary" if event.get("closing") else None,
                        )
                        event = {**event, "message": saved.to_public()}
                    yield _sse(event["type"], event)
            except Exception as exc:  # noqa: BLE001 - 流边界兜底，保证前端收到错误而不是断流
                logger.exception("会话 %s 执行异常", session_id)
                yield _sse("error", {"message": f"会话异常中止：{type(exc).__name__}: {exc}"})
            finally:
                store.set_status(session_id, "done")
            refreshed = store.get_session(session_id)
            yield _sse(
                "done",
                {"session": refreshed.to_public() if refreshed else session.to_public()},
            )

        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
                "Connection": "keep-alive",
            },
        )

    if WEB_DIR.exists():
        app.mount("/static", NoCacheStaticFiles(directory=WEB_DIR), name="static")

        @app.get("/")
        def index() -> FileResponse:
            return FileResponse(WEB_DIR / "index.html", headers={"Cache-Control": "no-cache"})

    return app
