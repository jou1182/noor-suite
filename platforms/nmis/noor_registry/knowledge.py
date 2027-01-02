"""Al-Noor knowledge layer: what stays the company's own even when everyone has AI.

* Activity plan: ATPAS codes registry (``codes_registry.json``, the format of the owner's
  ATPAS repo) read from ``NOOR_ATPAS_CONTENT_DIR``; the tender's project type picks the
  activities, ordered by ``sequence_order`` with their dependencies pulled in.
* Standards by sector: the reference table of the owner's JoUReady review constitution
  (v3.1, section "مرجع الأكواد حسب القطاع"): names of standards only, never clause text.
* Evidence vault: certificates, CVs, past projects, with expiry, kept in ``knowledge.sqlite``
  beside the registry database. Rows carry ``data_class`` (constitution 3.1.0, clause 4).
* Lessons: what earlier reviews found and what the people decided, counted per criterion.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
from collections import Counter
from datetime import date
from pathlib import Path

KB_FILENAME = "knowledge.sqlite"

# Project type (registry) -> ATPAS registry project_ids, and sectors for the standards table.
PROJECT_MAP = {
    "water_network": {"registry": ("water_supply", "water_transmission"), "sectors": ("water", "infra", "safety")},
    "sewer_network": {"registry": ("wastewater",), "sectors": ("water", "infra", "safety")},
    "storm_network": {"registry": ("wastewater",), "sectors": ("water", "infra", "safety")},
    "roads": {"registry": ("asphalt", "road_maintenance"), "sectors": ("roads", "infra", "safety")},
    "buildings": {"registry": ("general_construction",), "sectors": ("buildings", "mep", "safety")},
}

# Words in a tender title that point to a project type (checked in this order; the first that fits wins).
TITLE_TYPES = (
    ("storm_network", ("سيول", "تصريف الامطار", "تصريف مياه الامطار", "درء", "storm", "drainage")),
    ("sewer_network", ("صرف صحي", "الصرف الصحي", "مجاري", "sewer", "wastewater")),
    ("water_network", ("مياه", "شبكة المياه", "خطوط نقل", "water")),
    ("roads", ("طرق", "طريق", "سفلت", "اسفلت", "رصف", "road", "asphalt")),
    ("buildings", ("مبنى", "مباني", "انشاء مبنى", "مدرسة", "مستشفى", "building")),
)


def type_from_title(title: str | None) -> str | None:
    """The project type a tender title most likely means, or ``None`` when no word fits."""
    from .booklet import normalize
    t = normalize(title or "").lower()
    for kind, words in TITLE_TYPES:
        if any(normalize(w).lower() in t for w in words):
            return kind
    return None


# Source: JoUReady review constitution v3.1 (owner's repo), table "مرجع الأكواد حسب القطاع".
# The table is for checking that a proposal cites consistent standards; editions and clauses
# come from the booklet, never from memory.
STANDARDS = {
    "infra": ("البنية التحتية العامة", ("SBC", "AASHTO", "ASTM", "ACI", "PCI")),
    "water": ("المياه والصرف الصحي", ("AWWA", "WEF", "BS EN 752", "NWC Standards")),
    "roads": ("الطرق والنقل", ("AASHTO", "SBC-501", "MOT Standards", "Aramco Standards")),
    "buildings": ("المباني والإنشاءات", ("SBC 301–304", "ACI 318", "AISC", "IBC")),
    "mep": ("الكهروميكانيكال", ("IEEE", "NFPA", "ASHRAE", "NEC", "IEC")),
    "safety": ("السلامة", ("OSHA", "NFPA", "SBC 801", "NEBOSH Standards")),
}
STANDARDS_SOURCE = "جدول «مرجع الأكواد حسب القطاع» في دستور مراجعة JoUReady 3.1"

# Company assets used in every tender (owner request 2026-12-30), grouped as the owner listed them.
EVIDENCE_GROUPS = {
    "company": ("مستندات الشركة الثابتة", (
        ("cr", "السجل التجاري"), ("zakat", "شهادة الزكاة والدخل"), ("vat", "شهادة ضريبة القيمة المضافة"),
        ("classification", "تصنيف المقاولين"), ("chamber", "شهادة الغرفة التجارية"),
        ("saudization", "شهادة السعودة"), ("gosi", "شهادة التأمينات الاجتماعية"))),
    "quality": ("شهادات الجودة والسلامة", (
        ("iso", "شهادة ISO"), ("hse", "شهادة أمن وسلامة"))),
    "experience": ("الخبرة والفريق", (
        ("experience", "شهادة خبرة"), ("cv", "سيرة ذاتية"))),
    "projects": ("المشاريع", (
        ("project_similar", "مشروع مماثل"), ("project_completed", "مشروع مكتمل"),
        ("project_ongoing", "مشروع جارٍ"))),
    "other": ("أخرى", (("other", "مستند آخر"),)),
}
EVIDENCE_KINDS = {k: label for _, (_, items) in EVIDENCE_GROUPS.items() for k, label in items}
KIND_GROUP = {k: g for g, (_, items) in EVIDENCE_GROUPS.items() for k, _ in items}
# Expected in every tender submission; the tender page lists what is missing or expires before closing.
ALWAYS_REQUIRED = ("cr", "zakat", "vat", "classification", "chamber", "saudization", "gosi")
SECTOR_LABELS = {key: label for key, (label, _) in STANDARDS.items()}

def sample_vault(today: date) -> list[tuple[str, str, str | None, str | None]]:
    """Invented company assets that show how the vault works (kind, title, sector, valid until).

    Dates are set from ``today`` so the sample always has live, soon-to-expire and expired items.
    """
    def ahead(days: int) -> str:
        return date.fromordinal(today.toordinal() + days).isoformat()
    return [
        ("cr", "السجل التجاري (عينة)", None, ahead(220)), ("zakat", "شهادة الزكاة والدخل (عينة)", None, ahead(40)),
        ("vat", "شهادة ضريبة القيمة المضافة (عينة)", None, ahead(365)),
        ("classification", "شهادة تصنيف المقاولين (عينة)", None, ahead(300)),
        ("chamber", "شهادة الغرفة التجارية (عينة)", None, ahead(25)),
        ("saudization", "شهادة السعودة (عينة)", None, ahead(120)),
        ("gosi", "شهادة التأمينات الاجتماعية (عينة)", None, ahead(-5)),
        ("iso", "ISO 9001:2015 (عينة)", None, ahead(400)), ("hse", "ISO 45001 السلامة (عينة)", None, ahead(380)),
        ("cv", "م. أحمد سالم - مدير مشروع (16 سنة) (عينة)", None, None),
        ("cv", "م. خالد عمر - مهندس موقع (9 سنوات) (عينة)", None, None),
        ("cv", "م. سعيد - مسؤول سلامة HSE (7 سنوات) (عينة)", None, None),
        ("cv", "م. منى - مهندسة تخطيط Primavera (11 سنة) (عينة)", None, None),
        ("project_similar", "شبكة مياه حي مصطنع ألف (عينة)", "water", None),
        ("project_completed", "شبكة صرف صحي مخطط مصطنع باء (عينة)", "water", None),
        ("project_ongoing", "تصريف سيول طريق مصطنع جيم (عينة)", "water", None),
    ]

SCHEMA = """
CREATE TABLE IF NOT EXISTS evidence (
    evidence_id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    title TEXT NOT NULL,
    issuer TEXT,
    sector TEXT,
    valid_until TEXT,
    file_name TEXT,
    data_class TEXT NOT NULL CHECK (data_class IN ('synthetic', 'real')),
    added_by TEXT NOT NULL,
    added_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ai_runs (
    run_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tender_id TEXT NOT NULL,
    task TEXT NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    tokens_in INTEGER NOT NULL,
    tokens_out INTEGER NOT NULL,
    usd REAL NOT NULL,
    measured INTEGER NOT NULL,
    ran_by TEXT NOT NULL,
    ran_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS outcomes (
    tender_id TEXT PRIMARY KEY,
    result TEXT NOT NULL CHECK (result IN ('won', 'lost', 'withdrawn', 'cancelled')),
    winner TEXT,
    our_rank INTEGER,
    lesson TEXT,
    recorded_by TEXT NOT NULL,
    recorded_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS marks (
    tender_id TEXT NOT NULL,
    item_id TEXT NOT NULL,
    score INTEGER,
    status TEXT,
    note TEXT,
    marked_by TEXT NOT NULL,
    marked_at TEXT NOT NULL,
    PRIMARY KEY (tender_id, item_id)
);
CREATE TABLE IF NOT EXISTS ai_notes (
    note_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tender_id TEXT NOT NULL,
    rfp_name TEXT NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    text TEXT NOT NULL,
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""


ENTITIES = {"self": "الشركة نفسها", "sister": "شركة شقيقة", "parent": "الشركة الأم"}
_ADDED_COLUMNS = (("evidence", "entity", "TEXT NOT NULL DEFAULT 'self'"), ("evidence", "sha256", "TEXT"))


def open_kb(data_dir) -> sqlite3.Connection:
    conn = sqlite3.connect(str(Path(data_dir) / KB_FILENAME))
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    for table, column, decl in _ADDED_COLUMNS:   # columns added after the first release: add in place
        have = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}  # noqa: S608 - fixed names
        if column not in have:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")
    return conn


# ---------------------------------------------------------------- activity plan

def _registry_path() -> Path | None:
    folder = os.environ.get("NOOR_ATPAS_CONTENT_DIR")
    if not folder:
        return None
    path = Path(folder) / "codes_registry.json"
    return path if path.is_file() else None


def load_registry() -> dict:
    path = _registry_path()
    if path is None:
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    codes = data.get("codes") if isinstance(data, dict) else None
    return codes if isinstance(codes, dict) else {}


def activity_plan(project_type: str | None) -> list[dict]:
    """Active registry codes for the project type, dependencies first, in sequence order."""
    codes = load_registry()
    wanted = set(PROJECT_MAP.get(project_type or "", {}).get("registry", ()))
    if not codes or not wanted:
        return []
    chosen = {cid for cid, c in codes.items()
              if c.get("status", "active") == "active" and wanted & set(c.get("project_ids", []))}
    pending = list(chosen)
    while pending:  # pull in dependencies, whatever their project list says
        for dep in codes.get(pending.pop(), {}).get("dependencies", []) or []:
            if dep in codes and dep not in chosen:
                chosen.add(dep)
                pending.append(dep)
    rows = [{"code_id": cid, "name": codes[cid].get("activity_name_ar") or cid,
             "category": str(codes[cid].get("category", "")),
             "order": codes[cid].get("sequence_order", 9999),
             "dependencies": codes[cid].get("dependencies", []) or [],
             "pages": codes[cid].get("page_count")} for cid in chosen]
    return sorted(rows, key=lambda r: (r["order"], r["code_id"]))


def plan_categories(plan: list[dict], licensed: set[str]) -> list[str]:
    """Build codes (activities.json keys) that the plan covers and the content licenses."""
    seen: list[str] = []
    for row in plan:
        if row["category"] in licensed and row["category"] not in seen:
            seen.append(row["category"])
    return seen


# The Saudi Building Code parts by number and title, as SASO lists them in its SBC inspection guide.
SBC_PARTS = {
    "201": "الكود العام (Saudi Building Code-General)", "301": "كود الأحمال (Saudi Loading Code)",
    "302": "كود الإنشاء (Saudi Construction Code)", "303": "كود التربة والأساسات (Soils & Foundation)",
    "304": "كود المنشآت الخرسانية (Concrete Structures)", "305": "كود منشآت المباني (Masonry Structures)",
    "306": "كود المنشآت المعدنية (Steel Structures)", "401": "الكود الكهربائي (Electrical)",
    "501": "الكود الميكانيكي (Mechanical)", "601": "كود ترشيد الطاقة للمباني غير السكنية (Energy – Commercial)",
    "602": "كود ترشيد الطاقة للمباني السكنية (Energy – Low Rise)", "701": "الكود الصحي (Sanitary)",
    "702": "كود الصرف الصحي الخاص (Private Sewage Disposal)", "801": "كود الحماية من الحرائق (Fire)",
    "901": "كود المباني القائمة (Existing Building)", "1001": "كود المباني الخضراء (Green Building)",
    "1101": "كود المباني السكنية (Residential)", "1102": "كود المباني السكنية (Residential)",
}
SBC_SOURCE = "قائمة أجزاء كود البناء السعودي في دليل الفحص من هيئة المواصفات (SASO)"
# Which SBC parts each project type usually touches; the booklet's own list always wins.
SBC_BY_PROJECT = {
    "water_network": ("301", "303", "304", "701"), "sewer_network": ("301", "303", "304", "701", "702"),
    "storm_network": ("301", "303", "304", "701"), "roads": ("301", "303", "304"),
    "buildings": ("201", "301", "302", "303", "304", "305", "306", "401", "501", "601", "701", "801", "1001"),
}
LIBRARY_NOTES = (
    "جدول القطاعات في دستور المراجعة 3.1 حاطط SBC-501 تحت الطرق، لكن SBC 501 هو الكود الميكانيكي حسب قائمة SASO؛"
    " مشاريع الطرق بتتبع كود الطرق السعودي (SHC) ومواصفات الجهة.",
)


def standards_for(project_type: str | None) -> list[tuple[str, tuple[str, ...]]]:
    rows = [STANDARDS[s] for s in PROJECT_MAP.get(project_type or "", {}).get("sectors", ())]
    parts = SBC_BY_PROJECT.get(project_type or "")
    if parts:
        rows.insert(0, ("كود البناء السعودي", tuple(f"SBC {p} {SBC_PARTS[p].split(' (')[0]}" for p in parts)))
    if project_type == "roads":
        rows.insert(1, ("الطرق", ("كود الطرق السعودي SHC", "مواصفات الجهة المالكة")))
    return rows


# ---------------------------------------------------------------- evidence vault

def evidence_rows(conn, sector: str | None = None):
    rows = conn.execute("SELECT * FROM evidence ORDER BY kind, title").fetchall()
    today = date.today().isoformat()
    out = []
    for r in rows:
        if sector and r["sector"] and r["sector"] not in sector:
            continue
        expired = bool(r["valid_until"] and r["valid_until"] < today)
        soon = bool(r["valid_until"] and not expired and _days(today, r["valid_until"]) <= 60)
        out.append({**dict(r), "expired": expired, "soon": soon,
                    "kind_label": EVIDENCE_KINDS.get(r["kind"], r["kind"]),
                    "sector_label": SECTOR_LABELS.get(r["sector"] or "", "عام")})
    return out


def _days(a: str, b: str) -> int:
    return (date.fromisoformat(b) - date.fromisoformat(a)).days


DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def matching_evidence(conn, project_type: str | None):
    sectors = PROJECT_MAP.get(project_type or "", {}).get("sectors", ())
    return [r for r in evidence_rows(conn) if not r["sector"] or r["sector"] in sectors]


# ---------------------------------------------------------------- lessons

def lessons(registry_conn) -> list[dict]:
    """Per criterion: in how many tenders a gap was raised, and what people decided."""
    rows = registry_conn.execute(
        "SELECT criterion_id, COUNT(DISTINCT tender_id) AS tenders, COUNT(*) AS raised,"
        " SUM(state = 'task_created') AS tasks, SUM(state = 'rejected') AS rejected,"
        " MAX(summary) AS summary FROM gap_proposals GROUP BY criterion_id"
        " ORDER BY tenders DESC, raised DESC").fetchall()
    return [dict(r) for r in rows]


def lessons_by_criterion(registry_conn) -> dict[str, dict]:
    return {row["criterion_id"]: row for row in lessons(registry_conn)}


# ---------------------------------------------------------------- per-tender intelligence

def asset_check(kb, closing_at: str | None, project_type: str | None) -> dict:
    """Which always-required company documents are missing, expired, or expire before closing."""
    rows = evidence_rows(kb)
    closing = (closing_at or "")[:10] or None
    by_kind: dict[str, list] = {}
    for r in rows:
        by_kind.setdefault(r["kind"], []).append(r)
    missing = [EVIDENCE_KINDS[k] for k in ALWAYS_REQUIRED if k not in by_kind]
    expiring = [r for r in rows if r["valid_until"] and closing and r["valid_until"] < closing]
    sectors = PROJECT_MAP.get(project_type or "", {}).get("sectors", ())
    projects = [r for r in rows if KIND_GROUP.get(r["kind"]) == "projects"
                and (not r["sector"] or r["sector"] in sectors)]
    cvs = [r for r in rows if r["kind"] == "cv" and (not r["sector"] or r["sector"] in sectors)]
    return {"missing": missing, "expiring": expiring, "projects": projects, "cvs": cvs}


def go_no_go(registry_conn, kb, tender) -> dict:
    """A transparent first score for "should we bid?": each factor says what it saw.

    It advises; the decision stays the person's (recorded in approvals)."""
    from datetime import datetime
    factors = []
    score = 0
    closing = (tender["closing_at"] or "")[:10]
    if closing and DATE_RE.match(closing):
        days = (date.fromisoformat(closing) - date.today()).days
        pts = 25 if days >= 21 else 15 if days >= 10 else 5 if days >= 3 else 0
        factors.append((pts, 25, f"الوقت المتبقي {days} يوم" if days >= 0 else "الموعد انتهى"))
    else:
        pts = 10
        factors.append((pts, 25, "موعد الإغلاق مش معروف"))
    score += pts
    check = asset_check(kb, tender["closing_at"], tender["project_type"])
    pts = 20 if not check["missing"] and not check["expiring"] else 10 if len(check["missing"]) <= 2 else 0
    factors.append((pts, 20, "مستندات الشركة كاملة وسارية" if pts == 20 else
                    f"مستندات ناقصة أو هتنتهي: {len(check['missing']) + len(check['expiring'])}"))
    score += pts
    n_proj = len(check["projects"])
    pts = 25 if n_proj >= 3 else 15 if n_proj >= 1 else 0
    factors.append((pts, 25, f"مشاريع مماثلة في الخزنة: {n_proj}"))
    score += pts
    load = registry_conn.execute("SELECT COUNT(*) FROM tenders WHERE status = 'accepted'").fetchone()[0]
    pts = 15 if load <= 3 else 8 if load <= 6 else 0
    factors.append((pts, 15, f"منافسات شغالة دلوقتي: {load}"))
    score += pts
    ids = [r[0] for r in registry_conn.execute(
        "SELECT tender_id FROM tenders WHERE project_type = ? AND tender_id != ?",
        (tender["project_type"], tender["tender_id"]))] if tender["project_type"] else []
    same = len(ids)
    marks = ",".join("?" * len(ids))  # only "?" placeholders; values are bound
    won = sum(1 for (res,) in kb.execute(f"SELECT result FROM outcomes WHERE tender_id IN ({marks})",  # noqa: S608
                                         ids) if res == "won") if ids else 0
    pts = 15 if won else 8 if same else 5
    factors.append((pts, 15, f"منافسات سابقة من نفس النوع: {same}، كسبنا منها: {won}"))
    score += pts
    verdict = "ادخل" if score >= 70 else "ادرسها كويس" if score >= 45 else "الأرجح لأ"
    return {"score": score, "verdict": verdict, "factors": factors,
            "at": datetime.now().strftime("%Y-%m-%d")}


def clarification_questions(registry_conn, tender_id: str, analysis: dict | None,
                            regs: dict | None = None) -> list[str]:
    """Draft questions to send to the issuing entity before the inquiry deadline.

    Only what the booklet itself leaves unclear. A JoUReady gap is in our own proposal, so it goes to
    the closing pack and the team, never to the client.
    """
    qs: list[str] = []
    if regs:
        total = regs.get("weight_total") or 0
        if regs.get("criteria") and abs(total - 100) > 0.01:
            qs.append(f"مجموع أوزان معايير التقييم الفني في الكراسة {total:g} وليس 100؛ نرجو توضيح الأوزان المعتمدة.")
        if not regs.get("criteria"):
            qs.append("نرجو تزويدنا بجدول معايير التقييم الفني وأوزانها، لعدم وروده بشكل واضح في الكراسة.")
        if regs.get("passing_mark") is None:
            qs.append("نرجو تأكيد الحد الأدنى للدرجة الفنية المطلوبة للتأهل للتقييم المالي.")
        if "period" in regs and not regs.get("period"):
            qs.append("نرجو تأكيد مدة تنفيذ المشروع المعتمدة، لعدم ورودها صراحة في الكراسة.")
    if analysis is not None:
        result = analysis.get("result", {})
        if not result.get("sbc_refs"):
            qs.append("نرجو تحديد إصدارات كود البناء السعودي والمواصفات المعتمدة لهذا المشروع، لعدم ذكرها في الكراسة.")
        if not result.get("dates") and not (regs and "period" in regs):
            qs.append("نرجو تأكيد مدة التنفيذ وتاريخ بدء الأعمال المتوقع، لعدم ورودهما في الكراسة.")
    return qs[:12]


# The technical proposal's section skeleton, the way the company's proposal folders are numbered
# (0.x compliance letters ... 6.x organization). Each section lists the stems that send a booklet
# criterion to it; stems match the normalized Arabic (ة→ه, أ→ا).
PROPOSAL_SKELETON = [
    ("0", "خطابات الالتزام والمستندات النظامية", ("التزام", "خطاب", "اقرار", "تعهد", "نظامي", "سجل", "زكا", "تصنيف")),
    ("1", "الأعمال الهندسية والتصميم", ("تصميم", "هندس", "دراس", "مسح", "رسوم", "مخطط")),
    ("2", "المشتريات والمواد والموردين", ("مشتري", "مواد", "مورد", "توريد", "محتوى محلي", "محلي")),
    ("3", "منهجية التنفيذ والإنشاء", ("منهجي", "تنفيذ", "انشاء", "اسلوب", "طريق", "معدات", "اعمال")),
    ("4", "خطط الجودة والسلامة والبيئة والمخاطر", ("جود", "سلام", "بيئ", "مخاطر", "صحة", "طوارئ")),
    ("5", "البرنامج الزمني والسرد", ("زمني", "جدول", "برنامج", "مد", "مراحل")),
    ("6", "الهيكل التنظيمي والكوادر والخبرات", ("تنظيمي", "كوادر", "فريق", "خبر", "سير", "مؤهل", "مشاريع مماثل",
                                                  "سابق")),
]


def compliance_matrix(regs: dict | None, outline: list[dict] | None) -> list[dict]:
    """Every booklet requirement with the proposal section that answers it (D-51 compliance matrix)."""
    section_of = {}
    for sec in outline or []:
        for i in sec["items"]:
            section_of[i["id"]] = f"{sec['no']}.x {sec['title']}"
    return [{"id": r["id"], "type": r["type"], "text": r["text"],
             "section": section_of.get(r.get("criterion"), "0.x خطابات الالتزام والمستندات النظامية"
                                        if r["type"] in ("M", "D") else "3.x منهجية التنفيذ والإنشاء")}
            for r in (regs or {}).get("requirements", [])]


def section_of_text(text: str) -> str:
    """The proposal skeleton section (its number) whose words fit ``text`` best; method (3) when none does."""
    from .booklet import normalize
    t = normalize(text)
    best, hits = "3", 0
    for no, _title, stems in PROPOSAL_SKELETON:
        n = sum(1 for stem in stems if normalize(stem) in t)
        if n > hits:
            best, hits = no, n
    return best


def proposal_context(regs: dict | None, project_type: str | None, codes: list[str],
                     library: dict, staffing: list[dict] | None = None,
                     projects: list[dict] | None = None) -> dict:
    """What ATPAS needs to lay the proposal out the way the evaluator reads it.

    The proposal follows the skeleton sections; each section lists the booklet criteria it answers
    (with weights) and carries the library activities that fit it. Codes and standards come from the
    Saudi codes library for the project type plus every code the booklet itself names; the
    compliance matrix sends each requirement to its section.
    """
    outline = proposal_outline((regs or {}).get("criteria", []))
    by_section: dict[str, list[str]] = {no: [] for no, _t, _s in PROPOSAL_SKELETON}
    for code in codes:
        item = library.get(code) or {}
        by_section[section_of_text(item.get("title", ""))].append(code)
    sections = [{"no": sec["no"], "title": sec["title"], "weight": sec["weight"],
                 "criteria": [{"id": i["id"], "name": i["name"], "weight": i["weight"]} for i in sec["items"]],
                 "activities": by_section.get(sec["no"], [])} for sec in outline]
    named = [f"SBC {p} {SBC_PARTS.get(p, '').split(' (')[0]}".strip() for p in (regs or {}).get("codes") or []]
    return {"schema": "noor.proposal-context/v1",
            "sections": sections,
            "standards": [{"area": area, "codes": list(items)} for area, items in standards_for(project_type)],
            "booklet_codes": named,
            "matrix": compliance_matrix(regs, outline),
            "pass_mark": (regs or {}).get("passing_mark"),
            "weight_total": (regs or {}).get("weight_total"),
            "period": (regs or {}).get("period"),
            # Section 6 (team and experience) from the company vault: who fills each booklet role, and
            # the similar, completed and ongoing projects for this project type.
            "team": [{"role": t["role"], "years": t.get("years"), "cv": (t.get("cvs") or [None])[0],
                      "status": t["status"]} for t in staffing or []],
            "projects": [{"title": p["title"], "kind": EVIDENCE_KINDS.get(p["kind"], p["kind"])}
                         for p in (projects or [])][:15],
            # Section 5 (programme): the registry's execution sequence for the chosen activities.
            "phases": _phases(project_type, codes),
            # Section 4: skeletons for the plans the booklet scores (quality, safety, risk...), so the
            # proposal carries their headings even before the team writes them.
            "plans": _scored_plans(regs)}


def _scored_plans(regs: dict | None) -> list[dict]:
    from .booklet import normalize
    names = normalize(" ".join(c["name"] for c in (regs or {}).get("criteria", [])))
    return [{"title": title, "heads": list(heads), "section": section_of_text(title)}
            for stem, (title, heads) in PLAN_SKELETONS.items() if normalize(stem) in names]


def _phases(project_type: str | None, codes: list[str]) -> list[dict]:
    """The activities the proposal carries, in the registry's sequence, each with what it follows."""
    plan = [r for r in activity_plan(project_type) if r["category"] in set(codes)]
    names = {r["code_id"]: r["name"].replace(" (عينة)", "") for r in activity_plan(project_type)}
    out, step = [], 0
    last_order = None
    for r in plan:
        if r["order"] != last_order:
            step += 1
            last_order = r["order"]
        out.append({"step": step, "name": names[r["code_id"]],
                    "after": "، ".join(names.get(d, d) for d in r["dependencies"]) or "—"})
    return out


def proposal_outline(criteria: list[dict]) -> list[dict]:
    """Send every booklet criterion to the proposal section that answers it, with its weight.

    A criterion that fits no section goes to section 3 (method), where most scored narrative lives,
    and is flagged so the proposal manager places it by hand.
    """
    from .booklet import normalize
    sections = [{"no": no, "title": title, "stems": stems, "items": [], "weight": 0.0}
                for no, title, stems in PROPOSAL_SKELETON]
    for c in criteria or []:
        text = normalize(f"{c.get('group', '')} {c.get('name', '')}")
        best, hits = None, 0
        for s in sections:
            n = sum(1 for stem in s["stems"] if normalize(stem) in text)
            if n > hits:
                best, hits = s, n
        target = best or sections[3]
        target["items"].append({"id": c.get("id"), "name": c.get("name"), "weight": c.get("weight") or 0,
                                "guessed": best is None})
        target["weight"] += float(c.get("weight") or 0)
    for s in sections:
        s.pop("stems")
    return sections


ROLE_STEMS = {   # Arabic and English titles for the same role (the owner's D-40 synonym dictionary)
    "مدير المشروع": ("مدير مشروع", "مدير المشروع", "project manager", "pm "),
    "مهندس موقع": ("مهندس موقع", "مهندس الموقع", "مهندس تنفيذ", "site engineer", "resident engineer"),
    "مهندس تخطيط": ("تخطيط", "جدول زمني", "برايمافيرا", "primavera", "planning", "planner", "scheduler"),
    "مهندس جودة": ("مهندس جود", "مسؤول جود", "مدير جود", "qa/qc", "qaqc", "quality"),
    "مسؤول سلامة": ("سلام", "hse", "safety"),
    "مساح": ("مساح", "مسح", "surveyor", "survey"),
    "مهندس كهرباء": ("كهرب", "electrical"),
    "مهندس ميكانيكا": ("ميكانيك", "mechanical"),
    "مراقب": ("مراقب", "inspector", "supervisor", "foreman"),
}
LEADERSHIP = {"مدير المشروع"}
LEAD_MIN_YEARS = 10      # the owner's D-42: leadership roles need at least 10 years
YEARS = re.compile(r"(\d{1,2})\s*(?:سنه|سنوات|سنين|عام|اعوام|\+?\s*years?|yrs?|y\b)", re.I)


# Words that contain a role stem but name an activity, not a person: «مراقبة الجودة» is monitoring.
NOT_A_ROLE = ("مراقبه",)


def _roles_in(text: str) -> set[str]:
    from .booklet import normalize
    t = normalize(text).lower()
    for word in NOT_A_ROLE:
        t = t.replace(word, " ")
    return {role for role, stems in ROLE_STEMS.items() if any(normalize(s).lower() in t for s in stems)}


def staffing_match(regs: dict | None, cvs: list) -> list[dict]:
    """Booklet staffing asks (role + years) against the CVs in the vault, with the words to stress.

    CV titles follow the company's naming, "name - role". Nothing here rewrites a CV: it says which
    CV fills which ask and which booklet words that CV should carry for this tender.
    """
    from .booklet import normalize
    asks: dict[str, dict] = {}
    for r in (regs or {}).get("requirements", []):
        text = r.get("text", "")
        for role in _roles_in(text):
            m = YEARS.search(normalize(text))
            entry = asks.setdefault(role, {"role": role, "years": None, "refs": [], "words": set()})
            if m:
                entry["years"] = max(entry["years"] or 0, int(m.group(1)))
            entry["refs"].append(r.get("id"))
            entry["words"].update(w for w in r.get("words", []) if len(w) > 3)
    for c in (regs or {}).get("criteria", []):
        for role in _roles_in(f"{c.get('group', '')} {c.get('name', '')}"):
            asks.setdefault(role, {"role": role, "years": None, "refs": [], "words": set()})["refs"].append(c.get("id"))
    out = []
    for role, ask in sorted(asks.items()):
        need = max(ask["years"] or 0, LEAD_MIN_YEARS if role in LEADERSHIP else 0) or None
        fits = []
        for cv in cvs:
            if role not in _roles_in(cv["title"]):
                continue
            m = YEARS.search(normalize(cv["title"]))
            fits.append({"title": cv["title"], "years": int(m.group(1)) if m else None})
        strong = [f for f in fits if need is None or (f["years"] or 0) >= need]
        status = "OK" if strong else "WEAK_MATCH" if fits else "INSUFFICIENT"
        out.append({"role": role, "years": need, "refs": ask["refs"][:6], "status": status,
                    "cvs": [f["title"] for f in (strong or fits)][:3], "stress": sorted(ask["words"])[:8]})
    return out


def client_profiles(registry_conn, kb, entity: str | None = None) -> list[dict]:
    """What past tenders say about each issuing entity: how many, the result, who usually wins.

    The owner's D-52 (tender memory and client intelligence). Built only from outcomes the team
    recorded on the platform; an entity with no recorded result shows its tender count alone.
    """
    if entity:
        rows = registry_conn.execute("SELECT tender_id, issuing_entity FROM tenders WHERE issuing_entity = ?",
                                     (entity,)).fetchall()
    else:
        rows = registry_conn.execute("SELECT tender_id, issuing_entity FROM tenders").fetchall()
    by: dict[str, list[str]] = {}
    for r in rows:
        by.setdefault(r["issuing_entity"], []).append(r["tender_id"])
    outcomes = {r["tender_id"]: dict(r) for r in kb.execute("SELECT * FROM outcomes")}
    out = []
    for name, ids in sorted(by.items()):
        done = [outcomes[i] for i in ids if i in outcomes and outcomes[i]["result"] in ("won", "lost")]
        wins = sum(1 for o in done if o["result"] == "won")
        winners = Counter(o["winner"] for o in done if o["result"] == "lost" and o.get("winner"))
        out.append({"entity": name, "tenders": len(ids), "decided": len(done), "won": wins,
                    "rate": round(100 * wins / len(done)) if done else None,
                    "usual_winner": winners.most_common(1)[0][0] if winners else None,
                    "lessons": [o["lesson"] for o in done if o.get("lesson")][-3:]})
    return out


# Section headings for the plans a booklet usually scores, so a missing plan starts from a skeleton.
PLAN_SKELETONS = {
    "جود": ("خطة الجودة", ("الغرض والنطاق", "الهيكل التنظيمي للجودة والمسؤوليات", "إجراءات اعتماد المواد والعينات",
                            "خطة الفحص والاختبار (ITP)", "ضبط المستندات والسجلات", "عدم المطابقة والإجراءات التصحيحية",
                            "المراجعات الداخلية")),
    "سلام": ("خطة الصحة والسلامة المهنية والبيئة", ("السياسة والأهداف", "الهيكل التنظيمي ومؤهلات مسؤولي السلامة",
                                                     "تحليل المخاطر (JSA)", "تصاريح العمل", "التدريب والتوعية",
                                                     "الطوارئ والإخلاء", "الإبلاغ عن الحوادث", "حماية البيئة")),
    "مرور": ("خطة التحكم المروري", ("مراحل التحويلات", "اللوحات والحواجز", "التنسيق مع الجهات", "إدارة الإزعاج العام",
                                     "المتابعة اليومية")),
    "زمني": ("البرنامج الزمني", ("هيكل تجزئة الأعمال (WBS)", "الأنشطة والمدد والعلاقات", "المسار الحرج",
                                  "توزيع الموارد البشرية والمعدات", "مراحل التسليم")),
    "منهجي": ("منهجية التنفيذ", ("فهم نطاق العمل", "تسلسل الأعمال", "طرق التنفيذ لكل نشاط رئيسي", "المعدات",
                                 "اللوجستيات وتجهيز الموقع", "التنسيق مع الجهات والمرافق")),
}


def fix_pack(sheet: dict | None, regs: dict | None, staffing: list[dict], cvs: list, consistency: dict | None,
             assets: dict, findings: list[dict], outline: list[dict] | None,
             coverage: dict | None = None, claims: list[dict] | None = None) -> dict:
    """Everything left to close before submission, in one list, each with the next step.

    The owner's D-51 closing pack: a closing board, up to three CV alternatives for each weak role,
    a compliance matrix ready to paste, and skeletons for the scored plans. Built by code, no model.
    """
    from .booklet import normalize
    board: list[dict] = []
    for g in (sheet or {}).get("failing_gates", []):
        board.append({"prio": 1, "what": f"شرط عبور {g['id']}: {g['name'][:140]}", "next": "يتقفل قبل أي حاجة، لأنه بيستبعد العرض."})
    for f in (consistency or {}).get("findings", []):
        if f["severity"] == "high":
            board.append({"prio": 1, "what": f["text"], "next": "صحّح العرض وأعد الفحص."})
    for e in assets.get("missing", []):
        board.append({"prio": 1, "what": f"مستند نظامي ناقص: {e}", "next": "ارفعه في الخزنة."})
    for e in assets.get("expiring", []):
        board.append({"prio": 2, "what": f"{e['title']} بينتهي {e['valid_until']} قبل الإغلاق", "next": "جدّده أو جهّز البديل."})
    for c in claims or []:
        if c["status"] == "missing":
            board.append({"prio": 1, "what": f"العرض بيذكر {c['name']} ومفيش شهادة ليها في الخزنة",
                          "next": "ارفع الشهادة، أو شيل الإشارة ليها من العرض."})
        elif c["status"] == "expires":
            board.append({"prio": 2, "what": f"شهادة {c['name']} بتنتهي قبل الإغلاق", "next": "جدّدها قبل التقديم."})
    for r in (sheet or {}).get("recover_first", []):
        board.append({"prio": 2, "what": f"{r['id']} {r['name'][:100]}: {r['at_risk']:g} درجة معرّضة",
                      "next": "قوّي الدليل في القسم اللي بيرد عليه."})
    for f in findings:
        if f.get("result") != "match":
            board.append({"prio": 2, "what": f"{f['criterion_id']}: {f['message'][:140]}", "next": "راجع الدليل من الكراسة."})
    for c in sorted((regs or {}).get("criteria", []), key=lambda c: -(c.get("weight") or 0)):
        if (coverage or {}).get(c["id"], {}).get("covered") is False:
            board.append({"prio": 2, "what": f"العرض ساكت تقريبًا عن {c['id']} {c['name'][:100]} (وزن {c.get('weight') or 0:g})",
                          "next": "اكتب له فقرة صريحة باسم المعيار في القسم اللي بيرد عليه."})
    alternatives = []
    for s in staffing:
        if s["status"] == "OK":
            continue
        ranked = []
        for cv in cvs:
            m = YEARS.search(normalize(cv["title"]))
            years = int(m.group(1)) if m else 0
            score = (3 if s["role"] in _roles_in(cv["title"]) else 0) + min(years, 30) / 10
            if score > 0:
                ranked.append((score, cv["title"]))
        alternatives.append({"role": s["role"], "years": s["years"], "status": s["status"],
                             "options": [t for _, t in sorted(ranked, reverse=True)[:3]]})
        board.append({"prio": 1 if s["status"] == "INSUFFICIENT" else 2,
                      "what": f"وظيفة {s['role']}: {'مفيش سيرة مطابقة' if s['status'] == 'INSUFFICIENT' else 'الخبرة أقل من المطلوب'}",
                      "next": "اختار من البدائل تحت أو اطلب سيرة."})
    matrix = compliance_matrix(regs, outline)
    plans = []
    names = normalize(" ".join(c["name"] for c in (regs or {}).get("criteria", [])))
    for stem, (title, heads) in PLAN_SKELETONS.items():
        if normalize(stem) in names:
            plans.append({"title": title, "heads": heads})
    board.sort(key=lambda b: b["prio"])
    return {"board": board, "alternatives": alternatives, "matrix": matrix, "plans": plans}


def past_scores(kb, data_dir, tender_id: str, criteria: list[dict]) -> dict[str, dict]:
    """The learning loop: for each criterion of this tender, how we scored on similar criteria before.

    Similar means sharing at least two meaningful words with a criterion of an earlier tender whose
    reviewers recorded a score. Built from the platform's own registers and marks only.
    """
    folder = Path(data_dir) / "registers"
    if not folder.is_dir():
        return {}
    marks: dict[str, dict[str, int]] = {}
    for r in kb.execute("SELECT tender_id, item_id, score FROM marks WHERE score IS NOT NULL AND tender_id != ?",
                        (tender_id,)):
        marks.setdefault(r["tender_id"], {})[r["item_id"]] = r["score"]
    history = []
    for path in folder.glob("*.json"):
        tid = path.stem
        if tid == tender_id or tid not in marks:
            continue
        try:
            regs = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for c in regs.get("criteria", []):
            if c["id"] in marks[tid]:
                history.append((set(c.get("words", [])), marks[tid][c["id"]], tid))
    out = {}
    for c in criteria:
        words = set(c.get("words", []))
        hits = [(score, tid) for w, score, tid in history if len(words & w) >= 2]
        if hits:
            out[c["id"]] = {"avg": round(sum(s for s, _ in hits) / len(hits)), "tenders": len({t for _, t in hits})}
    return out


def portfolio(registry_conn, kb, data_dir) -> dict:
    """The win/loss picture across every tender on the platform, built only from what the team recorded.

    Win rate overall and by project type, who beats us most, our average rank, the criteria where our
    reviewers' scores are lowest across tenders (where points are lost), and the latest lessons.
    """
    tenders = {r["tender_id"]: dict(r) for r in registry_conn.execute(
        "SELECT tender_id, project_type, status, issuing_entity FROM tenders")}
    outcomes = [dict(r) for r in kb.execute("SELECT * FROM outcomes ORDER BY recorded_at")]
    decided = [o for o in outcomes if o["result"] in ("won", "lost") and o["tender_id"] in tenders]
    won = [o for o in decided if o["result"] == "won"]
    by_type: dict[str, dict] = {}
    for t in tenders.values():
        row = by_type.setdefault(t["project_type"] or "—", {"tenders": 0, "decided": 0, "won": 0})
        row["tenders"] += 1
    for o in decided:
        row = by_type[tenders[o["tender_id"]]["project_type"] or "—"]
        row["decided"] += 1
        row["won"] += o["result"] == "won"
    for row in by_type.values():
        row["rate"] = round(100 * row["won"] / row["decided"]) if row["decided"] else None
    rivals = Counter(o["winner"] for o in decided if o["result"] == "lost" and o.get("winner"))
    ranks = [o["our_rank"] for o in decided if o.get("our_rank")]
    # Lowest-scoring criteria across tenders, grouped by name.
    scores: dict[str, list[int]] = {}
    folder = Path(data_dir) / "registers"
    marks: dict[str, dict[str, int]] = {}
    for r in kb.execute("SELECT tender_id, item_id, score FROM marks WHERE score IS NOT NULL"):
        marks.setdefault(r["tender_id"], {})[r["item_id"]] = r["score"]
    for tid, items in marks.items():
        path = folder / f"{tid}.json"
        if not path.is_file():
            continue
        try:
            regs = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for c in regs.get("criteria", []):
            if c["id"] in items:
                scores.setdefault(c["name"][:80], []).append(items[c["id"]])
    weakest = sorted(({"name": n, "avg": round(sum(v) / len(v)), "times": len(v)} for n, v in scores.items()),
                     key=lambda x: (x["avg"], -x["times"]))[:6]
    return {"tenders": len(tenders), "accepted": sum(t["status"] == "accepted" for t in tenders.values()),
            "decided": len(decided), "won": len(won),
            "rate": round(100 * len(won) / len(decided)) if decided else None,
            "by_type": dict(sorted(by_type.items(), key=lambda kv: -kv[1]["tenders"])),
            "rivals": rivals.most_common(5), "avg_rank": round(sum(ranks) / len(ranks), 1) if ranks else None,
            "weakest": weakest, "review_gaps": review_gaps(registry_conn),
            "lessons": [{"tender_id": o["tender_id"], "result": o["result"], "lesson": o["lesson"]}
                        for o in outcomes if o.get("lesson")][-6:][::-1]}


CERT_CLAIMS = (("ISO 9001", r"ISO\s*9001"), ("ISO 14001", r"ISO\s*14001"),
               ("ISO 45001", r"ISO\s*45001|OHSAS\s*18001"))


def certificate_claims(proposal_text: str | None, evidence: list[dict], closing_at: str | None) -> list[dict]:
    """Every certificate the proposal says we hold, against the vault: a claim the evaluator can ask us to
    prove. ``backed`` has a vault document valid to the closing date, ``expires`` has one that ends before
    it, ``missing`` has none."""
    import re
    text = proposal_text or ""
    closing = (closing_at or "")[:10]
    out = []
    for name, pattern in CERT_CLAIMS:
        if not re.search(pattern, text, re.IGNORECASE):
            continue
        docs = [e for e in evidence if re.search(pattern, e.get("title") or "", re.IGNORECASE)]
        live = [e for e in docs if not e.get("valid_until") or not closing or e["valid_until"] >= closing]
        status = "backed" if live else "expires" if docs else "missing"
        out.append({"name": name, "status": status, "doc": (live or docs or [{}])[0].get("title")})
    return out


REVIEW_CHECKS = {"SBC-01": "إحالات كود البناء السعودي", "ACT-01": "أقسام الأنشطة المطلوبة",
                 "STD-01": "المواصفات الدولية اللي الكراسة بتسميها", "DUR-01": "مدة التنفيذ"}


def review_gaps(registry_conn) -> list[dict]:
    """Which JoUReady checks our proposals fail most, over each tender's latest review: the pattern to
    fix in the ATPAS library or the team's checklist, not tender by tender."""
    rows = registry_conn.execute(
        "SELECT f.criterion_id, COUNT(*) AS gaps, COUNT(DISTINCT r.tender_id) AS tenders FROM findings f"
        " JOIN review_reports r ON r.report_id = f.report_id"
        " WHERE f.result = 'mismatch' AND r.proposal_version = (SELECT MAX(proposal_version) FROM review_reports"
        " WHERE tender_id = r.tender_id) GROUP BY f.criterion_id ORDER BY tenders DESC, gaps DESC").fetchall()
    return [{"check": r["criterion_id"], "label": REVIEW_CHECKS.get(r["criterion_id"], r["criterion_id"]),
             "gaps": r["gaps"], "tenders": r["tenders"]} for r in rows]


def criteria_coverage(criteria: list[dict], proposal_text: str | None) -> dict[str, dict]:
    """Does the proposal say anything about each booklet criterion? A word-level check, no AI.

    A criterion counts as answered when a paragraph of the proposal holds at least two of its meaningful
    words (or its only word); the best paragraph is quoted so the reviewer can confirm it in seconds.
    It never scores: it only points at criteria the proposal seems silent on.
    """
    from .booklet import _words
    if not proposal_text:
        return {}
    paras = [(p.strip(), _words(p)) for p in proposal_text.splitlines() if p.strip()]
    out = {}
    for c in criteria or []:
        words = set(c.get("words") or [])
        if not words:
            continue
        need = 1 if len(words) == 1 else 2
        best, hits = "", 0
        for text, have in paras:
            n = len(words & have)
            if n > hits:
                best, hits = text, n
        out[c["id"]] = {"covered": hits >= need, "hits": hits, "of": len(words), "quote": best[:180] if hits else ""}
    return out
