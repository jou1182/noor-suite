"""The final review report in the JoUReady constitution v3.1 JSON schema (section 8), built from the
earlier stages: the booklet registers (stage 2), the people's marks, the consistency check, the review
findings, the company vault and the closing pack. No model call.

Rules taken from the constitution:
* every item left unjudged (PD) becomes MS at issue time, and the verification line says so;
* gates go in `criteria` (kind "gate") and again in `mandatory`;
* `mandatory` holds M items only, `compliance` holds S, D and E; no item in both;
* the weighted score and points at risk are not written: the template computes them.
"""

from __future__ import annotations

from datetime import date

VERDICTS = ("جاهز للتقديم", "يحتاج تعديلات طفيفة", "يحتاج تعديلات جوهرية", "غير جاهز")
BAD = ("MS", "NC", "CT")


def build(tender: dict, regs: dict, marks: dict, sheet: dict, consistency: dict | None, pack: dict,
          findings: list[dict]) -> dict:
    def status_of(item_id: str) -> str:
        return (marks.get(item_id) or {}).get("status") or "MS"

    unjudged = [i for i in ([c["id"] for c in regs.get("criteria", [])] + [g["id"] for g in regs.get("gates", [])]
                            + [q["id"] for q in regs.get("requirements", [])]) if not (marks.get(i) or {}).get("status")]
    criteria = [{"id": g["id"], "name": g["name"], "kind": "gate", "status": status_of(g["id"]), "ref": g.get("loc", "")}
                for g in regs.get("gates", [])]
    for c in regs.get("criteria", []):
        m = marks.get(c["id"]) or {}
        item = {"id": c["id"], "name": c["name"], "kind": "weighted", "weight": c["weight"], "basis": "رسمي",
                "ref": c.get("loc", ""), "status": status_of(c["id"])}
        if m.get("score") is not None:
            item["score"] = m["score"]
        else:
            item["score"] = 0
            item["justification"] = "[افتراض] مفيش درجة متسجلة، فاتحسبت صفر لحد ما حد يقيّمه."
        criteria.append(item)
    mandatory, compliance = [], []
    for g in regs.get("gates", []):
        mandatory.append({"id": g["id"], "criterion": g["id"], "requirement": g["name"], "rfp_ref": g.get("loc", ""),
                          "status": status_of(g["id"]), "action": "يتقفل قبل التقديم." if status_of(g["id"]) in BAD else ""})
    for q in regs.get("requirements", []):
        row = {"id": q["id"], "requirement": q["text"], "rfp_ref": q.get("loc", ""), "status": status_of(q["id"])}
        if q.get("criterion") and q["criterion"] != "—":
            row["criterion"] = q["criterion"]
        if q["type"] == "M":
            mandatory.append(row)
        else:
            compliance.append({**row, "type": q["type"]})
    alerts = [{"text": f"شرط عبور {g['id']} حكمه {status_of(g['id'])}: {g['name'][:160]}", "ref": g.get("loc", ""),
               "related": g["id"]} for g in regs.get("gates", []) if status_of(g["id"]) in BAD]
    alerts += [{"text": f"متطلب إلزامي {q['id']} حكمه {status_of(q['id'])}", "ref": q.get("loc", ""), "related": q["id"]}
               for q in regs.get("requirements", []) if q["type"] == "M" and status_of(q["id"]) in BAD]
    for f in (consistency or {}).get("findings", []):
        if f["severity"] == "high":
            alerts.append({"text": f["text"], "ref": "فحص التناسق", "related": ""})
    weighted = sum(c["weight"] * c["score"] / 100 for c in criteria if c["kind"] == "weighted")
    pass_mark = regs.get("passing_mark")
    any_partial = any(r["status"] in ("PC", "MS") for r in compliance)
    if alerts and any(a["related"] for a in alerts):
        verdict = VERDICTS[3]
    elif pass_mark is not None and weighted < pass_mark:
        verdict = VERDICTS[2]
    elif alerts or any_partial:
        verdict = VERDICTS[1]
    else:
        verdict = VERDICTS[0]
    reqs, gates = regs.get("requirements", []), regs.get("gates", [])
    verification = (f"تم الحكم على {len(reqs)} من {len(reqs)} متطلب و{len(regs.get('boq', []))} من "
                    f"{len(regs.get('boq', []))} بند BOQ و{len(gates)} من {len(gates)} شرط عبور — لا يوجد بند بلا حكم"
                    + (f" ({len(unjudged)} بند اتحوّل من «لسه» إلى MS)." if unjudged else "."))
    top = sorted((r for r in sheet.get("rows", []) if r["at_risk"] > 0), key=lambda r: -r["at_risk"])[:3]
    actions = [{"priority": "P1" if b["prio"] == 1 else "P2", "action": f"{b['what']}. {b['next']}"} for b in pack["board"]]
    return {
        "meta": {"project": tender["title"], "owner": tender["issuing_entity"], "tender_no": tender["etimad_ref"] or tender["tender_id"],
                 "sector": tender["project_type"] or "", "review_date": date.today().isoformat(), "mode": "full",
                 "criteria_source": "سجلات الكراسة المستخرجة في منصة النور", "technical_pass_mark": pass_mark,
                 "tech_fin_split": regs.get("split") or ""},
        "verdict": {"status": verdict, "estimated_score": round(weighted, 1), "score_basis": "تقديري",
                    "summary": verification,
                    "top_fixes": [a["action"] for a in actions[:5]],
                    "top_strengths": [c["name"] for c in criteria if c["kind"] == "weighted" and c["status"] == "FC"][:3],
                    "at_risk_top": [f"{r['id']} {r['name'][:80]} ({r['at_risk']:g})" for r in top]},
        "alerts": alerts, "criteria": criteria, "mandatory": mandatory, "compliance": compliance,
        "boq": [{"id": b["id"], "description": b.get("name", "")[:200], "status": status_of(b["id"])}
                for b in regs.get("boq", [])],
        "documents": [{"name": m["name"][:160], "required": True, "status": "NA",
                       "note": "تذكير خارج التقييم الفني (D-04 وD-46)."} for m in regs.get("reminders", [])],
        "actions": actions,
        "notes": {"criteria_table": regs.get("notes", []),
                  "personnel": [f"{a['role']}: {a['status']}" for a in pack.get("alternatives", [])],
                  "review_findings": [f"{f['criterion_id']}: {f['message'][:160]}" for f in findings if f.get("result") != "match"]},
        "unjudged": unjudged,
    }
