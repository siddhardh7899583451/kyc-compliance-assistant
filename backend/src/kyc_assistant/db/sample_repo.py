"""SQLite persistence for manually entered synthetic KYC sample definitions."""

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any


class CustomSampleRepository:
    def __init__(self, db_path: Path | str) -> None:
        self._db_path = Path(db_path)
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self._db_path)) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS custom_samples (
                    sample_id TEXT PRIMARY KEY,
                    payload TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.commit()

    def list_samples(self) -> list[dict[str, Any]]:
        with closing(sqlite3.connect(self._db_path)) as conn:
            rows = conn.execute(
                "SELECT payload FROM custom_samples ORDER BY sample_id"
            ).fetchall()
        return [json.loads(row[0]) for row in rows]

    def get_sample(self, sample_id: str) -> dict[str, Any] | None:
        with closing(sqlite3.connect(self._db_path)) as conn:
            row = conn.execute(
                "SELECT payload FROM custom_samples WHERE sample_id = ?", (sample_id,)
            ).fetchone()
        return json.loads(row[0]) if row else None

    def save_sample(self, payload: dict[str, Any]) -> None:
        with closing(sqlite3.connect(self._db_path)) as conn:
            conn.execute(
                """
                INSERT INTO custom_samples (sample_id, payload, created_at, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(sample_id) DO UPDATE SET
                    payload = excluded.payload,
                    updated_at = excluded.updated_at
                """,
                (
                    payload["case_id"],
                    json.dumps(payload, sort_keys=True),
                    payload["created_at"],
                    payload["updated_at"],
                ),
            )
            conn.commit()

    def delete_sample(self, sample_id: str) -> bool:
        with closing(sqlite3.connect(self._db_path)) as conn:
            cursor = conn.execute("DELETE FROM custom_samples WHERE sample_id = ?", (sample_id,))
            conn.commit()
            return cursor.rowcount == 1
