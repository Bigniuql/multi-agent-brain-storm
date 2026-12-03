"""SQLite 持久化：会话与消息。"""

from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    mode TEXT NOT NULL,
    max_rounds INTEGER NOT NULL DEFAULT 1,
    max_turns INTEGER NOT NULL DEFAULT 6,
    moderator_id TEXT,
    agent_ids TEXT NOT NULL,
    max_per_agent INTEGER NOT NULL DEFAULT 2,
    status TEXT NOT NULL DEFAULT 'idle',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    agent_id TEXT,
    agent_name TEXT,
    model TEXT,
    kind TEXT,
    content TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id, id);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class Session:
    id: str
    title: str
    mode: str
    agent_ids: list[str]
    moderator_id: str | None = None
    max_rounds: int = 1
    max_turns: int = 6
    max_per_agent: int = 2
    status: str = "idle"
    created_at: str = ""
    updated_at: str = ""

    def to_public(self) -> dict:
        return {
            "id": self.id,
            "title": self.title,
            "mode": self.mode,
            "agent_ids": self.agent_ids,
            "moderator_id": self.moderator_id,
            "max_rounds": self.max_rounds,
            "max_turns": self.max_turns,
            "max_per_agent": self.max_per_agent,
            "status": self.status,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


@dataclass
class Message:
    id: int
    session_id: str
    role: str
    content: str
    agent_id: str | None = None
    agent_name: str | None = None
    model: str | None = None
    kind: str | None = None
    created_at: str = ""

    def to_public(self) -> dict:
        return {
            "id": self.id,
            "session_id": self.session_id,
            "role": self.role,
            "content": self.content,
            "agent_id": self.agent_id,
            "agent_name": self.agent_name,
            "model": self.model,
            "kind": self.kind,
            "created_at": self.created_at,
        }


@dataclass
class SessionSummary:
    session: Session
    message_count: int = 0
    last_message: str = ""

    def to_public(self) -> dict:
        data = self.session.to_public()
        data["message_count"] = self.message_count
        data["last_message"] = self.last_message
        return data


class Store:
    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(SCHEMA)
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(messages)").fetchall()}
            if "kind" not in columns:
                conn.execute("ALTER TABLE messages ADD COLUMN kind TEXT")
            session_columns = {row["name"] for row in conn.execute("PRAGMA table_info(sessions)").fetchall()}
            if "status" not in session_columns:
                conn.execute("ALTER TABLE sessions ADD COLUMN status TEXT NOT NULL DEFAULT 'idle'")
                conn.execute(
                    "UPDATE sessions SET status = 'done' WHERE EXISTS "
                    "(SELECT 1 FROM messages WHERE messages.session_id = sessions.id)"
                )
            if "max_per_agent" not in session_columns:
                conn.execute("ALTER TABLE sessions ADD COLUMN max_per_agent INTEGER NOT NULL DEFAULT 2")
            # 进程重启时不会还有进行中的流，避免会话卡在「讨论中」
            conn.execute("UPDATE sessions SET status = 'done' WHERE status = 'discussing'")

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def create_session(
        self,
        *,
        agent_ids: list[str],
        mode: str,
        title: str = "",
        moderator_id: str | None = None,
        max_rounds: int = 1,
        max_turns: int = 6,
        max_per_agent: int = 2,
    ) -> Session:
        session = Session(
            id=uuid.uuid4().hex[:12],
            title=(title.strip() or "新头脑风暴"),
            mode=mode,
            agent_ids=list(agent_ids),
            moderator_id=moderator_id,
            max_rounds=max(1, int(max_rounds)),
            max_turns=max(1, int(max_turns)),
            max_per_agent=max(1, int(max_per_agent)),
            status="idle",
            created_at=_now(),
            updated_at=_now(),
        )
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO sessions (id, title, mode, max_rounds, max_turns, max_per_agent, moderator_id, agent_ids, status, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    session.id,
                    session.title,
                    session.mode,
                    session.max_rounds,
                    session.max_turns,
                    session.max_per_agent,
                    session.moderator_id,
                    json.dumps(session.agent_ids, ensure_ascii=False),
                    session.status,
                    session.created_at,
                    session.updated_at,
                ),
            )
        return session

    def get_session(self, session_id: str) -> Session | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
        return self._row_to_session(row) if row else None

    def list_sessions(self) -> list[SessionSummary]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT s.*, "
                " (SELECT COUNT(*) FROM messages m WHERE m.session_id = s.id) AS message_count, "
                " (SELECT content FROM messages m WHERE m.session_id = s.id ORDER BY m.id DESC LIMIT 1) AS last_message "
                "FROM sessions s ORDER BY s.updated_at DESC, s.created_at DESC"
            ).fetchall()
        summaries = []
        for row in rows:
            summaries.append(
                SessionSummary(
                    session=self._row_to_session(row),
                    message_count=int(row["message_count"] or 0),
                    last_message=row["last_message"] or "",
                )
            )
        return summaries

    def delete_session(self, session_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
            conn.execute("DELETE FROM messages WHERE session_id = ?", (session_id,))
        return cur.rowcount > 0

    def rename_session(self, session_id: str, title: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE sessions SET title = ?, updated_at = ? WHERE id = ?",
                (title.strip()[:80] or "未命名会话", _now(), session_id),
            )

    def set_status(self, session_id: str, status: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE sessions SET status = ?, updated_at = ? WHERE id = ?",
                (status, _now(), session_id),
            )

    def add_message(
        self,
        session_id: str,
        *,
        role: str,
        content: str,
        agent_id: str | None = None,
        agent_name: str | None = None,
        model: str | None = None,
        kind: str | None = None,
    ) -> Message:
        created_at = _now()
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO messages (session_id, role, agent_id, agent_name, model, kind, content, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (session_id, role, agent_id, agent_name, model, kind, content, created_at),
            )
            conn.execute("UPDATE sessions SET updated_at = ? WHERE id = ?", (created_at, session_id))
            message_id = int(cur.lastrowid)
        return Message(
            id=message_id,
            session_id=session_id,
            role=role,
            content=content,
            agent_id=agent_id,
            agent_name=agent_name,
            model=model,
            kind=kind,
            created_at=created_at,
        )

    def get_messages(self, session_id: str) -> list[Message]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM messages WHERE session_id = ? ORDER BY id ASC", (session_id,)
            ).fetchall()
        return [
            Message(
                id=row["id"],
                session_id=row["session_id"],
                role=row["role"],
                content=row["content"],
                agent_id=row["agent_id"],
                agent_name=row["agent_name"],
                model=row["model"],
                kind=row["kind"],
                created_at=row["created_at"],
            )
            for row in rows
        ]

    @staticmethod
    def _row_to_session(row: sqlite3.Row) -> Session:
        try:
            agent_ids = json.loads(row["agent_ids"])
        except (json.JSONDecodeError, TypeError):
            agent_ids = []
        return Session(
            id=row["id"],
            title=row["title"],
            mode=row["mode"],
            agent_ids=agent_ids,
            moderator_id=row["moderator_id"],
            max_rounds=row["max_rounds"],
            max_turns=row["max_turns"],
            max_per_agent=row["max_per_agent"],
            status=row["status"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )
