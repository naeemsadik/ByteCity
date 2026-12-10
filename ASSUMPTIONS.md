# Assumptions and readings of ambiguous points

The official documents (Problem Statement, Rule Language, Night 0, rulebook) are the source of truth.
Where they are silent, the choice below is isolated in one place in the code.

## 1. Combining several matched rules (main unverified assumption)
The documents define `stop` and the `default`, but not how several matched non-stop rules combine.
`engine.combine()`:
- final decision = most severe matched decision (DECLINE > HOLD > APPROVE);
- `reason_codes` = reasons of the matched rules whose decision equals the final decision,
  de-duplicated, in evaluation order;
- freeze = any matched DECLINE rule has `freeze: true` (Problem Statement 10.2 step 6).

## 2. Gap timeout with several consecutive missing seqs (`session.Session._run`)
A missing seq is given up `gap_timeout_ms` after it became *known missing*, meaning when the first
later event was buffered. It is not measured from when `next_expected` advanced to it. If seqs
5, 6 and 7 are all lost, they are all given up about 1.5 s after seq 8 arrives, not 4.5 s later.
The master prompt suggested resetting the clock on each advance. That changes no answer under the
documented timings (out-of-order stagger ≤ 100 ms; a late copy arrives ≥ 4 s after its slot was given
up), and it keeps several consecutive drops from pushing a request past the 8 s limit.

## 3. Deployment freeze date
The master prompt says "unchanged until 12 Dec 10:00 PM". The rulebook (3.1) says the API must stay
online **and unchanged until the finalists are announced, 14 Dec 2026 10:00 PM**, and that changing the
deployment after the deadline sets the score to zero. DEPLOY.md uses the stricter date: 14 Dec.

## 4. Documents folder
The documents live in `Docs/` (capital D), which the repository's `.gitignore` excludes, so the image
and the repository do not contain them. Consequences:
- The compile cache is pre-seeded with the three Night 0 rule texts and their **official compiled form
  from Rule Language 1.7**, which are also the prompt's few-shot examples. Set `DISABLE_SEED_CACHE=1`
  to force those texts through the LLM.
- `scripts/replay_night.py` finds `Docs/Night_Watch_Night_0*.json` by default, or takes `--file`.

## 5. Validation details (`validation.py`)
- Envelope: `session_id` must be a string; `seq` an int ≥ 1 (not bool); `ts`/`received_at` must match
  `YYYY-MM-DDTHH:MM:SS+06:00` and be a real date.
- `received_at` earlier than `ts` is `INVALID_FIELD`. The spec says it is "never earlier than ts", so a
  valid event can never be rejected by this.
- Nested blocks are fully checked: customer (7 fields; enums; non-negative integers), counterparty
  (`first_seen` key required, value a date or null), merchant, beneficiary, and SESSION_START config
  (timestamps, non-negative integers, accounts rows, duplicate account ids → INVALID_FIELD).
- A ruleset field must be an object with `default` (object) and `rules` (array). Its contents are not
  validated further (Rule Language 1.1: rulesets are always well-formed); a ruleset that cannot be
  compiled gives 422.
- Unknown extra fields are ignored. `ref_seq` must be an int ≥ 1.
- Validation runs before the idempotency check, so a malformed copy of a stored seq gets its 400.

## 6. Payload identity
Two deliveries are the same payload when their canonical JSON (keys sorted) is equal after removing
`received_at`, which is network arrival time and differs between copies.

## 7. Facts
- `event.<path>` reads the raw event (absent or null = missing, `""` present, arrays not addressable).
- `txn.geo_is_home` is defined only for TRANSFER and MFS_CASHOUT, the money-out types whose schema
  has `geo`. An unlisted `geo` on a card or bill event is ignored, as the spec says unlisted fields are.
- Hold capacity is bucketed by the Dhaka date + hour of the event's `ts` (the first 13 characters).
- Distinct counts key on (JSON type, value).

## 8. Compiler
- Disabled rules are not compiled (they are "skipped completely"), so they can never cause a 422.
- Each enabled rule text is compiled separately and concurrently, and cached by the SHA-256 of the
  exact text. Concurrent identical texts share one in-flight call.
- An LLM answer is accepted only if it passes the strict validator **and** a deterministic literal
  cross-check:
  - every quoted string and integer of the text is used;
  - every value used appears in the text, or is a published enum;
  - decision, reason, freeze and stop agree with the fixed outcome phrases found outside quotes.
- On failure the model is retried once with the problem as feedback, if time remains.
- Numbers built into a feature's own definition count as used: 100 for `f.small_card_10m`
  ("card payments of 100 Taka or less") and 10000 for `f.dev_big_60m`.
- The model returns only `{when, then, stop}`. A free-text reasoning field was measured with the real
  key: identical translations, about twice the output tokens, and 1.3–1.8 s slower on longer rules,
  too close to the 4.5 s call timeout. It was removed.
- If the retry also fails, the order is:
  1. the regex fallback, if it parses the whole condition and itself passes the cross-check;
  2. otherwise the best LLM answer, with its outcome forced to what the fixed outcome phrases say
     where they are unambiguous;
  3. otherwise `422 COMPILATION_FAILED`.

  A 422 guarantees wrong answers for the rest of the night; a cross-checked best effort may be right.
- A fact name outside the keyword table that is not `unknown.*` (for example a window that does not
  exist) is sent back once as feedback; if the model insists, the name is kept and evaluates as missing.
- The validator allows nesting up to 6 levels (the documents promise at most 5).
- Fallback (regex) results are not cached, so a later clean LLM result replaces them.

## 9. Responses
- Response bodies are serialized once with orjson and stored as bytes. A duplicate gets the byte-identical
  first reply, a stored 422 included. FastAPI's `Response` is used with these bytes instead of
  `ORJSONResponse`, which would re-serialize.
- `facts` is present (possibly `{}`) on every response that reached the rule engine, and omitted on
  steps 1–3 responses.
- If a request would exceed the overall 7 s guard, it gets `503 {"error":"TIMEOUT"}`. The event still
  takes its turn, and a later duplicate gets the stored answer. This should never happen in practice:
  compiles are bounded at 5.5 s, and gap waits at about 1.5 s.

## 10. Other
- A SESSION_START for an existing session is handled by the idempotency rules (same payload → stored
  ACK/422, different payload → PAYLOAD_MISMATCH).
- Sessions idle for more than 6 hours are dropped from memory.
