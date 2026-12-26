from datetime import datetime

from sqlalchemy import JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from ...core.db import Base, UTCDateTime, now

DEFAULT_WEIGHTS = {"sector": 35, "geography": 20, "urgency": 20, "reliability": 25}


class Mandate(Base):
    """Where a donor or organization wants its money to go, in terms the system can apply."""

    __tablename__ = "mandates"
    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    created_by: Mapped[str] = mapped_column(String(100))
    active: Mapped[bool] = mapped_column(default=True)
    name: Mapped[str] = mapped_column(String(200))
    purpose: Mapped[str] = mapped_column(Text, default="")
    budget: Mapped[int] = mapped_column()
    min_amount: Mapped[int] = mapped_column(default=0)
    max_amount: Mapped[int] = mapped_column()
    allow_partial: Mapped[bool] = mapped_column(default=False)
    organizations_only: Mapped[bool] = mapped_column(default=True)
    max_risk: Mapped[int] = mapped_column(default=50)
    # code -> priority 1..3; an empty countries dict means any country
    sectors: Mapped[dict] = mapped_column(JSON)
    countries: Mapped[dict] = mapped_column(JSON, default=dict)
    weights: Mapped[dict] = mapped_column(JSON, default=lambda: dict(DEFAULT_WEIGHTS))
