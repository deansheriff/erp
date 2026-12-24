"""WhatsApp templates (ADR 0042, 19c): messages Meta approved in advance, the only thing
WhatsApp allows once 24 hours have passed since the customer last wrote.

They are written and approved in WhatsApp Manager (or Twilio), copied by Chatwoot, and
read from Chatwoot with its inbox list. A manager chooses which ones staff may send. The
two kinds of inbox describe templates differently and take the filled-in blanks
differently; this file hides that from the rest of the module."""

import re
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import ValidationFailed
from app.modules.conversations.models import ConversationInbox, ConversationTemplate

MAX_VALUE = 300  # one blank
MAX_BODY = 1024  # WhatsApp's limit for the finished message
MAX_CODE = 15  # WhatsApp's limit for a coupon code
MAX_TEMPLATES = 500  # per inbox
AROUND = 3  # words shown either side of a blank
BLANK = re.compile(r"\{\{\s*([A-Za-z0-9_]{1,60})\s*\}\}")
CATEGORIES = {"utility": "Utility", "marketing": "Marketing"}
MEDIA = {"image": "a photo", "video": "a video", "document": "a document"}
LANGUAGES = {
    "en": "English",
    "en_us": "English (US)",
    "en_gb": "English (UK)",
    "ha": "Hausa",
    "fr": "French",
    "ar": "Arabic",
}


@dataclass(frozen=True, slots=True)
class Blank:
    """One gap to fill. `part` is header, body or button; `key` is what WhatsApp calls it
    (its number or name), or the button's position."""

    part: str
    key: str
    label: str
    example: str
    around: str  # the words around it, for a blank without an example

    @property
    def field(self) -> str:
        return f"{self.part}_{self.key}"


@dataclass(frozen=True, slots=True)
class Template:
    id: uuid.UUID
    name: str
    title: str
    category: str
    language: str
    header: str
    body: str
    footer: str
    buttons: list[str]
    blanks: list[Blank]
    allowed: bool
    approved: bool
    problem: str | None  # why the ERP can't send it

    def pieces(self, part: str) -> list[tuple[str, Blank | None]]:
        """The header or body cut at its blanks, for the preview: (text, None) or (its
        name, the blank)."""
        blanks = {b.key: b for b in self.blanks if b.part == part}
        cut = BLANK.split(self.header if part == "header" else self.body)
        # Text and blank names alternate.
        found = [(text, blanks.get(text) if n % 2 else None) for n, text in enumerate(cut)]
        return [(text, blank) for text, blank in found if text]


@dataclass(frozen=True, slots=True)
class Filled:
    """A template with its blanks filled in."""

    header: str
    body: str
    footer: str
    params: dict[str, Any]  # Chatwoot's template_params

    @property
    def text(self) -> str:
        """The finished message, as the chat keeps it."""
        return "\n\n".join(p for p in (self.header, self.body, self.footer) if p)


# ------------------------------------------------------------------ reading them


def _str(value: Any, size: int = 2000) -> str:
    return value.strip()[:size] if isinstance(value, str) else ""


def _keys(text: str) -> list[str]:
    return list(dict.fromkeys(BLANK.findall(text)))


def _blank(part: str, key: str, example: Any) -> dict[str, str]:
    return {"part": part, "key": key, "example": _str(example, 200)}


def _examples(component: dict[str, Any], part: str, keys: list[str]) -> dict[str, Any]:
    """Meta keeps an example for each blank: by name, or in order."""
    given = component.get("example")
    if not isinstance(given, dict):
        return {}
    named = given.get(f"{part}_text_named_params")
    if isinstance(named, list):
        return {str(n.get("param_name")): n.get("example") for n in named if isinstance(n, dict)}
    listed = given.get(f"{part}_text")
    if isinstance(listed, list) and listed and isinstance(listed[0], list):
        listed = listed[0]
    return dict(zip(keys, listed, strict=False)) if isinstance(listed, list) else {}


def _button(button: Any, index: int, out: dict[str, Any]) -> str | None:
    """Adds one of Meta's buttons. Returns why it can't be sent, if it can't."""
    if not isinstance(button, dict):
        return "It has a kind of button the ERP can't send."
    kind, text = _str(button.get("type"), 30).upper(), _str(button.get("text"), 60)
    if kind not in ("QUICK_REPLY", "PHONE_NUMBER", "URL", "COPY_CODE"):
        return "It has a kind of button the ERP can't send."
    out["buttons"].append({"text": text or "Copy code", "type": kind.lower()})
    example = button.get("example")
    first = example[0] if isinstance(example, list) and example else example
    if kind == "COPY_CODE" or (kind == "URL" and _keys(_str(button.get("url")))):
        out["blanks"].append(_blank("button", str(index), first))
    return None


def _from_meta(item: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {"header": "", "body": "", "footer": "", "buttons": [], "blanks": []}
    problem = None
    for part in item.get("components") or []:
        if not isinstance(part, dict):
            continue
        kind, text = _str(part.get("type"), 30).upper(), _str(part.get("text"))
        if kind == "HEADER" and _str(part.get("format"), 20).upper() not in ("", "TEXT"):
            media = MEDIA.get(_str(part.get("format"), 20).lower(), "something other than text")
            problem = f"It starts with {media}. Send it from Chatwoot."
        elif kind in ("HEADER", "BODY", "FOOTER"):
            name = kind.lower()
            out[name] = text
            keys = _keys(text)
            examples = _examples(part, name, keys)
            out["blanks"] += [_blank(name, k, examples.get(k)) for k in keys]
        elif kind == "BUTTONS":
            for index, button in enumerate(part.get("buttons") or []):
                problem = _button(button, index, out) or problem
        else:  # carousels, limited-time offers
            problem = "It has parts the ERP can't send. Send it from Chatwoot."
    return {
        **out,
        "name": _str(item.get("name"), 512),
        "language": _str(item.get("language"), 20),
        "category": _str(item.get("category"), 30).lower(),
        "approved": _str(item.get("status"), 30).lower() == "approved",
        "problem": problem,
        "source": "meta",
    }


def _from_twilio(item: dict[str, Any]) -> dict[str, Any]:
    body, kind = _str(item.get("body")), _str(item.get("template_type"), 30)
    variables = item.get("variables")
    given = variables if isinstance(variables, dict) else {}
    keys = list(dict.fromkeys([*_keys(body), *(str(k)[:60] for k in given)]))
    problem = None
    if kind == "media":
        media = MEDIA.get(_str(item.get("media_type"), 20), "a file")
        problem = f"It includes {media}. Send it from Chatwoot."
    elif kind not in ("text", "quick_reply", "call_to_action"):
        problem = "It has parts the ERP can't send. Send it from Chatwoot."
    return {
        "header": "",
        "body": body,
        "footer": "",
        "buttons": [],
        "blanks": [_blank("body", k, given.get(k)) for k in keys],
        "name": _str(item.get("friendly_name"), 512),
        "language": _str(item.get("language"), 20) or "en",
        "category": _str(item.get("category"), 30).lower(),
        "approved": _str(item.get("status"), 30).lower() == "approved",
        "problem": problem,
        "source": "twilio",
    }


def read(inbox: dict[str, Any]) -> list[dict[str, Any]]:
    """The templates in one inbox of Chatwoot's inbox list."""
    twilio = inbox.get("content_templates")
    if isinstance(twilio, dict):
        listed, parse = twilio.get("templates"), _from_twilio
    else:
        listed, parse = inbox.get("message_templates"), _from_meta
    found = []
    for item in listed[:MAX_TEMPLATES] if isinstance(listed, list) else []:
        if not isinstance(item, dict):
            continue
        parsed = parse(item)
        if not parsed["name"] or not parsed["language"]:
            continue
        if parsed["category"] == "authentication":
            parsed["problem"] = "Templates for sign-in codes can't be sent by staff."
        elif not parsed["body"]:
            parsed["problem"] = parsed["problem"] or "It has no text."
        found.append(parsed)
    return found


def copy(db: Session, row: ConversationInbox, inbox: dict[str, Any]) -> None:
    """Bring one WhatsApp inbox's templates up to date. New ones start switched off; one
    that is no longer approved keeps its switch, but isn't offered."""
    existing = {
        (t.name, t.language): t
        for t in db.scalars(
            select(ConversationTemplate).where(ConversationTemplate.conversation_inbox_id == row.id)
        )
    }
    seen = set()
    for item in read(inbox):
        key = (item["name"], item["language"])
        if key in seen:
            continue
        seen.add(key)
        template = existing.get(key)
        if template is None:
            template = ConversationTemplate(conversation_inbox_id=row.id)
            db.add(template)
        for name, value in item.items():
            if getattr(template, name) != value:
                setattr(template, name, value)
    for key, template in existing.items():
        if key not in seen and template.approved:
            template.approved = False
    db.flush()


# ------------------------------------------------------------------ showing them


def language_label(code: str) -> str:
    return LANGUAGES.get(code.lower().replace("-", "_"), code)


def _label(blank: dict[str, str], buttons: list[dict[str, str]]) -> str:
    part, key = blank["part"], blank["key"]
    if part == "button":
        button = buttons[int(key)] if int(key) < len(buttons) else {"text": "", "type": ""}
        if button["type"] == "copy_code":
            return "Coupon code"
        return f"End of the link in “{button['text']}”"
    name = f"Blank {key}" if key.isdigit() else key.replace("_", " ").capitalize()
    return f"{name} (heading)" if part == "header" else name


def _around(text: str, key: str) -> str:
    """The words either side of a blank, with other blanks as dots: "Hello ___, the … you"."""
    for found in BLANK.finditer(text):
        if found.group(1) == key:
            before = " ".join(BLANK.sub("…", text[: found.start()]).split(" ")[-AROUND - 1 :])
            after = " ".join(BLANK.sub("…", text[found.end() :]).split(" ")[: AROUND + 1])
            return " ".join(f"{before}___{after}".split())
    return ""


def _blank_view(row: ConversationTemplate, raw: dict[str, str]) -> Blank:
    text = {"header": row.header, "body": row.body}.get(raw["part"], "")
    around = "" if raw["example"] else _around(text, raw["key"])
    return Blank(raw["part"], raw["key"], _label(raw, row.buttons), raw["example"], around)


def view(row: ConversationTemplate) -> Template:
    return Template(
        row.id,
        row.name,
        row.name.replace("_", " ").strip().capitalize(),
        CATEGORIES.get(row.category, row.category.capitalize() or "Other"),
        language_label(row.language),
        row.header,
        row.body,
        row.footer,
        [b["text"] for b in row.buttons],
        [_blank_view(row, b) for b in row.blanks],
        row.allowed,
        row.approved,
        row.problem,
    )


def listed(db: Session, conversation_inbox_id: uuid.UUID) -> list[Template]:
    """Every approved template of the inbox, for the settings."""
    rows = db.scalars(
        select(ConversationTemplate)
        .where(
            ConversationTemplate.conversation_inbox_id == conversation_inbox_id,
            ConversationTemplate.approved,
        )
        .order_by(ConversationTemplate.name, ConversationTemplate.language)
    )
    return [view(r) for r in rows]


def _sendable(db: Session, inbox_id: int) -> list[ConversationTemplate]:
    return list(
        db.scalars(
            select(ConversationTemplate)
            .join(
                ConversationInbox,
                ConversationInbox.id == ConversationTemplate.conversation_inbox_id,
            )
            .where(
                ConversationInbox.inbox_id == inbox_id,
                ConversationTemplate.allowed,
                ConversationTemplate.approved,
                ConversationTemplate.problem.is_(None),
            )
            .order_by(ConversationTemplate.name, ConversationTemplate.language)
        )
    )


def offered(db: Session, inbox_id: int) -> list[Template]:
    """What staff may send in this Chatwoot inbox."""
    return [view(r) for r in _sendable(db, inbox_id)]


def find(db: Session, inbox_id: int, template_id: uuid.UUID) -> ConversationTemplate | None:
    return next((r for r in _sendable(db, inbox_id) if r.id == template_id), None)


# ------------------------------------------------------------------ filling them in


def _tidy(value: str) -> str:
    """WhatsApp refuses new lines and runs of spaces in a blank. Chatwoot drops straight
    quotes and angle brackets without saying so: curly quotes survive, brackets go here,
    so the preview is what the customer gets."""
    text = " ".join(value.split())
    text = re.sub(r"(^|[\s(])\"", r"\1“", text).replace('"', "”")
    return text.replace("'", "\u2019").replace("<", "").replace(">", "").strip()


def _put(text: str, values: dict[str, str]) -> str:
    return BLANK.sub(lambda m: values.get(m.group(1), m.group(0)), text)


def fill(row: ConversationTemplate, given: dict[str, str]) -> Filled:
    """Check the blanks and make both the finished text and what Chatwoot needs.
    Problems name the field: `body_1`, `header_1`, `button_0`."""
    errors: dict[str, str] = {}
    parts: dict[str, dict[str, str]] = {"header": {}, "body": {}, "button": {}}
    for raw in row.blanks:
        blank = Blank(raw["part"], raw["key"], "", "", "")
        value = _tidy(given.get(blank.field, ""))
        code = blank.part == "button" and row.buttons[int(blank.key)]["type"] == "copy_code"
        if not value:
            errors[blank.field] = "Fill this in."
        elif code and len(value) > MAX_CODE:
            errors[blank.field] = f"A coupon code has at most {MAX_CODE} characters."
        elif len(value) > MAX_VALUE:
            errors[blank.field] = f"Keep it under {MAX_VALUE} characters."
        parts[blank.part][blank.key] = value
    if errors:
        raise ValidationFailed(field_errors=errors)
    body = _put(row.body, parts["body"])
    if len(body) > MAX_BODY:
        raise ValidationFailed(
            field_errors={
                "form": f"The finished message is too long. WhatsApp allows {MAX_BODY} characters."
            }
        )
    processed: dict[str, Any]
    if row.source == "twilio":
        processed = dict(parts["body"])
    else:
        processed = {k: v for k, v in (("body", parts["body"]), ("header", parts["header"])) if v}
        if parts["button"]:
            last = max(int(k) for k in parts["button"])
            processed["buttons"] = [
                {"type": row.buttons[i]["type"], "parameter": parts["button"][str(i)]}
                if str(i) in parts["button"]
                else None
                for i in range(last + 1)
            ]
    params = {
        "name": row.name,
        "category": row.category.upper(),
        "language": row.language,
        "processed_params": processed,
    }
    return Filled(_put(row.header, parts["header"]), body, row.footer, params)
