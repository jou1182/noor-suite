"""Booklet registers by plain Python, before any model (owner directive 2026-12-30).

Etimad booklets are mostly Arabic, with tables, mixed digits and copy-paste noise. This
module reads a .docx (paragraphs and every table, in document order), normalises the Arabic,
and builds the registers of the review constitution v3.1 (stage 1-a / 1-b) deterministically:

* E: evaluation criteria with weights, G: gates (no weight, or exclusion wording);
  weight sum, passing mark and technical/financial split, with a "weight map" line;
* REQ: every mandatory sentence (يجب، يلتزم، يشترط، إلزامي ...; shall, must ...), typed
  M (exclusion), D (document to submit) or S (technical/scope), linked to a criterion by words;
* BOQ: rows of tables whose header has a unit and a quantity.

Everything carries its location (paragraph or table/row) so a person can check it. A model is
only needed afterwards, for judgement; the token estimate tells what that would cost.
"""

from __future__ import annotations

import re
from pathlib import Path

ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
DIACRITICS = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED]")
MANDATORY = re.compile(r"(يجب|يلتزم|تلتزم|يشترط|يُشترط|يتعين|إلزامي|الزامي|لا يقبل|لا يُقبل|على المقاول|"
                       r"\bshall\b|\bmust\b|\bmandatory\b|\brequired\b)", re.I)
EXCLUSION = re.compile(r"(يستبعد|يُستبعد|استبعاد|شرط أساسي|شرط اساسي|لن ينظر|disqualif|rejected)", re.I)
# Out of the technical evaluation (the owner's decisions D-04 and D-46): bid and final bank guarantees,
# the priced BOQ, the financial envelope and everything on local content are reminders only. They never
# enter the technical score, the gates or the verdict. Technical warranties (DLP, equipment) stay technical.
REMINDER = re.compile(r"(ضمان\s*(?:ابتدائي|إبتدائي|نهائي|بنكي)|الضمان\s*(?:الابتدائي|النهائي|البنكي)|خطاب\s*ضمان|"
                      r"bid\s*bond|performance\s*bond|bank\s*guarantee|المحتوى\s*المحلي|local\s*content|"
                      r"جدول\s*الكميات\s*المسعر|الكميات\s*المسعره|العرض\s*المالي|المظروف\s*المالي|"
                      r"financial\s*(?:proposal|envelope))", re.I)
DOCUMENT = re.compile(r"(تقديم|يقدم|يُقدم|إرفاق|ارفاق|يرفق|شهادة|نموذج|خطاب|submit|attach|certificate)", re.I)
CRIT_HEAD = re.compile(r"(المعيار|معايير|البند|criteria|criterion)", re.I)
WEIGHT_HEAD = re.compile(r"(الوزن|الدرج|النسب|weight|score|points|%)", re.I)
UNIT_HEAD = re.compile(r"(الوحد|وحده|unit)", re.I)
QTY_HEAD = re.compile(r"(الكمي|كميه|qty|quantity)", re.I)
PASS_MARK = re.compile(r"الحد الأدنى للنجاح(?: الفني)?\D{0,12}(\d{2,3})")
SPLIT = re.compile(r"(\d{2})\s*/\s*(\d{2})")
# The execution period: only a sentence that names it, so a warranty or maintenance period is skipped.
PERIOD = re.compile(r"(?:مد[ةه]\s+(?:ال)?(?:تنفيذ|مشروع|عقد|إنجاز|انجاز)[^\n|.]{0,40}?|فتر[ةه]\s+(?:ال)?تنفيذ[^\n|.]{0,40}?)"
                    r"\(?\s*(\d{1,4})\s*\)?\s*(شهر(?:اً|ًا|ا|ً)?|أشهر|اشهر|شهور|يوم(?:اً|ًا|ا|ً)?|أيام|ايام)")


# The inquiry deadline: the last day to send clarification questions to the entity.
INQUIRY = re.compile(r"(?:آخر|اخر)\s+(?:موعد|يوم|تاريخ)\s+(?:ل(?:تلقي|استلام|تقديم|إرسال|ارسال)\s+|لل|ل)?(?:ال)?(?:استفسارات|أسئلة|اسئلة)"
                     r"[^\n|]{0,30}?(\d{4}-\d{1,2}-\d{1,2}|\d{1,2}[/-]\d{1,2}[/-]\d{4})")


def inquiry_deadline_of(text: str) -> str | None:
    """The booklet's inquiry deadline as YYYY-MM-DD (Gregorian only), or None."""
    m = INQUIRY.search(text.translate(ARABIC_DIGITS))
    if not m:
        return None
    raw = m.group(1).replace("/", "-")
    parts = raw.split("-")
    y, mo, d = (parts if len(parts[0]) == 4 else parts[::-1])
    if not 2000 <= int(y) <= 2100:   # a Hijri year (14xx) is not read as Gregorian
        return None
    try:
        from datetime import date
        return date(int(y), int(mo), int(d)).isoformat()
    except ValueError:
        return None


def period_of(text: str) -> str | None:
    """The booklet's stated execution period in its own words ("12 شهرًا"), or None."""
    m = PERIOD.search(text.translate(ARABIC_DIGITS))
    return f"{m.group(1)} {m.group(2)}" if m else None
STOP = set("في من على إلى الى و أو او عن مع ال هذا هذه التي الذي كل أي اي بما لكل".split())


def normalize(text: str) -> str:
    """Arabic-aware normalisation used for matching (never for display)."""
    text = (text or "").translate(ARABIC_DIGITS)
    text = DIACRITICS.sub("", text).replace("\u0640", "")
    text = re.sub("[إأآٱ]", "ا", text).replace("ى", "ي").replace("ة", "ه")
    return re.sub(r"\s+", " ", text).strip()


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def read_docx_xml(path: Path) -> list[dict]:
    """Namespace-agnostic reader for word/document.xml (Strict OOXML, odd producers).

    python-docx refuses Strict OOXML packages (purl.oclc.org namespaces), which Etimad
    booklets exported from some tools use; this reads paragraphs and tables by local name."""
    import zipfile
    from xml.etree import ElementTree
    with zipfile.ZipFile(path) as z:
        if z.getinfo("word/document.xml").file_size > 60 * 1024 * 1024:
            raise ValueError("document.xml too large")
        raw = z.read("word/document.xml")
    if b"<!DOCTYPE" in raw[:4096] or b"<!ENTITY" in raw:
        raise ValueError("DTDs are not accepted in a booklet")
    root = ElementTree.fromstring(raw)  # noqa: S314 - no DTD/entities (checked above), size capped
    body = next((el for el in root.iter() if _local(el.tag) == "body"), root)

    def text_of(el) -> str:
        return "".join(t.text or "" for t in el.iter() if _local(t.tag) == "t").strip()

    blocks, p_no, t_no = [], 0, 0
    for child in body:
        tag = _local(child.tag)
        if tag == "p":
            text = text_of(child)
            if text:
                p_no += 1
                blocks.append({"kind": "p", "loc": f"فقرة {p_no}", "text": text})
        elif tag == "tbl":
            t_no += 1
            rows = [[text_of(tc) for tc in tr if _local(tc.tag) == "tc"]
                    for tr in child if _local(tr.tag) == "tr"]
            blocks.append({"kind": "t", "loc": f"جدول {t_no}", "rows": rows})
    return blocks


def read_docx(path: Path) -> list[dict]:
    """Paragraphs and table rows, in document order, each with its location."""
    try:
        return _read_docx_python_docx(path)
    except (KeyError, ValueError):
        return read_docx_xml(path)


def _read_docx_python_docx(path: Path) -> list[dict]:
    from docx import Document
    from docx.table import Table
    from docx.text.paragraph import Paragraph
    doc = Document(str(path))
    blocks, p_no, t_no = [], 0, 0
    for child in doc.element.body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            text = Paragraph(child, doc).text.strip()
            if text:
                p_no += 1
                blocks.append({"kind": "p", "loc": f"فقرة {p_no}", "text": text})
        elif tag == "tbl":
            t_no += 1
            rows = []
            for r in Table(child, doc).rows:
                cells, last = [], None
                for c in r.cells:  # merged cells repeat; keep each once
                    if c._tc is not last:
                        cells.append(c.text.strip())
                    last = c._tc
                rows.append(cells)
            blocks.append({"kind": "t", "loc": f"جدول {t_no}", "rows": rows})
    return blocks


def _num(text: str) -> float | None:
    m = re.search(r"\d+(?:\.\d+)?", normalize(text))
    return float(m.group()) if m else None


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[\w]{3,}", normalize(text)) if w not in STOP}


LETTERS = re.compile(r"[A-Za-z\u0600-\u06FF]")
SCANNED_BELOW = 40       # letters on a page under this = image page (scan or photo)
OCR_MAX_PAGES = 40
OCR_PCT = re.compile(r"(\d)\s*/(?=\s*\))")   # OCR reads "%" in "(54%)" as "/"
OCR_NOISE = re.compile(r"[\u200e\u200f\u202a-\u202e|‘’“”©»«_]+")
OCR_PAGE_SECONDS = 90


def ocr_engine() -> str | None:
    """Tesseract with Arabic, when this machine has it (the owner's PC, or the server's own copy)."""
    import shutil
    import subprocess
    tess = shutil.which("tesseract")
    if not tess or not (_has_pdfium() or shutil.which("pdftoppm")):
        return None
    try:
        langs = subprocess.run([tess, "--list-langs"], capture_output=True, text=True, timeout=20,  # noqa: S603 - fixed argv, no shell
                               check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    return "tesseract" if "ara" in langs.stdout.split() else None


def _has_pdfium() -> bool:
    try:
        import pypdfium2  # noqa: F401
    except ImportError:
        return False
    return True


def _render_page(path: Path, page_no: int, png: Path) -> None:
    """One page to a 200 dpi PNG: pypdfium2 in-process, pdftoppm otherwise."""
    import shutil
    import subprocess
    if _has_pdfium():
        import pypdfium2
        doc = pypdfium2.PdfDocument(str(path))
        try:
            doc[page_no - 1].render(scale=200 / 72).to_pil().save(png)
        finally:
            doc.close()
        return
    render = shutil.which("pdftoppm")
    if not render:
        raise OSError("no PDF renderer")
    argv = [render, "-r", "200", "-f", str(page_no), "-l", str(page_no), "-png", "-singlefile",
            str(path), str(png.with_suffix(""))]
    subprocess.run(argv, capture_output=True, timeout=OCR_PAGE_SECONDS, check=True)  # noqa: S603 - fixed argv


def _ocr_page(path: Path, page_no: int) -> list[str]:
    import shutil
    import subprocess
    import tempfile
    tess = shutil.which("tesseract")
    if not tess:
        raise OSError("OCR tools missing")
    with tempfile.TemporaryDirectory() as tmp:
        png = Path(tmp) / "p.png"
        _render_page(path, page_no, png)
        argv = [tess, str(png), "stdout", "-l", "ara+eng", "--psm", "6"]
        out = subprocess.run(argv, capture_output=True, text=True, timeout=OCR_PAGE_SECONDS,  # noqa: S603 - fixed argv
                             check=True)
    return [line.strip() for line in out.stdout.splitlines() if line.strip()]


def read_pdf_pages(path: Path, ocr: bool = True) -> tuple[list[str], dict]:
    """Text lines of a PDF, page by page: the text layer first, OCR only for image pages.

    Returns the lines and a report: which pages had no text layer, which were read by OCR,
    and which still need it (no engine on this machine, or past the page cap).
    """
    import subprocess
    import unicodedata

    from pypdf import PdfReader
    lines, scanned, done, failed = [], [], [], []
    engine = ocr_engine() if ocr else None
    pages = PdfReader(str(path)).pages
    for no, page in enumerate(pages, start=1):
        text = unicodedata.normalize("NFKC", page.extract_text() or "")
        if len(LETTERS.findall(text)) >= SCANNED_BELOW:
            lines.extend(line.strip() for line in text.splitlines() if line.strip())
            continue
        scanned.append(no)
        if engine and len(done) < OCR_MAX_PAGES:
            try:
                lines.extend(c for c in (OCR_PCT.sub(r"\1%", OCR_NOISE.sub(" ", unicodedata.normalize("NFKC", t))).strip()
                                         for t in _ocr_page(path, no)) if len(LETTERS.findall(c)) >= 3)
                done.append(no)
                continue
            except (OSError, ValueError, subprocess.SubprocessError):
                pass
        failed.append(no)
        lines.extend(line.strip() for line in text.splitlines() if line.strip())
    return lines, {"pages": len(pages), "scanned": scanned, "ocr_pages": done, "still_need_ocr": failed,
                   "engine": engine}


def read_pdf_lines(path: Path) -> list[str]:
    """Text lines of a PDF with a text layer (pypdf), Arabic presentation forms folded."""
    return read_pdf_pages(path, ocr=False)[0]


GROUP_LINE = re.compile(r"^(\d{1,2})\s+التقييم الفني\s+(.+)$")
TRAIL_NUM = re.compile(r"^(.*\D)\s(\d{1,2})$")
LEAD_NUM = re.compile(r"^(\d{1,3})\s+(\D.*)$")
BARE_NUM = re.compile(r"^\d{1,3}$")


def pdf_criteria(lines: list[str]) -> tuple[list[dict], list[str]]:
    """Multi-level criteria tables flattened by the PDF text layer (common on Etimad).

    Group header "N التقييم الفني <name>", items ending with their weight, the group total
    as a bare number somewhere in the group, and wrapped items whose weight sits on the next
    line. The group total is the bare number that the item weights add up to."""
    groups, notes, cur = [], [], None
    for line in lines:
        g = GROUP_LINE.match(line.translate(ARABIC_DIGITS))
        if g:
            cur = {"name": g.group(2).strip(), "items": [], "bare": [], "pending": None}
            groups.append(cur)
            continue
        if cur is None:
            continue
        line = line.translate(ARABIC_DIGITS)
        lead = LEAD_NUM.match(line)
        if lead and int(lead.group(1)) <= 100:
            cur["bare"].append(int(lead.group(1)))
            line = lead.group(2)
        if BARE_NUM.match(line):
            n = int(line)
            if cur["pending"] is not None and n <= 15:
                cur["items"].append({"name": cur["pending"], "weight": n})
                cur["pending"] = None
            else:
                cur["bare"].append(n)
            continue
        t = TRAIL_NUM.match(line)
        if t and re.search(r"[\u0600-\u06FF]", t.group(1)):
            name = ((cur["pending"] + " ") if cur["pending"] else "") + t.group(1).strip()
            cur["items"].append({"name": name, "weight": int(t.group(2))})
            cur["pending"] = None
        elif re.search(r"[\u0600-\u06FF]{3}", line) and not line.startswith("•"):
            cur["pending"] = ((cur["pending"] + " ") if cur["pending"] else "") + line
        elif line.startswith("•"):
            cur = None  # notes after the table
    criteria = []
    for grp in groups:
        total = sum(i["weight"] for i in grp["items"])
        stated = next((b for b in grp["bare"] if b == total), grp["bare"][0] if grp["bare"] else None)
        if stated is not None and stated != total:
            notes.append(f"مجموع بنود «{grp['name']}» = {total} والوزن المكتوب {stated}، محتاج مراجعة يدوية.")
        for item in grp["items"]:
            criteria.append({"id": f"E-{len(criteria) + 1:02d}", "group": grp["name"], "weight": float(item["weight"]),
                             "name": item["name"][:300], "loc": f"مجموعة «{grp['name']}»",
                             "words": sorted(_words(item["name"]))})
    return criteria, notes


def registers(path: Path) -> dict:
    if Path(path).suffix.lower() == ".pdf":
        return _registers_pdf(Path(path))
    blocks = read_docx(path)
    criteria, gates, boq, reqs, notes, reminders = [], [], [], [], [], []
    full_text = []
    for b in blocks:
        if b["kind"] == "p":
            full_text.append(b["text"])
            continue
        rows = b["rows"]
        if not rows:
            continue
        head = [normalize(h) for h in rows[0]]
        full_text.extend(" | ".join(r) for r in rows)
        w_col = next((i for i, h in enumerate(head) if WEIGHT_HEAD.search(h)), None)
        c_col = next((i for i, h in enumerate(head) if CRIT_HEAD.search(h)), None)
        u_col = next((i for i, h in enumerate(head) if UNIT_HEAD.search(h)), None)
        q_col = next((i for i, h in enumerate(head) if QTY_HEAD.search(h)), None)
        if u_col is not None and q_col is not None:
            d_col = next((i for i, h in enumerate(head) if re.search("الوصف|البيان|description", h, re.I)), None)
            for n, r in enumerate(rows[1:], 2):
                if len(r) <= max(u_col, q_col) or _num(r[q_col]) is None:
                    continue
                boq.append({"id": f"BOQ-{len(boq) + 1:03d}", "item_no": r[0] if d_col != 0 else "",
                            "description": r[d_col] if d_col is not None and d_col < len(r) else " ".join(r),
                            "unit": r[u_col], "qty": _num(r[q_col]), "loc": f"{b['loc']} صف {n}"})
        elif c_col is not None:
            for n, r in enumerate(rows[1:], 2):
                if len(r) <= c_col or not r[c_col].strip():
                    continue
                name = r[c_col].strip()
                weight = _num(r[w_col]) if w_col is not None and w_col < len(r) else None
                item = {"name": name, "loc": f"{b['loc']} صف {n}", "words": sorted(_words(name))}
                if REMINDER.search(name) or REMINDER.search(normalize(name)):
                    reminders.append({"id": f"R-{len(reminders) + 1:02d}", **item})
                elif weight is None or weight == 0 or EXCLUSION.search(name):
                    gates.append({"id": f"G-{len(gates) + 1:02d}", **item})
                else:
                    criteria.append({"id": f"E-{len(criteria) + 1:02d}", "weight": weight, **item})
    for b in blocks:
        if b["kind"] != "p":
            continue
        for sentence in re.split(r"(?<=[.!؟?؛])\s+", b["text"]):
            if not MANDATORY.search(sentence):
                continue
            if REMINDER.search(sentence):
                reminders.append({"id": f"R-{len(reminders) + 1:02d}", "name": sentence.strip()[:300],
                                  "loc": b["loc"], "words": []})
                continue
            kind = "M" if EXCLUSION.search(sentence) else "D" if DOCUMENT.search(sentence) else "S"
            words = _words(sentence)
            link = max(criteria, key=lambda c: len(words & set(c["words"])), default=None)
            linked = link["id"] if link and words & set(link["words"]) else "—"
            reqs.append({"id": f"REQ-{len(reqs) + 1:03d}", "type": kind, "text": sentence.strip()[:400],
                         "loc": b["loc"], "criterion": linked})
    text = "\n".join(full_text)
    total = sum(c["weight"] for c in criteria)
    if criteria and abs(total - 100) > 0.01:
        notes.append(f"مجموع الأوزان {total:g} مش 100، والتعارض محتاج حسم قبل المراجعة.")
    pm = PASS_MARK.search(normalize(text).replace("الادني", "الأدنى"))
    pm = PASS_MARK.search(text.translate(ARABIC_DIGITS)) or pm
    split = SPLIT.search(text.translate(ARABIC_DIGITS))
    top = sorted(criteria, key=lambda c: -c["weight"])[:2]
    weight_map = ""
    if top:
        weight_map = (f"تتركز {sum(c['weight'] for c in top):g}% من الدرجة في: "
                      + " و".join(f"{c['name']} ({c['weight']:g}%)" for c in top) + ".")
    counts = {t: sum(1 for r in reqs if r["type"] == t) for t in ("M", "S", "D")}
    return {
        "criteria": criteria, "gates": gates, "requirements": reqs, "boq": boq, "notes": notes,
        "reminders": reminders, "codes": codes_named(text),
        "weight_total": total, "passing_mark": int(pm.group(1)) if pm else None, "period": period_of(text),
        "inquiry_deadline": inquiry_deadline_of(text),
        "split": f"{split.group(1)}/{split.group(2)}" if split else None, "weight_map": weight_map,
        "count_line": (f"إجمالي السجل: {len(reqs)} متطلب (M: {counts['M']} / S: {counts['S']} / D: {counts['D']})"
                       f" — {len(boq)} بند BOQ — {len(criteria)} معيار مرجّح + {len(gates)} شرط عبور"),
        "chars": len(text), "est_tokens": estimate_tokens(text),
    }


PASS_PATTERNS = (re.compile(r"الحد الأدنى للنجاح(?: الفني)?\D{0,12}(\d{2,3})"),
                 re.compile(r"مجاز\S*\s+فني\S*\s+عند حصوله على\s*(\d{2,3})"),
                 re.compile(r"(\d{2,3})\s*%\s*فما فوق"))
LOCAL_CONTENT = re.compile(r"المحتوى المحلي[^%]{0,160}?\(?\s*(\d{1,2})\s*%")
FIN_WEIGHT = re.compile(r"وزن العرض المالي[^0-9]{0,40}(\d{2})")


def _registers_pdf(path: Path) -> dict:
    lines, scan = read_pdf_pages(path)
    text = "\n".join(lines).translate(ARABIC_DIGITS)
    criteria, notes = pdf_criteria(lines)
    gates, reminders = [], []
    lc = LOCAL_CONTENT.search(text)
    if lc:
        reminders.append({"id": "R-01", "name": f"نسبة المحتوى المحلي المستهدفة {lc.group(1)}%، والكراسة بتستبعد من"
                          " لا يقدمها. ده بيتجهّز مع العرض المالي ومش جزء من الدرجة الفنية.",
                          "loc": "ملاحظات معايير التقييم", "words": []})
    reqs = []
    for sentence in re.split(r"(?<=[.!؟?؛])\s+|•", text):
        sentence = sentence.strip()
        if len(sentence) > 15 and MANDATORY.search(sentence):
            if REMINDER.search(sentence):
                if not (lc and LOCAL_CONTENT.search(sentence)):
                    reminders.append({"id": f"R-{len(reminders) + 1:02d}", "name": sentence[:300], "loc": "PDF",
                                      "words": []})
                continue
            kind = "M" if EXCLUSION.search(sentence) else "D" if DOCUMENT.search(sentence) else "S"
            reqs.append({"id": f"REQ-{len(reqs) + 1:03d}", "type": kind, "text": sentence[:400],
                         "loc": "PDF", "criterion": "—"})
    pm = next((m for m in (p.search(text) for p in PASS_PATTERNS) if m), None)
    fin = FIN_WEIGHT.search(text)
    total = sum(c["weight"] for c in criteria)
    if criteria and abs(total - 100) > 0.01:
        notes.append(f"مجموع الأوزان {total:g} مش 100، والتعارض محتاج حسم قبل المراجعة.")
    if scan["ocr_pages"]:
        notes.append(f"{len(scan['ocr_pages'])} صفحة كانت صور واتقرت بـ OCR عربي؛ راجع الأرقام والأوزان فيها"
                     " على الأصل، لأن قراءة الصور بتغلط في الأرقام أكتر من النص.")
    if scan["ocr_pages"] and not criteria:
        notes.append("جدول المعايير اتقرا كنص من الصورة لكن الأوزان مطلعتش بدقة (الأرقام الصغيرة في خلايا الجدول"
                     " بتضيع في OCR). دخّل الأوزان من الأصل، أو ارفع نسخة PDF فيها نص أو Word.")
    if scan["still_need_ocr"]:
        where = "على الجهاز ده مفيش محرك OCR عربي" if not scan["engine"] else "عدّت حد الصفحات"
        notes.append(f"صفحات {', '.join(map(str, scan['still_need_ocr'][:12]))} صور ومتقرتش ({where}). شغّل"
                     " الاستخراج على جهاز عليه Tesseract بالعربي، أو ارفع نسخة Word من الكراسة.")
    top = sorted(criteria, key=lambda c: -c["weight"])[:2]
    counts = {t: sum(1 for r in reqs if r["type"] == t) for t in ("M", "S", "D")}
    return {
        "criteria": criteria, "gates": gates, "requirements": reqs, "boq": [], "notes": notes,
        "reminders": reminders, "codes": codes_named(text),
        "weight_total": total, "passing_mark": int(pm.group(1)) if pm else None, "period": period_of(text),
        "inquiry_deadline": inquiry_deadline_of(text),
        "split": f"وزن السعر {fin.group(1)}% في التقييم المالي" if fin else None,
        "weight_map": ("تتركز " + f"{sum(c['weight'] for c in top):g}% في: "
                       + " و".join(f"{c['name'][:60]} ({c['weight']:g}%)" for c in top) + ".") if top else "",
        "count_line": (f"إجمالي السجل: {len(reqs)} متطلب (M: {counts['M']} / S: {counts['S']} / D: {counts['D']})"
                       f" — 0 بند BOQ — {len(criteria)} معيار مرجّح + {len(gates)} شرط عبور"),
        "chars": len(text), "est_tokens": estimate_tokens(text), "scan": scan,
    }


SBC_REF = re.compile(r"(?:SBC|كود البناء السعودي)[\s\-:()]*(\d{3,4})", re.I)


def codes_named(text: str) -> list[str]:
    """SBC parts the booklet names itself, in order (these win over any suggestion)."""
    seen: list[str] = []
    for m in SBC_REF.finditer(text.translate(ARABIC_DIGITS)):
        if m.group(1) not in seen:
            seen.append(m.group(1))
    return seen


def estimate_tokens(text: str) -> int:
    """Rough token count for a model call on this text (Arabic ≈ 3 characters per token)."""
    arabic = len(re.findall(r"[\u0600-\u06FF]", text))
    return int(arabic / 3 + (len(text) - arabic) / 4) + 1


STATUS = {"FC": "متوافق بالكامل", "PC": "متوافق جزئيًا", "NC": "غير متوافق", "MS": "غير موجود",
          "CT": "تعارض", "NA": "غير منطبق"}


def score_sheet(criteria: list[dict], gates: list[dict], marks: dict) -> dict:
    """Weighted score and points at risk, computed by code from the people's marks.

    points at risk = weight × (100 − score) ÷ 100 (constitution v3.1, section 5)."""
    rows, total, scored = [], 0.0, 0
    for c in criteria:
        m = marks.get(c["id"]) or {}
        score = m.get("score")
        at_risk = c["weight"] * (100 - score) / 100 if score is not None else c["weight"]
        if score is not None:
            total += c["weight"] * score / 100
            scored += 1
        rows.append({**c, "score": score, "status": m.get("status"), "note": m.get("note"),
                     "at_risk": round(at_risk, 1)})
    gate_rows = [{**g, "status": (marks.get(g["id"]) or {}).get("status")} for g in gates]
    failing = [g for g in gate_rows if g["status"] in ("NC", "MS", "CT")]
    return {"rows": rows, "gates": gate_rows, "weighted": round(total, 1), "scored": scored,
            "at_risk": round(sum(r["at_risk"] for r in rows), 1),
            "recover_first": sorted([r for r in rows if r["at_risk"] > 0], key=lambda r: -r["at_risk"])[:3],
            "failing_gates": failing}
