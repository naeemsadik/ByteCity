# Night Watch: Byte City Mission 01

A real-time fraud rule engine for the Byte City AI Hackathon (RUET CSE Fest 2K27) online preliminary.
One HTTP service, two endpoints:

- `GET /health` → `{"status":"ok"}`
- `POST /decide` → one banking event in, one decision out (synchronously)

For every event the service puts it back in its night's order and keeps that night's ledger (balances,
holds, freezes, history). It compiles the desk's spoken English rules into exact rules, evaluates them,
and returns the one correct response.

## Tech stack

| Part | Choice |
|---|---|
| Language | Python 3.12 |
| HTTP | FastAPI + Uvicorn (uvloop, httptools), **one worker** |
| JSON | orjson (raw body, hand-written validation, no Pydantic request models) |
| Rule compiler | LangChain (`langchain-core`, `langchain-openai`) `ChatOpenAI` + OpenAI `gpt-4.1-mini` (structured output, strict JSON schema), plus a deterministic regex fallback |
| State | In memory, per session (no database) |
| Tests | pytest, pytest-asyncio, httpx |
| Container | Docker (`python:3.12-slim`) |

## Setup and run

```bash
python -m venv .venv
. .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
export OPENAI_API_KEY=sk-...    # optional locally: without it, compilation uses the cache and regex fallback
uvicorn app.main:app --port 8000 --no-access-log
```

With Docker:

```bash
docker build -t nightwatch .
docker run -d --name nightwatch -p 8000:8000 -e OPENAI_API_KEY=sk-... --restart unless-stopped nightwatch
curl http://localhost:8000/health
```

Environment variables:

| Variable | Default | Meaning |
|---|---|---|
| `OPENAI_API_KEY` | none | Enables the LLM compiler path |
| `OPENAI_MODEL` | `gpt-4.1-mini` | Fast non-reasoning model |
| `PORT` | `8000` | Container port |
| `COMPILE_CACHE_PATH` | none | Optional JSON file persisting compiled rules |
| `LANGCHAIN_TRACING_V2` | `false` | Keeps LangChain from making tracing calls |
| `COMPILE_BUDGET_S` / `LLM_TIMEOUT_S` | `5.5` / `4.5` | Compile deadline / per-call timeout |

## Tests

```bash
pytest -q                                        # unit, ordering, idempotency, compiler/injection tests
python scripts/replay_night.py http://localhost:8000            # Night 0 replay, diffs every graded field
python scripts/load_test.py http://localhost:8000 --sessions 10 # rush, out-of-order, duplicates
RUN_LIVE=1 OPENAI_API_KEY=sk-... pytest -q -m live              # opt-in real LLM test
```

## Architecture

```
POST /decide ─► validation.py ─► main.handle ─► Session.submit ─► per-session ordering task
                (400 codes)       (UNKNOWN_SESSION /   (duplicate / PAYLOAD_MISMATCH /   │ strictly seq order
                                   UNKNOWN_ACCOUNT)     STALE_SEQ / buffer + future)      ▼
                                                                          pipeline.py (steps 1-7, ledger,
                                                                          holds, verdicts, freeze)
                                                                            │            ▲
                                                               facts.py + engine.py   compiler.py
                                                               (features, operators,  (LangChain LLM,
                                                                combine)              validator, cross-check,
                                                                                      regex fallback, cache)
```

- `app/validation.py`: hand-written checks in the documented order, with exact error codes.
- `app/session.py`: one `Session` per `session_id`. One asyncio task per session processes events
  strictly in seq order. Requests only enqueue and await a future, so nights never block each other
  and a night's ledger is never touched concurrently. It also holds the gap timer, `STALE_SEQ`, and
  the byte-exact duplicate replies.
- `app/pipeline.py`: the money pipeline in the documented order: credit, frozen, funds, rules,
  hold capacity, freeze, apply. Also holds and analyst verdicts.
- `app/engine.py`: operators with strict missing/type semantics, priority/id ordering, `stop`, `combine()`.
- `app/facts.py` + `app/keywords.py`: the keyword table as data; every feature is computed table-driven over history.
- `app/compiler.py`: English → `{when, then, stop}`, one rule text per call, concurrently. SHA-256 cache
  with in-flight dedupe. Compilation starts as soon as SESSION_START/RULES_UPDATE is validated and is
  awaited at its turn.
- `app/regex_compiler.py`: a deterministic, conservative fallback for common phrasings (cannot be injected).

## Design decisions

- **In-memory per-session state, single worker.** All state is per night and short-lived. One process
  means no locks across processes and microsecond-level processing.
- **Serialized processing per night.** A per-session ordering task applies events in seq order, so
  overspending in a rush is impossible by construction.
- **Compile cache + early start.** The LLM is the only slow part. Each rule text is compiled once,
  concurrently, starting the moment its event arrives.
- **Never trust the model.** Strict JSON schema, then a strict validator, then a deterministic
  literal and outcome cross-check against the text, then one retry with feedback, then the regex
  fallback. The model gets no tools, no secrets and no event data. Rule text is passed as delimited
  untrusted data in a `HumanMessage`, never through a prompt template.
- **Bounded latency.** Compile budget 5.5 s (LLM call 4.5 s), gap timeout from the night's config, and
  an overall 7 s guard on every request.

See [ASSUMPTIONS.md](ASSUMPTIONS.md) for every reading of an ambiguous point and [DEPLOY.md](DEPLOY.md)
for deployment.

## AI tools used

- **OpenAI `gpt-4.1-mini`** (configurable via `OPENAI_MODEL`): used by the service at runtime to translate
  rule texts into compiled rules.
- **LangChain** (`langchain-core`, `langchain-openai`): used only in `app/compiler.py` for the chat model
  call (`ChatOpenAI`, `SystemMessage`/`HumanMessage`, `with_structured_output`). No agents, tools or tracing.
- **Claude Code** (Anthropic): AI coding assistant used to write this code during the event.

## Credits

Open-source libraries: FastAPI, Starlette, Uvicorn, uvloop, httptools, orjson, OpenAI Python SDK,
LangChain, httpx, pytest, pytest-asyncio.
