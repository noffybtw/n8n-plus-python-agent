"""FastAPI service: POST /qualify validates a lead, drops duplicates, qualifies, applies the rules.

Replies: 200 with a QualifyResponse (also for a duplicate: `duplicate: true`, nothing else asked),
422 for a lead that fails the schema, 500 when the provider fails on the first call (the
workflow's error output then writes a "needs review" row), 503 once the run is stopped. The 500
and 503 bodies name the error class only, never the lead or the provider text. An e-mail address
inside the model's reason is masked before the reply leaves the service (the reason lands in the
sheet row and the draft).

A stop of the run (StopRun: the CLI is down or answers with an error envelope, or the call cap is
reached) is latched: the stop marker file is written, that lead is answered 503, and every later
/qualify is answered 503 at once, before a claim or a counted start. The workflow answers the
webhook 503 without a row and the poster stops.

POST /release (the workflow could not write the lead's row): the stored answer stays and the next
post of the lead takes it (no new model call). POST /draft-failed (the row is written, the draft
is not): recorded; a re-post stays a duplicate, so no second row.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import JSONResponse

from .providers.base import Deadline, Provider, ProviderError, StopRun, append_row, mask_emails
from .qualify import DEADLINE_S, Qualifier, always
from .schema import Lead, LeadRef, QualifyResponse
from .store import LeadStore, lead_hash


def create_app(
    provider: Provider,
    store: LeadStore | None = None,
    records: Path | None = None,
    may_repair: Callable[[Lead], bool] = always,
    clock: Callable[[], float] = time.monotonic,
    stop_marker: Path | None = None,
    deadline_s: float = DEADLINE_S,
) -> FastAPI:
    store = store or LeadStore()
    qualifier = Qualifier(provider, may_repair)
    app = FastAPI(title="lead-agent", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.store = store
    latch: dict[str, str] = {}
    latch_lock = threading.Lock()

    def record(row: dict) -> None:
        if records is not None:
            append_row(records, row)

    def stopped() -> str | None:
        with latch_lock:
            if not latch and stop_marker is not None and Path(stop_marker).is_file():
                latch.update(json.loads(Path(stop_marker).read_text(encoding="utf-8")))
            return latch.get("reason")

    def stop(exc: StopRun, ref: str | None) -> None:
        with latch_lock:
            if latch:
                return
            latch.update({"reason": type(exc).__name__, "ref": ref or ""})
            latch["detail"] = mask_emails(str(exc))[:200]
            if stop_marker is not None:
                Path(stop_marker).parent.mkdir(parents=True, exist_ok=True)
                Path(stop_marker).write_text(json.dumps(latch, sort_keys=True) + "\n")

    def stop_reply(reason: str) -> JSONResponse:
        return JSONResponse(
            status_code=503, content={"detail": f"run stopped: {reason}", "stopped": True}
        )

    @app.get("/healthz")
    def healthz() -> dict:
        return {"status": "ok", "provider": provider.name, "stopped": stopped()}

    @app.post("/qualify", response_model=QualifyResponse)
    def qualify(lead: Lead):
        digest = lead_hash(lead.email, lead.message)
        reason = stopped()
        if reason is not None:
            record({"lead_hash": digest, "ref": lead.ref, "outcome": "stopped", "error": reason})
            return stop_reply(reason)
        if not store.claim(digest):
            stored = store.take_released(digest)
            if stored is not None:
                record({"lead_hash": digest, "ref": lead.ref, "outcome": "reused", "calls": 0})
                return QualifyResponse(**stored)
            record({"lead_hash": digest, "ref": lead.ref, "outcome": "duplicate"})
            return QualifyResponse(lead_hash=digest, duplicate=True)
        started = clock()
        try:
            out = qualifier.qualify(
                lead, item=lead.ref or digest[:12], deadline=Deadline(deadline_s, clock)
            )
        except ProviderError as exc:
            store.fail(digest)
            if isinstance(exc, StopRun):
                stop(exc, lead.ref)
            record(
                {
                    "lead_hash": digest,
                    "ref": lead.ref,
                    "outcome": "stopped" if isinstance(exc, StopRun) else "error",
                    "error": type(exc).__name__,
                    "service_ms": round((clock() - started) * 1000),
                }
            )
            if isinstance(exc, StopRun):
                return stop_reply(type(exc).__name__)
            return JSONResponse(
                status_code=500, content={"detail": f"qualification failed: {type(exc).__name__}"}
            )
        reply = QualifyResponse(
            lead_hash=digest,
            duplicate=False,
            score=out.answer.score,
            segment=out.answer.segment,
            reason=mask_emails(out.answer.reason),  # it reaches the sheet and the draft
            source=out.source,
            capped=out.capped,
            missing_fields=out.missing,
            repair_calls=out.repair_calls,
        )
        store.finish(digest, reply.model_dump(mode="json"))
        costs = [c.cost_usd for c in out.completions if c.cost_usd is not None]
        record(
            {
                "lead_hash": digest,
                "ref": lead.ref,
                "outcome": "qualified",
                "reply": reply.model_dump(mode="json"),
                "problems": out.problems,
                "calls": len(out.completions),
                "cost_usd": round(sum(costs), 6) if costs else None,
                "requested_model": provider.model,
                "reported_models": sorted({c.reported_model for c in out.completions}),
                "service_ms": round((clock() - started) * 1000),
                "envelopes": [c.envelope for c in out.completions],
            }
        )
        return reply

    @app.post("/release")
    def release(body: LeadRef) -> dict:
        released = store.release(body.lead_hash)
        record({"lead_hash": body.lead_hash, "outcome": "released", "released": released})
        return {"lead_hash": body.lead_hash, "released": released}

    @app.post("/draft-failed")
    def draft_failed(body: LeadRef) -> dict:
        record({"lead_hash": body.lead_hash, "outcome": "draft_failed"})
        return {"lead_hash": body.lead_hash, "recorded": True}

    return app
