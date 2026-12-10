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

### 1. System overview

```mermaid
flowchart LR
    G(["Grader / client"]) -->|"POST /decide, one event"| API["main.py<br/>FastAPI app"]
    G -->|"GET /health"| API
    API --> V["validation.py<br/>hand-written checks,<br/>exact 400 codes"]
    V --> REG["Session registry<br/>one Session per session_id"]
    REG --> S["session.py<br/>idempotency store, ordering buffer,<br/>gap timer, one worker per night"]
    S --> P["pipeline.py<br/>money steps 1-7, ledger,<br/>holds, verdicts, freeze"]
    P --> F["facts.py + keywords.py<br/>built-in facts and f.* features<br/>over the night's history"]
    P --> E["engine.py<br/>operators, priority, stop, combine"]
    S -.->|"SESSION_START / RULES_UPDATE:<br/>compile starts on arrival"| C["compiler.py<br/>LangChain ChatOpenAI<br/>gpt-4.1-mini"]
    C --> CACHE[("SHA-256 compile cache")]
    C --> RX["regex_compiler.py<br/>fallback without AI"]
    C -->|"strict JSON schema"| O(["OpenAI API"])
    C -.->|"live ruleset"| E
```

### 2. One `/decide` request

```mermaid
flowchart TD
    A["POST /decide<br/>raw body"] --> B{"Valid JSON object?"}
    B -- no --> E1["400 MALFORMED_JSON"]
    B -- yes --> C{"Envelope fields present?<br/>session_id, seq, type, ts, received_at"}
    C -- no --> E2["400 MISSING_FIELD"]
    C -- yes --> D{"One of the 13 types?"}
    D -- no --> E3["400 UNKNOWN_TYPE"]
    D -- yes --> F{"Required fields of<br/>this type present?"}
    F -- no --> E2
    F -- yes --> H{"Types and values valid?"}
    H -- no --> E4["400 INVALID_FIELD"]
    H -- yes --> I{"Night started?<br/>or this is its SESSION_START"}
    I -- no --> E5["400 UNKNOWN_SESSION"]
    I -- yes --> J{"Accounts known?<br/>money events only"}
    J -- no --> E6["400 UNKNOWN_ACCOUNT"]
    J -- yes --> K{"seq already received?"}
    K -- "yes, same payload" --> K1["Return or await<br/>the first answer"]
    K -- "yes, different payload" --> E7["409 PAYLOAD_MISMATCH"]
    K -- no --> L{"Night already moved<br/>past this seq?"}
    L -- yes --> E8["409 STALE_SEQ"]
    L -- no --> M["Buffer the event and wait<br/>for its turn, at most 7 s"]
    M --> N["Processed in seq order by<br/>the night's worker; answer stored"]
```

A 400 changes nothing and does not use up its seq. A 422 does use its seq and is stored like any answer.

### 3. Messy delivery: out of order, lost, duplicate

```mermaid
sequenceDiagram
    participant G as Grader
    participant N as Night worker
    G->>N: seq 4 SIM_SWAP arrives first
    Note over N: next expected is seq 3, so seq 4 waits in the buffer
    G->>N: seq 3 LOGIN, 50 ms later
    N-->>G: seq 3 ACK
    N-->>G: seq 4 ACK, after about 60 ms
    G->>N: seq 6 TRANSFER while seq 5 is lost
    Note over N: wait gap_timeout_ms, 1500 ms, for seq 5
    Note over N: give up seq 5, process seq 6
    N-->>G: seq 6 decision
    G->>N: seq 5 arrives late
    N-->>G: 409 STALE_SEQ
    G->>N: seq 6 again, same payload
    N-->>G: identical stored answer
```

### 4. Money pipeline (Problem Statement 10.2)

```mermaid
flowchart TD
    A["Money event, in seq order"] --> B{"1. Money coming in?<br/>SALARY_CREDIT or REMITTANCE_IN"}
    B -- yes --> B1["Credit it, even if frozen<br/>APPROVE, NONE"]
    B -- no --> C{"2. Account frozen?"}
    C -- yes --> C1["DECLINE, ACCOUNT_FROZEN"]
    C -- no --> D{"3. Available balance<br/>lower than amount?"}
    D -- yes --> D1["DECLINE, INSUFFICIENT_FUNDS"]
    D -- no --> E["4. Compute facts and<br/>run the live rules"]
    E --> F{"5. HOLD, and this Dhaka hour's<br/>analyst capacity is used up?"}
    F -- yes --> F1["APPROVE, HOLD_CAPACITY_EXCEEDED"]
    F -- no --> G{"6. DECLINE, and a matched<br/>DECLINE rule freezes?"}
    G -- yes --> G1["FREEZE action,<br/>account frozen for the night"]
    G -- no --> H["7. Apply money effect<br/>APPROVE debits, HOLD reserves, DECLINE nothing<br/>approved INTERNAL credits the receiver"]
    F1 --> H
    G1 --> H
    H --> I["Set balance_after, store the answer"]
    B1 --> I
    C1 --> I
    D1 --> I
```

Analyst verdicts close an open hold: FRAUD gives the money back, LEGIT makes the debit final (and credits the
receiver of an INTERNAL transfer). A FRAUD verdict on a transfer also marks its payee as a confirmed fraudster.

### 5. Rule compiler: English to exact rule

```mermaid
flowchart TD
    A["Rule text in English"] --> B{"In cache?<br/>SHA-256 of the exact text"}
    B -- yes --> Z["Compiled rule"]
    B -- no --> C{"Same text already<br/>being compiled?"}
    C -- yes --> W["Share that call"] --> Z
    C -- no --> D["LLM call through LangChain<br/>SystemMessage: keyword table, conventions, examples<br/>HumanMessage: rule text as untrusted data<br/>strict JSON schema, temperature 0"]
    D --> V{"Validator<br/>known facts, valid operators,<br/>enums, nesting depth"}
    D -- "error or timeout" --> R
    V -- fail --> R{"Time left for<br/>one retry?"}
    V -- pass --> X{"Cross-check against the text<br/>every number and quoted string used,<br/>decision, reason, freeze and stop match"}
    X -- pass --> K["Save in cache"] --> Z
    X -- fail --> R
    R -- "yes, with the problem as feedback" --> D
    R -- no --> RX{"Regex fallback parses it<br/>and passes the cross-check?"}
    RX -- yes --> Z
    RX -- no --> S{"Any LLM answer?"}
    S -- yes --> S1["Use it, outcome forced<br/>from the text's outcome words"] --> Z
    S -- no --> FAIL["422 COMPILATION_FAILED"]
```

Every enabled rule of a ruleset is compiled at the same time. If any rule fails, the event answers 422: after a
failed SESSION_START the night uses only the ruleset default, after a failed RULES_UPDATE the previous ruleset stays.

### 6. Rule evaluation

```mermaid
flowchart TD
    A["Live ruleset"] --> B["Skip disabled rules,<br/>sort by priority, then id"]
    B --> C["Next rule"]
    C --> D{"Condition true?<br/>a missing fact makes its leaf false"}
    D -- no --> NX{"More rules?"}
    D -- yes --> E["Add the rule id to matched_rules"]
    E --> ST{"Rule says stop?"}
    ST -- yes --> M{"Any rule matched?"}
    ST -- no --> NX
    NX -- yes --> C
    NX -- no --> M
    M -- no --> DEF["Ruleset default<br/>decision and reason"]
    M -- yes --> CMB["combine: most severe decision wins<br/>DECLINE, then HOLD, then APPROVE<br/>reasons of the winning rules, in order"]
```

### Modules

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
