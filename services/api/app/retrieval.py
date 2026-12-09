import os

import httpx

from . import db


def embed(text: str) -> list[float]:
    r = httpx.post(
        f"{os.environ.get('OLLAMA_URL', 'http://ollama:11434')}/api/embed",
        json={"model": os.environ.get("EMBED_MODEL", "nomic-embed-text"), "input": text},
        timeout=60,
    )
    r.raise_for_status()
    return r.json()["embeddings"][0]


def retrieve(question: str, top_k: int) -> list[dict]:
    """Top-k chunks by cosine distance, restricted to ready documents."""
    vec = embed(question)
    with db.connect() as conn:
        rows = conn.execute(
            """SELECT c.doc_key, c.chunk_idx, c.content, c.page
               FROM chunks c JOIN documents d ON d.doc_key = c.doc_key
               WHERE d.status = 'ready'
               ORDER BY c.embedding <=> %s::vector
               LIMIT %s""",
            (vec, top_k),
        ).fetchall()
    return [{"doc_key": r[0], "chunk_idx": r[1], "content": r[2], "page": r[3]} for r in rows]
