"""SQLite case store with optimistic version checks and immutable audit events."""

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from threading import RLock
from typing import Any

from kyc_assistant.config.thresholds import DEFAULT_THRESHOLDS
from kyc_assistant.models.case import AuditMetadata


class VersionConflictError(RuntimeError):
    pass


def _prepare_event_payload(
    payload: dict[str, Any],
    metadata: AuditMetadata | dict[str, Any] | None,
) -> dict[str, Any]:
    """Stamp every audit event with validated, immutable version metadata."""
    clean = dict(payload)
    existing = clean.pop("audit_metadata", None)
    if metadata is None:
        meta = (
            AuditMetadata.model_validate(existing)
            if existing is not None
            else AuditMetadata(rules_version=DEFAULT_THRESHOLDS.rule_version)
        )
    else:
        meta = metadata if isinstance(metadata, AuditMetadata) else AuditMetadata.model_validate(metadata)
    clean["audit_metadata"] = meta.model_dump(mode="json")
    return clean


class SQLiteRepository:
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = RLock()
        with closing(sqlite3.connect(self.path)) as conn:
            conn.executescript(
                """
                PRAGMA journal_mode=WAL;
                PRAGMA busy_timeout=10000;
                CREATE TABLE IF NOT EXISTS cases (
                    case_id TEXT PRIMARY KEY,
                    version INTEGER NOT NULL,
                    payload TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS audit_events (
                    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    case_id TEXT NOT NULL,
                    actor TEXT NOT NULL,
                    action TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE INDEX IF NOT EXISTS idx_audit_case ON audit_events(case_id, event_id);
                CREATE TRIGGER IF NOT EXISTS audit_no_update
                BEFORE UPDATE ON audit_events BEGIN
                    SELECT RAISE(ABORT, 'audit_events is append-only');
                END;
                CREATE TRIGGER IF NOT EXISTS audit_no_delete
                BEFORE DELETE ON audit_events BEGIN
                    SELECT RAISE(ABORT, 'audit_events is append-only');
                END;
                """
            )
            conn.commit()

    def get_case(self, case_id: str) -> dict[str, Any] | None:
        with closing(sqlite3.connect(self.path)) as conn:
            row = conn.execute("SELECT payload FROM cases WHERE case_id=?", (case_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def list_cases(self) -> list[dict[str, Any]]:
        with closing(sqlite3.connect(self.path)) as conn:
            rows = conn.execute("SELECT payload FROM cases ORDER BY case_id").fetchall()
        return [json.loads(row[0]) for row in rows]

    def save_case(
        self,
        case: dict[str, Any],
        *,
        expected_version: int | None = None,
        event: tuple[str, str, dict[str, Any]] | None = None,
        audit_metadata: AuditMetadata | dict[str, Any] | None = None,
    ) -> None:
        payload = json.dumps(case, sort_keys=True)
        prepared_event: tuple[str, str, str] | None = None
        if event is not None:
            actor, action, event_payload = event
            prepared_event = (
                actor,
                action,
                json.dumps(_prepare_event_payload(event_payload, audit_metadata), sort_keys=True),
            )
        with self._lock, closing(sqlite3.connect(self.path, timeout=10)) as conn:
            conn.execute("BEGIN IMMEDIATE")
            current = conn.execute(
                "SELECT version FROM cases WHERE case_id=?", (case["case_id"],)
            ).fetchone()
            if expected_version is None:
                if current is not None:
                    conn.rollback()
                    raise VersionConflictError("Case already exists")
                conn.execute(
                    "INSERT INTO cases(case_id, version, payload) VALUES(?,?,?)",
                    (case["case_id"], case["version"], payload),
                )
            else:
                if current is None or current[0] != expected_version:
                    conn.rollback()
                    raise VersionConflictError("Case version changed")
                cursor = conn.execute(
                    "UPDATE cases SET version=?, payload=? WHERE case_id=? AND version=?",
                    (case["version"], payload, case["case_id"], expected_version),
                )
                if cursor.rowcount != 1:
                    conn.rollback()
                    raise VersionConflictError("Case version changed")
            if prepared_event is not None:
                actor, action, event_json = prepared_event
                conn.execute(
                    "INSERT INTO audit_events(case_id, actor, action, payload) VALUES(?,?,?,?)",
                    (case["case_id"], actor, action, event_json),
                )
            conn.commit()

    def append_event(
        self,
        case_id: str,
        actor: str,
        action: str,
        payload: dict[str, Any],
        *,
        audit_metadata: AuditMetadata | dict[str, Any] | None = None,
    ) -> None:
        prepared = _prepare_event_payload(payload, audit_metadata)
        with self._lock, closing(sqlite3.connect(self.path, timeout=10)) as conn:
            conn.execute(
                "INSERT INTO audit_events(case_id, actor, action, payload) VALUES(?,?,?,?)",
                (case_id, actor, action, json.dumps(prepared, sort_keys=True)),
            )
            conn.commit()

    def list_events(self, case_id: str) -> list[dict[str, Any]]:
        with closing(sqlite3.connect(self.path)) as conn:
            rows = conn.execute(
                "SELECT event_id, actor, action, payload, created_at FROM audit_events WHERE case_id=? ORDER BY event_id",
                (case_id,),
            ).fetchall()
        return [
            {"event_id": row[0], "actor": row[1], "action": row[2],
             "payload": json.loads(row[3]), "created_at": row[4]}
            for row in rows
        ]
