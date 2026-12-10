import copy
import logging
import os
import time

os.environ.pop("OPENAI_API_KEY", None) if not os.environ.get("RUN_LIVE") else None
os.environ.setdefault("LANGCHAIN_TRACING_V2", "false")

import httpx  # noqa: E402
import orjson  # noqa: E402
import pytest  # noqa: E402

from app import compiler  # noqa: E402
from app.main import app  # noqa: E402
from app.session import SESSIONS  # noqa: E402

logging.getLogger("httpx").setLevel(logging.WARNING)  # one line per request is noise in test output

CUSTOMER = {"id": "C-1", "segment": "SALARIED", "age_band": "26-35", "account_age_days": 1000,
            "last_active_days": 1, "avg_monthly_out": 30000, "home_geo": "Rajshahi"}
CUSTOMER2 = {**CUSTOMER, "id": "C-2"}


def ts(minute: int, hour: int = 22, day: int = 10) -> str:
    h = hour + minute // 60
    m = minute % 60
    return f"2026-12-{day:02d}T{h:02d}:{m:02d}:00+06:00"


def rule(rid, text, priority=10, enabled=True):
    return {"id": rid, "priority": priority, "enabled": enabled, "text": text}


def ruleset(*rules, default=("APPROVE", "NONE"), version="R-1"):
    return {"version": version, "default": {"decision": default[0], "reason": default[1]}, "rules": list(rules)}


def register(text: str, when, decision="APPROVE", reason="NONE", freeze=False, stop=False):
    """Put a known compilation in the cache so tests do not need an LLM."""
    compiler._CACHE[compiler.text_key(text)] = {
        "when": when, "then": {"decision": decision, "reason": reason, "freeze": freeze}, "stop": stop}
    return text


def start(sid="S-1", rules=None, accounts=None, cap=5, gap_ms=300, seq=1):
    accounts = accounts or [{"account_id": "A-1", "customer_id": "C-1", "balance": 100000},
                            {"account_id": "A-2", "customer_id": "C-2", "balance": 5000}]
    return {"session_id": sid, "seq": seq, "type": "SESSION_START", "ts": ts(0), "received_at": ts(0),
            "config": {"night_start": ts(0), "night_end": ts(0, hour=23), "hold_capacity_per_hour": cap,
                       "gap_timeout_ms": gap_ms, "accounts": accounts, "rules": rules or ruleset()}}


def ev(seq, etype, minute, sid="S-1", **fields):
    e = {"session_id": sid, "seq": seq, "type": etype, "ts": ts(minute), "received_at": ts(minute)}
    e.update(copy.deepcopy(fields))
    return e


def transfer(seq, minute, amount, sid="S-1", account="A-1", cp="X-9", first_seen=None, rail="NPSB",
             customer=CUSTOMER, **extra):
    return ev(seq, "TRANSFER", minute, sid, customer=customer, account_id=account, amount=amount, rail=rail,
              device_id="D-1", geo="Dhaka",
              counterparty={"account_id": cp, "bank": "B", "name": "N", "first_seen": first_seen}, **extra)


def cashout(seq, minute, amount, sid="S-1", account="A-1", agent="AG-1", customer=CUSTOMER, **extra):
    return ev(seq, "MFS_CASHOUT", minute, sid, customer=customer, account_id=account, amount=amount,
              agent_id=agent, geo="Dhaka", **extra)


def card(seq, minute, amount, sid="S-1", account="A-1", card_id="K-1", customer=CUSTOMER):
    return ev(seq, "CARD_TXN", minute, sid, customer=customer, account_id=account, amount=amount, card_id=card_id,
              merchant={"id": "M-1", "category": "GROCERY", "country": "BD"}, entry_mode="POS")


def login(seq, minute, success=False, sid="S-1", device="D-1", customer=CUSTOMER):
    return ev(seq, "LOGIN", minute, sid, customer=customer, device_id=device, geo="Dhaka", success=success)


HTTP_TIMINGS: list = []  # (test name, ms) of every /decide call, for the end-of-run summary


def pytest_addoption(parser):
    parser.addoption("--show-http", action="store_true",
                     help="print every /decide request of every test with its status, response body and time")


def _label(event) -> str:
    if isinstance(event, dict):
        return f"{event.get('type', '?')} seq={event.get('seq', '?')} session={event.get('session_id', '?')}"
    raw = event if isinstance(event, str) else event.decode("utf-8", "replace")
    return f"raw body {raw[:40]!r}"


class Client:
    def __init__(self, c: httpx.AsyncClient, show: bool = False, test_name: str = ""):
        self.c = c
        self.show = show
        self.test_name = test_name

    async def send(self, event):
        body = event if isinstance(event, (bytes, str)) else orjson.dumps(event)
        t0 = time.perf_counter()
        r = await self.c.post("/decide", content=body)
        ms = (time.perf_counter() - t0) * 1000
        HTTP_TIMINGS.append((self.test_name, ms))
        if self.show:
            print(f"  -> {_label(event)}\n  <- {r.status_code} in {ms:.2f} ms  {r.text}")
        return r.status_code, r.json()


@pytest.fixture
async def client(request):
    SESSIONS.clear()
    show = request.config.getoption("--show-http") or os.environ.get("SHOW_HTTP") == "1"
    if show:
        print(f"\n===== {request.node.nodeid} =====")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
        yield Client(c, show, request.node.name)
    SESSIONS.clear()


def pytest_terminal_summary(terminalreporter, exitstatus, config):
    if not HTTP_TIMINGS or not (config.getoption("--show-http") or os.environ.get("SHOW_HTTP") == "1"):
        return
    xs = sorted(ms for _, ms in HTTP_TIMINGS)
    p = lambda q: xs[min(len(xs) - 1, int(len(xs) * q))]  # noqa: E731
    tr = terminalreporter
    tr.section("/decide response times (in-process, no network)")
    tr.write_line(f"requests={len(xs)}  p50={p(0.5):.2f} ms  p95={p(0.95):.2f} ms  max={xs[-1]:.2f} ms")
    slow = sorted(HTTP_TIMINGS, key=lambda x: -x[1])[:5]
    tr.write_line("slowest: " + ", ".join(f"{name} {ms:.0f} ms" for name, ms in slow))
    tr.write_line("(times in ordering tests include deliberate waits for missing seqs / gap timeouts)")


class FakeStructured:
    def __init__(self, parent):
        self.parent = parent

    async def ainvoke(self, messages):
        self.parent.calls.append(messages)
        out = self.parent.responses.pop(0) if self.parent.responses else self.parent.default
        if isinstance(out, Exception):
            raise out
        return out


class FakeLLM:
    """Stands in for ChatOpenAI: with_structured_output(...).ainvoke(messages) -> canned dicts."""

    def __init__(self, responses=None, default=None):
        self.responses = list(responses or [])
        self.default = default
        self.calls = []

    def with_structured_output(self, schema, **kwargs):
        return FakeStructured(self)


@pytest.fixture
def fake_llm():
    holder = {}

    def install(responses=None, default=None):
        llm = FakeLLM(responses, default)
        compiler.set_llm(llm)
        holder["llm"] = llm
        return llm

    yield install
    compiler.set_llm(None)
