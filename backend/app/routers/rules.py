"""Read-only country/document rule endpoints. Rules come from memory (loaded at startup,
refreshed when an admin edits one); the price comes from the settings table."""
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.database import get_session
from app.services import settings_store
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


class DocumentWithPrice(Document):
    price_aed: Decimal


@router.get("/documents/{slug}", response_model=DocumentWithPrice)
def get_document(slug: str, session: Session = Depends(get_session)) -> DocumentWithPrice:
    try:
        doc = rules.get_document(slug)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"Unknown document: {slug}")
    return DocumentWithPrice.model_validate(
        doc.model_dump() | {"price_aed": settings_store.price_for(session, slug)})
