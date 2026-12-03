"""One structured check result (CLAUDE.md rule 5): never a bare pass/fail.

Used by cropping (refusals), the pipeline's verify step and, later, photo validation.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True)
class Check:
    id: str                  # stable machine name, e.g. "head_height_pct"
    passed: bool
    value: Any               # what was measured (number, [w, h], text ...)
    threshold: Any           # what it was compared with (number, [min, max] ...)
    message_for_user: str    # plain-language text, shown to the customer when it fails

    def to_dict(self) -> dict:
        return asdict(self)


def all_passed(checks: list[Check]) -> bool:
    return all(c.passed for c in checks)
