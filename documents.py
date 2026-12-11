"""Extract document text and preserve its heading hierarchy for review."""
import re
from bisect import bisect_right
from collections import Counter
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from threading import Lock
from zipfile import ZipFile

import pymupdf
from docx import Document

TYPES = {".pdf", ".docx", ".txt", ".md"}
HEADINGS = re.compile(
    r"^(?:abstract|summary|overview|introduction|background|literature review|"
    r"materials and methods|methods|methodology|results|findings|discussion|"
    r"results and discussion|conclusions?|recommendations|limitations|references|"
    r"bibliography|acknowledg(?:e)?ments?|appendix(?:\s+[A-Z0-9]+)?|"
    r"chapter\s+[IVXLCDM\d]+(?:[ :.-].*)?)[:.]?$", re.I,
)
NUMBERED = re.compile(r"^(\d+(?:\.\d+)*)(?:[.)])?\s+([A-Za-z].+)$")
MARKDOWN = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
LIST = re.compile(r"^(?:[-*•]|\d+[.)])\s+(.+)$")
MAX_TEXT = 750_000
PAGE_NUMBER = re.compile(r"^(?:page\s+)?\d+(?:\s*(?:of|/)\s*\d+)?$", re.I)
TABLE_DIVIDER = re.compile(r":?-{3,}:?")
PDF_LOCK = Lock()


def inferred_level(line):
    if HEADINGS.fullmatch(line):
        return 2
    match = NUMBERED.fullmatch(line)
    if match and len(line) <= 85 and len(line.split()) <= 12:
        number, label = match.groups()
        if label == label.title() or ("." in number and not label.endswith(".")):
            return min(4, number.count(".") + 2)
    return 0


def text_source(content, markdown):
    parts = []
    title = ""
    for line in content.splitlines():
        line = line.strip()
        explicit = MARKDOWN.match(line)
        if markdown and explicit:
            marks, label = explicit.groups()
            if not parts and len(marks) == 1:
                title = label
                continue
            parts.append("#" * min(4, len(marks) + 1) + " " + label)
        else:
            level = inferred_level(line) if not markdown else 0
            parts.append("#" * level + " " + line if level else line)
    return title, "", "\n".join(parts).strip()


def word_source(blob):
    with ZipFile(BytesIO(blob)) as archive:
        if sum(entry.file_size for entry in archive.infolist()) > 80 * 1024 * 1024:
            raise ValueError("The expanded Word document is too large.")
    document = Document(BytesIO(blob))
    title = document.core_properties.title or ""
    author = document.core_properties.author or ""
    sections = []
    for paragraph in document.paragraphs:
        line = paragraph.text.strip()
        if not line:
            continue
        style = paragraph.style.name if paragraph.style else ""
        if style == "Title" and not sections:
            title = line
            continue
        heading = re.fullmatch(r"Heading (\d+)", style)
        if heading:
            sections.append("#" * min(4, int(heading[1]) + 1) + " " + line)
        elif style.startswith("List Bullet"):
            sections.append("- " + line)
        elif style.startswith("List Number"):
            sections.append("1. " + line)
        elif inferred_level(line):
            sections.append("#" * inferred_level(line) + " " + line)
        else:
            sections.append(line)
    return title, author, "\n\n".join(sections)


@dataclass(frozen=True)
class PDFLine:
    text: str
    size: float
    bold: bool
    x: float
    y: float
    margin: bool


def pdf_line(row, height):
    spans = [span for span in row["spans"] if span["text"].strip()]
    if not spans:
        return None
    # These dingbat glyphs can appear as letters during extraction even when
    # the PDF only contains a generic square. Mark the missing characters.
    text = "".join(re.sub(r"[IJ]", "\ufffd", span["text"])
                   if span["font"].endswith("ZapfDingbats") else span["text"]
                   for span in row["spans"]).strip()
    size = round(max(span["size"] for span in spans), 1)
    x, y = spans[0]["origin"]
    margin = row["bbox"][1] < 48 or row["bbox"][3] > height - 48
    bold = all(span["flags"] & pymupdf.TEXT_FONT_BOLD for span in spans
               if not span["font"].endswith("ZapfDingbats"))
    return PDFLine(text, size, bold, x, y, margin)


def table_rows(table, blocks):
    header = table.rows[0].cells
    if len(header) < 2 or any(cell is None for cell in header):
        return [], set()
    left, top, right, bottom = table.bbox
    columns = [cell[0] for cell in header]
    rows = [min(cell[1] for cell in row.cells if cell is not None) for row in table.rows]
    contents = [[[] for _ in columns] for _ in rows]
    consumed = set()
    for block in blocks:
        for line in block:
            if left - 1 <= line.x <= right + 1 and top <= line.y <= bottom + 1:
                column = max(0, bisect_right(columns, line.x + 0.5) - 1)
                row = bisect_right(rows, line.y) - 1
                if row >= 0:
                    contents[row][column].append(line)
                    consumed.add(line)
    values = [[" ".join(line.text for line in sorted(cell, key=lambda line: (line.y, line.x)))
               for cell in row] for row in contents]
    if not all(values[0]) or sum(any(row) for row in values[1:]) == 0:
        return [], set()
    return values, consumed


def pdf_page(page):
    blocks = []
    for block in page.get_text("dict", flags=pymupdf.TEXTFLAGS_TEXT, sort=True)["blocks"]:
        lines = [line for row in block["lines"] if (line := pdf_line(row, page.rect.height))]
        if lines:
            blocks.append(lines)

    events = []
    consumed = set()
    paths = page.get_drawings()
    if paths:
        for table in page.find_tables(strategy="lines", paths=paths).tables:
            values, used = table_rows(table, blocks)
            if values:
                events.append((table.bbox[1], "table", values))
                consumed.update(used)
    for block in blocks:
        lines = [line for line in block if line not in consumed]
        if lines:
            events.append((lines[0].y, "text", lines))
    return sorted(events, key=lambda event: event[0])


def append_table(sections, values):
    def row(cells):
        return "| " + " | ".join(cell.replace("|", r"\|") for cell in cells) + " |"

    header = row(values[0])
    divider = row(["---"] * len(values[0]))
    body = "\n".join(row(cells) for cells in values[1:] if any(cells))
    if sections and sections[-1].startswith(header + "\n" + divider + "\n"):
        sections[-1] += "\n" + body
    else:
        sections.append("\n".join((header, divider, body)))


def pdf_heading(line, body_size, main_size):
    known = HEADINGS.fullmatch(line.text)
    prominent = line.size >= body_size + 1.4 and line.bold and len(line.text) < 105
    if known:
        return 2
    if not prominent or line.text.endswith("."):
        return 0
    numbered = NUMBERED.fullmatch(line.text)
    if numbered:
        return min(4, numbered[1].count(".") + 2)
    return 3 if main_size and line.size < main_size - 1 else 2


def pdf_source(blob):
    with PDF_LOCK, pymupdf.open(stream=blob, filetype="pdf") as document:
        if document.needs_pass:
            raise ValueError("Unlock the PDF before uploading it.")
        if len(document) > 350:
            raise ValueError("Upload a PDF with 350 pages or fewer.")
        metadata = document.metadata or {}
        title = metadata.get("title") or ""
        author = metadata.get("author") or ""
        pages = []
        sizes = Counter()
        margins = Counter()
        for page in document:
            events = pdf_page(page)
            pages.append(events)
            for _, kind, lines in events:
                if kind != "text":
                    continue
                for line in lines:
                    if line.margin:
                        margins[line.text] += 1
                    elif len(line.text) >= 16:
                        sizes[line.size] += len(line.text)
        body_size = sizes.most_common(1)[0][0] if sizes else 11
        first_lines = [line for _, kind, lines in pages[0] if kind == "text" for line in lines]
        candidate = max((line for line in first_lines
                         if not line.margin and line.y < document[0].rect.height * 0.45
                         and line.size >= body_size + 4 and not NUMBERED.fullmatch(line.text)),
                        key=lambda line: (line.size, len(line.text)), default=None)
        if not title and candidate:
            title = candidate.text
        numbered_sizes = Counter(line.size for events in pages for _, kind, lines in events
                                 if kind == "text" for line in lines
                                 if line.bold and line.size >= body_size + 2
                                 and NUMBERED.fullmatch(line.text) and len(line.text) < 105)
        main_size = numbered_sizes.most_common(1)[0][0] if numbered_sizes else None
        sections = []
        for page_index, events in enumerate(pages):
            for _, kind, lines in events:
                if kind == "table":
                    append_table(sections, lines)
                    continue
                paragraph = []
                previous_heading = False
                for line in lines:
                    if line.margin and (margins[line.text] > 1 or PAGE_NUMBER.fullmatch(line.text)):
                        continue
                    if page_index == 0 and candidate and line.y <= candidate.y:
                        if line.text.casefold() == title.casefold():
                            continue
                        # Keep cover-series labels out of the contents list.
                        before_title = candidate.text == title and line.y < candidate.y
                    else:
                        before_title = False
                    level = 0 if before_title else pdf_heading(line, body_size, main_size)
                    if level or LIST.match(line.text):
                        if paragraph:
                            sections.append(" ".join(paragraph))
                        paragraph = [("#" * level + " " if level else "") + line.text]
                    elif previous_heading:
                        sections.append(" ".join(paragraph))
                        paragraph = [line.text]
                    elif paragraph and paragraph[-1].endswith("-") and line.text[0].islower():
                        paragraph[-1] = paragraph[-1][:-1] + line.text
                    else:
                        paragraph.append(line.text)
                    previous_heading = bool(level)
                if paragraph:
                    sections.append(" ".join(paragraph))
    return title, author, "\n\n".join(sections)


def extract(filename, blob):
    extension = Path(filename).suffix.lower()
    if extension not in TYPES:
        raise ValueError("Choose a PDF, DOCX, Markdown, or plain text file.")
    if extension == ".pdf":
        title, author, body = pdf_source(blob)
    elif extension == ".docx":
        title, author, body = word_source(blob)
    else:
        content = blob.decode("utf-16" if blob.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig")
        title, author, body = text_source(content, extension == ".md")
    if len(re.sub(r"[\s#]", "", body)) < 3:
        raise ValueError("No readable text was found. If this is a scan, run OCR and upload the searchable PDF.")
    if len(body) > MAX_TEXT:
        raise ValueError("The extracted text is too long. Split the document before uploading.")
    return title.strip() or Path(filename).stem.replace("_", " "), author.strip(), body


def table_cells(line):
    if line.startswith("|") and line.endswith("|"):
        return [cell.strip().replace(r"\|", "|")
                for cell in re.split(r"(?<!\\)\|", line[1:-1])]
    return []


def article_structure(body):
    blocks = []
    headings = []
    lines = iter(line.strip() for line in body.splitlines())
    line = next(lines, None)
    while line is not None:
        following = next(lines, None)
        cells = table_cells(line)
        divider = table_cells(following or "")
        if len(cells) > 1 and len(cells) == len(divider) and all(map(TABLE_DIVIDER.fullmatch, divider)):
            rows = []
            following = next(lines, None)
            while following is not None:
                row = table_cells(following)
                if len(row) != len(cells):
                    break
                rows.append(row)
                following = next(lines, None)
            blocks.append({"type": "table", "columns": cells, "rows": rows})
            line = following
            continue
        if not line:
            if blocks and blocks[-1]["type"] != "break":
                blocks.append({"type": "break"})
            line = following
            continue
        heading = MARKDOWN.match(line)
        item = LIST.match(line)
        if heading:
            block = {"type": "heading", "level": max(2, min(4, len(heading[1]))),
                     "text": heading[2], "id": f"section-{len(headings) + 1}"}
            headings.append(block)
            blocks.append(block)
        elif item:
            kind = "ordered" if line[0].isdigit() else "unordered"
            if blocks and blocks[-1]["type"] == "break" and len(blocks) > 1 and blocks[-2]["type"] == kind:
                blocks.pop()
            if blocks and blocks[-1]["type"] == kind:
                blocks[-1]["items"].append(item[1])
            else:
                blocks.append({"type": kind, "items": [item[1]]})
        elif blocks and blocks[-1]["type"] == "paragraph":
            blocks[-1]["text"] += " " + line
        else:
            blocks.append({"type": "paragraph", "text": line})
        line = following
    return [block for block in blocks if block["type"] != "break"], headings
