import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import httpx

from scoring import (aggregate, is_abstention, keyword_recall, markdown_table,
                     median_latency, retrieval_hit)


def test_retrieval_hit():
    cites = [{"doc_key": "a.md"}, {"doc_key": "docs/b.md"}]
    assert retrieval_hit("a.md", cites)
    assert retrieval_hit("b.md", cites)
    assert not retrieval_hit("c.md", cites)
    assert not retrieval_hit(None, cites)
    assert not retrieval_hit("a.md", [])


def test_keyword_recall():
    assert keyword_recall("Phobos and DEIMOS", ["phobos", "deimos"]) == 1.0
    assert keyword_recall("Phobos only", ["Phobos", "Deimos"]) == 0.5
    assert keyword_recall("", ["x"]) == 0.0
    assert keyword_recall("anything", []) == 1.0


def test_is_abstention():
    assert is_abstention("I don't know the answer.")
    assert is_abstention("The context does not mention that.")
    assert not is_abstention("Mercury orbits in 88 days.")


def test_median_latency():
    assert median_latency([3, 1, 2]) == 2
    assert median_latency([]) == 0.0


def test_aggregate_and_table():
    recs = [
        {"answerable": True, "expected_doc_key": "a.md", "expected_keywords": ["x"],
         "answer": "x", "citations": [{"doc_key": "a.md"}], "latency": 1.0},
        {"answerable": True, "expected_doc_key": "a.md", "expected_keywords": ["x"],
         "answer": "y", "citations": [], "latency": 3.0},
        {"answerable": False, "expected_doc_key": None, "expected_keywords": [],
         "answer": "I don't know", "citations": [], "latency": 2.0},
    ]
    m = aggregate(recs)
    assert m["retrieval_hit_rate"] == 0.5
    assert m["keyword_recall"] == 0.5
    assert m["abstention_accuracy"] == 1.0
    assert m["median_latency_s"] == 2.0
    assert "50.0%" in markdown_table(m)


def test_run_with_mocked_http(tmp_path):
    import run_eval

    corpus = tmp_path / "corpus"
    corpus.mkdir()
    (corpus / "a.md").write_text("hello")
    ds = tmp_path / "d.jsonl"
    ds.write_text('{"question": "q?", "expected_doc_key": "a.md", "expected_keywords": ["hi"], "answerable": true}\n')

    def handler(req: httpx.Request) -> httpx.Response:
        if req.method == "POST" and req.url.path == "/documents":
            return httpx.Response(200, json={"doc_key": "a.md"})
        if req.url.path == "/documents":
            return httpx.Response(200, json=[{"doc_key": "a.md", "status": "ready"}])
        if req.url.path == "/ask":
            return httpx.Response(200, json={"answer": "hi", "citations": [{"doc_key": "a.md"}]})
        return httpx.Response(404)

    real = httpx.Client
    run_eval.httpx.Client = lambda **kw: real(transport=httpx.MockTransport(handler), **kw)
    try:
        res = run_eval.run("http://test", ds, corpus, 5, 5, False)
    finally:
        run_eval.httpx.Client = real
    assert res["metrics"]["retrieval_hit_rate"] == 1.0
    assert res["metrics"]["keyword_recall"] == 1.0
