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


# International standards a booklet often names by number (STD-01). Each pattern gives the family and
# the designation; the key ignores spacing, dashes and the edition so "ASTM D-1557-12" == "ASTM D1557".
_STD = (
    ("ASTM", re.compile(r"\bASTM\s*([A-Z])\s*[-‐–]?\s*(\d{1,5})\b", re.IGNORECASE)),
    ("AASHTO", re.compile(r"\bAASHTO\s*([MT])\s*[-‐–]?\s*(\d{1,4})\b", re.IGNORECASE)),
    ("BS EN", re.compile(r"\bBS\s*EN\s*()(\d{2,5}(?:-\d{1,2})?)\b", re.IGNORECASE)),
    ("ISO", re.compile(r"\bISO\s*()(\d{3,5})\b", re.IGNORECASE)),
    ("NFPA", re.compile(r"\bNFPA\s*()(\d{1,4})\b", re.IGNORECASE)),
    ("ACI", re.compile(r"\bACI\s*()(\d{3}(?:\.\d)?)\b", re.IGNORECASE)),
    ("AWWA", re.compile(r"\bAWWA\s*([A-Z])\s*(\d{3})\b", re.IGNORECASE)),
)


@dataclass(frozen=True)
class Std:
    key: str
    locator: str
    quote: str


def standards(document: Document) -> dict[str, Std]:
    """Every international standard named in the document, first mention per designation."""
    found: dict[str, Std] = {}
    for block in document.blocks:
        clean = normalise(block.text)
        for family, pattern in _STD:
            for match in pattern.finditer(clean):
                key = f"{family} {match.group(1).upper()}{match.group(2)}"
                found.setdefault(key, Std(key, block.locator, block.text[:300]))
    return found
