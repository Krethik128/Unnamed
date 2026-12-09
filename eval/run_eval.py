"""RAG evaluation harness. Talks to the running API over HTTP only."""
from __future__ import annotations

import argparse
import json
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

from scoring import aggregate, markdown_table

HERE = Path(__file__).parent


def load_dataset(path: Path) -> list[dict]:
    return [json.loads(l) for l in path.read_text().splitlines() if l.strip()]


def upload_corpus(client: httpx.Client, corpus_dir: Path) -> list[str]:
    keys = []
    for f in sorted(corpus_dir.iterdir()):
        if not f.is_file():
            continue
        r = client.post("/documents", files={"file": (f.name, f.read_bytes())})
        r.raise_for_status()
        keys.append(r.json()["doc_key"])
    return keys


def wait_ready(client: httpx.Client, keys: list[str], timeout: float, interval: float = 2.0) -> None:
    deadline = time.monotonic() + timeout
    while True:
        r = client.get("/documents")
        r.raise_for_status()
        status = {d["doc_key"]: d["status"] for d in r.json()}
        failed = [k for k in keys if status.get(k) == "failed"]
        if failed:
            raise RuntimeError(f"documents failed processing: {failed}")
        if all(status.get(k) == "ready" for k in keys):
            return
        if time.monotonic() > deadline:
            raise TimeoutError(f"documents not ready after {timeout}s: {status}")
        time.sleep(interval)


def ask(client: httpx.Client, question: str, top_k: int) -> tuple[dict, float]:
    t0 = time.perf_counter()
    r = client.post("/ask", json={"question": question, "top_k": top_k})
    latency = time.perf_counter() - t0
    r.raise_for_status()
    return r.json(), latency


def run(base_url: str, dataset: Path, corpus: Path, timeout: float, top_k: int, skip_upload: bool) -> dict:
    with httpx.Client(base_url=base_url, timeout=300) as client:
        if not skip_upload:
            keys = upload_corpus(client, corpus)
            wait_ready(client, keys, timeout)
        records = []
        for item in load_dataset(dataset):
            resp, latency = ask(client, item["question"], top_k)
            records.append({**item, "answer": resp.get("answer", ""),
                            "citations": resp.get("citations", []), "latency": latency})
    return {"metrics": aggregate(records), "records": records}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--base-url", default="http://localhost:8000")
    p.add_argument("--dataset", type=Path, default=HERE / "dataset.jsonl")
    p.add_argument("--corpus", type=Path, default=HERE / "corpus")
    p.add_argument("--timeout", type=float, default=300, help="seconds to wait for ingestion")
    p.add_argument("--top-k", type=int, default=5)
    p.add_argument("--skip-upload", action="store_true")
    args = p.parse_args()

    result = run(args.base_url, args.dataset, args.corpus, args.timeout, args.top_k, args.skip_upload)
    print(markdown_table(result["metrics"]))
    out_dir = HERE / "results"
    out_dir.mkdir(exist_ok=True)
    out = out_dir / f"eval_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.json"
    out.write_text(json.dumps(result, indent=2))
    print(f"\nWrote {out}")


if __name__ == "__main__":
    main()
