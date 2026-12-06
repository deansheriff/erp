"""Stage 16a (ADR 0038): knowledge files. Saving makes a version and searchable passages
split at headings; rolling back makes a new version; a deleted file isn't searched until
restored; deleting forever needs a delete first. The preview strips scripts and unsafe
links. Imports turn PDF, Word, text and Markdown into Markdown for review, refusing old
.doc files, zip bombs and scanned PDFs."""

import io
import zipfile

import pytest
from pypdf import PdfWriter
from sqlalchemy import func, select

from app.core.errors import Conflict, PermissionDenied, ValidationFailed
from app.modules.chatbot import importer, knowledge
from app.modules.chatbot.models import KnowledgeVersion
from tests.chatbot.conftest import Bot

pytestmark = pytest.mark.db

DELIVERY = """# Delivery

## Do you deliver to Ajah?

Yes. We deliver to Ajah and Sangotedo every day.

## Pickup

You can pick up your order at the restaurant.
"""


def test_sections_follow_the_headings() -> None:
    found = knowledge.sections("delivery.md", DELIVERY)
    assert [(s.heading, s.body) for s in found] == [
        ("Delivery > Do you deliver to Ajah?", "Yes. We deliver to Ajah and Sangotedo every day."),
        ("Delivery > Pickup", "You can pick up your order at the restaurant."),
    ]
    long = "# T\n\n" + "\n\n".join("word " * 60 for _ in range(5))
    assert len(knowledge.sections("t.md", long, max_chars=700)) == 3


def test_save_search_and_roll_back(bot: Bot) -> None:
    db, chi = bot.db, bot.actor("Chi")
    with pytest.raises(PermissionDenied):
        knowledge.save(db, bot.actor("Hauwa"), None, "delivery.md", DELIVERY)
    file_id = knowledge.save(db, chi, None, "delivery.md", DELIVERY, note="First")
    hits = knowledge.search(db, "do you deliver to ajah")
    assert hits[0].filename == "delivery.md" and "Ajah" in hits[0].heading
    assert knowledge.search(db, "?!") == []
    knowledge.save(db, chi, file_id, "ignored.md", "# Delivery\n\n## Lekki\n\nLekki only.\n")
    assert knowledge.search(db, "ajah") == []
    knowledge.restore_version(db, chi, file_id, 1)
    rows = knowledge.versions(db, chi, file_id)
    assert [(v.version, v.current, v.note) for v in rows] == [
        (3, True, "Restored version 1"),
        (2, False, None),
        (1, False, "First"),
    ]
    assert knowledge.search(db, "ajah")[0].filename == "delivery.md"
    [row] = knowledge.files(db, chi)
    assert (row.filename, row.version, row.sections) == ("delivery.md", 3, 2)


def test_names_and_text_are_checked(bot: Bot) -> None:
    db, chi = bot.db, bot.actor("Chi")
    with pytest.raises(ValidationFailed) as problem:
        knowledge.save(db, chi, None, "../Delivery.txt", "  ")
    assert set(problem.value.field_errors) == {"filename", "content"}
    knowledge.save(db, chi, None, "faq.md", "# FAQ\n")
    with pytest.raises(ValidationFailed) as problem:
        knowledge.save(db, chi, None, "FAQ.md", "# Again\n")  # names are lower-cased
    assert "exists" in problem.value.field_errors["filename"]


def test_delete_restore_and_delete_forever(bot: Bot) -> None:
    db, chi = bot.db, bot.actor("Chi")
    file_id = knowledge.save(db, chi, None, "delivery.md", DELIVERY)
    with pytest.raises(Conflict):
        knowledge.purge(db, chi, file_id)  # delete first
    knowledge.remove(db, chi, file_id)
    assert knowledge.search(db, "ajah") == []
    with pytest.raises(Conflict):
        knowledge.save(db, chi, file_id, "delivery.md", DELIVERY)  # restore first
    [row] = knowledge.files(db, chi)
    assert row.deleted_at is not None and row.deleted_by
    knowledge.restore(db, chi, file_id)
    assert knowledge.search(db, "ajah")
    knowledge.remove(db, chi, file_id)
    knowledge.purge(db, chi, file_id)
    assert knowledge.files(db, chi) == []
    assert db.scalar(select(func.count()).select_from(KnowledgeVersion)) == 0


def test_the_preview_is_sanitised() -> None:
    html = knowledge.preview(
        "# Hi\n\n<script>alert(1)</script>\n\n[bad](javascript:alert(1)) [good](https://a.ng)\n\n"
        "| a | b |\n|---|---|\n| 1 | 2 |\n"
    )
    assert "<script" not in html and "javascript:" not in html
    assert '<a href="https://a.ng" rel="noopener noreferrer nofollow">good</a>' in html
    assert "<table>" in html and "<h1>Hi</h1>" in html


# ------------------------------------------------------------------ importing


def _docx(body: str, *, extra_files: int = 0) -> bytes:
    w = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    xml = f'<?xml version="1.0"?><w:document xmlns:w="{w}"><w:body>{body}</w:body></w:document>'
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("word/document.xml", xml)
        for i in range(extra_files):
            z.writestr(f"junk/{i}.txt", "x")
    return out.getvalue()


def _p(text: str, style: str = "") -> str:
    ppr = f'<w:pPr><w:pStyle w:val="{style}"/></w:pPr>' if style else ""
    return f"<w:p>{ppr}<w:r><w:t>{text}</w:t></w:r></w:p>"


def test_word_documents_keep_headings_lists_and_tables() -> None:
    table = (
        "<w:tbl><w:tr><w:tc>" + _p("Area") + "</w:tc><w:tc>" + _p("Days") + "</w:tc></w:tr>"
        "<w:tr><w:tc>" + _p("Ajah") + "</w:tc><w:tc>" + _p("Every day") + "</w:tc></w:tr></w:tbl>"
    )
    data = _docx(
        _p("Menu FAQ", "Title")
        + _p("Delivery", "Heading1")
        + _p("Do you deliver on Sundays?")
        + _p("Yes, from noon.")
        + _p("Ajah", "ListParagraph")
        + _p("Lekki", "ListParagraph")
        + table
    )
    result = importer.convert(data, "Menu FAQ.docx")
    assert result.kind == "docx" and result.filename == "menu-faq.md"
    assert result.markdown == (
        "# Menu FAQ\n\n## Delivery\n\n### Do you deliver on Sundays?\n\nYes, from noon.\n\n"
        "- Ajah\n- Lekki\n\n| Area | Days |\n| --- | --- |\n| Ajah | Every day |\n"
    )


def test_text_questions_become_headings() -> None:
    text = b"Can I pay by transfer?\nYes, to the account\nwe give you.\n\n- Cash\n- Card\n"
    result = importer.convert(text, "payment.txt")
    assert result.markdown == (
        "# Payment\n\n## Can I pay by transfer?\n\nYes, to the account we give you.\n\n"
        "- Cash\n\n- Card\n"
    )
    md = importer.convert(b"No heading here", "notes.md")
    assert md.markdown == "# Notes\n\nNo heading here\n"


def test_unsafe_or_unreadable_uploads_are_refused() -> None:
    def refused(data: bytes, name: str) -> str:
        with pytest.raises(ValidationFailed) as problem:
            importer.convert(data, name)
        return problem.value.field_errors["file"]

    assert "Old Word" in refused(b"\xd0\xcf\x11\xe0rest", "menu.doc")
    assert "unpacked" in refused(_docx(_p("x"), extra_files=2001), "big.docx")
    assert "PDF, a Word" in refused(b"\x89PNG....", "photo.png")
    assert "empty" in refused(b"", "a.txt")
    assert "UTF-8" in refused("café".encode("latin-1"), "a.txt")
    blank = io.BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    writer.write(blank)
    assert "scanned" in refused(blank.getvalue(), "scan.pdf")
    assert "larger" in refused(b"x" * (importer.MAX_BYTES + 1), "a.txt")
