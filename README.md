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

Full README (architecture diagram, trade-offs, eval results) is added after the services merge.
