"""Reading uploaded files as text, and writing Markdown as a Word document."""
import io
import re
from pathlib import Path

from docx import Document
from docx.table import Table
from pypdf import PdfReader

TYPES = (".pdf", ".docx", ".txt", ".md")
CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")  # a Word file cannot hold these


def read_text(name: str, data: bytes) -> str:
    """The text of an uploaded file. Raises ValueError for a type we do not read."""
    suffix = Path(name).suffix.lower()
    if suffix not in TYPES:
        raise ValueError(f"Only {', '.join(TYPES)} files can be read.")
    if suffix == ".pdf":
        text = "\n\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(data)).pages)
    elif suffix == ".docx":
        blocks = Document(io.BytesIO(data)).iter_inner_content()  # in the order they appear, tables where they are
        text = "\n".join(_table(b) if isinstance(b, Table) else b.text for b in blocks)
    else:
        text = data.decode("utf-8-sig", errors="replace")
    return CONTROL.sub("", text).strip()


def _table(table: Table) -> str:
    return "\n".join(" | ".join(cell.text.strip() for cell in row.cells) for row in table.rows)


def to_docx(title: str, markdown: str) -> bytes:
    """Headings, bullet lists and **bold**. Numbered lines keep their own numbers."""
    doc = Document()
    lines = CONTROL.sub("", markdown).splitlines()
    if not (lines and lines[0].startswith("# ")):
        doc.add_heading(CONTROL.sub("", title), 0)
    for line in lines:
        text = line.strip()
        if not text:
            continue
        if heading := re.match(r"(#{1,4})\s+(.*)", text):
            doc.add_heading(heading[2].replace("**", ""), len(heading[1]) - 1)  # one # is the document's title
        elif bullet := re.match(r"[-*]\s+(.*)", text):
            _write(doc.add_paragraph(style="List Bullet"), bullet[1])
        else:
            _write(doc.add_paragraph(), text)
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def _write(paragraph, text: str) -> None:
    for i, piece in enumerate(re.split(r"\*\*(.+?)\*\*", text)):
        if piece:
            paragraph.add_run(piece).bold = i % 2 == 1
