"""lead_hash and the SQLite store that makes a re-posted lead a duplicate.

A lead is claimed before the model is asked (INSERT OR IGNORE on the primary key), so two posts
of the same lead at the same time give one qualification and one duplicate. A claim whose
qualification failed (provider error, answered 500) can be claimed again by the next post.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import unicodedata
from pathlib import Path


def normalise_email(email: str) -> str:
    return email.strip().casefold()


def normalise_message(message: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", message).casefold().split())


def lead_hash(email: str, message: str) -> str:
    """sha256 over the normalised e-mail and message (case, Unicode form and spacing ignored)."""
    blob = normalise_email(email) + "\n" + normalise_message(message)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


SCHEMA = """
CREATE TABLE IF NOT EXISTS leads (
  lead_hash TEXT PRIMARY KEY,
  status TEXT NOT NULL CHECK (status IN ('pending', 'done', 'failed')),
  result TEXT
)
"""


class LeadStore:
    def __init__(self, path: Path | str = ":memory:"):
        self.path = str(path)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._db.execute(SCHEMA)

    def claim(self, digest: str) -> bool:
        """True when this call owns the lead now; False when it was seen (pending or done)."""
        with self._lock:
            cur = self._db.execute(
                "INSERT OR IGNORE INTO leads (lead_hash, status) VALUES (?, 'pending')", (digest,)
            )
            if cur.rowcount == 1:
                return True
            cur = self._db.execute(
                "UPDATE leads SET status = 'pending' WHERE lead_hash = ? AND status = 'failed'",
                (digest,),
            )
            return cur.rowcount == 1

    def finish(self, digest: str, result: dict) -> None:
        with self._lock:
            self._db.execute(
                "UPDATE leads SET status = 'done', result = ? WHERE lead_hash = ?",
                (json.dumps(result, sort_keys=True), digest),
            )

    def fail(self, digest: str) -> None:
        with self._lock:
            self._db.execute("UPDATE leads SET status = 'failed' WHERE lead_hash = ?", (digest,))

    def status(self, digest: str) -> str | None:
        with self._lock:
            row = self._db.execute(
                "SELECT status FROM leads WHERE lead_hash = ?", (digest,)
            ).fetchone()
        return row[0] if row else None

    def count(self, status: str = "done") -> int:
        with self._lock:
            return self._db.execute(
                "SELECT COUNT(*) FROM leads WHERE status = ?", (status,)
            ).fetchone()[0]
