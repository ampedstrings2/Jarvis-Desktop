"""Local persistent chat memory for Jarvis Desktop."""
from __future__ import annotations

import re
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from jarvis_secrets import protect_local_data, unprotect_local_data


def memory_path() -> Path:
    import os
    root = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    return root / "Jarvis" / "memory.sqlite3"


class JarvisMemory:
    def __init__(self, path: Path | None = None):
        self.path = path or memory_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("""CREATE TABLE IF NOT EXISTS conversations (
                id TEXT PRIMARY KEY, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT, conversation_id TEXT NOT NULL,
                role TEXT NOT NULL CHECK(role IN ('user','assistant')),
                content BLOB NOT NULL, created_at TEXT NOT NULL,
                FOREIGN KEY(conversation_id) REFERENCES conversations(id) ON DELETE CASCADE)""")
            db.execute("CREATE INDEX IF NOT EXISTS messages_conversation ON messages(conversation_id, id)")
            db.execute("""CREATE TABLE IF NOT EXISTS reminders (
                id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL,
                due_utc TEXT NOT NULL, notified INTEGER NOT NULL DEFAULT 0)""")
            db.execute("CREATE INDEX IF NOT EXISTS reminders_due ON reminders(due_utc, notified)")
            db.execute("""CREATE TABLE IF NOT EXISTS youtube_channels (
                id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
                channel_id TEXT NOT NULL UNIQUE, last_video_id TEXT NOT NULL DEFAULT '',
                last_checked_utc TEXT NOT NULL DEFAULT '')""")
            db.execute("""CREATE TABLE IF NOT EXISTS preferences (
                key TEXT PRIMARY KEY, value TEXT NOT NULL)""")

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        return db

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat(timespec="seconds")

    def create_conversation(self) -> str:
        conversation_id = str(uuid.uuid4())
        now = self._now()
        with self._connect() as db:
            db.execute("INSERT INTO conversations(id, created_at, updated_at) VALUES(?,?,?)",
                       (conversation_id, now, now))
        return conversation_id

    def latest_conversation(self) -> str | None:
        with self._connect() as db:
            row = db.execute("SELECT id FROM conversations ORDER BY updated_at DESC LIMIT 1").fetchone()
        return str(row["id"]) if row else None

    def get_preference(self, key: str, default: str = "") -> str:
        with self._connect() as db:
            row = db.execute("SELECT value FROM preferences WHERE key=?", (key,)).fetchone()
        return str(row["value"]) if row else default

    def save_preference(self, key: str, value: str) -> None:
        with self._connect() as db:
            db.execute("INSERT INTO preferences(key, value) VALUES(?, ?) "
                       "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))

    def list_conversations(self, limit: int = 60) -> list[dict[str, str]]:
        with self._connect() as db:
            rows = db.execute("""SELECT c.id, c.updated_at,
                (SELECT content FROM messages m WHERE m.conversation_id=c.id AND m.role='user' ORDER BY m.id LIMIT 1) AS first_message
                FROM conversations c ORDER BY c.updated_at DESC LIMIT ?""", (limit,)).fetchall()
        conversations = []
        for row in rows:
            title = "New chat"
            if row["first_message"]:
                try:
                    title = unprotect_local_data(bytes(row["first_message"])).decode("utf-8").replace("\n", " ").strip()
                except (OSError, UnicodeError, TypeError):
                    title = "Saved conversation"
            if len(title) > 54:
                title = title[:51].rstrip() + "…"
            conversations.append({"id": str(row["id"]), "title": title,
                                  "updated_at": str(row["updated_at"])})
        return conversations

    def save_message(self, conversation_id: str, role: str, content: str) -> None:
        if role not in {"user", "assistant"}:
            return
        now = self._now()
        with self._connect() as db:
            db.execute("INSERT OR IGNORE INTO conversations(id, created_at, updated_at) VALUES(?,?,?)",
                       (conversation_id, now, now))
            db.execute("INSERT INTO messages(conversation_id, role, content, created_at) VALUES(?,?,?,?)",
                       (conversation_id, role, protect_local_data(content.encode("utf-8")), now))
            db.execute("UPDATE conversations SET updated_at=? WHERE id=?", (now, conversation_id))

    def load_messages(self, conversation_id: str, limit: int = 30) -> list[dict[str, str]]:
        with self._connect() as db:
            rows = db.execute("""SELECT role, content FROM (
                SELECT id, role, content FROM messages WHERE conversation_id=? ORDER BY id DESC LIMIT ?
            ) ORDER BY id""", (conversation_id, limit)).fetchall()
        messages = []
        for row in rows:
            try:
                content = unprotect_local_data(bytes(row["content"])).decode("utf-8")
            except (OSError, UnicodeError, TypeError):
                continue
            messages.append({"role": str(row["role"]), "content": content})
        return messages

    def recall(self, query: str, exclude_conversation: str, limit: int = 4) -> list[dict[str, str]]:
        stopwords = {"about", "after", "again", "also", "because", "been", "before", "being", "could",
                     "does", "doing", "from", "have", "here", "into", "just", "more", "most", "only",
                     "other", "please", "should", "some", "than", "that", "their", "them", "there",
                     "these", "they", "this", "those", "through", "under", "using", "want", "what",
                     "when", "where", "which", "with", "would", "your"}
        terms = {word for word in re.findall(r"[a-z0-9]{3,}", query.casefold()) if word not in stopwords}
        if not terms:
            return []
        with self._connect() as db:
            rows = db.execute("""SELECT role, content, created_at FROM messages
                WHERE conversation_id<>? ORDER BY id DESC LIMIT 3000""", (exclude_conversation,)).fetchall()
        matches = []
        for row in rows:
            try:
                content = unprotect_local_data(bytes(row["content"])).decode("utf-8")
            except (OSError, UnicodeError, TypeError):
                continue
            text_terms = set(re.findall(r"[a-z0-9]{3,}", content.casefold()))
            score = len(terms & text_terms)
            if score:
                matches.append((score, str(row["created_at"]), str(row["role"]), content[:1600]))
        matches.sort(key=lambda item: (item[0], item[1]), reverse=True)
        return [{"role": role, "created_at": created, "content": content}
                for _score, created, role, content in matches[:limit]]

    def clear(self) -> None:
        with self._connect() as db:
            db.execute("DELETE FROM messages")
            db.execute("DELETE FROM conversations")

    def counts(self) -> tuple[int, int]:
        with self._connect() as db:
            messages = int(db.execute("SELECT COUNT(*) FROM messages").fetchone()[0])
            conversations = int(db.execute("SELECT COUNT(*) FROM conversations").fetchone()[0])
        return conversations, messages

    def add_reminder(self, title: str, due_utc: datetime) -> int:
        normalized = due_utc.astimezone(timezone.utc).isoformat(timespec="seconds")
        with self._connect() as db:
            cursor = db.execute("INSERT INTO reminders(title, due_utc) VALUES(?,?)", (title.strip(), normalized))
            return int(cursor.lastrowid)

    def list_reminders(self) -> list[dict]:
        with self._connect() as db:
            rows = db.execute("SELECT id, title, due_utc FROM reminders WHERE notified=0 ORDER BY due_utc").fetchall()
        return [{"id": int(row["id"]), "title": str(row["title"]), "due_utc": str(row["due_utc"])} for row in rows]

    def due_reminders(self, now: datetime | None = None) -> list[dict]:
        now_text = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat(timespec="seconds")
        with self._connect() as db:
            rows = db.execute("SELECT id, title, due_utc FROM reminders WHERE notified=0 AND due_utc<=? ORDER BY due_utc", (now_text,)).fetchall()
        return [{"id": int(row["id"]), "title": str(row["title"]), "due_utc": str(row["due_utc"])} for row in rows]

    def mark_reminder_notified(self, reminder_id: int) -> None:
        with self._connect() as db:
            db.execute("UPDATE reminders SET notified=1 WHERE id=?", (reminder_id,))

    def delete_reminder(self, reminder_id: int) -> None:
        with self._connect() as db:
            db.execute("DELETE FROM reminders WHERE id=?", (reminder_id,))

    def add_youtube_channel(self, name: str, channel_id: str, latest_video_id: str = "") -> int:
        with self._connect() as db:
            cursor = db.execute("""INSERT INTO youtube_channels(name, channel_id, last_video_id)
                VALUES(?,?,?) ON CONFLICT(channel_id) DO UPDATE SET name=excluded.name""",
                (name.strip() or channel_id, channel_id, latest_video_id))
            row = db.execute("SELECT id FROM youtube_channels WHERE channel_id=?", (channel_id,)).fetchone()
            return int(row["id"])

    def list_youtube_channels(self) -> list[dict]:
        with self._connect() as db:
            rows = db.execute("SELECT id, name, channel_id, last_video_id FROM youtube_channels ORDER BY name COLLATE NOCASE").fetchall()
        return [{"id": int(row["id"]), "name": str(row["name"]), "channel_id": str(row["channel_id"]),
                 "last_video_id": str(row["last_video_id"])} for row in rows]

    def update_youtube_channel(self, channel_id: str, video_id: str, checked_utc: datetime | None = None) -> None:
        checked = (checked_utc or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat(timespec="seconds")
        with self._connect() as db:
            db.execute("UPDATE youtube_channels SET last_video_id=?, last_checked_utc=? WHERE channel_id=?",
                       (video_id, checked, channel_id))

    def delete_youtube_channel(self, row_id: int) -> None:
        with self._connect() as db:
            db.execute("DELETE FROM youtube_channels WHERE id=?", (row_id,))
