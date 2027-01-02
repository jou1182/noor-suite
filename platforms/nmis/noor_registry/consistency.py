"""Cross-file consistency checks between the booklet and the proposal, by code, at no model cost.

The owner's decision D-46 came from a real review where trimming hid a 20-versus-30-month clash and a
city copied from an old proposal. These checks run on the whole text before anything is trimmed:

* durations: every project duration in the proposal against the booklet's;
* cities: Saudi cities named in the proposal that the booklet never names (copy-paste from old work);
* placeholders: template leftovers (XXX, [اسم المشروع], ....., TBD, lorem).
"""

from __future__ import annotations

import re
from collections import Counter

from .booklet import ARABIC_DIGITS, normalize

MONTH = re.compile(r"\(?\s*(\d{1,3})\s*\)?\s*(شهر|شهرا|شهور|اشهر|أشهر|month|months)", re.I)
DAY = re.compile(r"\(?\s*(\d{2,4})\s*\)?\s*(يوم|يوما|ايام|أيام|day|days)", re.I)
DURATION_CONTEXT = re.compile(r"(مد[هة]|تنفيذ|المشروع|العقد|duration|complet|period|within|programme|program)", re.I)

CITIES = ("الرياض", "جده", "مكه", "المدينه المنوره", "الدمام", "الخبر", "الظهران", "الاحساء", "الجبيل", "القطيف",
          "الطائف", "تبوك", "ابها", "خميس مشيط", "جازان", "نجران", "الباحه", "حائل", "بريده", "عنيزه", "القصيم",
          "سكاكا", "الجوف", "عرعر", "ينبع", "رابغ", "الخرج", "المجمعه", "الزلفي", "حفر الباطن", "القريات", "بيشه",
          "الدوادمي", "شقراء", "وادي الدواسر", "العلا", "نيوم", "القنفذه", "صبيا", "محايل", "بقيق", "رأس تنوره")

CITIES_EN = ("Riyadh", "Jeddah", "Makkah", "Mecca", "Madinah", "Medina", "Dammam", "Khobar", "Dhahran", "Al Ahsa",
             "Hofuf", "Jubail", "Qatif", "Taif", "Tabuk", "Abha", "Khamis Mushait", "Jazan", "Jizan", "Najran", "Al Baha",
             "Hail", "Buraydah", "Unaizah", "Qassim", "Sakaka", "Al Jouf", "Arar", "Yanbu", "Rabigh", "Al Kharj",
             "Majmaah", "Zulfi", "Hafr Al Batin", "Qurayyat", "Bisha", "Dawadmi", "Al Ula", "AlUla", "NEOM", "Dhurma",
             "Muzahmiyah", "Qunfudhah", "Sabya", "Abqaiq", "Ras Tanura")
PLACEHOLDER = re.compile(r"(X{3,}|x{3,}|\[[^\]]{0,40}(اسم|name|project|مشروع|تاريخ|date)[^\]]{0,40}\]|\.{5,}|_{5,}|"
                         r"\bTBD\b|\bTBC\b|lorem ipsum|<[^>]{0,30}(اسم|name)[^>]{0,30}>|اسم المشروع هنا)", re.I)


def _months(text: str) -> Counter:
    out = Counter()
    for line in text.translate(ARABIC_DIGITS).splitlines():
        if not DURATION_CONTEXT.search(line):
            continue
        out.update(int(m.group(1)) for m in MONTH.finditer(line) if 1 <= int(m.group(1)) <= 120)
        out.update(round(int(m.group(1)) / 30) for m in DAY.finditer(line) if 60 <= int(m.group(1)) <= 3650)
    return out


def _snippet(text: str, needle: str, width: int = 70) -> str:
    i = text.find(needle)
    if i < 0:
        return ""
    return " ".join(text[max(0, i - width):i + len(needle) + width].split())


def check(booklet_text: str, proposal_text: str) -> list[dict]:
    """Findings with a kind, a severity (high/medium), what was seen and where to look."""
    findings: list[dict] = []
    b_months, p_months = _months(booklet_text), _months(proposal_text)
    if b_months and p_months:
        main = b_months.most_common(1)[0][0]
        for value, n in sorted(p_months.items()):
            if value != main and value not in b_months:
                findings.append({"kind": "duration", "severity": "high",
                                 "text": f"العرض فيه مدة {value} شهر ({n} مرة) والكراسة مدتها {main} شهر.",
                                 "where": "ابحث في العرض عن «" + str(value) + "» جنب كلمة المدة أو التنفيذ."})
    nb, np_ = normalize(booklet_text), normalize(proposal_text)
    for city in CITIES:
        c = normalize(city)
        # Whole word, with the usual attached prefixes (وبالرياض، للمدينه): a bare substring test read
        # «الخبره» (expertise) as the city الخبر and «العلاقه» as العلا.
        pat = re.compile(r"(?<!\w)(?:و|ف)?(?:ب|ك|ل)?" + re.escape(c) + r"(?!\w)")
        if pat.search(np_) and not pat.search(nb):
            findings.append({"kind": "city", "severity": "high",
                             "text": f"العرض بيذكر «{city}» والكراسة مش بتذكرها؛ غالبًا منسوخة من عرض قديم.",
                             "where": _snippet(proposal_text, city) or _snippet(np_, c)})
    lb, lp = booklet_text.lower(), proposal_text.lower()
    for city in CITIES_EN:
        pat = re.compile(r"\b" + re.escape(city.lower()) + r"\b")
        if pat.search(lp) and not pat.search(lb):
            findings.append({"kind": "city", "severity": "high",
                             "text": f"العرض بيذكر «{city}» والكراسة مش بتذكرها؛ غالبًا منسوخة من عرض قديم.",
                             "where": _snippet(proposal_text, city)})
    seen = set()
    for m in PLACEHOLDER.finditer(proposal_text):
        token = m.group(0)[:40]
        if token in seen:
            continue
        seen.add(token)
        findings.append({"kind": "placeholder", "severity": "medium",
                         "text": f"بقايا قالب في العرض: «{token}».", "where": _snippet(proposal_text, m.group(0))})
        if len(seen) >= 12:
            break
    return findings
