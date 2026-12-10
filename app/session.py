"""Per-night state, the ordering buffer, gap timeouts and the idempotency store.

Each session owns one processing task that handles events strictly in seq order.
Requests only enqueue their event and await a future, so sessions never block each
other and the state of one night is never touched concurrently.
"""
from __future__ import annotations

import asyncio
import logging
import time

import orjson

from . import compiler
from .engine import empty_ruleset
from .pipeline import ACK_BODY, process_money, process_verdict
from .validation import MONEY

log = logging.getLogger("nightwatch.session")

RESP_PAYLOAD_MISMATCH = (409, orjson.dumps({"error": "PAYLOAD_MISMATCH"}))
RESP_STALE = (409, orjson.dumps({"error": "STALE_SEQ"}))
RESP_COMPILE_FAILED = (422, orjson.dumps({"error": "COMPILATION_FAILED"}))
RESP_TIMEOUT = (503, orjson.dumps({"error": "TIMEOUT"}))
RESP_INTERNAL = (500, orjson.dumps({"error": "INTERNAL"}))


class Pending:
    __slots__ = ("ev", "t", "hash", "fut", "arrived", "compile_task")

    def __init__(self, ev, t, h, fut, arrived, compile_task):
        self.ev = ev
        self.t = t
        self.hash = h
        self.fut = fut
        self.arrived = arrived
        self.compile_task = compile_task


class Session:
    def __init__(self, sid: str, start_ev: dict):
        cfg = start_ev["config"]
        self.id = sid
        self.config = cfg
        self.hold_capacity: int = cfg["hold_capacity_per_hour"]
        self.gap_s: float = cfg["gap_timeout_ms"] / 1000.0
        self.balances: dict[str, int] = {a["account_id"]: a["balance"] for a in cfg["accounts"]}
        self.frozen: set[str] = set()
        self.holds: dict = {}  # seq -> Hold (open holds only)
        self.hold_used: dict[str, int] = {}  # Dhaka hour bucket -> final HOLDs
        self.fraud_payees: set[str] = set()
        self.hist: dict[str, list] = {}  # type -> [(seq, t, event)] in seq order
        self.processed: dict[int, dict] = {}  # seq -> event
        self.responses: dict[int, tuple] = {}  # seq -> (status, body bytes, payload hash)
        self.ruleset = empty_ruleset(cfg.get("rules"))
        self.next_expected: int = start_ev["seq"]
        self.pending: dict[int, Pending] = {}
        self.given_up: set[int] = set()
        self._task: asyncio.Task | None = None
        self._wake = asyncio.Event()
        self.last_seen = time.monotonic()

    # ------------------------------------------------------------ public entry
    async def submit(self, ev: dict, t: int, h: bytes, deadline: float):
        self.last_seen = time.monotonic()
        seq = ev["seq"]
        stored = self.responses.get(seq)
        if stored is not None:
            if stored[2] != h:
                return RESP_PAYLOAD_MISMATCH
            return stored[0], stored[1]
        p = self.pending.get(seq)
        if p is not None:
            if p.hash != h:
                return RESP_PAYLOAD_MISMATCH
            return await self._wait(p.fut, deadline)
        if seq < self.next_expected:
            return RESP_STALE

        loop = asyncio.get_running_loop()
        task = None
        if ev["type"] == "SESSION_START":
            task = asyncio.ensure_future(compiler.compile_ruleset(ev["config"]["rules"]))
        elif ev["type"] == "RULES_UPDATE":
            task = asyncio.ensure_future(compiler.compile_ruleset(ev["rules"]))
        p = Pending(ev, t, h, loop.create_future(), loop.time(), task)
        self.pending[seq] = p
        self._kick()
        return await self._wait(p.fut, deadline)

    async def _wait(self, fut: asyncio.Future, deadline: float):
        remaining = deadline - asyncio.get_running_loop().time()
        if remaining <= 0:
            return RESP_TIMEOUT
        try:
            return await asyncio.wait_for(asyncio.shield(fut), remaining)
        except asyncio.TimeoutError:
            log.warning("session %s: request deadline reached while waiting", self.id)
            return RESP_TIMEOUT

    def _kick(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run())
        else:
            self._wake.set()

    # ------------------------------------------------------------ ordering loop
    async def _run(self) -> None:
        loop = asyncio.get_running_loop()
        while True:
            while self.next_expected in self.pending:
                p = self.pending[self.next_expected]
                try:
                    status, body = await self._process(p)
                except Exception:  # never stall a night
                    log.exception("session %s: processing seq %s failed", self.id, p.ev.get("seq"))
                    status, body = RESP_INTERNAL
                seq = self.next_expected
                self.responses[seq] = (status, body, p.hash)
                del self.pending[seq]
                self.next_expected = seq + 1
                if not p.fut.done():
                    p.fut.set_result((status, body))
            if not self.pending:
                break
            # The head seq is missing while later events wait. Every missing seq below a
            # buffered event became known-missing when the first such event arrived; give it
            # up gap_timeout after that moment (see ASSUMPTIONS.md).
            deadline = min(p.arrived for p in self.pending.values()) + self.gap_s
            delay = deadline - loop.time()
            if delay > 0:
                self._wake.clear()
                try:
                    await asyncio.wait_for(self._wake.wait(), delay)
                except asyncio.TimeoutError:
                    pass
                continue
            self.given_up.add(self.next_expected)
            self.next_expected += 1
        self._task = None

    async def _process(self, p: Pending):
        ev = p.ev
        etype = ev["type"]
        status, body = 200, ACK_BODY
        if etype in MONEY:
            body = orjson.dumps(process_money(self, ev, p.t))
        elif etype == "SESSION_START" or etype == "RULES_UPDATE":
            rs_json = ev["config"]["rules"] if etype == "SESSION_START" else ev["rules"]
            try:
                rs = await p.compile_task
            except Exception as exc:
                log.warning("session %s seq %s: compile failed: %r", self.id, ev["seq"], exc)
                rs = None
            if rs is None:
                status, body = RESP_COMPILE_FAILED
                if etype == "SESSION_START":
                    self.ruleset = empty_ruleset(rs_json)
            else:
                self.ruleset = rs
        elif etype == "ANALYST_VERDICT":
            process_verdict(self, ev)
        self._remember(ev, p.t)
        return status, body

    def _remember(self, ev: dict, t: int) -> None:
        seq = ev["seq"]
        self.processed[seq] = ev
        self.hist.setdefault(ev["type"], []).append((seq, t, ev))


SESSIONS: dict[str, Session] = {}


async def reaper(max_idle_s: float = 6 * 3600, every_s: float = 600) -> None:
    """Drop nights idle for a long time to bound memory over the 48-hour evaluation."""
    while True:
        await asyncio.sleep(every_s)
        now = time.monotonic()
        for sid in [s for s, v in SESSIONS.items() if now - v.last_seen > max_idle_s and not v.pending]:
            SESSIONS.pop(sid, None)
