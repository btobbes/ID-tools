"""SQLite persistence and on-disk image storage for verification sessions."""

from __future__ import annotations

import hashlib
import json
import secrets
import shutil
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

IMAGE_KINDS = ("front", "back", "selfie", "selfie_turn")
DERIVED_IMAGES = ("front_face", "selfie_face")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    token_hash TEXT NOT NULL UNIQUE,
    reference_id TEXT,
    metadata TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL,
    decision TEXT,
    decision_source TEXT,
    redirect_url TEXT,
    webhook_url TEXT,
    liveness_challenge TEXT NOT NULL,
    consent TEXT,
    steps TEXT NOT NULL DEFAULT '{}',
    result TEXT,
    name TEXT,
    state TEXT,
    doc_number TEXT,
    doc_key TEXT,
    fail_count INTEGER NOT NULL DEFAULT 0,
    warn_count INTEGER NOT NULL DEFAULT 0,
    face_similarity REAL,
    created_at TEXT NOT NULL,
    submitted_at TEXT,
    completed_at TEXT,
    expires_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS sessions_created ON sessions (created_at DESC);
CREATE INDEX IF NOT EXISTS sessions_doc_key ON sessions (doc_key);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    type TEXT NOT NULL,
    at TEXT NOT NULL,
    data TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS events_session ON events (session_id, id);
CREATE TABLE IF NOT EXISTS reviews (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    decision TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    reviewer TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS admin_logins (
    token_hash TEXT PRIMARY KEY,
    expires_at TEXT NOT NULL
);
"""


def now() -> datetime:
    return datetime.now(timezone.utc)


def iso(moment: datetime | None = None) -> str:
    return (moment or now()).strftime("%Y-%m-%dT%H:%M:%SZ")


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def empty_steps() -> dict[str, dict[str, Any]]:
    return {
        kind: {"captured": False, "attempts": 0, "issues": [], "source": None}
        for kind in IMAGE_KINDS
    }


class Store:
    """One SQLite file plus a directory of images per session.

    A single connection guarded by a lock is plenty for an MVP: writes are
    short and the heavy work (OCR, face models) happens outside the lock.
    """

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir
        self.images_dir = data_dir / "sessions"
        self.images_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(
            data_dir / "idv.sqlite3", check_same_thread=False, isolation_level=None
        )
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.executescript(_SCHEMA)

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                yield self._db
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            self._db.execute("COMMIT")

    # -- sessions ---------------------------------------------------------

    def create_session(
        self,
        *,
        reference_id: str | None,
        metadata: dict[str, Any],
        redirect_url: str | None,
        webhook_url: str | None,
        ttl_hours: int,
    ) -> tuple[dict[str, Any], str]:
        session_id = "vs_" + secrets.token_hex(12)
        token = "vct_" + secrets.token_urlsafe(32)
        created = now()
        with self._tx() as db:
            db.execute(
                "INSERT INTO sessions (id, token_hash, reference_id, metadata, status,"
                " redirect_url, webhook_url, liveness_challenge, steps, created_at,"
                " expires_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    session_id,
                    hash_token(token),
                    reference_id,
                    json.dumps(metadata),
                    "created",
                    redirect_url,
                    webhook_url,
                    secrets.choice(("left", "right")),
                    json.dumps(empty_steps()),
                    iso(created),
                    iso(created + timedelta(hours=ttl_hours)),
                ),
            )
        self.add_event(session_id, "session.created", {"reference_id": reference_id})
        return self.get_session(session_id), token  # type: ignore[return-value]

    def get_session(self, session_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._db.execute(
                "SELECT * FROM sessions WHERE id = ?", (session_id,)
            ).fetchone()
        return _session_row(row)

    def get_session_by_token(self, token: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._db.execute(
                "SELECT * FROM sessions WHERE token_hash = ?", (hash_token(token),)
            ).fetchone()
        return _session_row(row)

    def update_session(self, session_id: str, **fields: Any) -> None:
        if not fields:
            return
        encoded = {
            key: json.dumps(value)
            if key in {"metadata", "consent", "steps", "result"} and value is not None
            else value
            for key, value in fields.items()
        }
        assignments = ", ".join(f"{key} = ?" for key in encoded)
        with self._tx() as db:
            db.execute(
                f"UPDATE sessions SET {assignments} WHERE id = ?",
                (*encoded.values(), session_id),
            )

    def update_step(self, session_id: str, kind: str, step: dict[str, Any]) -> None:
        """Replace one capture step without disturbing the others.

        Uploads for different steps can arrive at the same time, so the
        read-modify-write happens inside one transaction.
        """
        with self._tx() as db:
            row = db.execute("SELECT steps, status FROM sessions WHERE id = ?",
                             (session_id,)).fetchone()
            if row is None:
                return
            steps = json.loads(row["steps"])
            steps[kind] = step
            status = "in_progress" if row["status"] == "created" else row["status"]
            db.execute("UPDATE sessions SET steps = ?, status = ? WHERE id = ?",
                       (json.dumps(steps), status, session_id))

    def complete_processing(self, session_id: str, **fields: Any) -> bool:
        """Store a pipeline result, unless the session was redacted meanwhile."""
        encoded = {key: json.dumps(value) if key == "result" else value
                   for key, value in fields.items()}
        assignments = ", ".join(f"{key} = ?" for key in encoded)
        with self._tx() as db:
            cursor = db.execute(
                f"UPDATE sessions SET {assignments} WHERE id = ? AND status != 'redacted'",
                (*encoded.values(), session_id))
            return cursor.rowcount == 1

    def claim_for_processing(self, session_id: str) -> bool:
        """Move a session to ``processing`` exactly once."""
        with self._tx() as db:
            cursor = db.execute(
                "UPDATE sessions SET status = 'processing', submitted_at = ?"
                " WHERE id = ? AND status IN ('created', 'in_progress')",
                (iso(), session_id),
            )
            return cursor.rowcount == 1

    def list_sessions(
        self,
        *,
        status: str | None = None,
        decision: str | None = None,
        query: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        where: list[str] = []
        args: list[Any] = []
        if status:
            where.append("status = ?")
            args.append(status)
        if decision:
            where.append("decision = ?")
            args.append(decision)
        if query:
            like = f"%{query.strip()}%"
            where.append(
                "(id LIKE ? OR reference_id LIKE ? OR name LIKE ? OR doc_number LIKE ?)"
            )
            args.extend([like] * 4)
        clause = (" WHERE " + " AND ".join(where)) if where else ""
        with self._lock:
            total = self._db.execute(
                f"SELECT COUNT(*) FROM sessions{clause}", args
            ).fetchone()[0]
            rows = self._db.execute(
                f"SELECT * FROM sessions{clause} ORDER BY created_at DESC, rowid DESC"
                " LIMIT ? OFFSET ?",
                (*args, max(1, min(limit, 200)), max(0, offset)),
            ).fetchall()
        return [_session_row(row) for row in rows], total  # type: ignore[misc]

    def counts(self) -> dict[str, int]:
        with self._lock:
            rows = self._db.execute(
                "SELECT status, decision, COUNT(*) AS n FROM sessions GROUP BY 1, 2"
            ).fetchall()
        counts = {"needs_review": 0, "approved": 0, "declined": 0, "in_progress": 0, "all": 0}
        for row in rows:
            counts["all"] += row["n"]
            if row["decision"] in counts:
                counts[row["decision"]] += row["n"]
            elif row["status"] in {"created", "in_progress", "processing"}:
                counts["in_progress"] += row["n"]
        return counts

    def sessions_with_document(self, doc_key: str, exclude: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._db.execute(
                "SELECT id, reference_id, created_at, decision FROM sessions"
                " WHERE doc_key = ? AND id != ? ORDER BY created_at DESC LIMIT 20",
                (doc_key, exclude),
            ).fetchall()
        return [dict(row) for row in rows]

    def expired_for_retention(self, cutoff: datetime) -> list[str]:
        with self._lock:
            rows = self._db.execute(
                "SELECT id FROM sessions WHERE status != 'redacted' AND created_at < ?",
                (iso(cutoff),),
            ).fetchall()
        return [row["id"] for row in rows]

    # -- events and reviews -----------------------------------------------

    def add_event(self, session_id: str, type_: str, data: dict[str, Any] | None = None) -> None:
        with self._tx() as db:
            db.execute(
                "INSERT INTO events (session_id, type, at, data) VALUES (?,?,?,?)",
                (session_id, type_, iso(), json.dumps(data or {})),
            )

    def events(self, session_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._db.execute(
                "SELECT type, at, data FROM events WHERE session_id = ? ORDER BY id",
                (session_id,),
            ).fetchall()
        return [
            {"type": row["type"], "at": row["at"], "data": json.loads(row["data"])}
            for row in rows
        ]

    def add_review(self, session_id: str, decision: str, note: str, reviewer: str) -> None:
        with self._tx() as db:
            db.execute(
                "INSERT INTO reviews (session_id, decision, note, reviewer, created_at)"
                " VALUES (?,?,?,?,?)",
                (session_id, decision, note, reviewer, iso()),
            )

    def reviews(self, session_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._db.execute(
                "SELECT decision, note, reviewer, created_at FROM reviews"
                " WHERE session_id = ? ORDER BY id",
                (session_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    # -- admin logins -----------------------------------------------------

    def create_admin_login(self, hours: int = 12) -> str:
        token = secrets.token_urlsafe(32)
        with self._tx() as db:
            db.execute("DELETE FROM admin_logins WHERE expires_at < ?", (iso(),))
            db.execute(
                "INSERT INTO admin_logins (token_hash, expires_at) VALUES (?,?)",
                (hash_token(token), iso(now() + timedelta(hours=hours))),
            )
        return token

    def admin_login_valid(self, token: str) -> bool:
        with self._lock:
            row = self._db.execute(
                "SELECT expires_at FROM admin_logins WHERE token_hash = ?",
                (hash_token(token),),
            ).fetchone()
        return row is not None and row["expires_at"] > iso()

    def delete_admin_login(self, token: str) -> None:
        with self._tx() as db:
            db.execute("DELETE FROM admin_logins WHERE token_hash = ?", (hash_token(token),))

    # -- images -----------------------------------------------------------

    def session_dir(self, session_id: str) -> Path:
        if not session_id.startswith("vs_") or not session_id[3:].isalnum():
            raise ValueError("bad session id")
        return self.images_dir / session_id

    def image_path(self, session_id: str, name: str) -> Path | None:
        if name not in IMAGE_KINDS + DERIVED_IMAGES:
            return None
        folder = self.session_dir(session_id)
        for suffix in (".jpg", ".png"):
            candidate = folder / f"{name}{suffix}"
            if candidate.is_file():
                return candidate
        return None

    def save_image(self, session_id: str, name: str, data: bytes, suffix: str) -> Path:
        folder = self.session_dir(session_id)
        folder.mkdir(parents=True, exist_ok=True)
        for old in (".jpg", ".png"):
            (folder / f"{name}{old}").unlink(missing_ok=True)
        path = folder / f"{name}{suffix}"
        path.write_bytes(data)
        return path

    def delete_images(self, session_id: str) -> None:
        shutil.rmtree(self.session_dir(session_id), ignore_errors=True)

    def close(self) -> None:
        with self._lock:
            self._db.close()


def _session_row(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    session = dict(row)
    for key in ("metadata", "consent", "steps", "result"):
        session[key] = json.loads(session[key]) if session[key] else None
    return session
