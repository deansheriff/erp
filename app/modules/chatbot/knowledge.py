"""Knowledge files (ADR 0038, stage 16a): Markdown kept in the database with every
version; the current version split at headings into passages; Postgres full-text search
over them; delete (restorable), restore, delete forever and roll back; and a sanitised
preview. Prices written in knowledge are never trusted: the bot quotes only the menu and
the delivery zones."""

import difflib
import hashlib
import re
import uuid
from dataclasses import dataclass
from datetime import datetime

import markdown as md
import nh3
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.core import clock
from app.core.errors import Conflict, NotFound, ValidationFailed
from app.identity.models import User
from app.identity.schemas import Actor
from app.modules.chatbot import common
from app.modules.chatbot.models import KnowledgeFile, KnowledgePassage, KnowledgeVersion

FILENAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,60}\.md$")
MAX_BYTES = 200_000
PASSAGE_CHARS = 900
TOP = 4
_HEADING = re.compile(r"^(#{1,6})\s+(.*\S)\s*$")
_WORD = re.compile(r"[A-Za-z]{2,40}")  # letters only: safe inside to_tsquery
ALLOWED_TAGS = {
    "p",
    "br",
    "hr",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "strong",
    "em",
    "b",
    "i",
    "ul",
    "ol",
    "li",
    "blockquote",
    "code",
    "pre",
    "table",
    "thead",
    "tbody",
    "tr",
    "th",
    "td",
    "a",
}


# ------------------------------------------------------------------ passages


@dataclass(frozen=True, slots=True)
class Section:
    heading: str
    body: str


def sections(filename: str, text: str, max_chars: int = PASSAGE_CHARS) -> list[Section]:
    """Split Markdown at headings (keeping the heading path), then pack paragraphs into
    passages of about `max_chars` (bott's chunker)."""
    out: list[Section] = []
    path: list[tuple[int, str]] = []
    buf: list[str] = []

    def flush() -> None:
        body = "\n".join(buf).strip()
        buf.clear()
        if not body:
            return
        heading = (" > ".join(h for _, h in path) or filename)[:300]
        current = ""
        for para in (p.strip() for p in re.split(r"\n\s*\n", body)):
            if not para:
                continue
            if current and len(current) + len(para) + 2 > max_chars:
                out.append(Section(heading, current))
                current = para
            else:
                current = f"{current}\n\n{para}" if current else para
        if current:
            out.append(Section(heading, current))

    for line in text.splitlines():
        m = _HEADING.match(line)
        if m:
            flush()
            level = len(m.group(1))
            path = [(lvl, h) for lvl, h in path if lvl < level]
            path.append((level, m.group(2)))
        else:
            buf.append(line)
    flush()
    return out


def _reindex(db: Session, row: KnowledgeFile, content: str) -> int:
    db.execute(delete(KnowledgePassage).where(KnowledgePassage.file_id == row.id))
    found = sections(row.filename, content)
    for i, s in enumerate(found):
        db.add(KnowledgePassage(file_id=row.id, ordinal=i, heading=s.heading, body=s.body))
    db.flush()
    return len(found)


@dataclass(frozen=True, slots=True)
class Hit:
    filename: str
    heading: str
    body: str
    score: float


def search(db: Session, question: str, limit: int = TOP) -> list[Hit]:
    """The best-matching passages from files that aren't deleted."""
    words = {w.lower() for w in _WORD.findall(question)}
    if not words:
        return []
    query = func.to_tsquery("english", " | ".join(sorted(words)))
    rank = func.ts_rank_cd(KnowledgePassage.search, query)
    rows = db.execute(
        select(KnowledgePassage, KnowledgeFile.filename, rank)
        .join(KnowledgeFile, KnowledgeFile.id == KnowledgePassage.file_id)
        .where(KnowledgeFile.deleted_at.is_(None), KnowledgePassage.search.op("@@")(query))
        .order_by(rank.desc(), KnowledgeFile.filename, KnowledgePassage.ordinal)
        .limit(limit)
    ).all()
    return [Hit(name, p.heading, p.body, round(float(score), 3)) for p, name, score in rows]


# ------------------------------------------------------------------ reading


@dataclass(frozen=True, slots=True)
class FileRow:
    id: uuid.UUID
    filename: str
    version: int
    sections: int
    saved_at: datetime | None
    saved_by: str | None
    deleted_at: datetime | None
    deleted_by: str | None


def _names(db: Session, ids: set[uuid.UUID | None]) -> dict[uuid.UUID, str]:
    wanted = {i for i in ids if i}
    if not wanted:
        return {}
    return dict(db.execute(select(User.id, User.full_name).where(User.id.in_(wanted))).all())


def files(db: Session, actor: Actor) -> list[FileRow]:
    """Every file, the deleted ones too (the page shows them apart)."""
    common.require(db, actor, common.KNOWLEDGE)
    rows = list(db.scalars(select(KnowledgeFile).order_by(KnowledgeFile.filename)))
    current = {
        v.file_id: v
        for v in db.scalars(
            select(KnowledgeVersion)
            .join(KnowledgeFile, KnowledgeFile.id == KnowledgeVersion.file_id)
            .where(KnowledgeVersion.version == KnowledgeFile.version)
        )
    }
    counts = dict(
        db.execute(
            select(KnowledgePassage.file_id, func.count()).group_by(KnowledgePassage.file_id)
        ).all()
    )
    names = _names(db, {v.created_by for v in current.values()} | {r.deleted_by for r in rows})
    out = []
    for r in rows:
        v = current.get(r.id)
        out.append(
            FileRow(
                r.id,
                r.filename,
                r.version,
                int(counts.get(r.id, 0)),
                v.created_at if v else None,
                names.get(v.created_by) if v and v.created_by else None,
                r.deleted_at,
                names.get(r.deleted_by) if r.deleted_by else None,
            )
        )
    return out


def get(db: Session, actor: Actor, file_id: uuid.UUID) -> KnowledgeFile:
    common.require(db, actor, common.KNOWLEDGE)
    row = db.get(KnowledgeFile, file_id)
    if row is None:
        raise NotFound()
    return row


def content(db: Session, row: KnowledgeFile, version: int | None = None) -> str:
    wanted = version if version is not None else row.version
    found = db.scalars(
        select(KnowledgeVersion.content).where(
            KnowledgeVersion.file_id == row.id, KnowledgeVersion.version == wanted
        )
    ).first()
    if found is None:
        raise NotFound()
    return found


@dataclass(frozen=True, slots=True)
class VersionRow:
    version: int
    note: str | None
    saved_at: datetime
    saved_by: str | None
    current: bool


def versions(db: Session, actor: Actor, file_id: uuid.UUID) -> list[VersionRow]:
    row = get(db, actor, file_id)
    found = list(
        db.scalars(
            select(KnowledgeVersion)
            .where(KnowledgeVersion.file_id == row.id)
            .order_by(KnowledgeVersion.version.desc())
        )
    )
    names = _names(db, {v.created_by for v in found})
    return [
        VersionRow(
            v.version,
            v.note,
            v.created_at,
            names.get(v.created_by) if v.created_by else None,
            v.version == row.version,
        )
        for v in found
    ]


def diff(old: str, new: str, old_label: str, new_label: str) -> list[str]:
    return list(
        difflib.unified_diff(old.splitlines(), new.splitlines(), old_label, new_label, lineterm="")
    )


def preview(text: str) -> str:
    """Markdown to HTML with only harmless tags and links kept."""
    html = md.markdown(text, extensions=["tables", "sane_lists"])
    return nh3.clean(
        html,
        tags=ALLOWED_TAGS,
        attributes={"a": {"href"}},
        url_schemes={"http", "https", "mailto"},
        link_rel="noopener noreferrer nofollow",
    )


# ------------------------------------------------------------------ writing


def check(filename: str, text: str) -> dict[str, str]:
    errors: dict[str, str] = {}
    if not FILENAME.fullmatch(filename):
        errors["filename"] = (
            "Use lower-case letters, numbers, - or _, ending in .md (for example faq.md)."
        )
    if not text.strip():
        errors["content"] = "Write something."
    elif "\x00" in text:
        errors["content"] = "The text has characters that can't be saved."
    elif len(text.encode("utf-8")) > MAX_BYTES:
        errors["content"] = f"Keep it under {MAX_BYTES // 1000:,} KB."
    return errors


def save(
    db: Session,
    actor: Actor,
    file_id: uuid.UUID | None,
    filename: str,
    text: str,
    *,
    note: str = "",
) -> uuid.UUID:
    """A new file (file_id None) or a new version of one. The bot uses it at once."""
    common.require(db, actor, common.KNOWLEDGE)
    text = text.replace("\r\n", "\n")
    filename = filename.strip().lower()
    if file_id is not None:
        row = get(db, actor, file_id)
        filename = row.filename
        if row.deleted_at is not None:
            raise Conflict("Restore this file before changing it.")
    errors = check(filename, text)
    if (
        file_id is None
        and not errors
        and db.scalars(select(KnowledgeFile.id).where(KnowledgeFile.filename == filename)).first()
    ):
        errors["filename"] = "A file with that name exists. Open it to add a version."
    if errors:
        raise ValidationFailed(field_errors=errors)
    if file_id is None:
        row = KnowledgeFile(filename=filename, version=0)
        db.add(row)
        db.flush()
    row.version += 1
    db.add(
        KnowledgeVersion(
            file_id=row.id,
            version=row.version,
            content=text,
            sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
            note=" ".join(note.split())[:200] or None,
            created_by=actor.user_id,
        )
    )
    db.flush()
    count = _reindex(db, row, text)
    common.audit(
        db,
        actor,
        "knowledge.save",
        "chatbot_knowledge_file",
        row.id,
        filename=filename,
        version=row.version,
        sections=count,
    )
    return row.id


def restore_version(db: Session, actor: Actor, file_id: uuid.UUID, version: int) -> None:
    """Roll back: the old version's text becomes a new version."""
    row = get(db, actor, file_id)
    old = content(db, row, version)
    save(db, actor, row.id, row.filename, old, note=f"Restored version {version}")


def remove(db: Session, actor: Actor, file_id: uuid.UUID) -> None:
    """The bot stops using it at once. Its versions are kept until deleted forever."""
    row = get(db, actor, file_id)
    if row.deleted_at is not None:
        return
    row.deleted_at, row.deleted_by = clock.now(), actor.user_id
    db.execute(delete(KnowledgePassage).where(KnowledgePassage.file_id == row.id))
    db.flush()
    common.audit(
        db, actor, "knowledge.delete", "chatbot_knowledge_file", row.id, filename=row.filename
    )


def restore(db: Session, actor: Actor, file_id: uuid.UUID) -> None:
    row = get(db, actor, file_id)
    if row.deleted_at is None:
        return
    row.deleted_at = row.deleted_by = None
    db.flush()
    _reindex(db, row, content(db, row))
    common.audit(
        db, actor, "knowledge.restore", "chatbot_knowledge_file", row.id, filename=row.filename
    )


def purge(db: Session, actor: Actor, file_id: uuid.UUID) -> None:
    """Delete forever, with every version. Only a deleted file can be purged."""
    row = get(db, actor, file_id)
    if row.deleted_at is None:
        raise Conflict("Delete the file first; then it can be deleted forever.")
    count = int(
        db.scalar(
            select(func.count())
            .select_from(KnowledgeVersion)
            .where(KnowledgeVersion.file_id == row.id)
        )
        or 0
    )
    common.audit(
        db,
        actor,
        "knowledge.purge",
        "chatbot_knowledge_file",
        row.id,
        filename=row.filename,
        versions=count,
    )
    db.delete(row)
    db.flush()
