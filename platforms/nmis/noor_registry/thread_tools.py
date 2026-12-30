"""Shared helpers for the build (W3) and review (W4) links: tool runs and the artifact store."""

from __future__ import annotations

import os
import sys
import uuid
from pathlib import Path

from .artifacts import ArtifactStore
from .registry import RegistryError
from .runners import run_tool

REPO = Path(__file__).resolve().parents[3]
PROJECT_TYPES = ("water_network", "sewer_network", "storm_network", "roads", "buildings")


def store(config) -> ArtifactStore:
    return ArtifactStore(Path(config.data_dir) / "artifacts")


def work_dir(config) -> Path:
    path = Path(config.data_dir) / "work" / uuid.uuid4().hex
    path.mkdir(parents=True)
    return path


def env_dir(name: str) -> Path:
    """An absolute folder outside the repository, named by an environment variable."""
    value = os.environ.get(name)
    if not value:
        raise RegistryError("not_configured", f"{name} is not set")
    path = Path(value)
    if not path.is_absolute() or not path.is_dir() or path.resolve().is_relative_to(REPO.resolve()):
        raise RegistryError("not_configured", f"{name} must be an absolute folder outside the repository")
    return path


def run_platform_cli(platform_dir: str, module: str, args: list[str], cwd: Path, timeout: float = 120):
    paths = [str(REPO / "platforms" / platform_dir)]
    if os.environ.get("PYTHONPATH"):
        paths.append(os.environ["PYTHONPATH"])
    return run_tool([sys.executable, "-m", module, *args], timeout=timeout,
                    env={"PYTHONPATH": os.pathsep.join(paths), "PYTHONIOENCODING": "utf-8"}, cwd=cwd)


def docx_text(data: bytes) -> str | None:
    """Same block order as jr_cli.docs: paragraphs, then table cells. Used to verify quotes."""
    import io

    try:
        from docx import Document
        doc = Document(io.BytesIO(data))
    except Exception:
        return None
    parts = [p.text for p in doc.paragraphs if p.text.strip()]
    for table in doc.tables:
        for row in table.rows:
            parts.extend(cell.text for cell in row.cells if cell.text.strip())
    return "\n".join(parts)
