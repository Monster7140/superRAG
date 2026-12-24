"""Puts words from a page into reading order: columns, headings and simple tables."""
from __future__ import annotations

from dataclasses import dataclass
from statistics import median


@dataclass
class Seg:
    """A run of words on one line, with no wide gap inside."""
    x0: float
    top: float
    x1: float
    bottom: float
    text: str
    size: float = 0
    bold: bool = False

    @property
    def h(self):
        return max(self.bottom - self.top, 0.1)


def segments(words: list[dict]) -> list[Seg]:
    """Words (x0, x1, top, bottom, text, size) to segments, split where a gap is wide."""
    lines: list[list[dict]] = []
    for w in sorted(words, key=lambda w: (round((w["top"] + w["bottom"]) / 2, 1), w["x0"])):
        mid = (w["top"] + w["bottom"]) / 2
        for ln in reversed(lines[-6:]):
            r = ln[-1]
            rh, wh = r["bottom"] - r["top"], w["bottom"] - w["top"]
            if abs((r["top"] + r["bottom"]) / 2 - mid) < 0.35 * min(rh, wh) + 0.1:
                ln.append(w)
                break
        else:
            lines.append([w])
    out = []
    for ln in lines:
        ln.sort(key=lambda w: w["x0"])
        cur = [ln[0]]
        for w in ln[1:]:
            h = max(w["bottom"] - w["top"], 1)
            if w["x0"] - cur[-1]["x1"] > 1.1 * h:
                out.append(_seg(cur))
                cur = []
            cur.append(w)
        out.append(_seg(cur))
    return out


def _seg(ws):
    text = ws[0]["text"]
    for a, b in zip(ws, ws[1:]):
        h = max(b["bottom"] - b["top"], 1)
        text += ("" if b["x0"] - a["x1"] < 0.12 * h else " ") + b["text"]
    return Seg(min(w["x0"] for w in ws), min(w["top"] for w in ws), max(w["x1"] for w in ws),
               max(w["bottom"] for w in ws), text, median(w.get("size") or 0 for w in ws),
               sum("bold" in str(w.get("fontname", "")).lower() for w in ws) * 2 > len(ws))


def _gaps(items: list[tuple[float, float]]):
    """Empty spans between intervals, as (width, start, end)."""
    out, end = [], None
    for a, b in sorted(items):
        if end is not None and a > end:
            out.append((a - end, end, a))
        end = b if end is None else max(end, b)
    return out


def _is_prose(segs: list[Seg], width: float) -> bool:
    """A text column has long lines. A table column has short cells."""
    if len(segs) < 3:
        return False
    return median(len(s.text) for s in segs) >= 14 and median(s.x1 - s.x0 for s in segs) >= 0.17 * width


def order(segs: list[Seg], width: float, depth=0) -> list[list[Seg]]:
    """Recursive XY-cut: split into columns where both sides are text, else into bands."""
    if len(segs) <= 1 or depth > 12:
        return [segs] if segs else []
    h = median(s.h for s in segs)
    for gap, a, b in sorted(_gaps([(s.x0, s.x1) for s in segs]), reverse=True)[:3]:
        if gap < 0.9 * h:
            break
        left = [s for s in segs if s.x1 <= a + 0.01]
        right = [s for s in segs if s.x0 >= b - 0.01]
        if _is_prose(left, width) and _is_prose(right, width):
            return order(left, width, depth + 1) + order(right, width, depth + 1)
    gaps = sorted(_gaps([(s.top, s.bottom) for s in segs]), reverse=True)
    # Cutting at any line gap lets a full-width title separate from the columns below it.
    for gap, a, b in gaps[:8]:
        up = [s for s in segs if s.bottom <= a + 0.01]
        down = [s for s in segs if s.top >= b - 0.01]
        if up and down and (gap > 0.9 * h or _columns(down, width) or _columns(up, width)):
            return order(up, width, depth + 1) + order(down, width, depth + 1)
    return [segs]


def _columns(segs, width):
    for gap, a, b in _gaps([(s.x0, s.x1) for s in segs]):
        if gap > 4 and _is_prose([s for s in segs if s.x1 <= a + 0.01], width) \
                and _is_prose([s for s in segs if s.x0 >= b - 0.01], width):
            return True
    return False


def rows(segs: list[Seg]) -> list[list[Seg]]:
    out: list[list[Seg]] = []
    for s in sorted(segs, key=lambda s: ((s.top + s.bottom) / 2, s.x0)):
        if out:
            r = out[-1][-1]
            if abs((r.top + r.bottom) / 2 - (s.top + s.bottom) / 2) < 0.45 * min(r.h, s.h):
                out[-1].append(s)
                continue
        out.append([s])
    return [sorted(r, key=lambda s: s.x0) for r in out]


def to_text(segs: list[Seg]) -> str:
    """Lines of one block. Cells on the same line are joined with a bar."""
    lines = [" | ".join(s.text for s in r) if len(r) > 1 else r[0].text for r in rows(segs)]
    out = ""
    for ln in lines:
        if out.endswith("-") and len(out) > 2 and out[-2].isalpha() and out[-2].isascii() and ln[:1].islower():
            out = out[:-1] + ln      # word broken across lines
        else:
            out += ("\n" if out else "") + ln
    return out
