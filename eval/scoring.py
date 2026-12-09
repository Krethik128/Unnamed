"""Pure scoring functions (no I/O)."""
from __future__ import annotations

import re
import statistics

ABSTAIN_PATTERNS = [
    r"don'?t know",
    r"do not know",
    r"not sure",
    r"cannot (find|answer)",
    r"can'?t (find|answer)",
    r"no (relevant )?information",
    r"not (mentioned|provided|contained|found|covered)",
    r"unable to (find|answer)",
    r"insufficient (information|context)",
    r"doesn'?t (say|mention|contain)",
    r"does not (say|mention|contain)",
]


def retrieval_hit(expected_doc_key: str | None, citations: list[dict]) -> bool:
    """True if expected_doc_key matches a cited doc_key (exact or basename)."""
    if not expected_doc_key:
        return False
    for c in citations or []:
        key = c.get("doc_key", "")
        if key == expected_doc_key or key.rsplit("/", 1)[-1] == expected_doc_key:
            return True
    return False


def keyword_recall(answer: str, keywords: list[str]) -> float:
    """Fraction of keywords found (case-insensitive) in the answer. 1.0 if no keywords."""
    if not keywords:
        return 1.0
    text = (answer or "").lower()
    return sum(1 for k in keywords if k.lower() in text) / len(keywords)


def is_abstention(answer: str) -> bool:
    text = (answer or "").lower()
    return any(re.search(p, text) for p in ABSTAIN_PATTERNS)


def median_latency(latencies: list[float]) -> float:
    return statistics.median(latencies) if latencies else 0.0


def aggregate(records: list[dict]) -> dict:
    """records: dicts with answerable, expected_doc_key, expected_keywords, answer, citations, latency."""
    ans = [r for r in records if r.get("answerable", True)]
    unans = [r for r in records if not r.get("answerable", True)]
    hits = [retrieval_hit(r["expected_doc_key"], r["citations"]) for r in ans]
    recalls = [keyword_recall(r["answer"], r["expected_keywords"]) for r in ans]
    abst = [is_abstention(r["answer"]) for r in unans]
    return {
        "n_answerable": len(ans),
        "n_unanswerable": len(unans),
        "retrieval_hit_rate": sum(hits) / len(hits) if hits else None,
        "keyword_recall": sum(recalls) / len(recalls) if recalls else None,
        "abstention_accuracy": sum(abst) / len(abst) if abst else None,
        "median_latency_s": median_latency([r["latency"] for r in records]),
    }


def markdown_table(metrics: dict) -> str:
    def fmt(v, pct=True):
        if v is None:
            return "n/a"
        return f"{v:.1%}" if pct else f"{v:.2f}s"

    rows = [
        ("Retrieval hit-rate", fmt(metrics["retrieval_hit_rate"])),
        ("Keyword recall", fmt(metrics["keyword_recall"])),
        ("Abstention accuracy", fmt(metrics["abstention_accuracy"])),
        ("Median latency", fmt(metrics["median_latency_s"], pct=False)),
    ]
    out = ["| Metric | Value |", "|---|---|"]
    out += [f"| {k} | {v} |" for k, v in rows]
    return "\n".join(out)
