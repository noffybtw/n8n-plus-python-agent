"""FastAPI service: POST /qualify validates a lead, drops duplicates, qualifies, applies the rules.

Replies: 200 with a QualifyResponse (also for a duplicate: `duplicate: true`, nothing else asked),
422 for a lead that fails the schema, 500 when the provider fails on the first call (the
workflow's error output then writes a "needs review" row). The 500 body names the error class
only, never the lead or the provider text. An e-mail address inside the model's reason is masked
before the reply leaves the service (the reason lands in the sheet row and the draft).
"""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import JSONResponse

from .providers.base import Provider, ProviderError, append_row, mask_emails
from .qualify import Qualifier, always
from .schema import Lead, QualifyResponse
from .store import LeadStore, lead_hash


def create_app(
    provider: Provider,
    store: LeadStore | None = None,
    records: Path | None = None,
    may_repair: Callable[[Lead], bool] = always,
    clock: Callable[[], float] = time.monotonic,
) -> FastAPI:
    store = store or LeadStore()
    qualifier = Qualifier(provider, may_repair)
    app = FastAPI(title="lead-agent", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.store = store

    def record(row: dict) -> None:
        if records is not None:
            append_row(records, row)

    @app.get("/healthz")
    def healthz() -> dict:
        return {"status": "ok", "provider": provider.name}

    @app.post("/qualify", response_model=QualifyResponse)
    def qualify(lead: Lead):
        digest = lead_hash(lead.email, lead.message)
        if not store.claim(digest):
            record({"lead_hash": digest, "ref": lead.ref, "outcome": "duplicate"})
            return QualifyResponse(lead_hash=digest, duplicate=True)
        started = clock()
        try:
            out = qualifier.qualify(lead, item=lead.ref or digest[:12])
        except ProviderError as exc:
            store.fail(digest)
            record(
                {
                    "lead_hash": digest,
                    "ref": lead.ref,
                    "outcome": "error",
                    "error": type(exc).__name__,
                    "service_ms": round((clock() - started) * 1000),
                }
            )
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

    return app
