"""Integrity seal over rfp, proposal and report (FR-016): SHA-256 only — not a signature."""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

NOTICE = "integrity-only; not a signature; does not prove issuer identity"
ROLES = ("rfp", "proposal", "report")


def entry(role: str, path: Path, version_id: str) -> dict:
    data = Path(path).read_bytes()
    return {"role": role, "sha256": hashlib.sha256(data).hexdigest(), "size": len(data),
            "version_id": version_id}


def create(report_id: str, created_at: str, files: dict[str, tuple[Path, str]]) -> dict:
    return {"schema": "noor.seal/v1", "report_id": report_id, "algorithm": "sha256",
            "created_at": created_at,
            "entries": [entry(role, *files[role]) for role in ROLES],
            "notice": NOTICE, "synthetic": True}


def verify(seal: dict, files: dict[str, Path]) -> list[str]:
    """Return the roles whose file no longer matches (empty = intact)."""
    broken = []
    for item in seal["entries"]:
        data = Path(files[item["role"]]).read_bytes()
        if hashlib.sha256(data).hexdigest() != item["sha256"] or len(data) != item["size"]:
            broken.append(item["role"])
    return broken


def main(argv: list[str] | None = None) -> int:
    import argparse
    parser = argparse.ArgumentParser(prog="jr_cli.seal", description="verify-seal")
    parser.add_argument("seal")
    parser.add_argument("--rfp", required=True)
    parser.add_argument("--proposal", required=True)
    parser.add_argument("--report", required=True)
    args = parser.parse_args(argv)
    seal = json.loads(Path(args.seal).read_text(encoding="utf-8"))
    broken = verify(seal, {"rfp": args.rfp, "proposal": args.proposal, "report": args.report})
    print(json.dumps({"intact": not broken, "changed": broken, "notice": NOTICE}))
    return 0 if not broken else 1


if __name__ == "__main__":
    sys.exit(main())
