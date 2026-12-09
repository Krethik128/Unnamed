import os

import httpx

SYSTEM = (
    "You answer questions using ONLY the provided context. "
    "If the context does not contain enough information, reply that you don't know "
    "based on the provided documents. Do not use outside knowledge."
)


def build_messages(question: str, chunks: list[dict]) -> list[dict]:
    ctx = "\n\n".join(
        f"[{i}] (source: {c['doc_key']}, chunk {c['chunk_idx']}"
        + (f", page {c['page']}" if c.get("page") is not None else "")
        + f")\n{c['content']}"
        for i, c in enumerate(chunks, 1)
    )
    return [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": f"Context:\n{ctx}\n\nQuestion: {question}"},
    ]


def chat(messages: list[dict]) -> str:
    r = httpx.post(
        f"{os.environ.get('OLLAMA_URL', 'http://ollama:11434')}/api/chat",
        json={"model": os.environ.get("LLM_MODEL", "llama3.2"), "messages": messages, "stream": False},
        timeout=300,
    )
    r.raise_for_status()
    return r.json()["message"]["content"]
