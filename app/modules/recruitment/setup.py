"""Recruitment settings (ADR 0040): the hiring stages between Applied and Offer, rejection
reasons and the rejection email delay, scorecard criteria, employment types, offer
expiry, how long applications are kept, and the careers page. Every figure is editable
and marked to confirm."""

import re

from sqlalchemy.orm import Session

from app.audit.service import diff_changes, record_by
from app.core import clock
from app.core.errors import ValidationFailed
from app.identity.schemas import Actor
from app.modules.recruitment import common
from app.modules.recruitment.models import RecruitmentSettings

LISTS = {
    "rejection_reasons": ("Rejection reasons", 1, 20),
    "scorecard_criteria": ("Scorecard criteria", 1, 12),
    "employment_types": ("Employment types", 1, 12),
}
FIXED_NAMES = {label.lower() for _, label in (*common.FIXED_BEFORE, *common.FIXED_AFTER)} | {
    label.lower() for _, label in common.FIXED_CLOSED
}


def get(db: Session, actor: Actor) -> RecruitmentSettings:
    common.require(db, actor, common.SETTINGS)
    return common.settings(db)


def _clean_items(items: list[str], *, label: str, low: int, high: int, key: str) -> list[str]:
    cleaned = list(dict.fromkeys(i.strip()[:60] for i in items if i.strip()))
    if not low <= len(cleaned) <= high:
        raise ValidationFailed(field_errors={key: f"{label}: keep {low} to {high} entries."})
    return cleaned


def save_list(db: Session, actor: Actor, which: str, items: list[str]) -> None:
    common.require(db, actor, common.SETTINGS)
    if which not in LISTS:
        raise ValidationFailed(field_errors={"form": "Unknown setting."})
    label, low, high = LISTS[which]
    row = common.settings(db, lock=True)
    before = list(getattr(row, which))
    after = _clean_items(items, label=label, low=low, high=high, key=which)
    setattr(row, which, after)
    db.flush()
    record_by(
        db,
        actor,
        "recruitment.settings.update",
        entity_type="recruitment_settings",
        entity_id="1",
        changes={which: {"from": before, "to": after}},
    )


def save_stages(db: Session, actor: Actor, stages: list[tuple[str, str]]) -> None:
    """The stages between Applied and Offer, in order, as (key, label). A renamed stage
    keeps its key; a new one gets a key from its label."""
    common.require(db, actor, common.SETTINGS)
    row = common.settings(db, lock=True)
    before = list(row.stages)
    taken: set[str] = {key for key, _ in (*common.FIXED_BEFORE, *common.FIXED_AFTER)}
    taken |= {key for key, _ in common.FIXED_CLOSED}
    known = {s["key"] for s in row.stages}
    result: list[dict[str, str]] = []
    labels: set[str] = set()
    for given_key, given_label in stages:
        label = given_label.strip()[:40]
        if not label:
            continue
        if label.lower() in FIXED_NAMES or label.lower() in labels:
            raise ValidationFailed(
                field_errors={"stages": f"“{label}” is already a stage. Use another name."}
            )
        labels.add(label.lower())
        key = given_key
        if key not in known or key in taken:
            base = re.sub(r"[^a-z0-9]+", "_", label.lower()).strip("_") or "stage"
            key, n = base, 1
            while key in taken or key in known - {s["key"] for s in result}:
                n += 1
                key = f"{base}_{n}"
        taken.add(key)
        result.append({"key": key, "label": label})
    if len(result) > 8:
        raise ValidationFailed(
            field_errors={"stages": "Use at most 8 stages between Applied and Offer."}
        )
    row.stages = result
    db.flush()
    record_by(
        db,
        actor,
        "recruitment.settings.update",
        entity_type="recruitment_settings",
        entity_id="1",
        changes={"stages": {"from": before, "to": result}},
    )


def _numbers(db: Session, actor: Actor, values: dict[str, tuple[str, int, int]]) -> None:
    common.require(db, actor, common.SETTINGS)
    errors: dict[str, str] = {}
    parsed = {
        key: common.parse_count(text, key, errors, low=low, high=high)
        for key, (text, low, high) in values.items()
    }
    if errors:
        raise ValidationFailed(field_errors=errors)
    row = common.settings(db, lock=True)
    before = {key: getattr(row, key) for key in parsed}
    for key, value in parsed.items():
        setattr(row, key, value)
    db.flush()
    record_by(
        db,
        actor,
        "recruitment.settings.update",
        entity_type="recruitment_settings",
        entity_id="1",
        changes=diff_changes(before, dict(parsed)),
    )


def save_rejection_delay(db: Session, actor: Actor, days: str) -> None:
    _numbers(db, actor, {"rejection_delay_days": (days, 0, 30)})


def save_offers(db: Session, actor: Actor, days: str, probation: str) -> None:
    """The defaults a new offer starts from (17e); each offer can change them."""
    _numbers(
        db, actor, {"offer_expiry_days": (days, 1, 90), "probation_months": (probation, 0, 24)}
    )


OFFER_FIELDS = (
    "{first_name}",
    "{last_name}",
    "{job}",
    "{position}",
    "{organisation}",
    "{start_date}",
    "{salary}",
    "{probation}",
    "{expiry_date}",
    "{terms}",
    "{today}",
)


def save_offer_letter(db: Session, actor: Actor, letter: str) -> None:
    """The offer letter's wording (17e). It's filled in and fixed when an offer is
    approved, so a change here never alters a letter already sent."""
    common.require(db, actor, common.SETTINGS)
    letter = letter.replace("\r\n", "\n").strip()
    if not letter:
        raise ValidationFailed(field_errors={"offer_letter": "Write the letter."})
    if len(letter) > 10000:
        raise ValidationFailed(field_errors={"offer_letter": "Keep it under 10,000 characters."})
    row = common.settings(db, lock=True)
    row.offer_letter = letter
    db.flush()
    record_by(
        db,
        actor,
        "recruitment.settings.update",
        entity_type="recruitment_settings",
        entity_id="1",
        changes={"offer_letter": "changed"},
    )


def save_keeping(db: Session, actor: Actor, months: str, pool_months: str) -> None:
    errors: dict[str, str] = {}
    keep = common.parse_count(months, "keep_months", errors, low=1, high=120)
    pool = common.parse_count(pool_months, "keep_pool_months", errors, low=1, high=120)
    if not errors and pool < keep:
        raise ValidationFailed(
            field_errors={"keep_pool_months": "The talent pool can't keep them for less."}
        )
    _numbers(
        db,
        actor,
        {"keep_months": (months, 1, 120), "keep_pool_months": (pool_months, 1, 120)},
    )


def save_careers(
    db: Session,
    actor: Actor,
    *,
    intro: str,
    privacy_notice: str,
    rate_limit: str,
    cv_max_mb: str,
) -> None:
    """The careers page. Changing the privacy notice starts a new version: applicants
    consent to the version they saw."""
    common.require(db, actor, common.SETTINGS)
    errors: dict[str, str] = {}
    limit = common.parse_count(rate_limit, "rate_limit_per_hour", errors, low=1, high=100)
    size = common.parse_count(cv_max_mb, "cv_max_mb", errors, low=1, high=25)
    notice = privacy_notice.strip()
    if not notice:
        errors["privacy_notice"] = "Write the privacy notice applicants agree to."
    if errors:
        raise ValidationFailed(field_errors=errors)
    row = common.settings(db, lock=True)
    before = {
        "careers_intro": row.careers_intro,
        "rate_limit_per_hour": row.rate_limit_per_hour,
        "cv_max_mb": row.cv_max_mb,
        "privacy_version": row.privacy_version,
    }
    row.careers_intro = intro.strip()[:2000]
    row.rate_limit_per_hour, row.cv_max_mb = limit, size
    if notice != row.privacy_notice:
        row.privacy_notice = notice
        row.privacy_version += 1
        row.privacy_updated_at = clock.now()
    db.flush()
    record_by(
        db,
        actor,
        "recruitment.settings.update",
        entity_type="recruitment_settings",
        entity_id="1",
        changes=diff_changes(
            before,
            {
                "careers_intro": row.careers_intro,
                "rate_limit_per_hour": limit,
                "cv_max_mb": size,
                "privacy_version": row.privacy_version,
            },
        ),
    )


MERGE_FIELDS = ("{first_name}", "{job}", "{organisation}")


def save_rejection_email(db: Session, actor: Actor, *, subject: str, body: str) -> None:
    """The rejection email's wording (17c). {first_name}, {job} and {organisation} are
    filled in when it's queued; each waiting email can still be changed on its own."""
    common.require(db, actor, common.SETTINGS)
    errors: dict[str, str] = {}
    if not subject.strip():
        errors["rejection_subject"] = "Write a subject."
    if not body.strip():
        errors["rejection_body"] = "Write the message."
    if errors:
        raise ValidationFailed(field_errors=errors)
    row = common.settings(db, lock=True)
    row.rejection_subject, row.rejection_body = subject.strip()[:200], body.strip()[:5000]
    db.flush()
    record_by(
        db,
        actor,
        "recruitment.settings.update",
        entity_type="recruitment_settings",
        entity_id="1",
        changes={"rejection_email": "changed"},
    )
