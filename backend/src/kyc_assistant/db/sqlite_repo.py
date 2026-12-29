"""SQLite case store with optimistic version checks and immutable audit events."""

import hashlib
import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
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
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    event_hash TEXT,
                    prev_hash TEXT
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
            self._ensure_hash_chain_columns(conn)
            conn.commit()

    @staticmethod
    def _ensure_hash_chain_columns(conn: sqlite3.Connection) -> None:
        """Additive migration: existing SQLite files upgrade seamlessly (nullable columns)."""
        existing = {row[1] for row in conn.execute("PRAGMA table_info(audit_events)").fetchall()}
        if "event_hash" not in existing:
            conn.execute("ALTER TABLE audit_events ADD COLUMN event_hash TEXT")
        if "prev_hash" not in existing:
            conn.execute("ALTER TABLE audit_events ADD COLUMN prev_hash TEXT")

    @staticmethod
    def _event_canonical_bytes(
        case_id: str,
        action: str,
        actor: str,
        payload: dict[str, Any] | None,
        created_at: str,
    ) -> bytes:
        obj = {
            "action": action,
            "actor": actor,
            "case_id": case_id,
            "created_at": created_at,
            "payload": payload or {},
        }
        return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("utf-8")

    @classmethod
    def compute_event_hash(
        cls,
        case_id: str,
        action: str,
        actor: str,
        payload: dict[str, Any] | None,
        created_at: str,
    ) -> str:
        """Deterministic SHA-256 event hash over canonical event fields."""
        return hashlib.sha256(cls._event_canonical_bytes(case_id, action, actor, payload, created_at)).hexdigest()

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
                now = datetime.now(UTC).isoformat()
                prepared_dict = json.loads(event_json)
                prev_row = conn.execute(
                    "SELECT event_hash FROM audit_events WHERE case_id = ? ORDER BY event_id DESC LIMIT 1",
                    (case["case_id"],),
                ).fetchone()
                prev_hash = prev_row[0] if prev_row else None
                event_hash = self.compute_event_hash(case["case_id"], action, actor, prepared_dict, now)
                conn.execute(
                    "INSERT INTO audit_events(case_id, actor, action, payload, created_at, event_hash, prev_hash) VALUES(?,?,?,?,?,?,?)",
                    (case["case_id"], actor, action, event_json, now, event_hash, prev_hash),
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
        now = datetime.now(UTC).isoformat()
        prepared = _prepare_event_payload(payload, audit_metadata)
        event_hash = self.compute_event_hash(case_id, action, actor, prepared, now)
        with self._lock, closing(sqlite3.connect(self.path, timeout=10)) as conn:
            prev_row = conn.execute(
                "SELECT event_hash FROM audit_events WHERE case_id = ? ORDER BY event_id DESC LIMIT 1",
                (case_id,),
            ).fetchone()
            prev_hash = prev_row[0] if prev_row else None
            conn.execute(
                "INSERT INTO audit_events(case_id, actor, action, payload, created_at, event_hash, prev_hash) VALUES(?,?,?,?,?,?,?)",
                (case_id, actor, action, json.dumps(prepared, sort_keys=True), now, event_hash, prev_hash),
            )
            conn.commit()

    def list_events(self, case_id: str) -> list[dict[str, Any]]:
        with closing(sqlite3.connect(self.path)) as conn:
            rows = conn.execute(
                "SELECT event_id, actor, action, payload, created_at, event_hash, prev_hash FROM audit_events WHERE case_id=? ORDER BY event_id",
                (case_id,),
            ).fetchall()
        return [
            {"event_id": row[0], "actor": row[1], "action": row[2],
             "payload": json.loads(row[3]), "created_at": row[4],
             "event_hash": row[5], "prev_hash": row[6]}
            for row in rows
        ]

    def verify_event_chain(self, case_id: str | None = None) -> dict[str, Any]:
        """Verify the SHA-256 hash chain over audit_events.

        Returns {valid, checked, first_broken_seq, reason}. A broken link means
        the stored event_hash was recomputed differently (tampered payload) or
        prev_hash does not link to the previous event's event_hash.
        """
        with closing(sqlite3.connect(self.path)) as conn:
            if case_id is not None:
                rows = conn.execute(
                    "SELECT event_id, case_id, actor, action, payload, created_at, prev_hash, event_hash FROM audit_events WHERE case_id=? ORDER BY event_id",
                    (case_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT event_id, case_id, actor, action, payload, created_at, prev_hash, event_hash FROM audit_events ORDER BY case_id, event_id",
                ).fetchall()
        checked = len(rows)
        prev_by_case: dict[str, str | None] = {}
        for row in rows:
            seq = row[0]
            cid = row[1]
            if cid not in prev_by_case:
                prev_by_case[cid] = None
            prev = prev_by_case[cid]
            stored_prev = row[6]
            stored_hash = row[7]
            try:
                payload = json.loads(row[4])
            except (TypeError, ValueError):
                payload = None
            expected_hash = self.compute_event_hash(cid, row[3], row[2], payload, row[5])
            if stored_hash != expected_hash:
                return {
                    "valid": False,
                    "checked": checked,
                    "first_broken_seq": seq,
                    "reason": f"event_hash mismatch at event {seq}: stored content does not match canonical hash",
                }
            if stored_prev != prev:
                return {
                    "valid": False,
                    "checked": checked,
                    "first_broken_seq": seq,
                    "reason": f"prev_hash chain break at event {seq}",
                }
            prev_by_case[cid] = stored_hash
        return {"valid": True, "checked": checked, "first_broken_seq": None, "reason": None}
