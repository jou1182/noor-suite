"""Extract Saudi Building Code references (FR-013): ``SBC 301``, ``SBC-304-2018``, ``الكود ٣٠١``.

Arabic-Indic and Eastern Arabic-Indic digits are normalised first. A reference is the
code number, plus the edition year when it is written. The check compares the set of
references required by the RFP with those cited in the proposal; it checks citations
only, not engineering compliance.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .docs import Document

_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_REF = re.compile(
    r"(?:\bSBC|الكود\s+السعودي(?:\s+للبناء)?|كود\s+البناء\s+السعودي)\s*[-‐–]?\s*(\d{3})(?:\s*[-‐–/]\s*((?:19|20)\d{2}))?",
    re.IGNORECASE)


@dataclass(frozen=True)
class Ref:
    code: str
    edition: str | None
    locator: str
    quote: str

    @property
    def key(self) -> str:
        return f"SBC {self.code}" + (f"-{self.edition}" if self.edition else "")


def normalise(text: str) -> str:
    return text.translate(_DIGITS)


def extract(document: Document) -> list[Ref]:
    found: list[Ref] = []
    for block in document.blocks:
        clean = normalise(block.text)
        for match in _REF.finditer(clean):
            found.append(Ref(match.group(1), match.group(2), block.locator, block.text[:300]))
    return found


def first_by_code(refs: list[Ref]) -> dict[str, Ref]:
    out: dict[str, Ref] = {}
    for ref in refs:
        out.setdefault(ref.code, ref)
    return out
