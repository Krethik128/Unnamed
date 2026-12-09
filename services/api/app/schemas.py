from pydantic import BaseModel, Field, field_validator


class AskRequest(BaseModel):
    question: str
    top_k: int = Field(default=5, ge=1, le=20)

    @field_validator("question")
    @classmethod
    def not_blank(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("question must not be empty")
        return v


class Citation(BaseModel):
    doc_key: str
    chunk_idx: int
    page: int | None = None
    snippet: str


class AskResponse(BaseModel):
    answer: str
    citations: list[Citation]
