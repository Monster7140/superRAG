"""Word, PowerPoint, OpenDocument, Hangul (HWP, HWPX) and RTF files."""
from __future__ import annotations

import re
import struct
import zipfile
import zlib
from pathlib import Path

from lxml import etree

from ..text import clean
from . import Block, Parsed, ParseError
from .sheets import add_grid

_XML = etree.XMLParser(resolve_entities=False, no_network=True, recover=True, huge_tree=True)


def _table(rows: list[list[str]], where="", page=0) -> Block | None:
    rows = [[clean(c).replace("\n", " ") for c in r] for r in rows]
    rows = [r for r in rows if any(r)]
    if not rows:
        return None
    w = max(map(len, rows))
    rows = [r + [""] * (w - len(r)) for r in rows]
    if w == 1 or len(rows) == 1:  # boxes used as frames around text
        return Block("\n".join(" | ".join(c for c in r if c) for r in rows), "text", where, page)
    return Block("", "table", where, page, header=rows[0], rows=rows[1:])


def _docx(path, out):
    import docx
    from docx.table import Table
    from docx.text.paragraph import Paragraph
    d = docx.Document(str(path))
    buf = []

    def flush():
        t = clean("\n".join(buf))
        buf.clear()
        if t:
            out.blocks.append(Block(t))

    def walk(parent, el):
        for ch in el.iterchildren():
            tag = etree.QName(ch).localname if isinstance(ch.tag, str) else ""
            if tag == "p":
                p = Paragraph(ch, parent)
                # Includes text that is inside links, tracked insertions and text boxes.
                t = "".join(x.text or "" if etree.QName(x).localname == "t" else "\t" if etree.QName(x).localname == "tab" else "\n"
                            for x in ch.iter("{*}t", "{*}tab", "{*}br") if not _in_fallback(x))
                if not t.strip():
                    continue
                style = (p.style.name or "").lower() if p.style is not None else ""
                m = re.match(r"(?:heading|제목) ?(\d)", style)
                if m or style == "title":
                    flush()
                    out.blocks.append(Block(clean(t), "heading", level=int(m[1]) if m else 1))
                else:
                    buf.append(("- " if "list" in style else "") + t)
            elif tag == "tbl":
                flush()
                t = Table(ch, parent)
                rows = []
                for r in t.rows:
                    cells, last = [], None
                    for c in r.cells:
                        if c._tc is not last:
                            cells.append(c.text)
                        last = c._tc
                    rows.append(cells)
                b = _table(rows)
                if b:
                    out.blocks.append(b)
            elif tag in ("sdt", "sdtContent", "ins", "smartTag"):
                walk(parent, ch)

    walk(d, d.element.body)
    flush()
    notes = [r for r in d.part.rels.values() if r.reltype.endswith(("/footnotes", "/endnotes"))]
    for r in notes:
        root = etree.fromstring(r.target_part.blob, _XML)
        t = clean("\n".join("".join(x.text or "" for x in n.iter("{*}t")) for n in root))
        if t:
            out.blocks.append(Block("Notes: " + t))


def _in_fallback(x):
    return any(etree.QName(a).localname == "Fallback" for a in x.iterancestors() if isinstance(a.tag, str))


def _pptx(path, out, progress):
    from pptx import Presentation
    from pptx.util import Emu
    pres = Presentation(str(path))
    n = len(pres.slides)
    out.pages = n

    def shapes(sh):
        for s in sh:
            if s.shape_type == 6:
                yield from shapes(s.shapes)
            else:
                yield s

    for i, slide in enumerate(pres.slides, 1):
        progress(i, n)
        where = f"slide {i}"
        title = slide.shapes.title
        if title is not None and title.has_text_frame and title.text_frame.text.strip():
            out.blocks.append(Block(clean(title.text_frame.text), "heading", where, i, 1))
        band = Emu(400000)
        items = sorted((s for s in shapes(slide.shapes) if title is None or s.shape_id != title.shape_id),
                       key=lambda s: ((s.top or 0) // band, s.left or 0))
        buf = []
        for s in items:
            if getattr(s, "has_table", False) and s.has_table:
                b = _table([[c.text for c in r.cells] for r in s.table.rows], where, i)
                if b:
                    out.blocks.append(b)
            elif getattr(s, "has_chart", False) and s.has_chart:
                try:
                    pl = s.chart.plots[0]
                    b = _table([["" , *[x.name or "" for x in pl.series]]] + [[str(c), *[str(x.values[k]) for x in pl.series]] for k, c in enumerate(pl.categories)], where, i)
                    if b:
                        out.blocks.append(b)
                except (IndexError, AttributeError, ValueError, KeyError):
                    pass
            elif s.has_text_frame and s.text_frame.text.strip():
                buf.append(s.text_frame.text)
            elif s.shape_type == 13:
                buf += _picture(s)
        t = clean("\n".join(buf))
        if t:
            out.blocks.append(Block(t, "text", where, i))
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame is not None:
            t = clean(slide.notes_slide.notes_text_frame.text)
            if t:
                out.blocks.append(Block("Speaker notes: " + t, "text", where, i))


def _picture(s) -> list[str]:
    from .. import config
    from . import layout, ocr
    if config.get("index.ocr") == "off" or not config.get("index.ocr_images") or not ocr.available():
        return []
    try:
        import io
        import numpy as np
        from PIL import Image
        im = Image.open(io.BytesIO(s.image.blob)).convert("RGB")
        if im.width * im.height < 60_000:
            return []
        im.thumbnail((3000, 3000))
        segs, _ = ocr.read(np.asarray(im))
        t = "\n".join(layout.to_text(g) for g in layout.order(segs, im.width))
        return ["[Picture] " + t] if len(t) > 12 else []
    except Exception:  # vector or damaged picture
        return []


def _odf(path, out):
    with zipfile.ZipFile(path) as z:
        root = etree.fromstring(z.read("content.xml"), _XML)
    T = "{urn:oasis:names:tc:opendocument:xmlns:table:1.0}"
    X = "{urn:oasis:names:tc:opendocument:xmlns:text:1.0}"
    O = "{urn:oasis:names:tc:opendocument:xmlns:office:1.0}"

    def text(e):
        return "".join(e.itertext())

    if path.suffix.lower() == ".ods":
        for tb in root.iter(T + "table"):
            grid = []
            for r in tb.iter(T + "table-row"):
                row = []
                for c in r:
                    if c.tag not in (T + "table-cell", T + "covered-table-cell"):
                        continue
                    n = int(c.get(T + "number-columns-repeated", 1))
                    kind = c.get(O + "value-type")
                    v = float(c.get(O + "value")) if kind in ("float", "currency", "percentage") and c.get(O + "value") \
                        else (c.get(O + "date-value") or text(c)) or None
                    row += [v] * (n if v is not None or n < 50 else 1)
                k = int(r.get(T + "number-rows-repeated", 1))
                grid += [row] * (k if any(x is not None for x in row) else 1)
            add_grid(out, grid, tb.get(T + "name", "Sheet"), named=True)
        return
    for e in root.iter(X + "h", X + "p", T + "table"):
        if e.tag == T + "table":
            b = _table([[text(c) for c in r.iter(T + "table-cell")] for r in e.iter(T + "table-row")])
            if b:
                out.blocks.append(b)
        elif not any(a.tag == T + "table" for a in e.iterancestors()):
            t = clean(text(e))
            if t:
                _add(out, t, int(e.get(X + "outline-level", 1)) if e.tag == X + "h" else 0)


def _add(out, t, level=0, where=""):
    if level:
        out.blocks.append(Block(t, "heading", where, level=level))
    elif out.blocks and out.blocks[-1].kind == "text" and out.blocks[-1].where == where and len(out.blocks[-1].text) < 6000:
        out.blocks[-1].text += "\n" + t
    else:
        out.blocks.append(Block(t, "text", where))


def _hwpx(path, out, progress):
    with zipfile.ZipFile(path) as z:
        names = sorted((n for n in z.namelist() if re.match(r"Contents/section\d+\.xml$", n)), key=lambda n: int(re.search(r"\d+", n)[0]))
        if not names:
            raise ParseError("This HWPX file has no readable text")

        def ptext(p):
            """Text of one paragraph, without the text of tables inside it."""
            bits = []
            for run in p.findall("{*}run"):
                for t in run.findall("{*}t"):
                    bits.append("".join(t.itertext()))
            return "".join(bits)

        def walk(el):
            for p in el.findall("{*}p"):
                t = clean(ptext(p))
                if t:
                    _add(out, t)
                for tb in p.iterfind("{*}run/{*}tbl"):
                    rows = [["\n".join(ptext(q) for q in tc.iter("{*}p")) for tc in tr.findall("{*}tc")] for tr in tb.findall("{*}tr")]
                    b = _table(rows)
                    if b:
                        out.blocks.append(b)
                for box in p.iterfind(".//{*}drawText/{*}subList"):
                    walk(box)

        for i, n in enumerate(names):
            progress(i, len(names))
            walk(etree.fromstring(z.read(n), _XML))


def _hwp(path, out, progress):
    """HWP 5 binary format: paragraph text records (tag 67) with table cells (tags 77, 72)."""
    import olefile
    if not olefile.isOleFile(str(path)):
        if zipfile.is_zipfile(path):
            return _hwpx(path, out, progress)
        raise ParseError("This HWP file is older than version 5. Save it as HWPX or PDF and add that.")
    with olefile.OleFileIO(str(path)) as ole:
        flags = struct.unpack("<I", ole.openstream("FileHeader").read()[36:40])[0]
        if flags & 2:
            raise ParseError("This HWP file is protected with a password. Save a copy without it and add that.")
        root = "ViewText" if flags & 4 else "BodyText"
        if flags & 4:
            raise ParseError("This HWP file is a protected distribution copy. Save it as PDF and add that.")
        secs = sorted((e for e in ole.listdir() if e[0] == root), key=lambda e: int(re.sub(r"\D", "", e[1]) or 0))
        for si, s in enumerate(secs):
            progress(si, len(secs))
            raw = ole.openstream(s).read()
            if flags & 1:
                raw = zlib.decompress(raw, -15)
            _hwp_records(raw, out)


def _hwp_records(raw, out):
    pos, n = 0, len(raw)
    table = None  # (level of the table record, columns, list of cells)

    def close():
        nonlocal table
        if table and table["cells"]:
            grid: dict[int, dict[int, str]] = {}
            for r, c, txt in table["cells"]:
                grid.setdefault(r, {})[c] = "\n".join(txt)
            w = max(max(r) for r in grid.values()) + 1
            b = _table([[grid[r].get(c, "") for c in range(w)] for r in sorted(grid)])
            if b:
                out.blocks.append(b)
        table = None

    while pos + 4 <= n:
        head = struct.unpack_from("<I", raw, pos)[0]
        tag, level, size = head & 0x3FF, (head >> 10) & 0x3FF, head >> 20
        pos += 4
        if size == 0xFFF:
            size = struct.unpack_from("<I", raw, pos)[0]
            pos += 4
        data = raw[pos:pos + size]
        pos += size
        if table and level < table["level"]:
            close()
        if tag == 77:
            close()
            table = {"level": level, "cells": []}
        elif tag == 72 and table and level == table["level"] and len(data) >= 12:
            col, row = struct.unpack_from("<HH", data, 8)
            table["cells"].append((row, col, []))
        elif tag == 67:
            t = clean(_hwp_text(data))
            if t:
                if table and table["cells"]:
                    table["cells"][-1][2].append(t)
                else:
                    _add(out, t)
    close()


def _hwp_text(data: bytes) -> str:
    out, i = [], 0
    while i + 1 < len(data):
        ch = data[i] | data[i + 1] << 8
        if ch in (10, 13):
            out.append("\n")
        elif ch < 32:
            if ch == 9:
                out.append(" ")
            if ch not in (0, 24, 25, 26, 27, 28, 29, 30, 31):
                i += 16  # inline and extended controls take 8 characters
                continue
        elif 0xD800 <= ch < 0xDC00 and i + 3 < len(data):
            out.append(data[i:i + 4].decode("utf-16-le", "replace"))
            i += 2
        else:
            out.append(chr(ch))
        i += 2
    return "".join(out)


def parse(path: Path, progress) -> Parsed:
    out = Parsed()
    ext = path.suffix.lower()
    try:
        if ext in (".docx", ".docm"):
            _docx(path, out)
        elif ext in (".pptx", ".pptm"):
            _pptx(path, out, progress)
        elif ext in (".odt", ".ods", ".odp"):
            _odf(path, out)
        elif ext == ".hwpx":
            _hwpx(path, out, progress)
        elif ext == ".hwp":
            _hwp(path, out, progress)
        elif ext == ".rtf":
            from striprtf.striprtf import rtf_to_text
            out.blocks.append(Block(clean(rtf_to_text(path.read_bytes().decode("latin-1"), errors="ignore"))))
    except ParseError:
        raise
    except Exception as e:
        with open(path, "rb") as f:
            if f.read(4) == b"\xd0\xcf\x11\xe0" and ext != ".hwp":
                raise ParseError("This file is protected with a password or uses the old Office format. Save it as a new file without a password.")
        raise ParseError(f"This file is damaged or not a real {ext} file ({type(e).__name__})")
    return out
