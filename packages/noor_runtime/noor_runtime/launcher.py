"""Suite launcher core (002 T042): refuse early, then start the home and received platforms.

``launcher/noor-suite.ps1`` is a thin wrapper around ``python -m noor_runtime.launcher``.
Everything that decides *whether* to start lives here so it is tested on every OS:

* every required variable is named when missing (002 tasks.md, «متغيرات البيئة»), with
  no defaults (principle III);
* the identity profile must build (US4-2), and any provider file in ``cloud`` mode is
  refused (US5-2, FR-015) — this edition has no cloud path at all;
* a platform starts only when its snapshot was received (``platforms/_snapshots/<id>.json``)
  and only on its loopback port from plan.md; ATPAS is a desktop app opened from the home.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

from .edition import NOOR_EDITION, assert_loopback

HOME_VARS = (
    "NOOR_DATA_DIR", "NOOR_EXCHANGE_DIR", "NOOR_IDENTITY_DIR", "NOOR_SECRET_KEY",
    "NOOR_HOME_SIGNING_KEY_FILE", "NOOR_PW_PROPOSAL_MANAGER", "NOOR_PW_REVIEW_APPROVER",
    "NOOR_PW_MEMBER", "NOOR_PW_VIEWER",
)
WEB_PLATFORM_VARS = ("NOOR_HOME_PUBLIC_KEY_FILE",)


@dataclass(frozen=True)
class PlatformSpec:
    platform_id: str
    snapshot: str            # file name under platforms/_snapshots/
    port: int | None         # loopback port from plan.md (None = desktop)
    variables: tuple[str, ...]
    command: tuple[str, ...] = field(default=())   # relative to the repo root; empty = defined at import
    workdir: str = ""


PLATFORMS: tuple[PlatformSpec, ...] = (
    PlatformSpec("nmis_full", "nmis_full.json", 5311,
                 WEB_PLATFORM_VARS + ("NOOR_PLATFORM_KEY_NMIS_FULL", "DASHBOARD_PASSWORD", "ADMIN_PASSWORD"),
                 ("{python}", "web_dashboard.py"), "platforms/nmis/full"),
    PlatformSpec("radar", "radar.json", 5312,
                 WEB_PLATFORM_VARS + ("NOOR_PLATFORM_KEY_RADAR", "NOOR_RADAR_DB")),
    PlatformSpec("quick_analysis", "quick-analysis.json", 5313,
                 WEB_PLATFORM_VARS + ("NOOR_PLATFORM_KEY_QUICK_ANALYSIS", "NOOR_PROVIDER_CONFIG_DIR")),
    PlatformSpec("atpas", "atpas.json", None, ("NOOR_ATPAS_DATA_DIR", "NOOR_ATPAS_CONTENT_DIR")),
    PlatformSpec("jouready", "jouready.json", 5314,
                 WEB_PLATFORM_VARS + ("NOOR_PLATFORM_KEY_JOUREADY", "NOOR_PROVIDER_CONFIG_DIR",
                                      "JR_STATE_DIR", "JR_DATA_DIR", "JR_USAGE_LOG", "JR_TENDERS_ROOT")),
)
HOME_PORT = 5310


class LaunchRefused(Exception):
    """The suite must not start; the message names the reason for the owner."""


def received(repo: Path) -> list[PlatformSpec]:
    """Platforms whose snapshot manifest is in the repository (FR-006/007)."""
    folder = repo / "platforms" / "_snapshots"
    return [spec for spec in PLATFORMS if (folder / spec.snapshot).is_file()]


def missing_variables(env: dict, specs: list[PlatformSpec]) -> list[str]:
    names: list[str] = list(HOME_VARS)
    for spec in specs:
        names.extend(name for name in spec.variables if name not in names)
    return [name for name in names if not env.get(name)]


def check_provider_configs(env: dict) -> list[str]:
    """Return the platforms with a provider file; refuse cloud mode and non-loopback endpoints."""
    folder = env.get("NOOR_PROVIDER_CONFIG_DIR")
    if not folder:
        return []
    seen = []
    for path in sorted(Path(folder).glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise LaunchRefused(f"provider config unreadable: {path.name}") from exc
        if not isinstance(data, dict) or data.get("schema") != "noor.provider-config/v1":
            raise LaunchRefused(f"provider config is not noor.provider-config/v1: {path.name}")
        if data.get("mode") != "local":
            raise LaunchRefused(f"cloud provider mode refused in the {NOOR_EDITION} edition: {path.name}")
        try:
            assert_loopback(data.get("endpoint", ""))
        except ValueError as exc:
            raise LaunchRefused(f"provider endpoint must be loopback: {path.name}") from exc
        seen.append(str(data.get("platform_id")))
    return seen


def check_identity(env: dict) -> None:
    try:
        from noor_identity.build import build_identity
    except ImportError as exc:  # pragma: no cover - packaging error, named for the owner
        raise LaunchRefused("noor_identity package is not installed") from exc
    try:
        build_identity(env["NOOR_IDENTITY_DIR"])
    except Exception as exc:  # the builder raises on a missing or invalid profile
        raise LaunchRefused(f"identity profile missing or invalid: {exc}") from exc


def preflight(env: dict, repo: Path) -> list[PlatformSpec]:
    """Run every refusal check; return the platforms that will be started."""
    specs = received(repo)
    missing = missing_variables(env, specs)
    if missing:
        raise LaunchRefused("Missing environment variables: " + ", ".join(missing))
    check_identity(env)
    check_provider_configs(env)
    return specs


def plan(specs: list[PlatformSpec], *, python: str) -> list[dict]:
    """The processes to start, home first; desktop and not-yet-wired platforms are listed, not run."""
    steps = [{"platform_id": "home", "port": HOME_PORT, "argv": [python, "-m", "noor_registry.app"],
              "workdir": "."}]
    for spec in specs:
        if spec.port is None:
            steps.append({"platform_id": spec.platform_id, "port": None, "argv": None,
                          "note": "desktop: opened from the home with a launch ticket"})
            continue
        argv = [python if part == "{python}" else part for part in spec.command] or None
        steps.append({"platform_id": spec.platform_id, "port": spec.port, "argv": argv,
                      "workdir": spec.workdir or None,
                      "note": None if argv else "received; start command is set when its session layer lands"})
    return steps


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="noor_runtime.launcher")
    parser.add_argument("--repo", default=str(Path(__file__).resolve().parents[3]))
    parser.add_argument("--check", action="store_true", help="run the refusal checks and print the plan only")
    args = parser.parse_args(argv)
    repo = Path(args.repo).resolve()
    try:
        specs = preflight(dict(os.environ), repo)
    except LaunchRefused as exc:
        print(f"Refusing to start. {exc}", file=sys.stderr)
        return 2
    steps = plan(specs, python=sys.executable)
    for step in steps:
        where = f"127.0.0.1:{step['port']}" if step["port"] else "desktop"
        print(f"{step['platform_id']}: {where}" + (f" ({step['note']})" if step.get("note") else ""))
    if args.check:
        return 0
    children = []
    try:
        for step in steps:
            if not step.get("argv"):
                continue
            # argv comes only from the fixed PLATFORMS table above, never from input or files.
            children.append(subprocess.Popen(step["argv"], cwd=str(repo / step["workdir"])))  # noqa: S603
        return children[0].wait() if children else 0
    finally:
        for child in children[1:]:
            if child.poll() is None:
                child.terminate()


if __name__ == "__main__":
    raise SystemExit(main())
