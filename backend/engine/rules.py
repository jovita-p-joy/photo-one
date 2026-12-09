"""Country rule models and loader.

Each JSON file in engine/rules/ is one country with one or more documents
(e.g. ca.json -> "ca-passport", "ca-visitor-visa"). The models below mirror the
JSON exactly; any unknown or wrongly-typed field is an error, so a typo in a
rule file stops the app at startup instead of silently producing a wrong photo.

Pure engine code: no FastAPI imports, so it can be used and tested on its own.
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    NonNegativeInt,
    PositiveFloat,
    PositiveInt,
    StringConstraints,
    ValidationError,
    model_validator,
)

from engine import config

# Folder with the seed rule files, next to this module.
DEFAULT_RULES_DIR = Path(__file__).resolve().parent / "rules"

MM_PER_INCH = 25.4
# Allowed gap between head.height_pct and the % computed from head.height_mm.
# The JSON stores % rounded to 1 decimal, so a small tolerance is needed.
HEIGHT_PCT_TOLERANCE = 0.2

HexColor = Annotated[str, StringConstraints(pattern=r"^#[0-9A-Fa-f]{6}$")]


class RulesError(Exception):
    """A rule file is missing, unreadable, or breaks the schema / consistency checks."""


class _Strict(BaseModel):
    # extra="forbid": a field not declared in the model is an error, not ignored.
    model_config = ConfigDict(extra="forbid")


class Source(_Strict):
    title: str
    url: str | None
    checked: date  # date the official page was last checked


class Background(_Strict):
    target: HexColor | None  # colour used when replacing; null = never replaced
    accepted: list[str] = Field(min_length=1)  # colour families accepted when checking
    require_contrast_with_subject: bool = False


class Head(_Strict):
    top: Literal["hair", "crown"]
    height_pct: tuple[float, float]  # [min, max] head height as % of output height
    height_mm: tuple[float, float] | None  # official mm range, when the source gives one
    allow_hair_crop: bool
    # [min, max] height of the eye line above the BOTTOM edge, as % of output height, when the
    # source gives one. null = not checked.
    eye_line_pct: tuple[float, float] | None = None
    # Demo studio framing only (engine/studio.py); null in every country rule.
    # top_margin_pct: space above the top of the head, % of output height (null = the space
    #   left over is split by HEAD_TOP_MARGIN_SHARE).
    # target_pct: the head % the crop aims at (null = middle of height_pct). With
    #   top_margin_pct set, the head is made larger, up to height_pct max, rather than
    #   leaving white below the photo's bottom edge.
    top_margin_pct: float | None = None
    target_pct: float | None = None


class Expression(_Strict):
    smile_allowed: bool
    teeth_visible: bool
    mouth_closed: bool


class ChildRelaxation(_Strict):
    """Rules relaxed for young children. Only the flags a country mentions are set."""

    eyes_open_required: bool | None = None
    no_visible_hands: bool | None = None
    no_toys_or_dummies: bool | None = None
    gaze_relaxed: bool | None = None
    expression_relaxed: bool | None = None
    pose_relaxed: bool | None = None
    head_size_relaxed: bool | None = None
    eye_position_relaxed: bool | None = None


class Children(_Strict):
    under_10: ChildRelaxation | None = None
    under_6: ChildRelaxation | None = None
    under_1: ChildRelaxation | None = None


class Output(_Strict):
    """One file to produce. Print outputs are sized in mm + dpi, digital ones in pixels."""

    id: str
    kind: Literal["print", "digital"]
    crop: bool  # false = keep head, shoulders and upper body (UK digital)
    formats: list[Literal["jpg", "png"]] = Field(min_length=1)
    # print only
    width_mm: PositiveFloat | None = None
    height_mm: PositiveFloat | None = None
    dpi: PositiveInt | None = None
    # digital only: either an exact size, or a minimum size (when crop is false)
    width_px: PositiveInt | None = None
    height_px: PositiveInt | None = None
    min_width_px: PositiveInt | None = None
    min_height_px: PositiveInt | None = None
    min_kb: NonNegativeInt | None = None
    max_kb: PositiveInt | None = None
    color: str | None = None
    note: str | None = None

    @model_validator(mode="after")
    def _fields_match_kind(self) -> Output:
        print_fields = ("width_mm", "height_mm", "dpi")
        digital_fields = ("width_px", "height_px", "min_width_px", "min_height_px", "min_kb", "max_kb")
        if self.kind == "print":
            missing = [f for f in print_fields if getattr(self, f) is None]
            wrong = [f for f in digital_fields if getattr(self, f) is not None]
            if missing:
                raise ValueError(f"print output '{self.id}' needs {', '.join(missing)}")
            if wrong:
                raise ValueError(f"print output '{self.id}' must not have {', '.join(wrong)}")
        else:
            wrong = [f for f in print_fields if getattr(self, f) is not None]
            if wrong:
                raise ValueError(f"digital output '{self.id}' must not have {', '.join(wrong)}")
            exact = self.width_px is not None and self.height_px is not None
            minimum = self.min_width_px is not None and self.min_height_px is not None
            if not (exact or minimum):
                raise ValueError(
                    f"digital output '{self.id}' needs width_px+height_px or min_width_px+min_height_px"
                )
        if self.min_kb is not None and self.max_kb is not None and self.min_kb > self.max_kb:
            raise ValueError(f"output '{self.id}': min_kb {self.min_kb} > max_kb {self.max_kb}")
        return self

    def pixel_size(self) -> tuple[int, int]:
        """(width, height) in pixels.

        Print: mm -> inches -> pixels at the output's dpi, rounded (35 mm @ 600 dpi = 827).
        Digital: the given size; if only a minimum is given, the minimum.
        """
        if self.kind == "print":
            return (
                round(self.width_mm / MM_PER_INCH * self.dpi),
                round(self.height_mm / MM_PER_INCH * self.dpi),
            )
        if self.width_px is not None and self.height_px is not None:
            return (self.width_px, self.height_px)
        return (self.min_width_px, self.min_height_px)


class Document(_Strict):
    """Rules for one document, e.g. 'Canadian Passport'."""

    slug: str = Field(pattern=r"^[a-z0-9]+(-[a-z0-9]+)*$")
    doc_type: Literal["passport", "visa", "id_card"]
    name: str
    edits_allowed: bool  # false = crop/resize only, background checked not replaced
    outfit_change_allowed: bool = False  # decided per country later; false everywhere for now
    background: Background
    head: Head
    expression: Expression
    glasses: Literal["not_allowed", "if_necessary"]
    head_covering: Literal["religious_or_medical"]
    recency_months: PositiveInt
    children: Children
    outputs: list[Output] = Field(min_length=1)
    customer_tips: list[str]
    declaration_reminders: dict[str, str] = Field(default_factory=dict)
    sources: list[Source] = Field(min_length=1)
    to_confirm: list[str]
    # Per-document quality thresholds, overriding engine/config.py QUALITY (same key names).
    quality_overrides: dict[str, float] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _consistency(self) -> Document:
        """Cross-field checks. Every problem is collected and reported with the slug."""
        problems: list[str] = []

        # A misspelt threshold name would otherwise be silently ignored.
        unknown = sorted(set(self.quality_overrides) - set(config.QUALITY))
        if unknown:
            problems.append(f"unknown quality_overrides key(s) {unknown}; see engine/config.py QUALITY")

        if self.head.eye_line_pct is not None:
            lo, hi = self.head.eye_line_pct
            if not (0 <= lo < hi <= 100):
                problems.append(f"head.eye_line_pct must be 0 <= min < max <= 100, got [{lo}, {hi}]")

        pct_min, pct_max = self.head.height_pct
        if not (0 <= pct_min < pct_max <= 100):
            problems.append(
                f"head.height_pct must be 0 <= min < max <= 100, got [{pct_min}, {pct_max}]"
            )

        # If the source gives head height in mm, the % we use must agree with it
        # for every print output (% = head mm / photo height mm * 100).
        if self.head.height_mm is not None:
            for out in self.outputs:
                if out.kind != "print":
                    continue
                for label, mm, pct in (
                    ("min", self.head.height_mm[0], pct_min),
                    ("max", self.head.height_mm[1], pct_max),
                ):
                    computed = mm / out.height_mm * 100
                    if abs(computed - pct) > HEIGHT_PCT_TOLERANCE:
                        problems.append(
                            f"head.height_mm {label} {mm:g} mm = {computed:.1f}% of the "
                            f"{out.height_mm:g} mm '{out.id}' output, but head.height_pct "
                            f"{label} is {pct:g}"
                        )

        # No edits allowed means the background is never replaced, so no target colour.
        if not self.edits_allowed and self.background.target is not None:
            problems.append(
                f"edits_allowed is false, so background.target must be null "
                f"(got {self.background.target})"
            )

        if problems:
            raise ValueError(f"{self.slug}: " + "; ".join(problems))
        return self


class CountryRules(_Strict):
    """One rule file: a country and its documents."""

    country_code: str = Field(pattern=r"^[A-Z]{2}$")
    country_name: str
    documents: list[Document] = Field(min_length=1)


# ---------------------------------------------------------------- loading


def _format_error(file_name: str, raw: object, err: dict) -> str:
    """Turn one Pydantic error into 'ca.json: documents[1] (ca-passport).head.top: msg'."""
    parts: list[str] = []
    loc = err["loc"]
    for i, key in enumerate(loc):
        if isinstance(key, int):
            parts[-1] = f"{parts[-1]}[{key}]" if parts else f"[{key}]"
            # Name the document too, so the error is easy to find in the file.
            if loc[:i] == ("documents",) and isinstance(raw, dict):
                try:
                    slug = raw["documents"][key].get("slug")
                except (IndexError, AttributeError, TypeError, KeyError):
                    slug = None
                if slug:
                    parts[-1] += f" ({slug})"
        else:
            parts.append(str(key))
    where = ".".join(parts) or "(top level)"
    msg = err["msg"].removeprefix("Value error, ")
    return f"{file_name}: {where}: {msg}"


def load_country_files(folder: Path | str = DEFAULT_RULES_DIR) -> list[CountryRules]:
    """Read and validate every *.json file in `folder`. Raises RulesError on any problem."""
    folder = Path(folder)
    files = sorted(folder.glob("*.json"))
    if not files:
        raise RulesError(f"no rule files (*.json) found in {folder}")

    countries: list[CountryRules] = []
    seen: dict[str, str] = {}  # slug -> file name it was first found in
    for path in files:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            raise RulesError(f"{path.name}: invalid JSON at line {e.lineno}: {e.msg}") from e
        try:
            country = CountryRules.model_validate(raw)
        except ValidationError as e:
            lines = [_format_error(path.name, raw, err) for err in e.errors()]
            raise RulesError("\n".join(lines)) from e

        for doc in country.documents:
            if doc.slug in seen:
                raise RulesError(
                    f"{path.name}: duplicate slug '{doc.slug}' (already in {seen[doc.slug]})"
                )
            seen[doc.slug] = path.name
        countries.append(country)
    return countries


def load_rules(folder: Path | str = DEFAULT_RULES_DIR) -> dict[str, Document]:
    """slug -> Document for every document in every rule file in `folder`."""
    return {doc.slug: doc for c in load_country_files(folder) for doc in c.documents}


# ------------------------------------------------- in-memory registry (startup)

# Filled by init_rules() at app startup; afterwards only set_document() changes one entry
# (an admin edited that rule in the database).
_countries: list[CountryRules] | None = None
_documents: dict[str, Document] | None = None


def init_rules(folder: Path | str = DEFAULT_RULES_DIR) -> None:
    """Load and validate all rules into memory. Call once at startup."""
    global _countries, _documents
    countries = load_country_files(folder)
    _countries = countries
    _documents = {doc.slug: doc for c in countries for doc in c.documents}


def _require_loaded() -> None:
    if _countries is None or _documents is None:
        raise RuntimeError("rules not loaded: call init_rules() first")


def get_countries() -> list[CountryRules]:
    _require_loaded()
    return _countries


def get_document(slug: str) -> Document:
    """The rules for one document. Raises KeyError if the slug is unknown."""
    _require_loaded()
    return _documents[slug]


def set_document(doc: Document) -> None:
    """Replace one document in the in-memory registry (after an admin edit of its rule).
    The country list is updated too, so /api/countries and get_document agree."""
    _require_loaded()
    if doc.slug not in _documents:
        raise KeyError(doc.slug)
    _documents[doc.slug] = doc
    for country in _countries:
        for i, d in enumerate(country.documents):
            if d.slug == doc.slug:
                country.documents[i] = doc