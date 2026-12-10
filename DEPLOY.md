# Deploying Night Watch on Coolify (own VPS)

The service keeps every night's state **in memory in one process**, so it must run as **one container,
one Uvicorn worker, no replicas**. Restarting it during evaluation loses the state of running nights.

## 1. Create the application
1. Coolify → *Projects* → your project → *+ New* → *Application* → choose the GitHub repository and branch `main`.
2. **Build pack: Dockerfile** (the repository root has the `Dockerfile`).
3. **Ports exposes: `8000`**.
4. Leave the start command empty (the Dockerfile `CMD` runs one Uvicorn worker with uvloop and httptools).

## 2. Environment variables (Configuration → Environment Variables)
| Name | Value |
|---|---|
| `OPENAI_API_KEY` | your key (mark it as secret; never commit it) |
| `OPENAI_MODEL` | `gpt-4.1-mini` |
| `LANGCHAIN_TRACING_V2` | `false` |
| `COMPILE_CACHE_PATH` | optional, e.g. `/data/compile_cache.json` (add a persistent volume mounted at `/data`) |

## 3. Domain and HTTPS
1. *Domains*: set `https://nightwatch.<your-domain>` (the DNS A record must point to the VPS).
2. Coolify's built-in proxy (Traefik/Caddy) obtains the Let's Encrypt certificate automatically.
3. The proxy must not buffer or time out below 10 s. The defaults are fine.

## 4. Reliability settings
- **Turn OFF "Auto Deploy"** (*Advanced* → uncheck *Auto Deploy*), so a push can never redeploy.
- Restart policy: `unless-stopped`. This is Coolify's default for Docker apps; check it under *Advanced*.
- Replicas / scaling: **1**. Do not enable horizontal scaling or a second instance.
- Health check: the Dockerfile `HEALTHCHECK` calls `/health` (no OpenAI dependency).
- Give the container at least 512 MB RAM.

## 5. Freeze
- **No redeploys and no commits after 10 Dec 2026, 10:00 PM.**
- Keep the deployment **online and unchanged until 14 Dec 2026, 10:00 PM** (rulebook 3.1: until the
  finalists are announced; changing it sets the score to zero). The grading window itself ends
  12 Dec 10:00 PM.
- Submit the commit hash of the deployed version (`git rev-parse HEAD`).

## 6. Final checklist
```bash
curl -s https://<domain>/health                       # {"status":"ok"}
python scripts/replay_night.py https://<domain>       # 7/7 deliveries match
python scripts/load_test.py https://<domain> --sessions 8
python scripts/load_test.py https://<domain> --sessions 2 --compile   # forces real LLM compiles
```
In Coolify → *Logs*, look for `Night Watch ready (model=gpt-4.1-mini, llm=on)` at startup and
`compile path=llm` lines after the `--compile` run. `compile path=regex` or `FAILED` lines mean the key,
the model name or the network is wrong. `GET /stats` shows the compile path counters.
