"""Cuts documents into passages. Headings and table headers travel with every passage."""
from __future__ import annotations

import re
from dataclasses import dataclass

from .parsers import Block
from .text import tokens

_SENT = re.compile(r"(?<=[.!?。！？])\s+|(?<=[다요음함됨]\.)\s*|\n+")
HARD_CHARS = 3600  # never send more than this to the search models


@dataclass
class Chunk:
    text: str
    context: str
    where: str
    kind: str = "text"
    page: int = 0
    ocr: bool = False


def _pieces(text: str, limit: int) -> list[str]:
    """Paragraphs, then sentences, then hard cuts, so that nothing exceeds the limit."""
    out = []
    for para in text.split("\n\n"):
        if tokens(para) <= limit:
            out.append(para)
            continue
        for s in _SENT.split(para):
            s = s.strip()
            if not s:
                continue
            if tokens(s) <= limit and len(s) <= HARD_CHARS:
                out.append(s)
            else:
                step = max(200, int(len(s) * limit / tokens(s)))
                out += [s[i:i + step] for i in range(0, len(s), step)]
    return [p for p in out if p.strip()]


def _span(blocks: list[Block]) -> str:
    ws = list(dict.fromkeys(b.where for b in blocks if b.where))
    if len(ws) <= 1:
        return ws[0] if ws else ""
    a, b = re.match(r"(.*?)(\d+)$", ws[0]), re.match(r"(.*?)(\d+)$", ws[-1])
    return f"{a[1].rstrip()}s {a[2]}-{b[2]}" if a and b and a[1] == b[1] else ws[0]


def row_text(header: list[str], row: list[str]) -> str:
    return " | ".join(f"{h}: {v}" if h else v for h, v in zip(header, row) if v)


def chunk(blocks: list[Block], title: str, size=420, overlap=60) -> list[Chunk]:
    out: list[Chunk] = []
    heads: list[tuple[int, str]] = []
    buf: list[tuple[str, Block]] = []

    def context():
        return " > ".join([title] + [h for _, h in heads][-3:])

    def flush(keep=False):
        nonlocal buf
        if not buf:
            return
        text = "\n".join(p for p, _ in buf)
        if re.search(r"\w", text):
            out.append(Chunk(text, context(), _span([b for _, b in buf]), page=buf[0][1].page, ocr=any(b.ocr for _, b in buf)))
        tail, n = [], 0
        if keep:
            for p, b in reversed(buf):
                n += tokens(p)
                if n > overlap:
                    break
                tail.insert(0, (p, b))
        buf = tail if len(tail) < len(buf) else []

    for b in blocks:
        if b.kind == "heading":
            # A title directly above a lower heading is already in the context of what follows.
            if len(buf) == 1 and buf[0][1].kind == "heading" and heads and heads[-1][0] < (b.level or 1):
                buf = []
            flush()
            while heads and heads[-1][0] >= (b.level or 1):
                heads.pop()
            heads.append((b.level or 1, b.text.replace("\n", " ")[:160]))
            # The heading is also part of the text, so a section with only a heading is found.
            buf.append((b.text, b))
        elif b.kind == "table":
            if buf and not (len(buf) == 1 and buf[0][1].kind == "heading"):
                flush()
            buf = []
            out += _table(b, context(), int(size * 0.8))
        else:
            for p in _pieces(b.text, size):
                have = sum(tokens(x) for x, _ in buf)
                if buf and (have + tokens(p) > size or sum(len(x) for x, _ in buf) + len(p) > HARD_CHARS):
                    flush(keep=True)
                buf.append((p, b))
    flush()
    return out


def _table(b: Block, ctx: str, size: int) -> list[Chunk]:
    out, cur, n, start = [], [], 0, 0
    rows = b.rows or [[""] * len(b.header)]
    header_only = not b.rows

    def emit(end):
        if not cur:
            return
        where = b.where
        if b.first_row:
            where = f"{b.where} rows {b.first_row + start}-{b.first_row + end}"
        out.append(Chunk("\n".join(cur), ctx, where, "table", b.page, b.ocr))

    for i, r in enumerate(rows):
        t = " | ".join(b.header) if header_only else row_text(b.header, r)
        for part in (_pieces(t, size) if tokens(t) > size else [t]):
            k = tokens(part)
            if cur and n + k > size:
                emit(i - 1)
                cur, n, start = [], 0, i
            cur.append(part)
            n += k
    emit(len(rows) - 1)
    return out
