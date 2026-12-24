"""Spreadsheets: finds the tables in each sheet, their headers and their column types."""
from __future__ import annotations

import csv
import datetime as dt
import io
import re
import zipfile
from pathlib import Path

from ..text import clean
from . import Block, Parsed, ParseError, Table

MAX_ROWS = 300_000


def cell(v) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, float):
        return str(int(v)) if v.is_integer() and abs(v) < 1e15 else f"{v:.10g}"
    if isinstance(v, dt.datetime):
        return v.strftime("%Y-%m-%d") if v.time() == dt.time() else v.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(v, (dt.date, dt.time)):
        return v.isoformat()
    return clean(str(v)).replace("\n", " ")


_CURRENCY = r"(?:[$€£¥₩₹₫฿₽]|USD|EUR|GBP|JPY|KRW|CNY|VND|INR|US\$)"
# Units may follow a number. Latin letters only from this list, so that codes such as "12B" stay text.
_UNIT = r"(?:%|" + _CURRENCY + r"|kg|mg|g|t|km|mm|cm|m|kW|kWh|V|A|h|hrs?|min|pcs|ea|EA|[^\W\d_a-zA-Z]{1,3})"
_NUM = re.compile(rf"^(?:[-+]?{_CURRENCY}\s?)?\(?[-+]?{_CURRENCY}?\d[\d,]*(\.\d+)?\)?\s?{_UNIT}?$")


def number(s) -> float | int | None:
    """'1,234', '(500)', '12.5%' to numbers. Codes such as '007' stay text."""
    if isinstance(s, bool) or s is None:
        return None
    if isinstance(s, (int, float)):
        return s
    t = str(s).strip()
    if not _NUM.match(t) or re.match(r"^0\d", t):
        return None
    neg = t.startswith("(") and ")" in t
    digits = re.sub(r"[^\d.\-]", "", t)
    try:
        f = float(digits)
    except ValueError:
        return None
    f = -f if neg else f
    return int(f) if f.is_integer() else f


def _split(grid: list[list]) -> list[tuple[int, int, list[list]]]:
    """Cut a sheet where a fully empty row separates two tables."""
    parts, start = [], None
    empty_run = 0
    for i, r in enumerate(grid + [[]]):
        blank = not any(cell(c) for c in r)
        if blank:
            empty_run += 1
            if start is not None and (i == len(grid) or empty_run >= 1):
                parts.append((start, i, grid[start:i]))
                start = None
        else:
            empty_run = 0
            if start is None:
                start = i
    # Rows with the same columns after an empty row belong to the table above.
    merged = []
    for s, e, g in parts:
        if merged:
            ps, pe, pg = merged[-1]
            if s - pe <= 2 and len(pg) >= 3 and _shape(pg[-1]) == _shape(g[0]) and any(number(c) is not None for c in g[0]):
                merged[-1] = (ps, e, pg + [[]] * (s - pe) + g)
                continue
        merged.append((s, e, g))
    return merged


def _shape(r):
    return tuple(("n" if number(c) is not None else "t") if cell(c) else "" for c in r)


def _header(g: list[list]) -> tuple[int, int]:
    """First header row and number of header rows. (-1, 0) when the table has no header."""
    width = max(sum(bool(cell(c)) for c in r) for r in g[:30])
    if width < 2:
        return -1, 0
    for i, r in enumerate(g[:15]):
        filled = [c for c in r if cell(c)]
        if len(filled) < max(2, 0.6 * width):
            continue
        texty = sum(number(c) is None and not isinstance(c, (dt.date, dt.datetime)) for c in filled)
        if texty < 0.7 * len(filled):
            years = all(re.fullmatch(r"(19|20)\d\d", cell(c)) for c in filled if number(c) is not None)
            if not years:
                return -1, 0  # data starts at once
        depth = 1
        # Two-line headers: the second line is also all text, and numbers start under it.
        if i + 2 < len(g):
            nxt = [c for c in g[i + 1] if cell(c)]
            below = [c for c in g[i + 2] if cell(c)]
            numeric = lambda cs: any(number(c) is not None or isinstance(c, (dt.date, dt.datetime)) for c in cs)
            groups = len({cell(c) for c in filled}) < len(filled) or any(not cell(c) for c in r[:len(g[i + 1])])
            if nxt and below and groups and not numeric(nxt) and numeric(below):
                depth = 2
        return i, depth
    return -1, 0


def _names(g, i, depth, width) -> list[str]:
    names, seen = [], {}
    for j in range(width):
        parts = []
        for k in range(i, i + depth):
            v = cell(g[k][j]) if j < len(g[k]) else ""
            if not v and k < i + depth - 1:  # a group title written once over several columns
                left = [cell(x) for x in g[k][:j] if cell(x)]
                v = left[-1] if left else ""
            if v and v not in parts:
                parts.append(v)
        n = " ".join(parts) or f"Column {j + 1}"
        seen[n] = seen.get(n, 0) + 1
        names.append(n if seen[n] == 1 else f"{n} ({seen[n]})")
    return names


def add_grid(out: Parsed, grid: list[list], sheet: str, first_row=1, named=False):
    if named:
        out.blocks.append(Block(sheet, "heading", sheet, level=1))
    parts = _split(grid)
    above = ""
    for n, (start, end, g) in enumerate(parts):
        width = max(len(r) for r in g)
        g = [list(r) + [None] * (width - len(r)) for r in g]
        keep = [j for j in range(width) if any(cell(r[j]) for r in g)]
        g = [[r[j] for j in keep] for r in g]
        width = len(keep)
        hi, depth = _header(g)
        where = f"{sheet} rows {start + first_row}-{end + first_row - 1}"
        if width < 2 or len(g) < 2:
            text = "\n".join(" | ".join(cell(c) for c in r if cell(c)) for r in g)
            # A short text above a table is the title of that table.
            if len(g) <= 3 and len(text) <= 200 and n + 1 < len(parts) and len(parts[n + 1][2]) >= 2:
                above = text
                out.blocks.append(Block(text, "heading", where, level=2))
            else:
                out.blocks.append(Block(text, "text", where))
            continue
        title, above = above, ""
        if hi > 0:
            title = "\n".join(" | ".join(cell(c) for c in r if cell(c)) for r in g[:hi]).strip()
            out.blocks.append(Block(title, "heading", f"{sheet} rows {start + first_row}-{start + first_row + hi - 1}", level=3))
        names = _names(g, hi, depth, width) if hi >= 0 else [f"Column {j + 1}" for j in range(width)]
        body0 = hi + depth if hi >= 0 else 0
        body = [r for r in g[body0:] if any(cell(c) for c in r)]
        if not body:
            out.blocks.append(Block(" | ".join(names), "text", where))
            continue
        b = Block("", "table", sheet, header=names, rows=[[cell(c) for c in r] for r in body])
        b.first_row = start + first_row + body0  # for exact row numbers in sources
        out.blocks.append(b)
        out.tables.append(Table(title.split("\n")[0] or sheet, sheet, names, _typed(body)))


def _typed(rows):
    """Columns of numbers become numbers. Mixed columns keep their exact text, such as '30 days' next to 'prepaid'."""
    cols = []
    for col in zip(*rows):
        full = [c for c in col if cell(c)]
        nums = sum(number(c) is not None for c in full)
        if full and nums >= 0.8 * len(full):
            cols.append([None if not cell(c) else number(c) if number(c) is not None else cell(c) for c in col])
        else:
            cols.append([cell(c) or None for c in col])
    return [list(r) for r in zip(*cols)]


def _xlsx(path, out, progress):
    import openpyxl
    try:
        wb = openpyxl.load_workbook(path, data_only=True)
    except (zipfile.BadZipFile, KeyError, ValueError, OSError) as e:
        with open(path, "rb") as f:
            if f.read(4) == b"\xd0\xcf\x11\xe0":  # old format, or protected with a password
                try:
                    return _xls(path, out, progress)
                except Exception:
                    raise ParseError("This workbook is protected with a password or damaged")
        raise ParseError(f"This workbook is damaged ({type(e).__name__})")
    formulas = None
    for si, ws in enumerate(wb.worksheets):
        progress(si, len(wb.worksheets))
        if not hasattr(ws, "iter_rows") or not ws.max_row:
            continue
        rows = [list(r) for r in ws.iter_rows(min_row=1, max_row=min(ws.max_row, MAX_ROWS), values_only=True)]
        if ws.max_row > MAX_ROWS:
            out.warnings.append(f"Only the first {MAX_ROWS:,} rows of sheet {ws.title} were read")
        for m in ws.merged_cells.ranges:  # repeat merged labels in every cell they cover
            r0, c0 = m.min_row - 1, m.min_col - 1
            if r0 >= len(rows) or c0 >= len(rows[r0]):
                continue
            v = rows[r0][c0]
            if v is None or m.min_row == m.max_row and (m.max_col - m.min_col + 1) >= 0.6 * ws.max_column:
                continue  # a title across the sheet
            for r in range(r0, min(m.max_row, len(rows))):
                for c in range(c0, min(m.max_col, len(rows[r]))):
                    rows[r][c] = v
        if not any(any(c is not None for c in r) for r in rows):
            continue
        if formulas is None:
            formulas = openpyxl.load_workbook(path, data_only=False)
        missing = _uncalculated(ws, formulas[ws.title], rows)
        if missing:
            out.warnings.append(f"Sheet {ws.title} has {missing} formulas without a saved result. Open and save the file in Excel once to include them.")
        add_grid(out, rows, ws.title, named=True)
    wb.close()


def _uncalculated(ws, wf, rows) -> int:
    n = 0
    for r in wf.iter_rows(max_row=min(wf.max_row, 20000)):
        for c in r:
            if c.data_type == "f" and c.row <= len(rows) and c.column <= len(rows[c.row - 1]) and rows[c.row - 1][c.column - 1] is None:
                n += 1
    return n


def _xls(path, out, progress):
    import xlrd
    try:
        wb = xlrd.open_workbook(str(path), formatting_info=False)
    except xlrd.XLRDError as e:
        if "xlsx" in str(e).lower():
            return _xlsx(path, out, progress)
        head = path.read_bytes()[:2000].lower()
        if b"<html" in head or b"<table" in head:  # web export saved with an .xls name
            from . import plain
            p = plain.html(path)
            out.blocks += p.blocks
            out.tables += p.tables
            return
        raise ParseError("This workbook is protected with a password or damaged")
    for si, ws in enumerate(wb.sheets()):
        progress(si, wb.nsheets)
        rows = []
        for r in range(ws.nrows):
            row = []
            for c in ws.row(r):
                if c.ctype == xlrd.XL_CELL_DATE:
                    try:
                        row.append(xlrd.xldate_as_datetime(c.value, wb.datemode))
                    except (ValueError, OverflowError):
                        row.append(c.value)
                elif c.ctype == xlrd.XL_CELL_BOOLEAN:
                    row.append(bool(c.value))
                elif c.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK, xlrd.XL_CELL_ERROR):
                    row.append(None)
                else:
                    row.append(c.value)
            rows.append(row)
        if rows:
            add_grid(out, rows, ws.name, named=True)


def decode(raw: bytes) -> str:
    for bom, enc in ((b"\xef\xbb\xbf", "utf-8-sig"), (b"\xff\xfe", "utf-16"), (b"\xfe\xff", "utf-16")):
        if raw.startswith(bom):
            return raw.decode(enc, "replace")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        pass
    try:  # the usual encoding of older Windows files here; it is strict, so other text fails
        t = raw.decode("cp949")
        if any("\uac00" <= c <= "\ud7a3" for c in t):
            return t
    except UnicodeDecodeError:
        pass
    from charset_normalizer import from_bytes
    best = from_bytes(raw[:200_000]).best()
    return raw.decode(best.encoding if best else "cp1252", "replace")


def parse(path: Path, progress) -> Parsed:
    out = Parsed()
    ext = path.suffix.lower()
    if ext in (".csv", ".tsv"):
        text = decode(path.read_bytes())
        csv.field_size_limit(10_000_000)
        try:
            delim = "\t" if ext == ".tsv" else csv.Sniffer().sniff(text[:20000], ",;\t|").delimiter
        except csv.Error:
            delim = ","
        rows = [[c if c.strip() else None for c in r] for r in csv.reader(io.StringIO(text), delimiter=delim)]
        if len(rows) > MAX_ROWS:
            out.warnings.append(f"Only the first {MAX_ROWS:,} rows were read")
        add_grid(out, rows[:MAX_ROWS], "Table")
    elif ext == ".xls":
        _xls(path, out, progress)
    else:
        _xlsx(path, out, progress)
    return out
