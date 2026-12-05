
"""SQLite storage with Supabase cloud synchronization."""

import sqlite3
from datetime import datetime
from pathlib import Path

from supabase_client import supabase


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


class Store:
    def __init__(self, db_path: str):
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(db_path)
        self.conn.row_factory = sqlite3.Row
        self._init()

    def _init(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                started_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id INTEGER NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (session_id) REFERENCES sessions(id)
            );
            CREATE TABLE IF NOT EXISTS memories (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                kind TEXT NOT NULL,
                content TEXT NOT NULL,
                embedding BLOB,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            """
        )
        self.conn.commit()

    # ---------- sessions and messages ----------

    def new_session(self) -> int:
        started_at = _now()

        cur = self.conn.execute(
            "INSERT INTO sessions (started_at) VALUES (?)",
            (started_at,),
        )
        self.conn.commit()

        session_id = cur.lastrowid

        try:
            supabase.table("chat_sessions").upsert(
                {
                    "local_id": session_id,
                    "started_at": started_at,
                },
                on_conflict="local_id",
            ).execute()
            print("Session synced to Supabase.")
        except Exception as e:
            print("Supabase session sync failed:", e)

        return session_id

    def add_message(self, session_id: int, role: str, content: str) -> None:
        created_at = _now()

        cur = self.conn.execute(
            "INSERT INTO messages (session_id, role, content, created_at) "
            "VALUES (?, ?, ?, ?)",
            (session_id, role, content, created_at),
        )
        self.conn.commit()

        message_id = cur.lastrowid

        try:
            remote_session = (
                supabase.table("chat_sessions")
                .select("id")
                .eq("local_id", session_id)
                .single()
                .execute()
            )

            supabase.table("chat_messages").upsert(
                {
                    "local_id": message_id,
                    "session_id": remote_session.data["id"],
                    "role": role,
                    "content": content,
                    "created_at": created_at,
                },
                on_conflict="local_id",
            ).execute()

            print("Message synced to Supabase.")
        except Exception as e:
            print("Supabase message sync failed:", e)

    def recent_messages(self, session_id: int, limit: int) -> list[dict]:
        rows = self.conn.execute(
            "SELECT role, content FROM messages WHERE session_id = ? "
            "ORDER BY id DESC LIMIT ?",
            (session_id, limit),
        ).fetchall()

        return [
            {"role": r["role"], "content": r["content"]}
            for r in reversed(rows)
        ]

    def list_sessions(self, limit: int = 10) -> list[dict]:
        rows = self.conn.execute(
            """
            SELECT s.id, s.started_at, COUNT(m.id) AS n
            FROM sessions s
            LEFT JOIN messages m ON m.session_id = s.id
            GROUP BY s.id
            ORDER BY s.id DESC LIMIT ?
            """,
            (limit,),
        ).fetchall()

        return [dict(r) for r in rows]

    def last_session_id(self) -> int | None:
        row = self.conn.execute(
            "SELECT id FROM sessions ORDER BY id DESC LIMIT 1"
        ).fetchone()

        return row["id"] if row else None

    def session_exists(self, session_id: int) -> bool:
        row = self.conn.execute(
            "SELECT 1 FROM sessions WHERE id = ?",
            (session_id,),
        ).fetchone()

        return row is not None

    def search_messages(self, text: str, limit: int = 10) -> list[dict]:
        """Keyword search over all past conversations."""
        rows = self.conn.execute(
            "SELECT session_id, role, content, created_at FROM messages "
            "WHERE content LIKE ? ORDER BY id DESC LIMIT ?",
            (f"%{text}%", limit),
        ).fetchall()

        return [dict(r) for r in rows]

    # ---------- memories ----------

    def add_memory(
        self,
        kind: str,
        content: str,
        embedding: bytes | None,
    ) -> int:
        now = _now()

        cur = self.conn.execute(
            "INSERT INTO memories "
            "(kind, content, embedding, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (kind, content, embedding, now, now),
        )
        self.conn.commit()

        memory_id = cur.lastrowid

        try:
            supabase.table("orion_memories").upsert(
                {
                    "local_id": memory_id,
                    "kind": kind,
                    "content": content,
                    "embedding": None,
                    "created_at": now,
                    "updated_at": now,
                },
                on_conflict="local_id",
            ).execute()

            print("Memory synced to Supabase.")
        except Exception as e:
            print("Supabase memory sync failed:", e)

        return memory_id

    def get_memory(self, mem_id: int) -> dict | None:
        row = self.conn.execute(
            "SELECT id, kind, content, created_at, updated_at "
            "FROM memories WHERE id = ?",
            (mem_id,),
        ).fetchone()

        return dict(row) if row else None

    def list_memories(self) -> list[dict]:
        rows = self.conn.execute(
            "SELECT id, kind, content, created_at, updated_at "
            "FROM memories ORDER BY id"
        ).fetchall()

        return [dict(r) for r in rows]

    def memory_rows(self) -> list[dict]:
        """All memories including embedding bytes."""
        rows = self.conn.execute(
            "SELECT id, kind, content, embedding FROM memories ORDER BY id"
        ).fetchall()

        return [dict(r) for r in rows]

    def update_memory(
        self,
        mem_id: int,
        content: str,
        embedding: bytes | None,
    ) -> None:
        updated_at = _now()

        self.conn.execute(
            "UPDATE memories SET content = ?, embedding = ?, updated_at = ? "
            "WHERE id = ?",
            (content, embedding, updated_at, mem_id),
        )
        self.conn.commit()

        try:
            supabase.table("orion_memories").update(
                {
                    "content": content,
                    "updated_at": updated_at,
                }
            ).eq("local_id", mem_id).execute()

            print("Updated memory synced to Supabase.")
        except Exception as e:
            print("Supabase memory update failed:", e)

    def delete_memory(self, mem_id: int) -> bool:
        cur = self.conn.execute(
            "DELETE FROM memories WHERE id = ?",
            (mem_id,),
        )
        self.conn.commit()

        deleted = cur.rowcount > 0

        if deleted:
            try:
                supabase.table("orion_memories").delete().eq(
                    "local_id", mem_id
                ).execute()

                print("Deleted memory synced to Supabase.")
            except Exception as e:
                print("Supabase memory deletion failed:", e)

        return deleted

    def close(self) -> None:
        self.conn.close()
