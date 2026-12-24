import datetime as dt
import io

import openpyxl
import pytest

from superrag import chunking
from superrag.parsers import ParseError, parse
from superrag.parsers.layout import order, segments, to_text
from superrag.parsers.sheets import number
from superrag.text import search_terms, tokens


def test_excel_title_header_types_and_merged_cells(tmp_path):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Orders"
    ws.append(["Orders of spring"])
    ws.append([])
    ws.append(["No", "Date", "Region", "Amount"])
    ws.append(["A-1", dt.date(2025, 3, 1), "North", 1200.5])
    ws.append(["A-2", dt.date(2025, 3, 2), None, 300])
    ws.merge_cells("C4:C5")
    b = wb.create_sheet("Budget")
    b.append(["Dept", "2024", None, "2025", None])
    b.append([None, "Plan", "Actual", "Plan", "Actual"])
    b.merge_cells("B1:C1")
    b.merge_cells("D1:E1")
    b.append(["IT", 100, 95, 120, 133])
    b.append(["HR", 50, 51, 60, 58])
    wb.save(tmp_path / "book.xlsx")
    p = parse(tmp_path / "book.xlsx")
    orders, budget = p.tables
    assert orders.title == "Orders of spring" and orders.columns == ["No", "Date", "Region", "Amount"]
    assert orders.rows == [["A-1", "2025-03-01", "North", 1200.5], ["A-2", "2025-03-02", "North", 300]]
    assert budget.columns == ["Dept", "2024 Plan", "2024 Actual", "2025 Plan", "2025 Actual"]
    chunks = chunking.chunk(p.blocks, "book")
    first = next(c for c in chunks if c.kind == "table")
    assert "Region: North | Amount: 1200.5" in first.text and first.where == "Orders rows 4-5" and "Orders of spring" in first.context


def test_formula_without_result_is_reported(tmp_path):
    wb = openpyxl.Workbook()
    wb.active.append(["a", "b"])
    wb.active.append([1, "=A2*2"])
    wb.active.append([2, 3])
    wb.save(tmp_path / "f.xlsx")
    assert "formulas without a saved result" in parse(tmp_path / "f.xlsx").warnings[0]


@pytest.mark.parametrize("text,value", [("1,234", 1234), ("(500)", -500), ("12.5%", 12.5), ("$ 3.10", 3.1), ("007", None), ("A-12", None), ("B2", None), ("12B", None), ("-$5", -5), ("$-5", -5), ("($1,000)", -1000), ("3 kg", 3), ("1.2.3", None), ("2025-01-02", None), ("", None)])
def test_numbers(text, value):
    assert number(text) == value


def test_mixed_columns_keep_their_text(tmp_path):
    (tmp_path / "m.csv").write_text("name,terms,qty\nA,30 kg,5 kg\nB,prepaid,\nC,15 kg,7 kg\n", encoding="utf-8")
    t = parse(tmp_path / "m.csv").tables[0]
    assert [r[1] for r in t.rows] == ["30 kg", "prepaid", "15 kg"] and [r[2] for r in t.rows] == [5, None, 7]


def test_csv_with_semicolons_and_old_encoding(tmp_path):
    (tmp_path / "c.csv").write_bytes("name;city\nZoë;Köln\nJosé;Málaga\n".encode("cp1252"))
    t = parse(tmp_path / "c.csv").tables[0]
    assert t.columns == ["name", "city"] and t.rows[0][1].startswith("K")


def test_pdf_columns_are_read_one_after_the_other(tmp_path):
    canvas = pytest.importorskip("reportlab.pdfgen.canvas")
    c = canvas.Canvas(str(tmp_path / "two.pdf"), pagesize=(600, 800))
    c.setFont("Helvetica", 10)
    for i in range(12):
        c.drawString(40, 700 - 14 * i, f"left column sentence number {i:02d} goes here")
        c.drawString(320, 700 - 14 * i, f"right column sentence number {i:02d} goes here")
    c.save()
    text = "\n".join(b.text for b in parse(tmp_path / "two.pdf").blocks)
    assert text.index("left column sentence number 11") < text.index("right column sentence number 00")


def test_cells_on_one_line_stay_together():
    words = [dict(x0=x, x1=x + 40, top=y, bottom=y + 10, text=t, size=10) for y, row in enumerate([["Bolt", "12", "0.40"], ["Nut", "30", "0.10"], ["Gear", "2", "9.90"]])
             for x, t in zip((10, 200, 400), row) for y in [y * 16]]
    groups = order(segments(words), 600)
    assert "Bolt | 12 | 0.40" in "\n".join(to_text(g) for g in groups)


def test_markdown_html_and_json(tmp_path):
    (tmp_path / "a.md").write_text("# Guide\n\nHello\n\n| k | v |\n|---|---|\n| x | 1 |\n", encoding="utf-8")
    b = parse(tmp_path / "a.md").blocks
    assert [x.kind for x in b] == ["heading", "text", "table"] and b[2].rows == [["x", "1"]]
    (tmp_path / "a.html").write_text("<h1>T</h1><script>evil()</script><p>Body text</p><table><tr><th>A</th><th>B</th></tr><tr><td>1</td><td>2</td></tr></table>", encoding="utf-8")
    p = parse(tmp_path / "a.html")
    assert "evil" not in " ".join(x.text for x in p.blocks) and p.tables[0].rows == [[1, 2]]
    (tmp_path / "a.json").write_text('[{"id": 1, "n": "x"}, {"id": 2, "n": "y"}]', encoding="utf-8")
    assert parse(tmp_path / "a.json").tables[0].columns == ["id", "n"]


def test_word_and_powerpoint(tmp_path):
    import docx
    import pptx
    d = docx.Document()
    d.add_heading("Policy", 1)
    d.add_paragraph("Doors close at nine.")
    t = d.add_table(2, 2)
    for i, row in enumerate([["Level", "Time"], ["High", "1 hour"]]):
        for j, v in enumerate(row):
            t.cell(i, j).text = v
    d.save(tmp_path / "p.docx")
    assert [c.text for c in chunking.chunk(parse(tmp_path / "p.docx").blocks, "p")][-1] == "Level: High | Time: 1 hour"
    s = pptx.Presentation()
    sl = s.slides.add_slide(s.slide_layouts[1])
    sl.shapes.title.text, sl.placeholders[1].text = "Plan", "Launch in May"
    sl.notes_slide.notes_text_frame.text = "Budget is 5"
    s.save(tmp_path / "s.pptx")
    assert "Budget is 5" in "\n".join(b.text for b in parse(tmp_path / "s.pptx").blocks)


def test_bad_files_give_a_clear_message(tmp_path):
    for name, data in {"empty.txt": b"", "x.exe": b"MZ", "broken.pdf": b"%PDF-1.4 nothing", "broken.docx": b"not a zip", "broken.xlsx": b"PK\x03\x04junk"}.items():
        (tmp_path / name).write_bytes(data)
        with pytest.raises(ParseError) as e:
            parse(tmp_path / name)
        assert len(str(e.value)) > 10


def test_long_text_never_exceeds_the_limit():
    from superrag.parsers import Block
    text = "word " * 5000 + "\n\n" + "x" * 20000
    chunks = chunking.chunk([Block(text)], "doc", 400, 50)
    assert max(tokens(c.text) for c in chunks) <= 480 and max(len(c.text) for c in chunks) <= 4000


def test_search_terms_split_codes():
    assert {"ab-123", "ab", "123"} <= set(search_terms("Part AB-123"))
    assert search_terms("What are the policies?", query=True) == ["policy"]
