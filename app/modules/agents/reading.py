"""Reading files attached to a task (ADR 0041, 18c), as the person who gave it. Text goes
to the model as text (PDF, Word, CSV, and spreadsheets as tables); photos, and PDFs with
no text layer (scans), go as they are, for the model to read."""

import base64
import csv
import io
import uuid
from dataclasses import dataclass
from functools import lru_cache

from openpyxl import load_workbook
from sqlalchemy.orm import Session

from app.files import service as files
from app.identity.schemas import Actor
from app.modules.agents.files import DOCX, XLSX
from app.modules.assistant import service as assistant

TEXT_LIMIT = 60_000  # characters of one file the model sees
SHEETS, ROWS, COLUMNS = 5, 300, 30


@dataclass(frozen=True, slots=True)
class Readable:
    name: str
    text: str | None  # what the model reads as text
    mime: str | None = None  # or a file it reads itself (images, scanned PDFs)
    data: str | None = None  # base64


def _sheets(data: bytes) -> str:
    book = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    out = []
    for sheet in book.worksheets[:SHEETS]:
        lines = []
        for row in sheet.iter_rows(max_row=ROWS, max_col=COLUMNS, values_only=True):
            cells = ["" if c is None else str(c) for c in row]
            while cells and not cells[-1]:
                cells.pop()
            if cells:
                lines.append(" | ".join(cells))
        out.append(f"Sheet: {sheet.title}\n" + "\n".join(lines))
    book.close()
    return "\n\n".join(out)


def _looks_like_csv(name: str, text: str) -> bool:
    if name.lower().endswith(".csv"):
        return True
    lines = [line for line in text.splitlines()[:20] if line.strip()]
    return len(lines) > 1 and all(line.count(",") == lines[0].count(",") > 0 for line in lines)


def _plain(name: str, data: bytes) -> str:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    if _looks_like_csv(name, text):  # lay it out as a table
        rows = list(csv.reader(io.StringIO(text)))[:ROWS]
        return "\n".join(" | ".join(r[:COLUMNS]) for r in rows)
    return text


def _readable(name: str, mime: str, data: bytes) -> Readable:
    if mime in ("image/jpeg", "image/png"):
        return Readable(name, None, mime, base64.b64encode(data).decode())
    if mime == XLSX:
        return Readable(name, _sheets(data)[:TEXT_LIMIT])
    if mime == "text/plain":
        return Readable(name, _plain(name, data)[:TEXT_LIMIT])
    if mime in ("application/pdf", DOCX):
        text = assistant.document_text(data)
        if text:
            return Readable(name, text[:TEXT_LIMIT])
        if mime == "application/pdf":  # a scan: the model reads the pages
            return Readable(name, None, mime, base64.b64encode(data).decode())
    return Readable(name, "(This file couldn't be read.)")


@lru_cache(maxsize=16)
def _cached(file_id: uuid.UUID, name: str, mime: str, data: bytes) -> Readable:
    return _readable(name, mime, data)


def read(db: Session, actor: Actor, attachment: dict[str, str]) -> Readable:
    file_id = uuid.UUID(attachment["id"])
    mime, data = files.read_bytes(db, actor, file_id)
    return _cached(file_id, attachment.get("name", "file"), mime, data)
