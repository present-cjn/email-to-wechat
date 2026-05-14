import os
import sqlite3
from datetime import datetime
from typing import Optional


class StateStore:
    def __init__(self, path: str) -> None:
        self.path = path
        directory = os.path.dirname(path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path)

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS processed_messages (
                    message_id TEXT PRIMARY KEY,
                    subject TEXT NOT NULL,
                    status TEXT NOT NULL,
                    draft_media_id TEXT,
                    processed_at TEXT NOT NULL,
                    error TEXT
                )
                """
            )

    def is_processed(self, message_id: str) -> bool:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM processed_messages WHERE message_id = ? AND status = 'published'",
                (message_id,),
            ).fetchone()
        return row is not None

    def mark_processed(
        self,
        message_id: str,
        subject: str,
        status: str,
        draft_media_id: Optional[str] = None,
        error: Optional[str] = None,
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO processed_messages (
                    message_id, subject, status, draft_media_id, processed_at, error
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(message_id) DO UPDATE SET
                    subject = excluded.subject,
                    status = excluded.status,
                    draft_media_id = excluded.draft_media_id,
                    processed_at = excluded.processed_at,
                    error = excluded.error
                """,
                (
                    message_id,
                    subject,
                    status,
                    draft_media_id,
                    datetime.utcnow().isoformat(timespec="seconds") + "Z",
                    error,
                ),
            )
