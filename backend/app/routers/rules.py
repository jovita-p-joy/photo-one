"""Read-only country/document rule endpoints. Rules come from memory (loaded at startup)."""
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from engine import rules
from engine.rules import Document

router = APIRouter(prefix="/api", tags=["rules"])


class DocumentSummary(BaseModel):
    slug: str
    name: str
    doc_type: str


class CountrySummary(BaseModel):
    code: str
    name: str
    documents: list[DocumentSummary]


@router.get("/countries", response_model=list[CountrySummary])
def list_countries() -> list[CountrySummary]:
    return [
        CountrySummary(
            code=c.country_code,
            name=c.country_name,
            documents=[
                DocumentSummary(slug=d.slug, name=d.name, doc_type=d.doc_type) for d in c.documents
            ],
        )
        for c in rules.get_countries()
    ]


@router.get("/documents/{slug}", response_model=Document)
def get_document(slug: str) -> Document:
    try:
        return rules.get_document(slug)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"Unknown document: {slug}")
