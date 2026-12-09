# Unnamed — Document Intelligence Pipeline

Upload a document to S3 (MinIO) → a watcher emits an event → a worker parses, chunks and
embeds it → vectors land in Postgres/pgvector → `/ask` answers questions with citations.
Fully local: LLM and embeddings run on Ollama.

See [CONTRACT.md](CONTRACT.md) for the architecture contract between services.

## Quick start (once all services are merged)
```bash
cp .env.example .env
docker compose up --build
```

## Choosing the answering model (optional)
Embeddings always run on local Ollama. For answers you can use either:
- **Ollama** (default, fully local): nothing to configure.
- **Claude API**: set `ANTHROPIC_API_KEY` in `.env` (optionally `CLAUDE_MODEL`, default `claude-opus-5-5`).

Set the default with `LLM_PROVIDER=ollama|claude`, or choose per request:
```bash
curl localhost:8000/providers
curl -X POST localhost:8000/ask -H 'content-type: application/json' \
  -d '{"question": "...", "provider": "claude"}'
```

## Operations
- Evaluate quality against a running stack: `python eval/run_eval.py` (see `eval/README.md`).
- Failed ingestions land in a dead-letter queue: `docker compose run --rm worker python -m app.replay --list`
  and `--replay` after fixing the cause (e.g. Ollama was down).
- `RELEVANCE_MAX_DISTANCE` (default 0.42) drops irrelevant chunks so unanswerable questions get no
  citations and no LLM call. It was calibrated on a small corpus; re-tune it on your own documents.

Full README (architecture diagram, trade-offs, eval results) is still to come.
