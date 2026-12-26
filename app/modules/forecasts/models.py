"""The forecasts' figures (ADR 0043, 20b). Nothing a forecast works out is stored."""

from decimal import Decimal

from sqlalchemy import CheckConstraint, Numeric, SmallInteger
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class ForecastSettings(Base):
    """One row (id 1), changed in Checks → Settings. Every number is to confirm."""

    __tablename__ = "forecast_settings"
    __table_args__ = (
        CheckConstraint("id = 1", name="one_row"),
        CheckConstraint(
            "use_days BETWEEN 14 AND 365 AND lead_days BETWEEN 1 AND 365 "
            "AND spare_days BETWEEN 0 AND 365 AND cover_days BETWEEN 1 AND 365",
            name="stock",
        ),
        CheckConstraint(
            "till_weeks BETWEEN 1 AND 52 AND skip_days BETWEEN 1 AND 365 "
            "AND remit_day BETWEEN 1 AND 28 AND (floor IS NULL OR floor >= 0)",
            name="cash",
        ),
        CheckConstraint(
            "later_by BETWEEN 1 AND 365 AND limit_times > 0 AND halve_after BETWEEN 1 AND 365",
            name="customers",
        ),
        CheckConstraint(
            "over_by BETWEEN 1 AND 500 AND finish_by BETWEEN 1 AND 365", name="projects"
        ),
    )

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    # Stock
    use_days: Mapped[int] = mapped_column(SmallInteger, server_default="90")
    lead_days: Mapped[int] = mapped_column(SmallInteger, server_default="14")
    spare_days: Mapped[int] = mapped_column(SmallInteger, server_default="7")
    cover_days: Mapped[int] = mapped_column(SmallInteger, server_default="30")
    # Cash
    floor: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))  # none: warn below zero
    till_weeks: Mapped[int] = mapped_column(SmallInteger, server_default="8")
    skip_days: Mapped[int] = mapped_column(SmallInteger, server_default="90")
    remit_day: Mapped[int] = mapped_column(SmallInteger, server_default="10")
    # Customers
    later_by: Mapped[int] = mapped_column(SmallInteger, server_default="7")
    limit_times: Mapped[Decimal] = mapped_column(Numeric(5, 2), server_default="1.5")
    halve_after: Mapped[int] = mapped_column(SmallInteger, server_default="14")
    # Projects
    over_by: Mapped[int] = mapped_column(SmallInteger, server_default="10")  # percent
    finish_by: Mapped[int] = mapped_column(SmallInteger, server_default="7")
