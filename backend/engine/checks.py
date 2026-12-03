"""Structured check results (CLAUDE.md rule 5): never a bare pass/fail.

A Check has a LEVEL: "pass", "warn" (usable, but the customer should know) or "fail" (the
photo must not be used as final). Used by cropping (refusals), the pipeline's verify step and
the photo quality checks.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

Level = Literal["pass", "warn", "fail"]
LEVELS: tuple[Level, ...] = ("pass", "warn", "fail")  # in order of severity


@dataclass(frozen=True)
class Check:
    id: str                  # stable machine name, e.g. "head_height_pct"
    level: Level
    value: Any               # what was measured (number, [w, h], text, dict ...)
    threshold: Any           # what it was compared with (number, [min, max], dict ...)
    message: str             # short, friendly; tells the customer what to do

    def __post_init__(self) -> None:
        if self.level not in LEVELS:
            raise ValueError(f"check {self.id}: level must be one of {LEVELS}, got {self.level!r}")

    @property
    def passed(self) -> bool:
        """True unless the check failed (a warning still counts as passed)."""
        return self.level != "fail"

    @classmethod
    def from_bool(cls, id: str, ok: bool, value: Any, threshold: Any, message: str) -> Check:
        """A two-level check (pass or fail), for the crop and verify steps."""
        return cls(id, "pass" if ok else "fail", value, threshold, message)

    def to_dict(self) -> dict:
        return {"id": self.id, "level": self.level, "passed": self.passed,
                "value": self.value, "threshold": self.threshold, "message": self.message}


def all_passed(checks: list[Check]) -> bool:
    return all(c.passed for c in checks)


def verdict(checks: list[Check]) -> Level:
    """The worst level among the checks ("pass" if there are none)."""
    return max((c.level for c in checks), key=LEVELS.index, default="pass")
