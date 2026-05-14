import os
import sqlite3
from datetime import datetime, timedelta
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
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS published_issues (
                    issue_key TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    date_from TEXT NOT NULL,
                    date_to TEXT NOT NULL,
                    status TEXT NOT NULL,
                    draft_media_id TEXT,
                    processed_at TEXT NOT NULL,
                    error TEXT
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS used_source_urls (
                    normalized_url TEXT PRIMARY KEY,
                    issue_key TEXT NOT NULL,
                    used_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS used_source_keys (
                    stable_key TEXT PRIMARY KEY,
                    issue_key TEXT NOT NULL,
                    used_at TEXT NOT NULL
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

    def is_issue_published(self, issue_key: str) -> bool:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM published_issues WHERE issue_key = ? AND status = 'published'",
                (issue_key,),
            ).fetchone()
        return row is not None

    def mark_issue(
        self,
        issue_key: str,
        title: str,
        date_from: str,
        date_to: str,
        status: str,
        draft_media_id: Optional[str] = None,
        error: Optional[str] = None,
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO published_issues (
                    issue_key, title, date_from, date_to, status, draft_media_id, processed_at, error
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(issue_key) DO UPDATE SET
                    title = excluded.title,
                    date_from = excluded.date_from,
                    date_to = excluded.date_to,
                    status = excluded.status,
                    draft_media_id = excluded.draft_media_id,
                    processed_at = excluded.processed_at,
                    error = excluded.error
                """,
                (
                    issue_key,
                    title,
                    date_from,
                    date_to,
                    status,
                    draft_media_id,
                    datetime.utcnow().isoformat(timespec="seconds") + "Z",
                    error,
                ),
            )

    def is_used_url(self, normalized_url: str) -> bool:
        if not normalized_url:
            return False
        with self._connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM used_source_urls WHERE normalized_url = ?",
                (normalized_url,),
            ).fetchone()
        return row is not None

    def mark_used_urls(self, issue_key: str, normalized_urls) -> None:
        now = datetime.utcnow().isoformat(timespec="seconds") + "Z"
        rows = [(url, issue_key, now) for url in normalized_urls if url]
        if not rows:
            return
        with self._connect() as conn:
            conn.executemany(
                """
                INSERT OR IGNORE INTO used_source_urls (normalized_url, issue_key, used_at)
                VALUES (?, ?, ?)
                """,
                rows,
            )

    def is_used_key(self, stable_key: str, cooldown_days: int = None) -> bool:
        if not stable_key:
            return False
        with self._connect() as conn:
            row = conn.execute(
                "SELECT used_at FROM used_source_keys WHERE stable_key = ?",
                (stable_key,),
            ).fetchone()
        if row is None:
            return False
        if cooldown_days is None:
            return True
        try:
            used_at = datetime.fromisoformat(row[0].replace("Z", "+00:00")).replace(tzinfo=None)
        except ValueError:
            return True
        return datetime.utcnow() - used_at < timedelta(days=cooldown_days)

    def mark_used_keys(self, issue_key: str, stable_keys) -> None:
        now = datetime.utcnow().isoformat(timespec="seconds") + "Z"
        rows = [(key, issue_key, now) for key in stable_keys if key]
        if not rows:
            return
        with self._connect() as conn:
            conn.executemany(
                """
                INSERT INTO used_source_keys (stable_key, issue_key, used_at)
                VALUES (?, ?, ?)
                ON CONFLICT(stable_key) DO UPDATE SET
                    issue_key = excluded.issue_key,
                    used_at = excluded.used_at
                """,
                rows,
            )
