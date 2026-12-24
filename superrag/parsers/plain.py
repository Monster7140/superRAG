"""Text, Markdown, HTML, JSON, e-mail and source code."""
from __future__ import annotations

import email
import email.policy
import json
import re
from pathlib import Path

from ..text import clean
from . import Block, Parsed, ParseError
from .sheets import add_grid, cell, decode


def markdown(text: str, out: Parsed):
    buf, table, in_code = [], [], False

    def flush():
        t = clean("\n".join(buf))
        buf.clear()
        if t:
            out.blocks.append(Block(t))

    def flush_table():
        if len(table) >= 2:
            rows = [[clean(c.replace("\\|", "|")) for c in re.split(r"(?<!\\)\|", r.strip().strip("|"))] for r in table]
            rows = [r for r in rows if not all(re.fullmatch(r":?-{2,}:?", c or "--") for c in r)]
            out.blocks.append(Block("", "table", header=rows[0], rows=rows[1:]))
        else:
            buf.extend(table)
        table.clear()

    for ln in text.split("\n"):
        if ln.strip().startswith("```"):
            in_code = not in_code
        if not in_code and ln.strip().startswith("|") and ln.count("|") >= 2:
            if not table:
                flush()
            table.append(ln)
            continue
        flush_table()
        m = None if in_code else re.match(r"^(#{1,6})\s+(.+)", ln)
        if m:
            flush()
            out.blocks.append(Block(clean(m[2].rstrip("# ")), "heading", level=len(m[1])))
        else:
            buf.append(ln)
    flush_table()
    flush()


def html_text(text: str, out: Parsed):
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(text, "lxml")
    for t in soup(["script", "style", "noscript", "nav", "footer", "template", "svg"]):
        t.decompose()
    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    if title:
        out.blocks.append(Block(clean(title), "heading", level=1))
    for tb in soup.find_all("table"):
        if tb.find("table"):
            continue  # layout table
        rows = []
        for tr in tb.find_all("tr"):
            r = []
            for td in tr.find_all(["td", "th"]):
                try:
                    span = min(int(td.get("colspan", 1)), 50)
                except ValueError:
                    span = 1
                r += [clean(td.get_text(" ")).replace("\n", " ") or None] * span
            if any(r):
                rows.append(r)
        if len(rows) >= 2 and max(map(len, rows)) >= 2:
            i = len(out.tables)
            marker = soup.new_tag("p")
            marker.string = f"\u241etable{len(out.blocks)}:{i}\u241e"
            sub = Parsed()
            add_grid(sub, rows, "table")
            out._pending = getattr(out, "_pending", {})
            out._pending[marker.string] = sub
            tb.replace_with(marker)
            out.tables += sub.tables
    pending = getattr(out, "_pending", {})
    buf = []

    def flush():
        t = clean("\n".join(buf))
        buf.clear()
        if t:
            out.blocks.append(Block(t))

    body = soup.body or soup
    for el in body.find_all(["h1", "h2", "h3", "h4", "h5", "h6", "p", "li", "pre", "blockquote", "dt", "dd", "div", "td"]):
        if el.name in ("div", "td", "li", "blockquote") and el.find(["p", "div", "li", "h1", "h2", "h3", "h4", "pre", "table"]):
            own = " ".join(s.strip() for s in el.find_all(string=True, recursive=False) if s.strip())
            if own:
                buf.append(own)
            continue
        t = el.get_text("\n" if el.name == "pre" else " ", strip=el.name != "pre")
        if t in pending:
            flush()
            out.blocks += pending[t].blocks
        elif el.name[0] == "h" and t:
            flush()
            out.blocks.append(Block(clean(t), "heading", level=int(el.name[1])))
        elif t:
            buf.append(("- " if el.name == "li" else "") + t)
    flush()
    if not any(b.kind != "heading" for b in out.blocks):
        t = clean(body.get_text("\n"))
        if t:
            out.blocks.append(Block(t))


def html(path: Path) -> Parsed:
    out = Parsed()
    raw = path.read_bytes()
    m = re.search(rb"charset=[\"']?([\w\-]+)", raw[:3000], re.I)
    text = None
    if m:
        try:
            text = raw.decode(m[1].decode())
        except (LookupError, UnicodeDecodeError):
            pass
    html_text(text if text is not None else decode(raw), out)
    return out


def _json(text: str, out: Parsed, lines: bool, name: str):
    try:
        data = [json.loads(x) for x in text.splitlines() if x.strip()] if lines else json.loads(text)
    except ValueError:
        out.blocks.append(Block(clean(text)))
        return
    if isinstance(data, list) and data and all(isinstance(x, dict) for x in data):
        cols = list(dict.fromkeys(k for x in data for k in x))
        flat = all(not isinstance(v, (dict, list)) for x in data[:200] for v in x.values())
        if flat and len(cols) <= 60:
            add_grid(out, [cols] + [[x.get(c) for c in cols] for x in data], name)
            return
        for i, x in enumerate(data):
            out.blocks.append(Block(_flat(x), where=f"item {i + 1}"))
        return
    out.blocks.append(Block(_flat(data)))


def _flat(x, pre="") -> str:
    if isinstance(x, dict):
        return "\n".join(_flat(v, f"{pre}{k}" if not isinstance(v, (dict, list)) else f"{pre}{k} > ") for k, v in x.items())
    if isinstance(x, list):
        if all(not isinstance(v, (dict, list)) for v in x):
            return f"{pre.removesuffix(' > ')}: " + ", ".join(cell(v) for v in x)
        return "\n".join(_flat(v, f"{pre}{i + 1} > ") for i, v in enumerate(x))
    return f"{pre}: {cell(x)}" if pre else cell(x)


def _eml(path: Path, out: Parsed):
    msg = email.message_from_bytes(path.read_bytes(), policy=email.policy.default)
    head = "\n".join(f"{h}: {msg[h]}" for h in ("From", "To", "Cc", "Date") if msg[h])
    out.blocks.append(Block(clean(str(msg["Subject"] or path.stem)), "heading", level=1))
    out.blocks.append(Block(clean(head)))
    body = msg.get_body(("plain", "html"))
    if body is not None:
        try:
            text = body.get_content()
        except (LookupError, UnicodeError):
            text = decode(body.get_payload(decode=True) or b"")
        if body.get_content_type() == "text/html":
            html_text(text, out)
        else:
            out.blocks.append(Block(clean(text)))
    names = [a.get_filename() for a in msg.iter_attachments() if a.get_filename()]
    if names:
        out.blocks.append(Block("Attachments: " + ", ".join(names)))
        out.warnings.append("Attachments are listed but not read. Save them and add them as files.")


def _msg(path: Path, out: Parsed):
    import olefile
    if not olefile.isOleFile(str(path)):
        raise ParseError("This Outlook message is damaged")
    with olefile.OleFileIO(str(path)) as ole:
        def prop(tag):
            for typ, enc in (("001F", "utf-16-le"), ("001E", None)):
                name = f"__substg1.0_{tag}{typ}"
                if ole.exists(name):
                    raw = ole.openstream(name).read()
                    return raw.decode(enc, "replace") if enc else decode(raw)
            return ""
        out.blocks.append(Block(clean(prop("0037")) or path.stem, "heading", level=1))
        out.blocks.append(Block(clean(f"From: {prop('0C1A')} {prop('0C1F')}\nTo: {prop('0E04')}")))
        out.blocks.append(Block(clean(prop("1000"))))


def parse(path: Path, progress) -> Parsed:
    out = Parsed()
    ext = path.suffix.lower()
    if ext == ".eml":
        _eml(path, out)
    elif ext == ".msg":
        _msg(path, out)
    elif ext in (".html", ".htm"):
        return html(path)
    else:
        text = decode(path.read_bytes())
        if ext in (".json", ".jsonl"):
            _json(text, out, ext == ".jsonl", path.stem)
        elif ext in (".md", ".markdown"):
            markdown(text, out)
        elif ext == ".xml":
            from bs4 import BeautifulSoup
            out.blocks.append(Block(clean(BeautifulSoup(text, "lxml-xml").get_text("\n"))))
        else:
            out.blocks.append(Block(clean(text) if ext in (".txt", ".log") else text.strip()))
    return out
