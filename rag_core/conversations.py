"""Explicit, bounded private history. This store neither generates nor captures prompts."""

import hmac
import logging
import os
import re
import secrets
import sqlite3
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager

from .errors import RagError
from .settings import Settings, identifier, private_path
from .store import token_hash

MAX_PER_WORKSPACE = 16
MAX_INSTALLATION = 256
MAX_TURNS = 32
MAX_TURN_BYTES = 2048
DAY_SECONDS = 86_400
HISTORY_FILENAME = "conversations-v1.sqlite3"

DDL = """
CREATE TABLE IF NOT EXISTS conversations (
 id TEXT NOT NULL, workspace TEXT NOT NULL, token_digest TEXT NOT NULL,
 created REAL NOT NULL, expires REAL NOT NULL,
 PRIMARY KEY(workspace,id));
CREATE INDEX IF NOT EXISTS conversation_expiry ON conversations(expires);
CREATE TABLE IF NOT EXISTS conversation_turns (
 workspace TEXT NOT NULL, conversation TEXT NOT NULL, position INTEGER NOT NULL,
 role TEXT NOT NULL CHECK (role IN ('user','assistant')), content TEXT NOT NULL,
 created REAL NOT NULL,
 PRIMARY KEY(workspace,conversation,position),
 FOREIGN KEY(workspace,conversation) REFERENCES conversations(workspace,id) ON DELETE CASCADE);
"""


class ConversationStore:
    """Workspace grants are checked by the API; the independent secret identifies a session."""

    def __init__(self, settings: Settings, *, clock: Callable[[], float] = time.time):
        self.path = settings.state_dir / HISTORY_FILENAME
        self.maximum_days = settings.conversation_retention_days
        self.clock = clock
        if self.path.is_symlink():
            raise RagError("unsafe_private_path")
        self.available = self.path.exists() or bool(self.maximum_days)
        if not self.available:
            return
        private_path(settings.state_dir, directory=True)
        if not self.path.exists():
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
            except FileExistsError:
                pass  # Another startup created it; validate it before opening.
            else:
                os.close(fd)
        private_path(self.path)
        for suffix in ("-journal", "-wal", "-shm"):
            if self.path.with_name(self.path.name + suffix).is_symlink():
                raise RagError("unsafe_private_path")
        with self.connect() as db:
            db.executescript(DDL)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA secure_delete=ON")
        try:
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def _enabled(self) -> None:
        if not self.maximum_days:
            raise RagError("conversation_history_disabled", 409)

    @staticmethod
    def _public(row: sqlite3.Row) -> dict:
        return {"id": row["id"], "created_at": row["created"], "expires_at": row["expires"]}

    def _session(
        self, db: sqlite3.Connection, wid: str, cid: str, secret: str, now: float
    ) -> sqlite3.Row:
        if not re.fullmatch(r"[0-9a-f]{64}", secret):
            raise RagError("conversation_not_found", 404)
        identifier(cid)
        row = db.execute(
            "SELECT id,token_digest,created,expires FROM conversations "
            "WHERE workspace=? AND id=? AND expires>?",
            (wid, cid, now),
        ).fetchone()
        if not row or not hmac.compare_digest(row["token_digest"], token_hash(secret)):
            raise RagError("conversation_not_found", 404)
        return row

    def create(self, wid: str, retention_days: int | None) -> dict:
        self._enabled()
        days = self.maximum_days if retention_days is None else retention_days
        if not 1 <= days <= self.maximum_days:
            raise RagError("invalid_conversation_retention", 422)
        now = self.clock()
        expires = now + days * DAY_SECONDS
        cid, secret = uuid.uuid4().hex, secrets.token_hex(32)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM conversations WHERE expires<=?", (now,))
            if (
                db.execute(
                    "SELECT count(*) FROM conversations WHERE workspace=?", (wid,)
                ).fetchone()[0]
                >= MAX_PER_WORKSPACE
                or db.execute("SELECT count(*) FROM conversations").fetchone()[0]
                >= MAX_INSTALLATION
            ):
                raise RagError("conversation_limit", 429)
            db.execute(
                "INSERT INTO conversations VALUES(?,?,?,?,?)",
                (cid, wid, token_hash(secret), now, expires),
            )
        return {"id": cid, "created_at": now, "expires_at": expires, "conversation_token": secret}

    def read(self, wid: str, cid: str, secret: str) -> dict:
        self._enabled()
        with self.connect() as db:
            db.execute("BEGIN")
            row = self._session(db, wid, cid, secret, self.clock())
            messages = [
                dict(item)
                for item in db.execute(
                    "SELECT position,role,content,created AS created_at FROM conversation_turns "
                    "WHERE workspace=? AND conversation=? ORDER BY position",
                    (wid, cid),
                )
            ]
        return {**self._public(row), "turns": messages}

    def append(self, wid: str, cid: str, secret: str, role: str, content: str) -> dict:
        self._enabled()
        try:
            size = len(content.encode("utf-8"))
        except UnicodeEncodeError:
            raise RagError("invalid_conversation_turn", 422) from None
        if role not in {"user", "assistant"} or not content.strip() or size > MAX_TURN_BYTES:
            raise RagError("invalid_conversation_turn", 422)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            now = self.clock()
            self._session(db, wid, cid, secret, now)
            count = db.execute(
                "SELECT count(*) FROM conversation_turns WHERE workspace=? AND conversation=?",
                (wid, cid),
            ).fetchone()[0]
            if count >= MAX_TURNS:
                raise RagError("conversation_turn_limit", 429)
            db.execute(
                "INSERT INTO conversation_turns VALUES(?,?,?,?,?,?)",
                (wid, cid, count + 1, role, content, now),
            )
        return {"position": count + 1, "role": role, "content": content, "created_at": now}

    def delete(self, wid: str, cid: str, secret: str, confirmation: str) -> None:
        self._enabled()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self._session(db, wid, cid, secret, self.clock())
            if confirmation != cid:
                raise RagError("confirmation_mismatch")
            db.execute("DELETE FROM conversations WHERE workspace=? AND id=?", (wid, cid))

    def delete_workspace(self, wid: str) -> None:
        if self.available:
            with self.connect() as db:
                db.execute("DELETE FROM conversations WHERE workspace=?", (wid,))

    def prune_expired(self) -> None:
        if self.available:
            with self.connect() as db:
                db.execute("DELETE FROM conversations WHERE expires<=?", (self.clock(),))

    def periodic_cleanup(self) -> None:
        try:
            self.prune_expired()
        except sqlite3.Error:
            # Reads still enforce expiry; a cleanup failure must not stop the ingestion worker.
            logging.getLogger(__name__).warning("Conversation expiry cleanup could not complete.")
