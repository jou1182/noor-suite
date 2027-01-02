"""Deterministic pre-submission review (001 T086): RFP + proposal Word ⇒ report, seal, gaps.

Checks (deterministic, no model):

* ``SBC-01`` — every Saudi Building Code reference the RFP requires is cited in the proposal,
  with the same edition when the RFP names one. Citations only, not engineering compliance.
* ``ACT-01`` — every activity code of the tender has its section in the proposal.
* ``STD-01`` — every international standard the RFP names by number (ASTM, AASHTO, BS EN, ISO,
  NFPA, ACI, AWWA) is cited in the proposal. Citations only, editions not compared.

Every verdict is ``proposed`` until an authorised person approves it in NMIS (principle I).
An unreadable file yields ``unverifiable``, never "not found" (principle II).

Usage::

    python -m jr_cli.review --root DIR --rfp rfp.docx --proposal proposal.docx \
        --tender tender.json --version 1 --out-dir OUT
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from . import seal as seal_mod
from .docs import Document, Unreadable, read_docx
from .duration import period
from .sbc_refs import extract, first_by_code, standards

CHECKS = ("SBC-01", "ACT-01", "STD-01", "DUR-01")
LIMITATIONS = (
    "فحص إحالات SBC المحدود: يفحص وجود الإحالة وإصدارها فقط، ولا يحقق المطابقة الهندسية.",
    "فحص الأنشطة يتحقق من وجود قسم لكل كود نشاط، ولا يقيّم جودة المحتوى.",
    "فحص المواصفات الدولية (ASTM وAASHTO وBS EN وISO وNFPA وACI وAWWA) يتحقق من ذكر الرقم فقط، ولا يقارن الإصدار.",
    "فحص مدة التنفيذ يقارن أول مدة مذكورة صراحة في الكراسة والعرض (الشهر 30 يومًا)، ولا يقرأ البرنامج الزمني التفصيلي.",
    "كل حكم مقترح حتى يعتمده صاحب الصلاحية في NMIS.",
)


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _key(*parts: str) -> str:
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()


def _src(doc: str, document: Document, locator: str, quote: str | None) -> dict:
    item = {"doc": doc, "sha256": document.sha256, "locator": locator}
    if quote:
        item["quote"] = quote[:300]
    return item


def _sbc_findings(tender_id: str, rfp: Document, proposal: Document) -> list[dict]:
    required = first_by_code(extract(rfp))
    cited = first_by_code(extract(proposal))
    findings = []
    for code in sorted(required):
        need = required[code]
        have = cited.get(code)
        key = _key(tender_id, "SBC-01", code)
        if have is None:
            findings.append({"finding_key": key, "criterion_id": "SBC-01", "result": "mismatch",
                             "sources": [_src("rfp", rfp, need.locator, need.quote)],
                             "message": f"الكراسة تشترط {need.key} ولا إحالة إليه في العرض."})
        elif need.edition and have.edition != need.edition:
            findings.append({"finding_key": key, "criterion_id": "SBC-01", "result": "mismatch",
                             "sources": [_src("rfp", rfp, need.locator, need.quote),
                                         _src("proposal", proposal, have.locator, have.quote)],
                             "message": f"الكراسة تشترط {need.key} والعرض يحيل إلى {have.key}."})
        else:
            findings.append({"finding_key": key, "criterion_id": "SBC-01", "result": "match",
                             "sources": [_src("rfp", rfp, need.locator, need.quote),
                                         _src("proposal", proposal, have.locator, have.quote)],
                             "message": f"العرض يحيل إلى {need.key} كما تشترط الكراسة."})
    return findings


def _standard_findings(tender_id: str, rfp: Document, proposal: Document) -> list[dict]:
    required, cited = standards(rfp), standards(proposal)
    findings = []
    for key in sorted(required):
        need, have = required[key], cited.get(key)
        fkey = _key(tender_id, "STD-01", key)
        if have is None:
            findings.append({"finding_key": fkey, "criterion_id": "STD-01", "result": "mismatch",
                             "sources": [_src("rfp", rfp, need.locator, need.quote)],
                             "message": f"الكراسة بتذكر {key} والعرض ما ذكرهاش."})
        else:
            findings.append({"finding_key": fkey, "criterion_id": "STD-01", "result": "match",
                             "sources": [_src("rfp", rfp, need.locator, need.quote),
                                         _src("proposal", proposal, have.locator, have.quote)],
                             "message": f"العرض بيذكر {key} زي الكراسة."})
    return findings


def _duration_findings(tender_id: str, rfp: Document, proposal: Document) -> list[dict]:
    need = period(rfp)
    if need is None:
        return []
    have = period(proposal)
    key = _key(tender_id, "DUR-01", "period")
    src = [_src("rfp", rfp, need.locator, need.quote)]
    if have is None:
        return [{"finding_key": key, "criterion_id": "DUR-01", "result": "mismatch", "sources": src,
                 "message": f"الكراسة بتحدد مدة التنفيذ بـ {need.words}، والعرض ما ذكرش مدة التنفيذ."}]
    src.append(_src("proposal", proposal, have.locator, have.quote))
    if have.days > need.days:
        return [{"finding_key": key, "criterion_id": "DUR-01", "result": "mismatch", "sources": src,
                 "message": f"العرض بيقول مدة التنفيذ {have.words}، وده أطول من {need.words} في الكراسة."}]
    return [{"finding_key": key, "criterion_id": "DUR-01", "result": "match", "sources": src,
             "message": f"مدة التنفيذ في العرض {have.words}، في حدود {need.words} في الكراسة."}]


def _activity_findings(tender: dict, rfp: Document, proposal: Document) -> list[dict]:
    findings = []
    first_rfp = rfp.blocks[0] if rfp.blocks else None
    for code in tender["activity_codes"]:
        marker = f"[{code}]"
        hit = next((b for b in proposal.blocks if marker in b.text), None)
        key = _key(tender["tender_id"], "ACT-01", code)
        if hit is not None:
            findings.append({"finding_key": key, "criterion_id": "ACT-01", "result": "match",
                             "sources": [_src("proposal", proposal, hit.locator, hit.text)],
                             "message": f"قسم النشاط {code} موجود في العرض."})
        else:
            source = (_src("rfp", rfp, first_rfp.locator, None) if first_rfp
                      else _src("proposal", proposal, "p1", None))
            findings.append({"finding_key": key, "criterion_id": "ACT-01", "result": "mismatch",
                             "sources": [source],
                             "message": f"لا قسم في العرض لكود النشاط {code} المسجّل على المنافسة."})
    return findings


def _unverifiable(tender_id: str, which: str, sha: str) -> dict:
    return {"finding_key": _key(tender_id, "UNREADABLE", which), "criterion_id": "SBC-01",
            "result": "unverifiable",
            "sources": [{"doc": which, "sha256": sha, "locator": "p1"}],
            "message": f"تعذّر التحقق: ملف {'الكراسة' if which == 'rfp' else 'العرض'} غير مقروء."}


def review(*, root: Path, rfp_path: Path, proposal_path: Path, tender: dict, version: int,
           out_dir: Path) -> dict:
    """Run the checks, write report.json, seal.json and gaps.json in ``out_dir``; return paths."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    from .docs import confine
    raw = {name: confine(root, Path(p)).read_bytes() for name, p in (("rfp", rfp_path), ("proposal", proposal_path))}
    sha = {name: hashlib.sha256(data).hexdigest() for name, data in raw.items()}
    docs: dict[str, Document | None] = {}
    for name, path in (("rfp", rfp_path), ("proposal", proposal_path)):
        try:
            docs[name] = read_docx(root, path)
        except Unreadable:
            docs[name] = None
    tender_id = tender["tender_id"]
    if docs["rfp"] is None or docs["proposal"] is None:
        findings = [_unverifiable(tender_id, name, sha[name]) for name in ("rfp", "proposal") if docs[name] is None]
    else:
        findings = _sbc_findings(tender_id, docs["rfp"], docs["proposal"]) + \
            _activity_findings(tender, docs["rfp"], docs["proposal"]) + \
            _standard_findings(tender_id, docs["rfp"], docs["proposal"]) + \
            _duration_findings(tender_id, docs["rfp"], docs["proposal"])
    report_id = "RR-" + _key(tender_id, str(version), sha["rfp"], sha["proposal"])[:12]
    generated = _now()
    report = {"schema": "noor.review-report/v1", "report_id": report_id, "tender_id": tender_id,
              "proposal_version": version, "proposal_sha256": sha["proposal"], "rfp_sha256": sha["rfp"],
              "generated_at": generated, "approval_state": "proposed", "checks_run": list(CHECKS),
              "limitations": list(LIMITATIONS), "findings": findings, "synthetic": True}
    report_path = out_dir / "report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    gaps = [{"schema": "noor.gap-proposal/v1", "finding_key": f["finding_key"], "tender_id": tender_id,
             "report_id": report_id, "proposal_version": version, "criterion_id": f["criterion_id"],
             "summary": f["message"][:500], "state": "pending", "synthetic": True}
            for f in findings if f["result"] == "mismatch"]
    gaps_path = out_dir / "gaps.json"
    gaps_path.write_text(json.dumps(gaps, ensure_ascii=False, indent=2), encoding="utf-8")
    sealed = seal_mod.create(report_id, generated, {
        "rfp": (Path(rfp_path), "rfp-" + sha["rfp"][:12]),
        "proposal": (Path(proposal_path), f"v{version}"),
        "report": (report_path, report_id)})
    seal_path = out_dir / "seal.json"
    seal_path.write_text(json.dumps(sealed, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"report": str(report_path), "seal": str(seal_path), "gaps": str(gaps_path),
            "report_id": report_id, "mismatches": len(gaps)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="jr_cli.review")
    parser.add_argument("--root", required=True, help="the only folder files may be read from")
    parser.add_argument("--rfp", required=True)
    parser.add_argument("--proposal", required=True)
    parser.add_argument("--tender", required=True, help="noor.tender/v1 JSON")
    parser.add_argument("--version", type=int, required=True)
    parser.add_argument("--out-dir", required=True)
    args = parser.parse_args(argv)
    try:
        tender = json.loads(Path(args.tender).read_text(encoding="utf-8"))
        from noor_contracts.validate import validate
        validate(tender, "tender")
        result = review(root=Path(args.root), rfp_path=Path(args.rfp), proposal_path=Path(args.proposal),
                        tender=tender, version=args.version, out_dir=Path(args.out_dir))
    except PermissionError:
        print("refused: file outside the allowed root", file=sys.stderr)
        return 3
    except Exception as exc:  # noqa: BLE001 - one honest failure line, no partial result
        print(f"review failed: {type(exc).__name__}", file=sys.stderr)
        return 2
    print(json.dumps({k: v for k, v in result.items() if k in ("report_id", "mismatches")}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
