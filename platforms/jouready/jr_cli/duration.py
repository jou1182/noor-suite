"""The execution period (DUR-01): the booklet's stated duration against the proposal's.

Only a sentence that names the period ("مدة التنفيذ", "مدة المشروع", "مدة العقد", "فترة التنفيذ",
"execution period", "contract duration") counts, so a warranty or a maintenance period elsewhere
does not. Months count as 30 days and weeks as 7 for the comparison; the message keeps the words
each document used.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .docs import Document

_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_CONTEXT = re.compile(r"(مد[ةه]\s+(?:ال)?(?:تنفيذ|مشروع|عقد|إنجاز|انجاز)|فتر[ةه]\s+(?:ال)?تنفيذ"
                      r"|execution\s+period|contract\s+(?:duration|period)|completion\s+period)", re.IGNORECASE)
_AMOUNT = re.compile(r"\(?\s*(\d{1,4})\s*\)?\s*(شهر(?:اً|ًا|ا|ً)?|أشهر|اشهر|شهور|يوم(?:اً|ًا|ا|ً)?|أيام|ايام|أسبوع(?:اً|ًا|ا|ً)?|أسابيع|اسابيع"
                     r"|months?|days?|weeks?)", re.IGNORECASE)
_DAYS = {"شهر": 30, "أشهر": 30, "اشهر": 30, "شهور": 30, "month": 30, "يوم": 1, "أيام": 1, "ايام": 1, "day": 1,
         "أسبوع": 7, "أسابيع": 7, "اسابيع": 7, "week": 7}


@dataclass(frozen=True)
class Period:
    days: int
    words: str
    locator: str
    quote: str


def _unit_days(unit: str) -> int:
    u = unit.lower().rstrip("s").rstrip("اً").rstrip("ا")
    return _DAYS.get(u, _DAYS.get(unit, 30))


def period(document: Document) -> Period | None:
    """The first stated execution period in the document, or None."""
    for block in document.blocks:
        text = block.text.translate(_DIGITS)
        ctx = _CONTEXT.search(text)
        if not ctx:
            continue
        m = _AMOUNT.search(text, ctx.end()) or _AMOUNT.search(text)
        if not m:
            continue
        return Period(int(m.group(1)) * _unit_days(m.group(2)), f"{m.group(1)} {m.group(2)}", block.locator,
                      block.text)
    return None
