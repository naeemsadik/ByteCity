import copy
import os

os.environ.pop("OPENAI_API_KEY", None) if not os.environ.get("RUN_LIVE") else None
os.environ.setdefault("LANGCHAIN_TRACING_V2", "false")

import httpx  # noqa: E402
import orjson  # noqa: E402
import pytest  # noqa: E402

from app import compiler  # noqa: E402
from app.main import app  # noqa: E402
from app.session import SESSIONS  # noqa: E402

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


class Client:
    def __init__(self, c: httpx.AsyncClient):
        self.c = c

    async def send(self, event):
        body = event if isinstance(event, (bytes, str)) else orjson.dumps(event)
        r = await self.c.post("/decide", content=body)
        return r.status_code, r.json()


@pytest.fixture
async def client():
    SESSIONS.clear()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
        yield Client(c)
    SESSIONS.clear()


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
