"""lead_hash and the SQLite store that makes a re-posted lead a duplicate.

A lead is claimed before the model is asked (INSERT OR IGNORE on the primary key), so two posts
of the same lead at the same time give one qualification and one duplicate. A claim whose
qualification failed (provider error, answered 500 or 503) can be claimed again by the next post.
A done lead whose sheet row could not be written is released by the workflow: its stored answer
stays, and the next post of it takes that answer (no new model call) to write the row.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import unicodedata
from pathlib import Path


def drop_format_chars(text: str) -> str:
    """Without Unicode category Cf (zero-width space, soft hyphen, BOM): invisible in a form."""
    return "".join(ch for ch in text if unicodedata.category(ch) != "Cf")


def normalise_email(email: str) -> str:
    return drop_format_chars(email).strip().casefold()


def normalise_message(message: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", drop_format_chars(message)).casefold().split())


def lead_hash(email: str, message: str) -> str:
    """sha256 over the normalised e-mail and message (case, Unicode form, invisible format
    characters and spacing ignored)."""
    blob = normalise_email(email) + "\n" + normalise_message(message)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


SCHEMA = """
CREATE TABLE IF NOT EXISTS leads (
  lead_hash TEXT PRIMARY KEY,
  status TEXT NOT NULL CHECK (status IN ('pending', 'done', 'failed', 'released')),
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

    def release(self, digest: str) -> bool:
        """A done lead whose row was not written: the next post reuses its stored answer."""
        with self._lock:
            cur = self._db.execute(
                "UPDATE leads SET status = 'released' WHERE lead_hash = ? AND status = 'done'",
                (digest,),
            )
            return cur.rowcount == 1

    def take_released(self, digest: str) -> dict | None:
        """The stored answer of a released lead, which is done again from now on (one taker)."""
        with self._lock:
            row = self._db.execute(
                "SELECT result FROM leads WHERE lead_hash = ? AND status = 'released'", (digest,)
            ).fetchone()
            if row is None:
                return None
            self._db.execute("UPDATE leads SET status = 'done' WHERE lead_hash = ?", (digest,))
            return json.loads(row[0])

    def fail_pending(self) -> int:
        """At service start: a claim left pending by a stopped process can be claimed again."""
        with self._lock:
            cur = self._db.execute("UPDATE leads SET status = 'failed' WHERE status = 'pending'")
            return cur.rowcount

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
