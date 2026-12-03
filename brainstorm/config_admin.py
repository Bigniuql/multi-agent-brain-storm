"""从界面增删改成员与 provider：改的是 YAML 原始结构，校验通过后整份写回。

API Key 不进 YAML，也不回传给前端：写到 .env，YAML 里只留 ${变量名} 引用。
"""

from __future__ import annotations

import os
import re
import secrets
import shutil
import threading
from pathlib import Path
from typing import Any

import yaml
from dotenv import set_key

from .config import AppConfig, ConfigError, ConfigStore, parse_config

_ENV_REF = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
_HEADER = (
    "# brain-storm 配置。成员与 provider 可以在界面的「成员与配置」里维护，手动修改同样有效。\n"
    "# 注意：从界面保存会重写整份文件，手写的注释不会保留（首次保存前的原文件备份在同目录的 .bak）。\n"
    "# API Key 一律用 ${ENV_NAME} 引用，实际的值放在项目根目录的 .env 里。\n\n"
)


class NotFound(LookupError):
    pass


class _Dumper(yaml.SafeDumper):
    pass


def _represent_str(dumper: yaml.SafeDumper, data: str):
    # 系统提示词是多行文本，用 | 块样式写出来才方便人读和手改
    if "\n" in data:
        data = "\n".join(line.rstrip() for line in data.splitlines())
        return dumper.represent_scalar("tag:yaml.org,2002:str", data, style="|")
    return dumper.represent_scalar("tag:yaml.org,2002:str", data)


_Dumper.add_representer(str, _represent_str)


def _env_ref(raw_provider: dict) -> str | None:
    """这个 provider 的 Key 引用的是哪个环境变量；写死在 YAML 里或没配时返回 None。"""
    value = raw_provider.get("api_key")
    if isinstance(value, str):
        match = _ENV_REF.fullmatch(value.strip())
        if match:
            return match.group(1)
        if value.startswith("env:"):
            return value[4:].strip() or None
    if raw_provider.get("api_key_env"):
        return str(raw_provider["api_key_env"])
    return None


class ConfigEditor:
    def __init__(self, store: ConfigStore, env_path: Path):
        self._store = store
        self._env_path = Path(env_path)
        self._lock = threading.Lock()

    # ---------- 读 ----------

    def _read_raw(self) -> dict:
        try:
            raw = yaml.safe_load(self._store.path.read_text(encoding="utf-8")) or {}
        except (OSError, yaml.YAMLError) as exc:
            raise ConfigError(f"读取配置失败：{exc}") from exc
        if not isinstance(raw, dict):
            raise ConfigError("配置文件顶层必须是一个对象")
        raw.setdefault("providers", {})
        raw.setdefault("agents", [])
        return raw

    def snapshot(self) -> dict:
        """管理界面用的完整视图：包含已停用的成员，但不包含任何 Key 的值。"""
        raw = self._read_raw()
        config = self._store.get()
        agents_by_id = config.agent_map()
        providers = []
        for name, provider in config.providers.items():
            raw_provider = raw["providers"].get(name) or {}
            providers.append(
                {
                    "name": name,
                    "type": provider.type,
                    "base_url": provider.base_url,
                    "timeout": provider.timeout,
                    "key_set": bool(provider.api_key),
                    "key_env": _env_ref(raw_provider),
                    "ready": provider.ready,
                    "used_by": [agent.name for agent in config.agents if agent.provider == name],
                }
            )
        agents = []
        for item in raw["agents"]:
            agent = agents_by_id.get(str(item.get("id", "")).strip())
            if agent is None:
                continue
            provider = config.providers.get(agent.provider)
            agents.append(
                {
                    "id": agent.id,
                    "name": agent.name,
                    "role": agent.role,
                    "description": agent.description,
                    "color": agent.color,
                    "provider": agent.provider,
                    "model": agent.model,
                    "temperature": agent.temperature,
                    "max_tokens": agent.max_tokens,
                    "system_prompt": agent.system_prompt,
                    "enabled": agent.enabled,
                    "default_moderator": agent.id == config.defaults.moderator_id,
                    "ready": bool(provider and provider.ready),
                    "mock": bool(provider and provider.is_mock),
                }
            )
        return {"providers": providers, "agents": agents}

    # ---------- 写 ----------

    def _commit(self, raw: dict) -> AppConfig:
        """先在内存里按正式规则校验，通过了才落盘；校验失败时磁盘上的文件不变。"""
        path = self._store.path
        enabled = [item for item in raw["agents"] if item.get("enabled", True)]
        if not enabled:
            raise ConfigError("至少需要保留一位启用的成员")
        defaults = raw.get("defaults") or {}
        raw["defaults"] = defaults
        if defaults.get("moderator_id") not in {item.get("id") for item in enabled}:
            # 默认主持人被删除或停用后，交给第一位启用的成员，否则新建会话会直接失败
            defaults["moderator_id"] = enabled[0]["id"]
        parse_config(raw, path.resolve(), self._store.db_path)

        backup = path.with_name(path.name + ".bak")
        if not backup.exists():
            shutil.copy2(path, backup)
        text = _HEADER + yaml.dump(raw, Dumper=_Dumper, allow_unicode=True, sort_keys=False, width=1000)
        temp = path.with_name(path.name + ".tmp")
        temp.write_text(text, encoding="utf-8")
        os.replace(temp, path)
        self._store.invalidate()
        return self._store.get()

    def _store_key(self, name: str, entry: dict, api_key: str) -> None:
        if "\n" in api_key or "\r" in api_key:
            raise ConfigError("API Key 不能包含换行")
        variable = _env_ref(entry) or "BRAINSTORM_" + re.sub(r"[^A-Za-z0-9]", "_", name).upper() + "_API_KEY"
        self._env_path.touch(exist_ok=True)
        set_key(str(self._env_path), variable, api_key, quote_mode="always")
        os.environ[variable] = api_key  # 当前进程立即生效，不用重启
        entry["api_key"] = "${" + variable + "}"
        entry.pop("api_key_env", None)

    def save_provider(self, name: str, fields: dict[str, Any], *, create: bool) -> dict:
        with self._lock:
            raw = self._read_raw()
            exists = name in raw["providers"]
            if create and exists:
                raise ConfigError(f"provider「{name}」已存在")
            if not create and not exists:
                raise NotFound(name)
            entry = dict(raw["providers"].get(name) or {})
            entry["type"] = fields["type"]
            if fields["type"] == "mock":
                entry.pop("base_url", None)
            else:
                entry["base_url"] = fields["base_url"].strip().rstrip("/")
            entry["timeout"] = fields["timeout"]
            raw["providers"][name] = entry
            api_key = (fields.get("api_key") or "").strip()
            if api_key and fields["type"] != "mock":
                # Key 先写 .env；即使后面的校验失败，多出来的也只是一条没被引用的环境变量
                parse_config(raw, self._store.path.resolve(), self._store.db_path)
                self._store_key(name, entry, api_key)
            self._commit(raw)
        return self._find(self.snapshot()["providers"], "name", name)

    def delete_provider(self, name: str) -> None:
        with self._lock:
            raw = self._read_raw()
            if name not in raw["providers"]:
                raise NotFound(name)
            users = [str(item.get("name", item.get("id"))) for item in raw["agents"] if item.get("provider") == name]
            if users:
                raise ConfigError(f"还有成员在使用这个 provider：{'、'.join(users)}。请先给他们换一个。")
            if len(raw["providers"]) == 1:
                raise ConfigError("至少需要保留一个 provider")
            del raw["providers"][name]
            self._commit(raw)

    def save_agent(self, agent_id: str | None, fields: dict[str, Any]) -> dict:
        with self._lock:
            raw = self._read_raw()
            agents: list[dict] = raw["agents"]
            if agent_id is None:
                taken = {item.get("id") for item in agents}
                agent_id = "m" + secrets.token_hex(3)
                while agent_id in taken:
                    agent_id = "m" + secrets.token_hex(3)
                entry: dict = {"id": agent_id}
                agents.append(entry)
            else:
                entry = next((item for item in agents if item.get("id") == agent_id), None)
                if entry is None:
                    raise NotFound(agent_id)
            for key in ("name", "role", "description", "color", "provider", "model", "temperature", "system_prompt", "enabled"):
                entry[key] = fields[key]
            if fields.get("max_tokens"):
                entry["max_tokens"] = fields["max_tokens"]
            else:
                entry.pop("max_tokens", None)
            if fields.get("default_moderator"):
                if not fields["enabled"]:
                    raise ConfigError("默认主持人必须是启用状态")
                raw["defaults"] = raw.get("defaults") or {}
                raw["defaults"]["moderator_id"] = agent_id
            self._commit(raw)
        return self._find(self.snapshot()["agents"], "id", agent_id)

    def delete_agent(self, agent_id: str) -> None:
        with self._lock:
            raw = self._read_raw()
            remaining = [item for item in raw["agents"] if item.get("id") != agent_id]
            if len(remaining) == len(raw["agents"]):
                raise NotFound(agent_id)
            raw["agents"] = remaining
            self._commit(raw)

    @staticmethod
    def _find(items: list[dict], key: str, value: str) -> dict:
        return next(item for item in items if item[key] == value)
