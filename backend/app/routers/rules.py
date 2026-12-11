"""Read-only country/document rule endpoints. Rules come from memory (loaded at startup,
refreshed when an admin edits one); the price comes from the settings table."""
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_session
from app.services import settings_store
from engine import config as engine_config
from engine import rules
from engine.checks import background_notice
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


class StudioFraming(BaseModel):
    """Demo studio mode's framing, for the live camera guide (same numbers the server crops
    with: engine/config.py STUDIO_*). The camera sizes its oval and frame from these."""
    head_pct: tuple[float, float]
    head_pct_max: float
    top_margin_pct: float
    background: str
    aspect: tuple[int, int]          # the guide frame's width : height (3:4)
    camera_head_pct: float           # the oval: head % of the guide frame
    closer_below_pct: float          # head % of the camera frame under which "move closer"
    back_above_pct: float            # head % of the camera frame over which "move back"
    room_head_pct: float             # "move back" unless the camera frame below the chin
                                     # holds a portrait with the head at this % of it


class DocumentWithPrice(Document):
    price_aed: Decimal
    # Customer text: set when we cannot replace the background (edits not allowed), so the
    # site can say so before the photo is taken. None when we replace it.
    background_notice: str | None = None
    # Set only when the API runs with DEMO_STUDIO: photos get studio framing, not this
    # document's head size, so the camera guide must frame for that instead.
    studio: StudioFraming | None = None


def studio_framing() -> StudioFraming | None:
    if not get_settings().demo_studio:
        return None
    head = engine_config.STUDIO_HEAD_PCT     # one fixed head %: never zoomed in further
    return StudioFraming(head_pct=(head, head), head_pct_max=head,
                         top_margin_pct=engine_config.STUDIO_TOP_MARGIN_PCT,
                         background=engine_config.STUDIO_BACKGROUND, aspect=engine_config.STUDIO_ASPECT,
                         camera_head_pct=engine_config.STUDIO_CAMERA_HEAD_PCT,
                         closer_below_pct=engine_config.STUDIO_CAMERA_CLOSER_PCT,
                         back_above_pct=engine_config.STUDIO_CAMERA_BACK_PCT,
                         room_head_pct=engine_config.STUDIO_CAMERA_ROOM_PCT)


@router.get("/documents/{slug}", response_model=DocumentWithPrice)
def get_document(slug: str, session: Session = Depends(get_session)) -> DocumentWithPrice:
    try:
        doc = rules.get_document(slug)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"Unknown document: {slug}")
    studio = studio_framing()
    # Studio mode always replaces the background with white (engine/studio.py), so no notice.
    notice = None if studio else background_notice(
        doc.edits_allowed, doc.background.target is not None, doc.background.accepted)
    return DocumentWithPrice.model_validate(
        doc.model_dump() | {"price_aed": settings_store.price_for(session, slug),
                            "background_notice": notice, "studio": studio})
