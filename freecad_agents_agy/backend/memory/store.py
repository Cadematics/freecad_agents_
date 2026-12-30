"""Persistent SQLite project memory store for conventions, failure lessons, and artifacts."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

from backend.core.config import settings
from backend.core.schemas import ArtifactRef


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class ProjectMemoryStore:
    """Thread-safe SQLite store for long-term CAD project memory outside AgentState."""

    def __init__(self, db_path: Path | str | None = None) -> None:
        self.db_path = Path(db_path) if db_path is not None else settings.MEMORY_DB
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL;")
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS conventions (
                    key TEXT PRIMARY KEY,
                    value_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS failure_lessons (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    job_id TEXT NOT NULL,
                    agent TEXT NOT NULL,
                    error_signature TEXT NOT NULL,
                    fix_note TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS artifacts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    thread_id TEXT NOT NULL,
                    run_id TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    path TEXT NOT NULL,
                    sha256 TEXT NOT NULL,
                    size_bytes INTEGER NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            cur.execute(
                "CREATE INDEX IF NOT EXISTS idx_artifacts_thread ON artifacts(thread_id, run_id)"
            )
            cur.execute(
                "CREATE INDEX IF NOT EXISTS idx_lessons_agent ON failure_lessons(agent)"
            )
            self._conn.commit()

    def set_convention(self, key: str, value: Any) -> None:
        """Create or update a project convention entry."""
        now = _utc_now()
        payload = json.dumps(value)
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO conventions (key, value_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value_json = excluded.value_json,
                    updated_at = excluded.updated_at
                """,
                (key, payload, now),
            )
            self._conn.commit()

    def get_convention(self, key: str, default: Any = None) -> Any:
        """Retrieve a single convention value by key."""
        with self._lock:
            row = self._conn.execute(
                "SELECT value_json FROM conventions WHERE key = ?",
                (key,),
            ).fetchone()
        if row is None:
            return default
        return json.loads(row["value_json"])

    def get_conventions(self) -> dict[str, Any]:
        """Return all stored project conventions as a dict."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT key, value_json FROM conventions ORDER BY key ASC"
            ).fetchall()
        return {row["key"]: json.loads(row["value_json"]) for row in rows}

    def record_failure_lesson(
        self,
        job_id: str,
        agent: str,
        error_signature: str,
        fix_note: str,
    ) -> int:
        """Record a CAD/FEM/MCP failure signature and its fix note."""
        now = _utc_now()
        with self._lock:
            cur = self._conn.execute(
                """
                INSERT INTO failure_lessons (job_id, agent, error_signature, fix_note, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (job_id, agent, error_signature, fix_note, now),
            )
            self._conn.commit()
            return int(cur.lastrowid or 0)

    def search_lessons(
        self,
        query: str = "",
        agent: str | None = None,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        """Search past failure lessons by keyword query and/or agent name."""
        clauses: list[str] = []
        params: list[Any] = []

        if agent:
            clauses.append("agent = ?")
            params.append(agent)

        tokens = [tok.strip() for tok in query.split() if tok.strip()]
        if tokens:
            token_clauses = []
            for tok in tokens:
                pattern = f"%{tok}%"
                token_clauses.append("(error_signature LIKE ? OR fix_note LIKE ? OR job_id LIKE ?)")
                params.extend([pattern, pattern, pattern])
            clauses.append("(" + " OR ".join(token_clauses) + ")")

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"""
            SELECT id, job_id, agent, error_signature, fix_note, created_at
            FROM failure_lessons
            {where_sql}
            ORDER BY id DESC
            LIMIT ?
        """
        params.append(max(1, int(limit)))

        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()

        return [
            {
                "id": int(row["id"]),
                "job_id": row["job_id"],
                "agent": row["agent"],
                "error_signature": row["error_signature"],
                "fix_note": row["fix_note"],
                "created_at": row["created_at"],
            }
            for row in rows
        ]

    def register_artifacts(
        self,
        thread_id: str,
        artifacts: Sequence[ArtifactRef],
    ) -> list[int]:
        """Persist generated ArtifactRef entries associated with a thread."""
        now = _utc_now()
        inserted_ids: list[int] = []
        with self._lock:
            cur = self._conn.cursor()
            for ref in artifacts:
                cur.execute(
                    """
                    INSERT INTO artifacts (thread_id, run_id, kind, path, sha256, size_bytes, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        thread_id,
                        ref.run_id,
                        ref.kind,
                        ref.path,
                        ref.sha256,
                        int(ref.size_bytes),
                        now,
                    ),
                )
                inserted_ids.append(int(cur.lastrowid or 0))
            self._conn.commit()
        return inserted_ids

    def list_thread_artifacts(
        self,
        thread_id: str,
        run_id: str | None = None,
    ) -> list[ArtifactRef]:
        """List registered artifacts for a thread (optionally filtered by run_id)."""
        with self._lock:
            if run_id:
                rows = self._conn.execute(
                    """
                    SELECT run_id, kind, path, sha256, size_bytes
                    FROM artifacts
                    WHERE thread_id = ? AND run_id = ?
                    ORDER BY id ASC
                    """,
                    (thread_id, run_id),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    """
                    SELECT run_id, kind, path, sha256, size_bytes
                    FROM artifacts
                    WHERE thread_id = ?
                    ORDER BY id ASC
                    """,
                    (thread_id,),
                ).fetchall()

        return [
            ArtifactRef(
                kind=row["kind"],
                path=row["path"],
                run_id=row["run_id"],
                sha256=row["sha256"],
                size_bytes=int(row["size_bytes"]),
            )
            for row in rows
        ]

    def close(self) -> None:
        """Close the underlying SQLite connection."""
        with self._lock:
            self._conn.close()

    def __enter__(self) -> ProjectMemoryStore:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()
