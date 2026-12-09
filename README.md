# Unnamed: Document Intelligence Pipeline

Drop a document into object storage and ask questions about it. The system parses, chunks and
embeds the document in the background, stores the vectors in Postgres (pgvector), and answers
questions with **citations**, using either a **local LLM (Ollama)** or the **Claude API**.

It is a small, production-shaped RAG backend: event-driven ingestion, idempotent workers, a dead-letter
queue, relevance-gated retrieval, and an evaluation harness. It is deliberately simple: no LangChain,
no framework magic, one vector store, one queue.

## Contents
- [Tech stack at a glance](#tech-stack-at-a-glance)
- [Architecture](#architecture)
- [User flow](#user-flow)
- [Quick start](#quick-start)
- [Choosing the answering model](#choosing-the-answering-model-optional)
- [Object storage: SeaweedFS (default) or MinIO](#object-storage-seaweedfs-default-or-minio)
- [API](#api)
- [Configuration](#configuration)
- [Operations](#operations)
- [Quality evaluation](#quality-evaluation)
- [Design decisions and trade-offs](#design-decisions-and-trade-offs)
- [Project layout](#project-layout)
- [Testing](#testing)
- [Known limitations](#known-limitations)

## Tech stack at a glance

```mermaid
flowchart TB
    subgraph Client["Client"]
        U["User / curl / any HTTP client"]
    end

    subgraph App["Application layer (Python 3.12)"]
        API["API<br/>FastAPI + Uvicorn"]
        WAT["Watcher<br/>minio client + redis-py"]
        WRK["Worker<br/>pypdf + psycopg + httpx"]
    end

    subgraph Data["Data layer (Docker Compose)"]
        S3[("Object storage<br/>SeaweedFS (default) or MinIO<br/>S3 API + credentials")]
        RED[("Redis 7<br/>queue + dead-letter queue")]
        PG[("PostgreSQL 16<br/>+ pgvector (HNSW, cosine)")]
    end

    subgraph AI["Model layer"]
        OLL["Ollama<br/>embeddings: nomic-embed-text 768-d<br/>chat: llama3.2"]
        CLA["Claude API<br/>optional answering model"]
    end

    U --> API
    API --> S3
    API --> PG
    API --> OLL
    API -. "optional" .-> CLA
    WAT --> S3
    WAT --> RED
    WRK --> RED
    WRK --> S3
    WRK --> OLL
    WRK --> PG
```

| Layer | Technology | Why |
|---|---|---|
| API | FastAPI, Uvicorn, Pydantic | Typed request validation, simple, async-capable |
| Object storage | SeaweedFS (default) or MinIO | Any S3-compatible store works; the `minio` Python client speaks plain S3 |
| Queue | Redis lists (`LPUSH`/`BRPOP`) | Simplest broker that gives at-least-once delivery and a dead-letter list |
| Vector store | PostgreSQL 16 + pgvector (HNSW, cosine) | One database for documents, chunks and vectors; no extra service |
| Embeddings | Ollama `nomic-embed-text` (768-d) | Local, free, one embedding space regardless of the answering model |
| Answering LLM | Ollama `llama3.2` (default) or Claude API | Fully local by default; Claude is opt-in |
| Packaging | Docker Compose | One command to run everything |

## Architecture

Two independent paths share the database: **ingestion** (asynchronous, event-driven) and **question
answering** (synchronous, request/response).

```mermaid
flowchart LR
    subgraph Ingest["Ingestion path (asynchronous)"]
        direction LR
        UP["POST /documents"] --> S3[("Object storage<br/>bucket: documents")]
        S3 -- "poll every 5s,<br/>compare etags" --> WAT["Watcher"]
        WAT -- "LPUSH event" --> Q[["Redis<br/>doc_events"]]
        Q -- "BRPOP" --> WRK["Worker"]
        WRK -- "download" --> S3
        WRK -- "parse, chunk,<br/>batch embed" --> OLL1["Ollama<br/>/api/embed"]
        WRK -- "replace chunks,<br/>status = ready" --> PG[("Postgres + pgvector<br/>documents, chunks")]
        WRK -. "on failure" .-> DLQ[["Redis<br/>doc_events_dead"]]
    end

    subgraph Ask["Question path (synchronous)"]
        direction LR
        Q1["POST /ask"] --> EMB["Embed question<br/>Ollama /api/embed"]
        EMB --> RET["Top-k cosine search<br/>ready documents only"]
        RET --> CUT{"Chunks within<br/>relevance cutoff?"}
        CUT -- "no" --> IDK["Answer: I don't know<br/>no citations, no LLM call"]
        CUT -- "yes" --> PROMPT["Grounded prompt:<br/>answer only from context"]
        PROMPT --> LLM{"provider"}
        LLM -- "ollama (default)" --> OL2["Ollama /api/chat"]
        LLM -- "claude (opt-in)" --> CL["Claude API"]
        OL2 --> RESP["Answer + citations"]
        CL --> RESP
    end

    PG -. "same database" .- RET
```

### Components

| Service | Responsibility | Key behavior |
|---|---|---|
| **api** | Upload, list, ask, provider discovery | Validates input, retrieves, applies the relevance cutoff, calls the chosen LLM, returns citations |
| **watcher** | Turns new/changed objects into events | Polls the bucket, remembers seen etags in a Redis hash (so restarts do not re-emit), `LPUSH`es JSON events |
| **worker** | Turns events into searchable chunks | Skips an already-`ready` etag (idempotent), parses PDF (page-aware) / text / markdown, chunks 800 chars with 100 overlap, embeds in batches with retry and backoff, replaces a document's chunks in a single transaction |
| **postgres** | Source of truth | `documents` (status: `processing`, `ready`, `failed`) and `chunks` (768-d vectors, HNSW index) |
| **redis** | Decoupling and failure handling | `doc_events` queue and `doc_events_dead` dead-letter list |
| **ollama** | Local models | Embeddings always; answers by default |

### Data model

```mermaid
erDiagram
    DOCUMENTS ||--o{ CHUNKS : "has"
    DOCUMENTS {
        text doc_key PK
        text etag
        text status "processing | ready | failed"
        int chunk_count
        timestamptz updated_at
    }
    CHUNKS {
        bigint id PK
        text doc_key FK
        int chunk_idx "unique per doc_key"
        text content
        vector768 embedding "HNSW, cosine"
        int page "null for text files"
    }
```

## User flow

What a user (or client application) experiences, end to end, including the failure and update paths.

```mermaid
sequenceDiagram
    autonumber
    actor User
    participant API
    participant Store as Object storage
    participant Watcher
    participant Redis
    participant Worker
    participant Ollama
    participant PG as Postgres (pgvector)
    participant LLM as Answering LLM<br/>(Ollama or Claude)

    rect rgb(235, 245, 255)
    Note over User,PG: 1. Upload and ingestion (asynchronous)
    User->>API: POST /documents (file)
    API->>Store: put object
    API-->>User: 200 {doc_key}
    Watcher->>Store: list objects (every 5s)
    Store-->>Watcher: new or changed etag
    Watcher->>Redis: LPUSH doc_events {bucket, key, etag, size}
    Worker->>Redis: BRPOP doc_events
    Worker->>PG: same doc_key + etag already ready?
    alt already processed
        Worker->>Worker: skip (idempotent)
    else new or changed content
        Worker->>PG: upsert document, status = processing
        Worker->>Store: download object
        Worker->>Worker: parse, chunk (800 / 100 overlap)
        Worker->>Ollama: embed chunks (batches of 32, retry with backoff)
        Worker->>PG: replace chunks and set status = ready (one transaction)
    end
    end

    rect rgb(240, 255, 240)
    Note over User,PG: 2. Check status
    User->>API: GET /documents
    API->>PG: list documents
    API-->>User: [{doc_key, status, chunk_count}]
    end

    rect rgb(255, 250, 235)
    Note over User,LLM: 3. Ask a question
    User->>API: POST /ask {question, top_k, provider?}
    API->>API: resolve provider (fails fast with 400 if unavailable)
    API->>Ollama: embed question
    API->>PG: top-k cosine search (ready documents only)
    alt nothing within relevance cutoff
        API-->>User: "I don't know", no citations (no LLM call)
    else relevant chunks found
        API->>LLM: grounded prompt (answer only from context)
        LLM-->>API: answer
        API-->>User: {answer, provider, citations[doc_key, chunk, page, snippet, distance]}
    end
    end

    rect rgb(255, 240, 240)
    Note over Worker,Redis: 4. Failure and recovery
    Worker--)Redis: on error: status = failed, push event + error to doc_events_dead
    User->>Worker: python -m app.replay --list / --replay
    Worker->>Redis: move events back to doc_events (fails again: back to the dead queue)
    end
```

### Document lifecycle

```mermaid
stateDiagram-v2
    [*] --> processing: worker picks up event
    processing --> ready: chunks embedded and stored
    processing --> failed: parse / embed / storage error<br/>(event dead-lettered)
    failed --> processing: replay from dead-letter queue
    ready --> processing: content changed (new etag)
    ready --> ready: same etag re-sent (skipped)
```

Only documents in `ready` are searchable, so a half-processed or re-processing document never
returns partial results.

## Quick start

Requirements: Docker with Compose, about 3 GB of disk for the Ollama models, and 8 GB+ RAM recommended.

```bash
cp .env.example .env
docker compose up --build        # first run pulls images and models (a few minutes)
```

Then, in another terminal:

```bash
# 1. Upload a document (.pdf, .txt, .md)
curl -X POST -F "file=@handbook.pdf" localhost:8000/documents

# 2. Wait until it is ready (the watcher polls every 5s)
curl localhost:8000/documents

# 3. Ask
curl -X POST localhost:8000/ask -H 'content-type: application/json' \
  -d '{"question": "How many solar array wings does the station have?"}'
```

Example response:

```json
{
  "answer": "According to [1], Kestrel has four solar array wings.",
  "provider": "ollama",
  "citations": [
    {"doc_key": "kestrel.md", "chunk_idx": 0, "page": null,
     "snippet": "# Kestrel Orbital Station Handbook ...", "distance": 0.2326}
  ]
}
```

Stop everything with `docker compose down` (add `-v` to also delete stored documents and models).

## Choosing the answering model (optional)

Embeddings always run on local Ollama. Claude has no embeddings endpoint, and one embedding space
means switching the answering model never requires re-indexing your documents. For the *answers* you
can use either:

| Provider | Setup | Notes |
|---|---|---|
| **Ollama** (default) | none | Fully local, free, slower on CPU |
| **Claude API** | set `ANTHROPIC_API_KEY` in `.env` | Default model `claude-opus-5-5`; set `CLAUDE_MODEL=claude-haiku-5-5` for a much cheaper option |

Set the default with `LLM_PROVIDER=ollama|claude`, or choose per request:

```bash
curl localhost:8000/providers
# {"default":"ollama","available":["ollama","claude"]}

curl -X POST localhost:8000/ask -H 'content-type: application/json' \
  -d '{"question": "...", "provider": "claude"}'
```

`claude` appears in `available` only when a key is set. Asking for it without a key returns a clear
`400` before any work is done. Your key is read from the environment, is never logged, and `.env` is
gitignored.

## Object storage: SeaweedFS (default) or MinIO

The stack talks plain S3 through the `minio` Python client, so any S3-compatible store works. The
Compose service is called `minio` and configured through `MINIO_*` variables whichever
implementation runs, so swapping it never touches the application services.

| | SeaweedFS (default) | MinIO (optional override) |
|---|---|---|
| Image | `chrislusf/seaweedfs` | `quay.io/minio/minio` |
| Run | `docker compose up` | `docker compose -f docker-compose.yml -f docker-compose.minio.yml up` |
| S3 endpoint | http://localhost:9000 | http://localhost:9000 |
| Web console | none | http://localhost:9001 |
| Credentials | **Enforced**: `MINIO_ACCESS_KEY` / `MINIO_SECRET_KEY` | Enforced: same variables |
| Status | **Tested end to end** (every result in this README) | Configured, **not tested by the author** |

How credentials work with SeaweedFS: at container start, a tiny shell step writes an S3 identity file
from `MINIO_ACCESS_KEY` / `MINIO_SECRET_KEY`, so the store and the services always agree. Verified:
anonymous requests get `403`, wrong keys are rejected, and changing the keys in `.env` and recreating the
containers works.

Why SeaweedFS is the default: the `minio/minio` Docker Hub image could not be pulled (access denied)
and the `quay.io/minio/minio` image was not reachable from the environment this project was developed
in. A default that may not pull is a bad first experience, so the tested, pullable option is the default
and MinIO remains available if you can pull its image.

## API

| Method | Path | Description |
|---|---|---|
| `GET` | `/health` | Liveness: `{"status": "ok"}` |
| `POST` | `/documents` | Multipart upload (`file`). Stored under its sanitized filename; returns `{"doc_key"}` |
| `GET` | `/documents` | List documents with `status`, `chunk_count`, `updated_at` |
| `GET` | `/providers` | `{"default", "available"}` answering providers |
| `POST` | `/ask` | `{"question", "top_k"=5 (1-20), "provider"?}` returns `{"answer", "provider", "citations"[]}` |

Error behavior: `422` invalid input, `400` provider not configured, `429` Claude rate limit,
`502` upstream (Ollama / Claude / storage) failure. Interactive docs: http://localhost:8000/docs.

## Configuration

All configuration is environment variables; see [`.env.example`](.env.example). The ones you are most
likely to change:

| Variable | Default | Purpose |
|---|---|---|
| `LLM_PROVIDER` | `ollama` | Default answering provider (`ollama` or `claude`) |
| `ANTHROPIC_API_KEY` | empty | Enables the Claude provider |
| `CLAUDE_MODEL` | `claude-opus-5-5` | Claude model used for answers |
| `LLM_MODEL` / `EMBED_MODEL` | `llama3.2` / `nomic-embed-text` | Ollama models (changing `EMBED_MODEL` changes vector size: re-index) |
| `RELEVANCE_MAX_DISTANCE` | `0.42` | Cosine-distance cutoff; chunks above it are ignored |
| `CHUNK_SIZE` / `CHUNK_OVERLAP` | `800` / `100` | Characters per chunk and overlap |
| `WATCH_INTERVAL_SECONDS` | `5` | Watcher poll interval |

The shared contract between services (event format, schema, API) is in [CONTRACT.md](CONTRACT.md).

## Operations

**Dead-letter queue.** Events the worker cannot process (unsupported file type, Ollama down, corrupt
PDF) are marked `failed` and moved to `doc_events_dead` with the error. After fixing the cause:

```bash
docker compose run --rm worker python -m app.replay --list
docker compose run --rm worker python -m app.replay --replay [--limit N]
```

Events that fail again return to the dead queue; a replay never loops.

**Re-uploading.** The same content (same etag) is skipped. Changed content replaces the document's
chunks and answers reflect it once the status is `ready` again.

**Outages.** If the worker is down, events wait in Redis and are processed on restart. If the watcher
restarts, it does not re-emit already-seen objects (state is kept in Redis).

## Quality evaluation

[`eval/`](eval/) runs a fixed question set against the live API and scores it: retrieval hit-rate
(did the right document get cited), keyword recall, abstention accuracy (does it say "I don't know"
when it should), and latency.

```bash
pip install -r eval/requirements.txt
python eval/run_eval.py          # needs the stack running
```

Result on the bundled sample corpus (3 documents, 12 questions including 2 unanswerable), local
`llama3.2` on a 4-core CPU:

| Metric | Value |
|---|---|
| Retrieval hit-rate | 100% |
| Keyword recall | 100% |
| Abstention accuracy | 100% |
| Median latency | 2.2 s (warm model) |

These are real runs against the full stack, but the corpus is tiny, so treat them as a regression
guard, not a benchmark. Measure on your own documents before trusting a number. The relevance
cutoff (`0.42`) was calibrated on a slightly larger set of 6 documents: answerable questions' best chunk
was at distance 0.10 to 0.38, unanswerable ones at 0.45 to 0.54.

## Design decisions and trade-offs

| Decision | Why | Cost |
|---|---|---|
| Polling watcher instead of S3 bucket notifications | Works identically on every S3-compatible store; trivial to reason about | Up to 5 s ingestion delay; lists the bucket each poll |
| Redis lists, not Kafka/RabbitMQ/Celery | Smallest thing that gives decoupling, backpressure and a dead-letter list | At-least-once only (duplicates are absorbed by etag idempotency); no priorities |
| Idempotency by `doc_key + etag` | Safe re-delivery, safe restarts, cheap re-uploads | A content change that keeps the same etag is not detected |
| pgvector inside Postgres | One datastore, transactional chunk replacement, easy local setup | Not built for billions of vectors |
| Cosine-distance cutoff before the LLM | No citations for unanswerable questions and no wasted LLM call | Threshold depends on the embedding model and corpus; needs re-tuning |
| Embeddings fixed on Ollama, answers pluggable | Switching Ollama and Claude never forces a re-index | Claude mode still needs Ollama running |
| No RAG framework | Every step is a few readable lines; easy to explain and debug | You write the glue yourself |
| Chunks never span pages | Page numbers in citations are exact | Slightly smaller chunks at page boundaries |

## Project layout

```
.
├── docker-compose.yml               # infra + service build contexts (SeaweedFS as S3 store)
├── docker-compose.minio.yml         # optional override: MinIO instead of SeaweedFS
├── .env.example                     # all configuration
├── CONTRACT.md                      # shared contract between services
├── db/init.sql                      # schema (documents, chunks, HNSW index)
├── services/
│   ├── api/                         # FastAPI: upload, list, ask, providers
│   ├── watcher/                     # bucket poller -> Redis events
│   └── worker/                      # parse, chunk, embed, store; app.replay for the DLQ
└── eval/                            # sample corpus, question set, scoring, runner
```

## Testing

```bash
# Unit tests (fast, no services needed)
for d in services/api services/worker services/watcher eval; do (cd $d && python -m pytest -q); done

# Real end-to-end check against the running stack
python eval/run_eval.py
```

The unit tests mock external services, so they cannot catch integration bugs. Running the real stack
found two that they missed (a Redis timeout that could drop events, and an unpullable MinIO image), both fixed.
Always run the end-to-end check after changing a service.

## Known limitations

- The Claude provider is wired up and its error handling is verified against the live API, but a full
  successful completion has not been run by the author yet (no API key was available). Please run the
  steps in [Choosing the answering model](#choosing-the-answering-model-optional) once with your key.
- The MinIO override is untested by the author (see above); SeaweedFS is the tested path.
- Supported formats: `.pdf` (text-based; no OCR for scanned PDFs), `.txt`, `.md`.
- The API itself has no authentication, and the default credentials (`minioadmin`) are for local use:
  change them in `.env` and add auth before exposing anything. This is a development setup, not a hardened
  deployment.
- Documents are keyed by filename; uploading a different file with the same name replaces it.
- A single worker processes events sequentially; scale by running more worker replicas.
