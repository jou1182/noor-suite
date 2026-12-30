"""Read .docx text with stable locators: ``p<n>`` for body paragraphs, ``t<n>:r<r>c<c>`` for cells."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

MAX_BYTES = 20 * 1024 * 1024
MAX_BLOCKS = 20_000


class Unreadable(Exception):
    """The file exists but cannot be read; checks on it are ``unverifiable``, never ``not found``."""


@dataclass(frozen=True)
class Block:
    locator: str
    text: str


@dataclass(frozen=True)
class Document:
    sha256: str
    size: int
    blocks: tuple[Block, ...]

    @property
    def text(self) -> str:
        return "\n".join(block.text for block in self.blocks)


def confine(root: Path, path: Path) -> Path:
    root = Path(root).resolve()
    resolved = Path(path).resolve()
    if not resolved.is_relative_to(root) or not resolved.is_file():
        raise PermissionError("file is outside the allowed root")
    return resolved


def read_docx(root: Path, path: Path) -> Document:
    target = confine(root, path)
    data = target.read_bytes()
    if len(data) > MAX_BYTES:
        raise Unreadable("file too large")
    digest = hashlib.sha256(data).hexdigest()
    try:
        from docx import Document as load
        doc = load(str(target))
    except Exception as exc:  # corrupt or not a Word file
        raise Unreadable("not a readable .docx") from exc
    blocks = []
    for index, paragraph in enumerate(doc.paragraphs, start=1):
        if paragraph.text.strip():
            blocks.append(Block(f"p{index}", paragraph.text))
    for t_index, table in enumerate(doc.tables, start=1):
        for r_index, row in enumerate(table.rows, start=1):
            for c_index, cell in enumerate(row.cells, start=1):
                if cell.text.strip():
                    blocks.append(Block(f"t{t_index}:r{r_index}c{c_index}", cell.text))
    if len(blocks) > MAX_BLOCKS:
        raise Unreadable("too many elements")
    return Document(digest, len(data), tuple(blocks))
