"""Post leads to the n8n webhook one by one and store what came back (stdlib only).

The poster waits up to 330 s per post: longer than the 300 s timeout of the workflow's "Qualify
lead" node, so a slow service ends as a "needs review" row in n8n, not as a poster timeout. A post
that times out or cannot connect anyway is stored with status 0, and the batch goes on.
The elapsed time is measured here, from just before the request is sent to the end of the
response body: webhook in to response out, as the caller sees it. Rows go through the same scrub
as every other record, so e-mail addresses in the echoed sheet row are masked on disk.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable
from pathlib import Path

from .providers.base import append_row

# no proxy from the environment: the webhook is on 127.0.0.1
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def read_leads(path: Path) -> list[dict]:
    rows = [json.loads(x) for x in Path(path).read_text(encoding="utf-8").splitlines() if x.strip()]
    return [row["lead"] for row in rows]


def post_one(url: str, lead: dict, timeout: float, clock: Callable[[], float]) -> dict:
    body = json.dumps(lead).encode("utf-8")
    req = urllib.request.Request(
        url, data=body, method="POST", headers={"Content-Type": "application/json"}
    )
    started = clock()
    try:
        with OPENER.open(req, timeout=timeout) as resp:
            status, raw = resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        status, raw = exc.code, exc.read()
    except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
        elapsed_ms = round((clock() - started) * 1000)
        return {"status": 0, "elapsed_ms": elapsed_ms, "response": {"error": type(exc).__name__}}
    elapsed_ms = round((clock() - started) * 1000)
    try:
        payload = json.loads(raw.decode("utf-8")) if raw else None
    except (UnicodeDecodeError, json.JSONDecodeError):
        payload = {"unreadable_body_bytes": len(raw)}
    return {"status": status, "elapsed_ms": elapsed_ms, "response": payload}


def post_all(
    url: str,
    leads: Iterable[dict],
    out: Path,
    repeat_refs: Iterable[str] = (),
    timeout: float = 330.0,
    clock: Callable[[], float] = time.monotonic,
) -> int:
    """Each lead once, in file order, then the leads named in repeat_refs once more."""
    leads = list(leads)
    by_ref = {lead.get("ref"): lead for lead in leads}
    plan = [(lead, 1) for lead in leads] + [(by_ref[r], 2) for r in repeat_refs]
    for lead, attempt in plan:
        row = post_one(url, lead, timeout, clock)
        append_row(out, {"ref": lead.get("ref"), "post": attempt, **row})
    return len(plan)
