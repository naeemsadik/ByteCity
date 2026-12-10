"""Night Watch HTTP service: GET /health and POST /decide."""
from __future__ import annotations

import asyncio
import contextlib
import logging
import os

os.environ.setdefault("LANGCHAIN_TRACING_V2", "false")

import orjson  # noqa: E402
from fastapi import FastAPI, Request  # noqa: E402
from fastapi.responses import Response  # noqa: E402

from . import compiler  # noqa: E402
from .openapi_docs import DECIDE_OPENAPI  # noqa: E402
from .session import SESSIONS, Session, reaper  # noqa: E402
from .timeutil import parse_ts  # noqa: E402
from .validation import MONEY, payload_hash, validate  # noqa: E402

logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("nightwatch")

REQUEST_DEADLINE_S = float(os.environ.get("REQUEST_DEADLINE_S", "7.0"))
HEALTH_BODY = b'{"status":"ok"}'
JSON = "application/json"


def _err(status: int, code: str) -> tuple[int, bytes]:
    return status, orjson.dumps({"error": code})


async def handle(raw: bytes) -> tuple[int, bytes]:
    """Validate, route to the night, and wait for the event's response (bounded by a deadline)."""
    deadline = asyncio.get_running_loop().time() + REQUEST_DEADLINE_S
    ev, error = validate(raw)
    if error is not None:
        return _err(*error)
    sid = ev["session_id"]
    sess = SESSIONS.get(sid)
    etype = ev["type"]
    if sess is None:
        if etype != "SESSION_START":
            return _err(400, "UNKNOWN_SESSION")
        sess = Session(sid, ev)
        SESSIONS[sid] = sess
    if etype in MONEY:
        if ev["account_id"] not in sess.balances:
            return _err(400, "UNKNOWN_ACCOUNT")
        if etype == "TRANSFER" and ev["rail"] == "INTERNAL" and ev["counterparty"]["account_id"] not in sess.balances:
            return _err(400, "UNKNOWN_ACCOUNT")
    return await sess.submit(ev, parse_ts(ev["ts"]), payload_hash(ev), deadline)


@contextlib.asynccontextmanager
async def lifespan(_app: FastAPI):
    task = asyncio.create_task(reaper())
    llm_on = compiler.get_llm() is not None  # build the shared client once; /health never depends on it
    warm = asyncio.create_task(compiler.warm_up())  # background: never delays startup or /health
    log.info("Night Watch ready (model=%s, llm=%s)", compiler.MODEL, "on" if llm_on else "OFF")
    yield
    task.cancel()
    warm.cancel()


_DOCS = os.environ.get("ENABLE_DOCS", "1") == "1"
app = FastAPI(
    title="Night Watch", version="1.0",
    description="Byte City Mission 01 real-time fraud rule engine. The grader uses only /health and /decide.",
    lifespan=lifespan, redoc_url=None,
    swagger_ui_parameters={"displayRequestDuration": True, "tryItOutEnabled": True},
    docs_url="/docs" if _DOCS else None, openapi_url="/openapi.json" if _DOCS else None,
)


@app.get("/health", summary="Readiness check")
async def health() -> Response:
    return Response(content=HEALTH_BODY, media_type=JSON)


@app.post("/decide", summary="Decide one event", openapi_extra=DECIDE_OPENAPI)
async def decide(request: Request) -> Response:
    raw = await request.body()
    try:
        status, body = await handle(raw)
    except Exception:  # never return a non-JSON body
        log.exception("unhandled error in /decide")
        status, body = 500, b'{"error":"INTERNAL"}'
    return Response(content=body, status_code=status, media_type=JSON)


@app.get("/stats", summary="Compile path counters (cache / llm / regex / failed)")
async def stats() -> Response:
    return Response(content=orjson.dumps({"sessions": len(SESSIONS), "compile": compiler.STATS}), media_type=JSON)
