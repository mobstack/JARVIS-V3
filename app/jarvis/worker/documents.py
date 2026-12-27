"""The text of PDF, Word, Excel and PowerPoint files. Runs in the helper: a damaged file can then only trouble the helper.

Long documents come in parts: PDF by pages, the others by length.
"""
from __future__ import annotations

import datetime as dt
import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

LIMIT = 40_000                                      # characters in one part, about ten thousand tokens
SCANS = 8                                           # scanned pages read in one go
UNPACKED = 200_000_000
W_, S_, A_ = ("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}", "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}", "{http://schemas.openxmlformats.org/drawingml/2006/main}")


def read(path: str, page: int = 1) -> str:
    kind = Path(path).suffix.lower()
    page = max(1, int(page or 1))
    if kind == ".pdf":
        return pdf(path, page)
    try:
        with zipfile.ZipFile(path) as z:
            if sum(i.file_size for i in z.infolist()) > UNPACKED:
                raise ValueError("the document is too large to read")
            text = {".docx": word, ".xlsx": excel, ".xlsm": excel, ".pptx": slides}[kind](z)
    except (zipfile.BadZipFile, KeyError, ET.ParseError):
        raise ValueError("the document is damaged or protected with a password") from None
    parts = max(1, -(-len(text) // LIMIT))
    if page > parts:
        raise ValueError(f"the document has only {parts} part{'s' if parts > 1 else ''}")
    more = f"\n(Part {page} of {parts}." + (f" For more: page={page + 1}.)" if page < parts else ")") if parts > 1 else ""
    return (text[(page - 1) * LIMIT: page * LIMIT].strip() or "(no text in it)") + more


def pdf(path: str, first: int) -> str:
    import pypdfium2 as pdfium
    try:
        doc = pdfium.PdfDocument(path)
    except pdfium.PdfiumError as e:
        raise ValueError("the PDF is protected with a password" if "password" in str(e).lower() else "the PDF is damaged") from None
    try:
        total, out, size, n, scans = len(doc), [], 0, first, 0
        if first > total:
            raise ValueError(f"the PDF has only {total} pages")
        while n <= total and size < LIMIT and scans < SCANS:
            p = doc[n - 1]
            t = p.get_textpage()
            text = re.sub(r"[ \t]+", " ", t.get_text_bounded()).replace("\r\n", "\n").strip()
            t.close()
            if len(text) < 15:                                           # a picture of a page
                text, scans = _scanned(p) or text, scans + 1
            p.close()
            out.append(f"[page {n}]\n{text[:LIMIT]}")
            size += len(text)
            n += 1
        last = n - 1
        return "\n".join(out) + (f"\n(Pages {first} to {last} of {total}. For more: page={n}.)" if last < total else f"\n(Page{'s' if total > 1 else ''} {f'{first} to {last}' if last > first else last} of {total}.)")
    finally:
        doc.close()


def _scanned(page) -> str:
    from ..win.ocr import recognise
    w, h = page.get_size()
    b = page.render(scale=min(3.0, 1700 / max(1.0, w, h)), prefer_bgrx=True)
    try:
        raw, row = bytes(b.buffer), b.width * 4
        if b.stride != row:
            raw = b"".join(raw[y * b.stride: y * b.stride + row] for y in range(b.height))
        return "\n".join(recognise(raw, b.width, b.height))
    except (OSError, RuntimeError):
        return ""
    finally:
        b.close()


def word(z) -> str:
    out = []
    for e in ET.fromstring(z.read("word/document.xml")).iter():
        if e.tag == W_ + "t":
            out.append(e.text or "")
        elif e.tag == W_ + "p":
            out.append("\n")
        elif e.tag in (W_ + "tab", W_ + "tc"):
            out.append("\t")
        elif e.tag == W_ + "br":
            out.append("\n")
    return re.sub(r"\n\s*\n+", "\n", re.sub(r"\t\n", "\t", "".join(out))).strip()


def slides(z) -> str:
    names = sorted((n for n in z.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)), key=lambda n: int(re.search(r"\d+", n)[0]))
    out = []
    for i, n in enumerate(names, 1):
        lines = ["".join(t.text or "" for t in p.iter(A_ + "t")) for p in ET.fromstring(z.read(n)).iter(A_ + "p")]
        out.append(f"[slide {i}]\n" + "\n".join(x for x in lines if x.strip()))
    return "\n".join(out)


def excel(z) -> str:
    names = set(z.namelist())
    shared = ["".join(t.text or "" for t in s.iter(S_ + "t")) for s in ET.fromstring(z.read("xl/sharedStrings.xml"))] if "xl/sharedStrings.xml" in names else []
    dates = _date_styles(z) if "xl/styles.xml" in names else set()
    links = {r.get("Id"): r.get("Target") for r in ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))}
    book = ET.fromstring(z.read("xl/workbook.xml"))
    start = dt.datetime(1904, 1, 1) if any(p.get("date1904") in ("1", "true") for p in book.iter(S_ + "workbookPr")) else dt.datetime(1899, 12, 30)
    out, size = [], 0
    for sheet in book.iter(S_ + "sheet"):
        target = links.get(sheet.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"), "")
        name = target.lstrip("/") if target.startswith("/") else "xl/" + target
        if name not in names or "worksheets" not in name:
            continue
        out.append(f"[sheet {sheet.get('name')}]")
        with z.open(name) as f:
            for _, row in ET.iterparse(f):
                if row.tag != S_ + "row":
                    continue
                cells = [f"{c.get('r', '')}: {v}" for c in row.iter(S_ + "c") if (v := _cell(c, shared, dates, start))]
                row.clear()
                if cells:
                    out.append(" | ".join(cells))
                    size += len(out[-1])
                if size > 20 * LIMIT:
                    return "\n".join(out) + "\n(The rest was left out.)"
    return "\n".join(out)


def _date_styles(z) -> set:
    root = ET.fromstring(z.read("xl/styles.xml"))
    own = {f.get("numFmtId"): re.sub(r'"[^"]*"|\[[^\]]*\]|\\.', "", f.get("formatCode", "")) for f in root.iter(S_ + "numFmt")}
    is_date = lambda i: 14 <= int(i) <= 22 or 45 <= int(i) <= 47 or bool(re.search(r"[ymdhs]", own.get(i, ""), re.I)) and "general" not in own.get(i, "").lower()       # noqa: E731
    styles = root.find(S_ + "cellXfs")
    return {str(n) for n, x in enumerate(styles if styles is not None else ()) if is_date(x.get("numFmtId", "0"))}


def _cell(c, shared, dates, start) -> str:
    kind, v = c.get("t"), c.find(S_ + "v")
    if kind == "inlineStr":
        return "".join(t.text or "" for t in c.iter(S_ + "t")).strip()
    if v is None or v.text is None:
        return ""
    if kind == "s":
        return shared[int(v.text)].strip() if int(v.text) < len(shared) else ""
    if kind == "b":
        return "yes" if v.text == "1" else "no"
    if kind in ("str", "e", "d"):
        return v.text.strip()
    try:
        x = float(v.text)
        if c.get("s") in dates and 0 <= x < 2_958_466:
            d = start + dt.timedelta(seconds=round(x * 86400))
            return d.strftime("%H:%M") if x < 1 else d.strftime("%Y-%m-%d" if x == int(x) else "%Y-%m-%d %H:%M")
        return f"{x:.10g}"
    except (ValueError, OverflowError):
        return v.text
