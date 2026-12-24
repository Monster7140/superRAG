"""Turns files into blocks of text with their position in the document."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


class ParseError(Exception):
    """The file cannot be read. The text is shown to the user."""


@dataclass
class Block:
    text: str
    kind: str = "text"            # text | heading | table
    where: str = ""               # "page 3", "Sheet1 rows 2-40"
    page: int = 0
    level: int = 0                # heading level
    header: list[str] = field(default_factory=list)   # table header
    rows: list[list[str]] = field(default_factory=list)
    ocr: bool = False
    first_row: int = 0            # row number of the first data row in a sheet


@dataclass
class Table:
    """A spreadsheet table that questions can be calculated over."""
    title: str
    where: str
    columns: list[str]
    rows: list[list]


@dataclass
class Parsed:
    blocks: list[Block] = field(default_factory=list)
    tables: list[Table] = field(default_factory=list)
    pages: int = 0
    warnings: list[str] = field(default_factory=list)


EXTENSIONS: dict[str, str] = {}


def _register():
    groups = {
        "pdf": "pdf",
        "sheets": "xlsx xlsm xltx xls csv tsv",
        "office": "docx docm pptx pptm odt ods odp hwpx hwp rtf",
        "plain": "txt md markdown log json jsonl xml html htm yaml yml ini cfg eml msg srt vtt "
                 "py js ts java c h cpp hpp cs go rs sql sh bat ps1 kt php rb",
        "image": "png jpg jpeg bmp tif tiff webp",
    }
    for mod, exts in groups.items():
        for e in exts.split():
            EXTENSIONS["." + e] = mod


_register()


def parse(path: Path, progress=lambda done, total: None) -> Parsed:
    mod = EXTENSIONS.get(path.suffix.lower())
    if not mod:
        raise ParseError(f"{path.suffix or 'This type of file'} is not supported")
    if path.stat().st_size == 0:
        raise ParseError("The file is empty")
    if mod == "pdf":
        from . import pdf as m
    elif mod == "sheets":
        from . import sheets as m
    elif mod == "office":
        from . import office as m
    elif mod == "image":
        from . import image as m
    else:
        from . import plain as m
    out = m.parse(path, progress)
    if not any(b.text.strip() or b.rows for b in out.blocks) and not out.tables:
        why = "; ".join(out.warnings) or "No text was found in this file"
        raise ParseError(why)
    return out
