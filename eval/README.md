# RAG evaluation harness

Runs against a live API (`docker compose up`), over HTTP only.

```bash
cd eval
pip install -r requirements.txt
python run_eval.py                      # defaults to http://localhost:8000
python run_eval.py --base-url http://host:8000 --timeout 600 --skip-upload
```

Steps: upload `corpus/` via `POST /documents`, poll `GET /documents` until all are `ready`,
ask each question in `dataset.jsonl` via `POST /ask`, then print a markdown table and write
JSON (metrics plus per-question records) to `results/` (gitignored).

Metrics:
- Retrieval hit-rate: `expected_doc_key` appears in citations (answerable questions).
- Keyword recall: fraction of `expected_keywords` found in the answer (case-insensitive).
- Abstention accuracy: for `answerable: false` questions, answer says it doesn't know (regex heuristic in `scoring.py`).
- Median latency of `/ask`.

Dataset line: `{"question", "expected_doc_key", "expected_keywords", "answerable"}`.
Doc keys are matched exactly or by basename, so MinIO prefixes are tolerated.

Tests (scoring is pure; HTTP is mocked): `python -m pytest tests`
