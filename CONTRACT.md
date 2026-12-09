# Shared contract (owned by master — do not change in feature branches)

Project: **Document Intelligence Pipeline** — upload a document to S3-compatible storage (SeaweedFS default, MinIO optional) →
watcher emits an event → worker parses/chunks/embeds → pgvector → `/ask` answers with citations.
Everything runs locally with `docker compose up`; LLM + embeddings via **Ollama**.

## Layout
```
services/watcher/   Dockerfile, app code, tests   (branch feat/watcher)
services/worker/    Dockerfile, app code, tests   (branch feat/worker)
services/api/       Dockerfile, app code, tests   (branch feat/api)
eval/               RAG evaluation harness        (branch feat/eval)
db/init.sql         schema (master-owned)
docker-compose.yml  infra + service build contexts (master-owned)
.env.example        all env vars (master-owned)
```
Each service is a self-contained Python 3.12 project: `requirements.txt`, `Dockerfile`, `app/`, `tests/`.
Only edit files inside your own directory. If you need a change to a master-owned
file, say so in your final report instead of editing it.

## Redis event (watcher -> worker)
List key: `doc_events` (watcher `LPUSH`, worker `BRPOP`). Payload JSON:
```json
{"bucket": "documents", "key": "reports/q3.pdf", "etag": "abc123", "size": 12345}
```
Failed messages go to list `doc_events_dead` with an added `"error"` field. Inspect/replay them with
`docker compose run --rm worker python -m app.replay --list|--replay [--limit N]`.

## Postgres (db/init.sql)
- `documents(doc_key PK, etag, status, chunk_count, updated_at)`; status in `processing|ready|failed`
- `chunks(id, doc_key FK, chunk_idx, content, embedding vector(768), page, created_at)`
- Embedding dim is **768** (`nomic-embed-text`). Re-processing a doc with the same etag is a no-op
  (idempotent); a new etag replaces that doc's chunks.

## Models
- Embeddings: always Ollama `nomic-embed-text` (768-d). Claude has no embeddings API, and one embedding
  space means switching the answering LLM never requires re-indexing.
- Answering LLM, selected by `LLM_PROVIDER` (default) or per request via `provider`:
  - `ollama`: `llama3.2` (override via `LLM_MODEL`)
  - `claude`: Anthropic API, model `CLAUDE_MODEL` (default `claude-opus-5-5`), needs `ANTHROPIC_API_KEY`
- Ollama API at `OLLAMA_URL` (default `http://ollama:11434`).

## API (services/api)
- `GET /health` -> `{"status":"ok"}`
- `POST /documents` (multipart file) -> uploads to the S3 bucket, returns `{"doc_key": ...}`
- `GET /documents` -> list with status
- `POST /ask` `{"question": str, "top_k": int=5, "provider": "ollama"|"claude"|null}` ->
  `{"answer": str, "provider": str|null, "citations": [{"doc_key": str, "chunk_idx": int, "page": int|null, "snippet": str, "distance": float|null}]}`
  - Chunks with cosine distance > `RELEVANCE_MAX_DISTANCE` are dropped. If none remain the API answers
    "I don't know", returns no citations and does not call an LLM (`provider` is null).
- `GET /providers` -> `{"default": "ollama", "available": ["ollama", "claude"]}` (`claude` only when `ANTHROPIC_API_KEY` is set)

## Git workflow
- One branch per task off `main`, small commits, push the branch, do **not** push to `main`.
- Commit messages end with: `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`
- Master merges branches into `main` in dependency order: api & worker -> watcher -> eval.
