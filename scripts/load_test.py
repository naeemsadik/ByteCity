"""Concurrency / out-of-order / duplicate stress test against a running service.

Usage: python scripts/load_test.py [BASE_URL] [--sessions 8] [--compile]
Each session: SESSION_START (balance 10000), then a shuffled wave of 30 transfers of 1000 on the
same account sent concurrently (stagger < 100 ms) plus duplicates. Asserts exactly 10 approvals,
no negative balance, identical answers for duplicates. --compile adds a RULES_UPDATE whose text is
new for every run, so the real LLM path is measured (needs OPENAI_API_KEY on the server).
"""
from __future__ import annotations

import argparse
import asyncio
import random
import statistics
import sys
import time
import uuid

import httpx

CUST = {"id": "C-1", "segment": "SALARIED", "age_band": "26-35", "account_age_days": 900, "last_active_days": 1,
        "avg_monthly_out": 30000, "home_geo": "Rajshahi"}


def ts(sec: int) -> str:
    m, s = divmod(sec, 60)
    h, m = divmod(m, 60)
    return f"2026-12-10T{22 + h:02d}:{m:02d}:{s:02d}+06:00"


def transfer(sid, seq, amount):
    return {"session_id": sid, "seq": seq, "type": "TRANSFER", "ts": ts(seq * 5), "received_at": ts(seq * 5 + 1),
            "customer": CUST, "account_id": "A-1", "amount": amount, "rail": "NPSB", "device_id": "D-1",
            "geo": "Dhaka", "counterparty": {"account_id": "X-1", "bank": "B", "name": "N", "first_seen": None}}


async def run_session(client, lat, use_compile: bool, run_id: str):
    sid = f"LOAD-{uuid.uuid4().hex[:10]}"
    rules = {"version": "L", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": []}
    start = {"session_id": sid, "seq": 1, "type": "SESSION_START", "ts": ts(0), "received_at": ts(0),
             "config": {"night_start": ts(0), "night_end": ts(3600), "hold_capacity_per_hour": 5,
                        "gap_timeout_ms": 1500, "accounts": [{"account_id": "A-1", "customer_id": "C-1",
                                                              "balance": 10000}], "rules": rules}}

    async def post(e, delay=0.0, kind="plain"):
        if delay:
            await asyncio.sleep(delay)
        t0 = time.perf_counter()
        r = await client.post("/decide", json=e)
        lat[kind].append((time.perf_counter() - t0) * 1000)
        return e["seq"], r.status_code, r.json()

    s, status, body = await post(start, kind="compile" if use_compile else "plain")
    assert status == 200, body
    first = 2
    if use_compile:
        text = (f"If the amount is {random.randint(900000, 999999)} Taka or more, hold it for the analysts as mule "
                f"activity, and keep checking the rest. ({run_id})")
        upd = {"session_id": sid, "seq": 2, "type": "RULES_UPDATE", "ts": ts(5), "received_at": ts(5),
               "rules": {"version": "L2", "default": {"decision": "APPROVE", "reason": "NONE"},
                         "rules": [{"id": "R1", "priority": 1, "enabled": True, "text": text}]}}
        _, status, body = await post(upd, kind="compile")
        print(f"  {sid} RULES_UPDATE -> {status} {body}")
        first = 3
    events = [transfer(sid, seq, 1000) for seq in range(first, first + 30)]
    wave = events + random.sample(events, 5)  # 5 duplicates
    random.shuffle(wave)
    results = await asyncio.gather(*(post(e, random.random() * 0.09) for e in wave))
    by_seq = {}
    for seq, status, body in results:
        assert status == 200, (seq, status, body)
        if seq in by_seq:
            assert by_seq[seq] == body, f"duplicate seq {seq} answered differently"
        by_seq[seq] = body
    approved = sum(1 for b in by_seq.values() if b["decision"] == "APPROVE")
    min_bal = min(b["balance_after"] for b in by_seq.values())
    assert approved == 10, f"{sid}: {approved} approvals (expected 10)"
    assert min_bal >= 0, f"{sid}: negative balance {min_bal}"
    final = by_seq[first + 29]["balance_after"]
    assert final == 0, f"{sid}: final balance {final}"
    return sid


def pct(xs, p):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(len(xs) * p))] if xs else float("nan")


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("base_url", nargs="?", default="http://127.0.0.1:8000")
    ap.add_argument("--sessions", type=int, default=8)
    ap.add_argument("--compile", action="store_true")
    args = ap.parse_args()
    lat = {"plain": [], "compile": []}
    run_id = uuid.uuid4().hex[:6]
    limits = httpx.Limits(max_connections=400, max_keepalive_connections=100)
    async with httpx.AsyncClient(base_url=args.base_url, timeout=10, limits=limits) as client:
        t0 = time.perf_counter()
        sids = await asyncio.gather(*(run_session(client, lat, args.compile, run_id) for _ in range(args.sessions)))
        wall = time.perf_counter() - t0
    for kind, xs in lat.items():
        if xs:
            print(f"{kind:8s} n={len(xs):4d} p50={statistics.median(xs):7.1f} ms  p95={pct(xs, 0.95):7.1f} ms  "
                  f"max={max(xs):7.1f} ms")
    print(f"OK: {len(sids)} sessions, no overspend, duplicates identical, wall {wall:.2f}s")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
