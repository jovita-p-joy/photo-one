"""Copy the country rule files (engine/rules/*.json, already loaded by engine.rules) into the
countries / document_rules / document_rule_versions tables.

Orders reference document_rules rows and record the rule VERSION they were made with, so the
worker processes each photo with exactly that rule even if the file changes later.
Runs at API and worker start-up. Idempotent: an unchanged rule writes nothing; a changed
rule gets current_version + 1 and a new version row. is_active is NOT touched.

Once an admin has edited a rule (document_rules.updated_by is set) the DATABASE owns it: the
file no longer overwrites it at start-up (a warning is logged if they differ), and
refresh_cache() puts the database version into the in-memory registry instead.
"""
from __future__ import annotations

import logging

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.models import Country, DocumentRule, DocumentRuleVersion
from engine import rules
from engine.rules import Document

RULES_SYNC_LOCK = 7_001  # any fixed number, unique to this lock

log = logging.getLogger("photo_one.rules_sync")


def rule_json(doc: Document) -> dict:
    # mode="json": dates become strings, so the dict can go into JSONB and compare equal later.
    return doc.model_dump(mode="json")


def sync_rules(session: Session) -> None:
    # The API and the worker may start at the same moment: a transaction-level advisory lock
    # makes the second one wait, then see the first one's rows (no duplicate-insert error).
    session.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": RULES_SYNC_LOCK})
    for order, c in enumerate(rules.get_countries()):
        country = session.scalar(select(Country).where(Country.code == c.country_code))
        if country is None:
            country = Country(code=c.country_code, name=c.country_name, sort_order=order)
            session.add(country)
            session.flush()  # need country.id below
        else:
            country.name = c.country_name
        for doc in c.documents:
            data = rule_json(doc)
            row = session.scalar(select(DocumentRule).where(DocumentRule.slug == doc.slug))
            if row is None:
                row = DocumentRule(country_id=country.id, slug=doc.slug, doc_type=doc.doc_type,
                                   name=doc.name, rule=data, current_version=1,
                                   needs_confirmation=bool(doc.to_confirm))
                session.add(row)
                session.flush()
                session.add(DocumentRuleVersion(document_rule_id=row.id, version=1, rule=data,
                                                change_note="initial import from rule file"))
            elif row.updated_by is not None:
                if row.rule != data:
                    log.warning("rule file for %s differs from the admin-edited rule in the database; "
                                "keeping the database version", doc.slug)
            elif row.rule != data:
                row.current_version += 1
                row.rule, row.name, row.doc_type = data, doc.name, doc.doc_type
                row.needs_confirmation = bool(doc.to_confirm)
                session.add(DocumentRuleVersion(document_rule_id=row.id, version=row.current_version,
                                                rule=data, change_note="rule file changed"))
    session.commit()


def refresh_cache(session: Session) -> None:
    """Load admin-edited rules from the database into the in-memory registry."""
    for row in session.scalars(select(DocumentRule).where(DocumentRule.updated_by.is_not(None))):
        try:
            rules.set_document(Document.model_validate(row.rule))
        except KeyError:
            pass  # a document that is no longer in any rule file: nothing to replace

