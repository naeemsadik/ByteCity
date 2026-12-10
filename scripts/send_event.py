"""Send event(s) to /decide and print status, response time and body. Works the same in any shell.

Usage:
  python scripts/send_event.py examples/demo_night.json --fresh    # a JSON array of events, sent in order
  python scripts/send_event.py examples/full_night.json --fresh
  python scripts/send_event.py my_event.json                       # one event (a JSON object)
  python scripts/send_event.py a.json b.json --url http://127.0.0.1:8000
--fresh gives the night(s) new session ids, so a file can be re-run against the same server
(without it, re-sending returns the stored first answers: duplicates are idempotent).
Files may be UTF-8 (with or without BOM) or UTF-16, as PowerShell writes them.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import uuid

import httpx


def load(path: str):
    if not os.path.isfile(path):
        hint = ", ".join(sorted(f"examples/{f}" for f in os.listdir("examples"))) if os.path.isdir("examples") else ""
        sys.exit(f"File not found: {path}" + (f"\nReady-made files: {hint}" if hint else ""))
    raw = open(path, "rb").read()
    for enc in ("utf-8-sig", "utf-16"):
        try:
            return json.loads(raw.decode(enc))
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
    sys.exit(f"{path}: not valid JSON")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="+")
    ap.add_argument("--url", default="http://127.0.0.1:8000")
    ap.add_argument("--fresh", action="store_true", help="append a random suffix to every session_id")
    args = ap.parse_args()
    events = []
    for f in args.files:
        data = load(f)
        events += data if isinstance(data, list) else [data]
    if args.fresh:
        suffix = "-" + uuid.uuid4().hex[:6]
        for ev in events:
            if isinstance(ev, dict) and isinstance(ev.get("session_id"), str):
                ev["session_id"] += suffix
    with httpx.Client(base_url=args.url, timeout=10) as c:
        for ev in events:
            t0 = time.perf_counter()
            r = c.post("/decide", content=json.dumps(ev, ensure_ascii=False).encode("utf-8"),
                       headers={"Content-Type": "application/json"})
            ms = (time.perf_counter() - t0) * 1000
            label = f"{ev.get('type', '?')} seq={ev.get('seq', '?')} session={ev.get('session_id', '?')}" \
                if isinstance(ev, dict) else "?"
            print(f"-> {label}\n<- {r.status_code} in {ms:.1f} ms  {r.text}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
