from datetime import datetime

from sqlalchemy import JSON, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from ...core.db import Base, UTCDateTime, now


class Decision(Base):
    __tablename__ = "decisions"
    __table_args__ = (UniqueConstraint("application_id", "process"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    application_id: Mapped[int] = mapped_column(ForeignKey("applications.id"))
    # platform: decided here. existing: what the organization's current process decided.
    process: Mapped[str] = mapped_column(String(20))
    outcome: Mapped[str] = mapped_column(String(20))  # fund | decline
    amount: Mapped[int] = mapped_column(default=0)
    mandate_id: Mapped[int | None] = mapped_column(ForeignKey("mandates.id"))
    reason: Mapped[str] = mapped_column(Text, default="")
    by: Mapped[str] = mapped_column(String(100))
    at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    committed: Mapped[bool] = mapped_column(default=False)
    # What the system advised at that moment, frozen so later changes cannot rewrite the comparison.
    advice: Mapped[dict] = mapped_column(JSON)
