"""Recruitment settings (ADR 0040, 17a): the defaults to confirm, stages, lists, numbers
and the careers page with its versioned privacy notice."""

import pytest

from app.core.errors import PermissionDenied, ValidationFailed
from app.modules.recruitment import common, setup
from tests.recruitment.conftest import Rec

pytestmark = pytest.mark.db


def test_the_defaults(rec: Rec) -> None:
    s = setup.get(rec.db, rec.actor("Chi"))
    assert [st["label"] for st in s.stages] == ["Screening", "Interview"]
    assert common.stage_list(s)[0] == ("applied", "Applied")
    assert common.stage_list(s)[-2:] == [("offer", "Offer"), ("hired", "Hired")]
    assert s.employment_types == ["Full-time", "Part-time", "Contract", "Internship"]
    assert (s.rejection_delay_days, s.offer_expiry_days, s.keep_months, s.keep_pool_months) == (
        2,
        7,
        6,
        12,
    )
    assert (s.rate_limit_per_hour, s.cv_max_mb, s.privacy_version) == (5, 10, 1)
    assert "talent pool" in s.privacy_notice
    with pytest.raises(PermissionDenied):  # an HR Officer doesn't change them
        setup.get(rec.db, rec.actor("Dayo"))


def test_stages_keep_their_keys_when_renamed(rec: Rec) -> None:
    c = rec.actor("Chi")
    setup.save_stages(
        rec.db, c, [("screening", "Phone screen"), ("", "Assessment"), ("interview", "Interview")]
    )
    s = common.settings(rec.db)
    assert s.stages == [
        {"key": "screening", "label": "Phone screen"},
        {"key": "assessment", "label": "Assessment"},
        {"key": "interview", "label": "Interview"},
    ]
    for bad in ([("", "Offer")], [("", "Test"), ("", "test")]):
        with pytest.raises(ValidationFailed):
            setup.save_stages(rec.db, c, bad)
    setup.save_stages(rec.db, c, [])  # no stages between Applied and Offer is allowed
    assert common.stage_list(common.settings(rec.db)) == [
        ("applied", "Applied"),
        ("offer", "Offer"),
        ("hired", "Hired"),
    ]


def test_lists_and_numbers(rec: Rec) -> None:
    c = rec.actor("Chi")
    setup.save_list(rec.db, c, "employment_types", ["Full-time", " Full-time ", "NYSC"])
    assert common.settings(rec.db).employment_types == ["Full-time", "NYSC"]
    with pytest.raises(ValidationFailed):
        setup.save_list(rec.db, c, "rejection_reasons", ["", "  "])
    setup.save_rejection_delay(rec.db, c, "3")
    setup.save_offers(rec.db, c, "14", "3")
    with pytest.raises(ValidationFailed):
        setup.save_offers(rec.db, c, "0", "3")
    with pytest.raises(ValidationFailed):
        setup.save_offers(rec.db, c, "14", "25")
    assert common.settings(rec.db).probation_months == 3
    with pytest.raises(ValidationFailed):  # the talent pool keeps them at least as long
        setup.save_keeping(rec.db, c, "12", "6")
    setup.save_keeping(rec.db, c, "3", "24")
    s = common.settings(rec.db)
    assert (s.rejection_delay_days, s.offer_expiry_days, s.keep_months, s.keep_pool_months) == (
        3,
        14,
        3,
        24,
    )


def test_a_changed_privacy_notice_is_a_new_version(rec: Rec) -> None:
    c = rec.actor("Chi")
    s = common.settings(rec.db)
    setup.save_careers(
        rec.db, c, intro="Join us.", privacy_notice=s.privacy_notice, rate_limit="5", cv_max_mb="10"
    )
    assert common.settings(rec.db).privacy_version == 1  # unchanged text, same version
    setup.save_careers(
        rec.db, c, intro="Join us.", privacy_notice="New wording.", rate_limit="8", cv_max_mb="5"
    )
    s = common.settings(rec.db)
    assert (s.privacy_version, s.rate_limit_per_hour, s.cv_max_mb, s.careers_intro) == (
        2,
        8,
        5,
        "Join us.",
    )
    with pytest.raises(ValidationFailed):
        setup.save_careers(rec.db, c, intro="", privacy_notice="", rate_limit="500", cv_max_mb="10")
