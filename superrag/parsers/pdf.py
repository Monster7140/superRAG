"""PDF reader. Handles normal, scanned, mixed, multi-column and table-heavy files."""
from __future__ import annotations

import logging
import re
from collections import Counter
from pathlib import Path
from statistics import median

import pdfplumber
import pypdfium2 as pdfium

from .. import config
from ..text import clean
from . import Block, Parsed, ParseError, layout, ocr

logging.getLogger("pdfminer").setLevel(logging.ERROR)


def _broken(text: str) -> bool:
    """True when the page has a text layer that is not readable (missing font tables)."""
    t = re.sub(r"\s", "", text)
    if len(t) < 12:
        return False
    bad = t.count("\ufffd") + sum("\ue000" <= c <= "\uf8ff" for c in t) + 5 * len(re.findall(r"\(cid:\d+\)", t))
    return bad / len(t) > 0.12


def render(doc, i: int, dpi: int, box=None):
    page = doc[i]
    try:
        w, h = page.get_size()
        scale = min(dpi / 72, 5000 / max(w, h, 1))
        img = page.render(scale=scale).to_pil().convert("RGB")
    finally:
        page.close()
    if box:
        img = img.crop(tuple(int(v * scale) for v in box))
    import numpy as np
    return np.asarray(img)


def _cell(c):
    return clean(str(c or "")).replace("\n", " ")


def _tables(page):
    found = []
    try:
        for t in page.find_tables():
            data = [[_cell(c) for c in r] for r in t.extract()]
            data = [r for r in data if any(r)]
            filled = sum(bool(c) for r in data for c in r)
            cols = max((sum(bool(c) for c in r) for r in data), default=0)
            if len(data) >= 2 and cols >= 2 and filled >= 4:
                keep = [j for j in range(len(data[0])) if any(j < len(r) and r[j] for r in data)]
                found.append((t.bbox, [[r[j] if j < len(r) else "" for j in keep] for r in data]))
    except Exception:  # damaged drawing commands: the text is still read below
        return []
    return found


def _inside(w, b):
    x, y = (w["x0"] + w["x1"]) / 2, (w["top"] + w["bottom"]) / 2
    return b[0] - 1 <= x <= b[2] + 1 and b[1] - 1 <= y <= b[3] + 1


def table_block(data, where, page=0, used_ocr=False) -> Block:
    return Block("", "table", where, page, header=data[0], rows=data[1:], ocr=used_ocr)


def _ocr_blocks(img, no, tag="") -> list[Block]:
    segs, _ = ocr.read(img)
    out = []
    for group in layout.order(segs, img.shape[1]):
        t = clean(layout.to_text(group))
        if t:
            out.append(Block(tag + t, "text", f"page {no}", no, ocr=True))
    return out


def _page(pl, doc, i, body_size, mode, dpi, warnings) -> list[Block]:
    no, where = i + 1, f"page {i + 1}"
    W, H = float(pl.width), float(pl.height)
    words = pl.extract_words(extra_attrs=["size", "fontname"], keep_blank_chars=False, use_text_flow=False, x_tolerance_ratio=0.15)
    ox, oy = pl.bbox[0], pl.bbox[1]
    raw = " ".join(w["text"] for w in words)
    images = [(max(m["x0"] - ox, 0), max(m["top"] - oy, 0), min(m["x1"] - ox, W), min(m["bottom"] - oy, H)) for m in pl.images]
    area = lambda b: max(b[2] - b[0], 0) * max(b[3] - b[1], 0) / max(W * H, 1)
    covered = sum(area(b) for b in images)
    chars = len(re.sub(r"\s", "", raw))
    scanned = chars < 25 and (covered > 0.2 or chars == 0) or _broken(raw)
    if mode == "always" or (mode == "auto" and scanned):
        has_ink = images or words or pl.curves or pl.rects or pl.lines
        if not has_ink:
            return []
        if ocr.available():
            got = _ocr_blocks(render(doc, i, dpi), no)
            if got or not chars:
                return got
        else:
            warnings.append("Scanned pages were skipped because the OCR models are missing from models/ocr")
    if _broken(raw):
        return []

    blocks: list[tuple[float, float, Block]] = []
    tabs = _tables(pl) if (pl.lines or pl.rects or pl.curves) else []
    for bbox, data in tabs:
        blocks.append((bbox[1], bbox[0], table_block(data, where, no)))
    rest = [w for w in words if not any(_inside(w, b) for b, _ in tabs)]
    order = []
    for group in layout.order(layout.segments(rest), W):
        for part in _split_headings(group, body_size):
            order.append(part)
    # Tables are placed before the first text that starts below them.
    out, pending = [], sorted(blocks, key=lambda b: b[0])
    for kind, segs, lvl in order:
        top = min(s.top for s in segs)
        while pending and pending[0][0] <= top:
            out.append(pending.pop(0)[2])
        t = clean(layout.to_text(segs))
        if t:
            out.append(Block(t, kind, where, no, lvl))
    out += [b for _, _, b in pending]

    if mode == "auto" and config.get("index.ocr_images") and ocr.available():
        for b in sorted(images, key=area, reverse=True)[:6]:
            if area(b) < 0.05 or sum(_inside(w, b) for w in words) > 5:
                continue  # small logo, or a scan that already has a text layer
            got = _ocr_blocks(render(doc, i, dpi, b), no)
            text = "\n".join(g.text for g in got)
            if len(text) > 12:
                out.append(Block("[Picture] " + text, "text", where, no, ocr=True))
    return out


def _split_headings(group, body):
    """Separate headings (larger or bold short lines) from paragraphs."""
    cur, out = [], []
    for r in layout.rows(group):
        size = median(s.size for s in r)
        text = " ".join(s.text for s in r)
        big = body and size >= body * 1.18
        bold = all(s.bold for s in r) and len(r) == 1
        if (big or bold) and 2 <= len(text) <= 120 and not text.endswith((".", ",", ";")) and re.search(r"[^\W\d_]", text):
            if cur:
                out.append(("text", cur, 0))
                cur = []
            out.append(("heading", r, 1 if big and size >= body * 1.5 else 2 if big else 3))
        else:
            cur += r
    if cur:
        out.append(("text", cur, 0))
    return out


def _drop_running_lines(blocks: list[Block], pages: int) -> list[Block]:
    """Remove headers, footers and page numbers that repeat on most pages."""
    if pages < 4:
        return blocks
    norm = lambda s: re.sub(r"\d+", "#", s.strip())
    edge = Counter()
    by_page: dict[int, list[str]] = {}
    for b in blocks:
        if b.kind != "table":
            by_page.setdefault(b.page, []).extend(b.text.split("\n"))
    for lines in by_page.values():
        edge.update({norm(x) for x in lines[:2] + lines[-2:] if x.strip()})
    junk = {k for k, n in edge.items() if n >= max(3, 0.5 * pages) and len(k) < 120}
    out = []
    for b in blocks:
        if b.kind != "table":
            lines = b.text.split("\n")
            b.text = "\n".join(x for x in lines if norm(x) not in junk)
            if not b.text.strip():
                continue
        out.append(b)
    return out


def parse(path: Path, progress) -> Parsed:
    out = Parsed()
    mode, dpi = config.get("index.ocr"), config.get("index.ocr_dpi")
    try:
        doc = pdfium.PdfDocument(str(path))
    except pdfium.PdfiumError as e:
        if "password" in str(e).lower():
            raise ParseError("This PDF is protected with a password. Save a copy without the password and add that.")
        raise ParseError("This PDF is damaged and cannot be opened")
    try:
        try:
            pl = pdfplumber.open(str(path), unicode_norm="NFC")
        except Exception:
            pl = None
        n = len(doc)
        out.pages = n
        sizes = Counter()
        if pl:
            for p in pl.pages[: min(n, 12)]:
                try:
                    for c in p.chars:
                        sizes[round(c["size"] * 2) / 2] += 1
                    p.close()
                except Exception:
                    pass
        body = sizes.most_common(1)[0][0] if sizes else 0
        for i in range(n):
            progress(i, n)
            try:
                if not pl:
                    raise ValueError("no layout reader")
                page = pl.pages[i]
                out.blocks += _page(page, doc, i, body, mode, dpi, out.warnings)
                page.close()
            except ParseError:
                raise
            except Exception:  # fall back to plain text so that one odd page never loses the file
                page = doc[i]
                t = clean(page.get_textpage().get_text_bounded())
                page.close()
                if t:
                    out.blocks.append(Block(t, "text", f"page {i + 1}", i + 1))
                elif mode != "off" and ocr.available():
                    out.blocks += _ocr_blocks(render(doc, i, dpi), i + 1)
        if pl:
            pl.close()
    finally:
        doc.close()
    out.blocks = _drop_running_lines(out.blocks, n)
    out.warnings = list(dict.fromkeys(out.warnings))
    return out
