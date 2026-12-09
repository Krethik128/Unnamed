import logging
import posixpath

import httpx
from fastapi import FastAPI, File, HTTPException, UploadFile

from . import db, llm, retrieval, storage
from .schemas import AskRequest, AskResponse, Citation

log = logging.getLogger("api")
app = FastAPI(title="Document Intelligence API")

NO_CONTEXT = "I don't know; no relevant documents were found."


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/documents")
def upload_document(file: UploadFile = File(...)):
    name = posixpath.basename((file.filename or "").replace("\\", "/")).strip()
    if not name:
        raise HTTPException(400, "file must have a filename")
    try:
        storage.upload(name, file.file, file.content_type)
    except Exception as e:
        log.exception("upload failed")
        raise HTTPException(502, f"storage error: {e}") from e
    return {"doc_key": name}


@app.get("/documents")
def list_documents():
    return db.list_documents()


@app.post("/ask", response_model=AskResponse)
def ask(req: AskRequest):
    try:
        chunks = retrieval.retrieve(req.question, req.top_k)
        if not chunks:
            return AskResponse(answer=NO_CONTEXT, citations=[])
        answer = llm.chat(llm.build_messages(req.question, chunks))
    except httpx.HTTPError as e:
        raise HTTPException(502, f"ollama error: {e}") from e
    return AskResponse(
        answer=answer,
        citations=[
            Citation(doc_key=c["doc_key"], chunk_idx=c["chunk_idx"], page=c["page"],
                     snippet=c["content"][:300])
            for c in chunks
        ],
    )
