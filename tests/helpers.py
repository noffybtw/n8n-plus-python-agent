"""Shared test helpers (imported as tests.helpers)."""

from __future__ import annotations

import json
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CAPTURED = Path(__file__).parent / "fixtures" / "captured"
BAD = Path(__file__).parent / "bad_samples"
LEADS_FILE = ROOT / "data" / "leads.jsonl"


def load_captured(name: str) -> dict:
    return json.loads((CAPTURED / name).read_text())


def load_bad(name: str):
    return json.loads((BAD / name).read_text())


def gold_rows() -> list[dict]:
    return [json.loads(x) for x in LEADS_FILE.read_text().splitlines() if x.strip()]


def lead(ref: str) -> dict:
    return next(row["lead"] for row in gold_rows() if row["lead"]["ref"] == ref)


def client_for(app):
    from fastapi.testclient import TestClient

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # starlette warns about its httpx-based TestClient
        return TestClient(app)
