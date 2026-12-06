"""Turn an uploaded document (PDF, Word .docx, .txt or .md) into knowledge Markdown, for a
person to review before saving (ADR 0038). Ported from bott.

Uploads are untrusted:
- the type comes from the content, not the name;
- Word archives are checked for zip bombs and read with defusedxml;
- PDFs are limited to 300 pages, and scanned ones (no text) are refused;
- the upload is read in memory and never stored; only the reviewed text is saved.

FAQ-friendly: a short line ending in "?" becomes a heading, so each question and its
answer is its own passage."""

import io
import re
import unicodedata
import zipfile
from dataclasses import dataclass, field
from pathlib import PurePath

from defusedxml import ElementTree
from pypdf import PdfReader
from pypdf.errors import PdfReadError

from app.core.errors import ValidationFailed

MAX_BYTES = 10_000_000
MAX_PDF_PAGES = 300
MAX_DOCX_UNPACKED = 50_000_000
MAX_ZIP_ENTRIES = 2_000
MAX_QUESTION = 200
_BULLET = re.compile(
    "^\\s*(?:[\u2022\u25cf\u25aa\u25e6\u2023\\-\\*\u2013]|\\(?\\d{1,3}[\\.\\)])\\s+"
)
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


@dataclass
class Converted:
    markdown: str
    kind: str  # pdf, docx, txt or md
    filename: str  # suggested
    warnings: list[str] = field(default_factory=list)


def _refuse(message: str) -> ValidationFailed:
    return ValidationFailed(field_errors={"file": message})


def suggest_filename(original: str) -> str:
    stem = PurePath(original or "document").stem
    stem = unicodedata.normalize("NFKD", stem).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", stem.lower()).strip("-")[:56] or "document"
    return f"{slug}.md"


def _title(original: str) -> str:
    stem = PurePath(original or "Document").stem
    return re.sub(r"[_\-]+", " ", stem).strip().title() or "Document"


def _clean(text: str) -> str:
    text = unicodedata.normalize("NFC", text).replace("\x00", "")
    text = re.sub("[\u200b\u00ad\ufeff]", "", text)  # zero-width, soft hyphen, BOM
    return re.sub("[ \t\u00a0]+", " ", text).strip()


def _is_question(text: str) -> bool:
    return text.endswith("?") and len(text) <= MAX_QUESTION and "\n" not in text


def _heading_text(text: str) -> str:
    return text.lstrip("#").strip()


def kind_of(data: bytes, filename: str) -> str:
    if data.startswith(b"%PDF-"):
        return "pdf"
    if data.startswith(b"PK\x03\x04"):
        return "docx"
    if data.startswith(b"\xd0\xcf\x11\xe0"):
        raise _refuse("Old Word .doc files can't be read. Save it as .docx, or as a PDF.")
    ext = PurePath(filename or "").suffix.lower()
    if ext in (".md", ".markdown"):
        return "md"
    if ext == ".txt":
        return "txt"
    raise _refuse("Upload a PDF, a Word (.docx), .txt or .md file.")


# ------------------------------------------------------------------ text


def text_to_markdown(text: str, title: str) -> str:
    """Re-flow hard-wrapped text (from PDFs) into paragraphs, lists and FAQ headings."""
    blocks: list[str] = []
    para: list[str] = []

    def flush() -> None:
        if para:
            blocks.append(" ".join(para))
            para.clear()

    for raw in text.splitlines():
        line = _clean(raw)
        if not line:
            flush()
            continue
        if _BULLET.match(line):
            flush()
            blocks.append("- " + _BULLET.sub("", line, count=1))
            continue
        if _is_question(line) and not para:
            blocks.append("## " + _heading_text(line))
            continue
        para.append(line)
        if len(para) > 1 and _is_question(" ".join(para)):  # a question over two lines
            question = " ".join(para)
            para.clear()
            blocks.append("## " + _heading_text(question))
    flush()
    out = [b if b.startswith("#") else re.sub(r"(\w)- (\w)", r"\1\2", b) for b in blocks]
    body = "\n\n".join(out)
    return f"# {title}\n\n{body}\n" if body else ""


def _decode(data: bytes) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise _refuse("The file isn't UTF-8 text. Save it as UTF-8 and try again.") from exc


def _txt(data: bytes, title: str) -> Converted:
    return Converted(text_to_markdown(_decode(data), title), "txt", "")


def _md(data: bytes, title: str) -> Converted:
    text = _decode(data).replace("\r\n", "\n").replace("\x00", "")
    if not text.lstrip().startswith("#"):
        text = f"# {title}\n\n{text}"
    return Converted(text.strip() + "\n", "md", "")


# ------------------------------------------------------------------ pdf


def _pdf(data: bytes, title: str) -> Converted:
    warnings: list[str] = []
    try:
        reader = PdfReader(io.BytesIO(data), strict=False)
        if reader.is_encrypted:
            try:
                opened = reader.decrypt("")
            except Exception as exc:
                raise _refuse("This PDF is protected and can't be read.") from exc
            if not opened:
                raise _refuse("This PDF has a password. Remove it and upload again.")
        pages = reader.pages
        if len(pages) > MAX_PDF_PAGES:
            warnings.append(f"Only the first {MAX_PDF_PAGES} of {len(pages)} pages were read.")
        texts = []
        for i, page in enumerate(pages):
            if i >= MAX_PDF_PAGES:
                break
            try:
                texts.append(page.extract_text() or "")
            except Exception:  # noqa: BLE001  (one bad page shouldn't stop the rest)
                warnings.append(f"Page {i + 1} couldn't be read and was left out.")
    except ValidationFailed:
        raise
    except (PdfReadError, ValueError, KeyError, TypeError) as exc:
        raise _refuse("This PDF couldn't be read. Try exporting it again.") from exc
    joined = "\n\n".join(texts)
    if len(_clean(joined)) < 20:
        raise _refuse(
            "No text was found in this PDF. It's probably scanned; upload the Word file or a "
            "PDF with text."
        )
    warnings.append(
        "PDF columns and tables can't be fully recovered. Check headings and lists before saving."
    )
    return Converted(text_to_markdown(joined, title), "pdf", "", warnings)


# ------------------------------------------------------------------ docx


def _open_docx(data: bytes) -> bytes:
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise _refuse("This isn't a Word .docx document.") from exc
    with archive:
        infos = archive.infolist()
        if len(infos) > MAX_ZIP_ENTRIES or sum(i.file_size for i in infos) > MAX_DOCX_UNPACKED:
            raise _refuse("This document is too large once unpacked.")
        if "word/document.xml" not in archive.namelist():
            raise _refuse("This isn't a Word .docx document. Other Office files can't be read.")
        return archive.read("word/document.xml")


def _style(para: object) -> str:
    style = para.find(f"{_W}pPr/{_W}pStyle")  # type: ignore[attr-defined]
    return (style.get(f"{_W}val") or "").lower() if style is not None else ""


def _level(style: str) -> int | None:
    if style == "title":
        return 1
    m = re.fullmatch(r"heading\s*(\d)", style)
    return min(int(m.group(1)) + 1, 6) if m else None  # the title is "#", Heading 1 "##"


def _numbered(para: object) -> bool:
    return para.find(f"{_W}pPr/{_W}numPr") is not None  # type: ignore[attr-defined]


def _para_text(para: object) -> str:
    return _clean("".join(t.text or "" for t in para.iter(f"{_W}t")))  # type: ignore[attr-defined]


def _table(table: object) -> str:
    rows = []
    for tr in table.iter(f"{_W}tr"):  # type: ignore[attr-defined]
        cells = [
            " ".join(_para_text(p) for p in tc.iter(f"{_W}p")).replace("|", "\\|").strip()
            for tc in tr.iter(f"{_W}tc")
        ]
        rows.append(cells)
    if not rows:
        return ""
    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows]
    lines = ["| " + " | ".join(rows[0]) + " |", "| " + " | ".join(["---"] * width) + " |"]
    return "\n".join(lines + ["| " + " | ".join(r) + " |" for r in rows[1:]])


def _docx(data: bytes, title: str) -> Converted:  # noqa: PLR0912  (one branch per block kind)
    xml = _open_docx(data)
    try:
        root = ElementTree.fromstring(xml, forbid_dtd=True)
    except ElementTree.ParseError as exc:
        raise _refuse("This Word document couldn't be read. Save it again as .docx.") from exc
    body = root.find(f"{_W}body")
    blocks: list[str] = []
    has_title = False
    for el in list(body) if body is not None else []:
        if el.tag == f"{_W}p":
            text = _para_text(el)
            if not text:
                continue
            style = _style(el)
            level = _level(style)
            if level == 1:
                blocks.append(("# " if not has_title else "## ") + _heading_text(text))
                has_title = True
            elif level:
                blocks.append("#" * level + " " + _heading_text(text))
            elif "list" in style or _numbered(el) or _BULLET.match(text):
                blocks.append("- " + _BULLET.sub("", text, count=1))
            elif _is_question(text):
                blocks.append("### " + _heading_text(text))
            else:
                blocks.append(text)
        elif el.tag == f"{_W}tbl":
            table = _table(el)
            if table:
                blocks.append(table)
    out: list[str] = []
    for b in blocks:  # keep list items together
        if out and b.startswith("- ") and out[-1].startswith("- "):
            out[-1] += "\n" + b
        else:
            out.append(b)
    if not out:
        raise _refuse("No text was found in this Word document.")
    if not has_title:
        out.insert(0, f"# {title}")
    return Converted("\n\n".join(out) + "\n", "docx", "")


# ------------------------------------------------------------------ entry point


def convert(data: bytes, filename: str) -> Converted:
    if not data:
        raise _refuse("The file is empty.")
    if len(data) > MAX_BYTES:
        raise _refuse(f"The file is larger than {MAX_BYTES // 1_000_000} MB.")
    kind = kind_of(data, filename)
    title = _title(filename)
    result = {"pdf": _pdf, "docx": _docx, "txt": _txt, "md": _md}[kind](data, title)
    if not result.markdown.strip():
        raise _refuse("No text was found in this file.")
    result.filename = suggest_filename(filename)
    return result
