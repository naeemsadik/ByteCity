"""Replay a Night Watch practice night against a base URL and diff every graded field.

Usage: python scripts/replay_night.py [BASE_URL] [--file PATH] [--session-suffix X]
Waves: "seq" deliveries are sent one at a time; an "ooo" wave sends its block's seqs in the
listed order, concurrently, staggered by < 100 ms.
"""
from __future__ import annotations

import argparse
import asyncio
import glob
import json
import sys
import time
import uuid

import httpx

GRADED = ("decision", "reason_codes", "matched_rules", "actions", "balance_after")


def default_file() -> str:
    hits = sorted(glob.glob("Docs/Night_Watch_Night_0*.json") + glob.glob("docs/Night_Watch_Night_0*.json"))
    if not hits:
        sys.exit("Night 0 file not found; pass --file")
    return hits[0]


def diff(expected_status, expected_body, status, body) -> list:
    out = []
    if status != expected_status:
        out.append(f"status {status} != {expected_status}")
    if "error" in expected_body:
        if body.get("error") != expected_body["error"]:
            out.append(f"error {body.get('error')} != {expected_body['error']}")
        return out
    for k in GRADED:
        if k in expected_body and body.get(k) != expected_body[k]:
            out.append(f"{k}: {body.get(k)!r} != {expected_body[k]!r}")
    for name, val in (expected_body.get("facts") or {}).items():
        got = (body.get("facts") or {}).get(name, "<absent>")
        if got != val:
            out.append(f"facts[{name}]: {got!r} != {val!r}")
    return out


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("base_url", nargs="?", default="http://127.0.0.1:8000")
    ap.add_argument("--file", default=None)
    ap.add_argument("--same-session", action="store_true", help="keep the file's session_id (default: unique)")
    ap.add_argument("--show-body", action="store_true", help="print every response body")
    args = ap.parse_args()
    night = json.load(open(args.file or default_file(), encoding="utf-8"))
    sid_map = {}
    deliveries = night["deliveries"]
    for d in deliveries:
        sid = d["event"]["session_id"]
        if not args.same_session:
            sid_map.setdefault(sid, f"{sid}-{uuid.uuid4().hex[:8]}")
            d["event"]["session_id"] = sid_map[sid]

    failures = 0
    latencies = []
    async with httpx.AsyncClient(base_url=args.base_url, timeout=10) as client:
        async def send(d, delay=0.0):
            if delay:
                await asyncio.sleep(delay)
            t0 = time.perf_counter()
            r = await client.post("/decide", content=json.dumps(d["event"], ensure_ascii=False).encode())
            ms = (time.perf_counter() - t0) * 1000
            latencies.append(ms)
            try:
                body = r.json()
            except Exception:
                body = {"_raw": r.text}
            return d, r.status_code, body, ms

        i = 0
        while i < len(deliveries):
            d = deliveries[i]
            if d.get("wave") == "ooo":
                block = [x for x in deliveries[i:] if x.get("wave") == "ooo" and x.get("block") == d.get("block")]
                # Send in the wave's "order" (e.g. [4, 3]), staggered < 100 ms, all in flight together.
                waves = night.get("waves") or []
                order = waves[d["block"]].get("order") if isinstance(d.get("block"), int) and d["block"] < len(waves) else None
                if order:
                    by_seq = {x["event"]["seq"]: x for x in block}
                    block = [by_seq[s] for s in order if s in by_seq] + [x for x in block if x["event"]["seq"] not in order]
                print(f"  out-of-order wave: sending seqs {[x['event']['seq'] for x in block]}")
                results = await asyncio.gather(*(send(x, k * 0.05) for k, x in enumerate(block)))
                i += len(block)
            else:
                results = [await send(d)]
                i += 1
            for dd, status, body, ms in results:
                problems = diff(dd["status"], dd["body"], status, body)
                tag = "OK  " if not problems else "FAIL"
                print(f"{tag} seq={dd['event']['seq']:<3} {dd['event']['type']:<15} -> {status} "
                      f"{str(body.get('decision', body.get('error'))):<8} {ms:7.1f} ms")
                if args.show_body:
                    print("        " + json.dumps(body, ensure_ascii=False))
                for p in problems:
                    print("       ", p)
                failures += bool(problems)
    lat = sorted(latencies)
    print(f"\n{len(deliveries) - failures}/{len(deliveries)} deliveries match. "
          f"latency ms p50={lat[len(lat) // 2]:.1f} max={lat[-1]:.1f}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
