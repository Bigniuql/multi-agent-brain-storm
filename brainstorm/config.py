"""加载与校验 brain-storm 配置，并支持按文件 mtime 热重载。"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

MODES = ("moderator", "round_robin", "mention")
_UNRESOLVED_ENV = re.compile(r"\$\{[^}]+\}")


class ConfigError(RuntimeError):
    """配置文件不合法，消息里会带上具体字段路径，便于直接定位。"""


@dataclass(frozen=True)
class ProviderConfig:
    name: str
    type: str  # openai | anthropic | mock
    base_url: str = ""
    api_key: str = ""
    timeout: float = 60.0
    mock_delay: float = 0.0
    stream_usage: bool = False

    @property
    def is_mock(self) -> bool:
        return self.type == "mock"

    @property
    def ready(self) -> bool:
        return self.is_mock or bool(self.api_key)


@dataclass(frozen=True)
class AgentConfig:
    id: str
    name: str
    role: str
    color: str
    provider: str
    model: str
    temperature: float = 0.7
    max_tokens: int | None = None
    description: str = ""
    system_prompt: str = ""
    enabled: bool = True


@dataclass(frozen=True)
class DefaultsConfig:
    mode: str = "moderator"
    max_rounds: int = 1
    max_turns: int = 6
    max_per_agent: int = 2
    moderator_id: str | None = None
    history_limit: int = 40


@dataclass(frozen=True)
class AppConfig:
    agents: list[AgentConfig]
    providers: dict[str, ProviderConfig] = field(default_factory=dict)
    defaults: DefaultsConfig = field(default_factory=DefaultsConfig)
    config_path: Path | None = None
    db_path: Path | None = None

    def agent_map(self) -> dict[str, AgentConfig]:
        return {a.id: a for a in self.agents}

    def get_agent(self, agent_id: str) -> AgentConfig | None:
        return self.agent_map().get(agent_id)


def _resolve_secret(value: Any) -> str:
    """展开 ${ENV}；引用了未设置的环境变量时返回空串，而不是把占位符当 key 发出去。"""
    if value is None:
        return ""
    if isinstance(value, str) and value.startswith("env:"):
        value = "${" + value[4:] + "}"
    expanded = os.path.expandvars(str(value)).strip()
    if _UNRESOLVED_ENV.search(expanded):
        return ""
    return expanded


def _require(mapping: dict, key: str, path: str) -> Any:
    if key not in mapping:
        raise ConfigError(f"缺少必填字段 {path}.{key}")
    return mapping[key]


def _parse_provider(name: str, raw: Any) -> ProviderConfig:
    if not isinstance(raw, dict):
        raise ConfigError(f"providers.{name} 必须是一个对象")
    ptype = str(raw.get("type", "openai")).lower()
    if ptype not in ("openai", "anthropic", "mock"):
        raise ConfigError(f"providers.{name}.type 不支持 {ptype!r}（可选 openai / anthropic / mock）")
    base_url = str(raw.get("base_url", "")).rstrip("/")
    if ptype in ("openai", "anthropic") and not base_url:
        raise ConfigError(f"providers.{name}.base_url 不能为空")
    api_key = _resolve_secret(raw.get("api_key")) or _resolve_secret(
        "${" + str(raw["api_key_env"]) + "}" if raw.get("api_key_env") else ""
    )
    return ProviderConfig(
        name=name,
        type=ptype,
        base_url=base_url,
        api_key=api_key,
        timeout=float(raw.get("timeout", 60)),
        mock_delay=max(0.0, float(raw.get("mock_delay", 0))),
        stream_usage=bool(raw.get("stream_usage", False)),
    )


def _parse_agent(raw: Any, index: int, palette: list[str]) -> AgentConfig:
    path = f"agents[{index}]"
    if not isinstance(raw, dict):
        raise ConfigError(f"{path} 必须是一个对象")
    agent_id = str(_require(raw, "id", path)).strip()
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", agent_id):
        raise ConfigError(f"{path}.id 只能包含字母、数字、下划线和短横线")
    return AgentConfig(
        id=agent_id,
        name=str(_require(raw, "name", path)).strip(),
        role=str(raw.get("role", "成员")).strip(),
        color=str(raw.get("color") or palette[index % len(palette)]),
        provider=str(_require(raw, "provider", path)).strip(),
        model=str(_require(raw, "model", path)).strip(),
        temperature=float(raw.get("temperature", 0.7)),
        max_tokens=int(raw["max_tokens"]) if raw.get("max_tokens") else None,
        description=str(raw.get("description", "")).strip(),
        system_prompt=str(raw.get("system_prompt", "")).strip(),
        enabled=bool(raw.get("enabled", True)),
    )


def load_config(path: str | Path, db_path: str | Path | None = None) -> AppConfig:
    config_path = Path(path).expanduser().resolve()
    if not config_path.exists():
        raise ConfigError(f"配置文件不存在：{config_path}")
    try:
        raw = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise ConfigError(f"YAML 解析失败：{exc}") from exc
    return parse_config(raw, config_path, db_path)


def parse_config(raw: Any, config_path: Path, db_path: str | Path | None = None) -> AppConfig:
    """校验并解析已经读进内存的配置。界面保存前也用它预检，保证写进文件的一定能被加载。"""
    if not isinstance(raw, dict):
        raise ConfigError("配置文件顶层必须是一个对象")

    # 没写 color 的成员按顺序取色。不含紫色：紫色是界面的主题色，留给产品自己
    palette = ["#84cc16", "#f59e0b", "#14b8a6", "#f43f5e", "#3b82f6", "#ec4899"]
    raw_providers = raw.get("providers") or {}
    if not isinstance(raw_providers, dict) or not raw_providers:
        raise ConfigError("providers 至少需要配置一个")
    providers = {name: _parse_provider(name, item) for name, item in raw_providers.items()}

    raw_agents = raw.get("agents") or []
    if not isinstance(raw_agents, list) or not raw_agents:
        raise ConfigError("agents 至少需要一个成员")
    agents: list[AgentConfig] = []
    seen: set[str] = set()
    for index, item in enumerate(raw_agents):
        agent = _parse_agent(item, index, palette)
        if agent.id in seen:
            raise ConfigError(f"agents 里存在重复的 id：{agent.id}")
        if agent.provider not in providers:
            raise ConfigError(f"agents[{index}]（{agent.name}）引用了未定义的 provider：{agent.provider}")
        seen.add(agent.id)
        agents.append(agent)

    raw_defaults = raw.get("defaults") or {}
    mode = str(raw_defaults.get("mode", "moderator"))
    if mode not in MODES:
        raise ConfigError(f"defaults.mode 不支持 {mode!r}（可选 {' / '.join(MODES)}）")
    moderator_id = raw_defaults.get("moderator_id")
    if moderator_id and moderator_id not in seen:
        raise ConfigError(f"defaults.moderator_id 指向了不存在的成员：{moderator_id}")
    defaults = DefaultsConfig(
        mode=mode,
        max_rounds=max(1, int(raw_defaults.get("max_rounds", 1))),
        max_turns=max(1, int(raw_defaults.get("max_turns", 6))),
        max_per_agent=max(1, int(raw_defaults.get("max_per_agent", 2))),
        moderator_id=moderator_id or agents[0].id,
        history_limit=max(4, int(raw_defaults.get("history_limit", 40))),
    )

    resolved_db = Path(db_path).expanduser().resolve() if db_path else config_path.parent.parent / "data" / "brain-storm.db"
    return AppConfig(
        agents=agents,
        providers=providers,
        defaults=defaults,
        config_path=config_path,
        db_path=resolved_db,
    )


class ConfigStore:
    """读取配置并按 mtime 热重载，保证编辑 YAML 后下一次请求即生效。"""

    def __init__(self, path: str | Path, db_path: str | Path | None = None):
        self.path = Path(path).expanduser()
        self.db_path = db_path
        self._config: AppConfig | None = None
        self._mtime: float = -1.0

    def get(self) -> AppConfig:
        try:
            mtime = self.path.stat().st_mtime
        except FileNotFoundError as exc:
            raise ConfigError(f"配置文件不存在：{self.path}") from exc
        if self._config is None or mtime != self._mtime:
            self._config = load_config(self.path, self.db_path)
            self._mtime = mtime
        return self._config

    def invalidate(self) -> None:
        """强制下次重新加载。.env 里的 Key 变了但 YAML 的 mtime 没变时需要它。"""
        self._config = None
