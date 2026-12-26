from datetime import date, datetime

from sqlalchemy import JSON, Date, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ...core.db import Base, UTCDateTime, now


class Application(Base):
    __tablename__ = "applications"
    id: Mapped[int] = mapped_column(primary_key=True)
    reference: Mapped[str] = mapped_column(String(20), unique=True)
    # Public identifier used in the registry; reveals nothing about the applicant.
    project_id: Mapped[str] = mapped_column(String(64), unique=True)
    # Only a hash of the applicant's private link is stored.
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    lang: Mapped[str] = mapped_column(String(5), default="en")

    title: Mapped[str] = mapped_column(String(200))
    summary: Mapped[str] = mapped_column(Text)
    sector: Mapped[str] = mapped_column(String(30))
    country: Mapped[str] = mapped_column(String(2))
    region: Mapped[str] = mapped_column(String(120), default="")
    beneficiaries: Mapped[int] = mapped_column(Integer)
    urgency: Mapped[int] = mapped_column(Integer)
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)
    amount: Mapped[int] = mapped_column(Integer)
    budget: Mapped[dict] = mapped_column(JSON)

    applicant_type: Mapped[str] = mapped_column(String(20))
    applicant_name: Mapped[str] = mapped_column(String(200))
    registration_number: Mapped[str] = mapped_column(String(80), default="")
    founded_year: Mapped[int | None] = mapped_column(Integer)
    annual_budget: Mapped[int | None] = mapped_column(Integer)
    website: Mapped[str] = mapped_column(String(300), default="")
    references: Mapped[str] = mapped_column(Text, default="")
    contact_name: Mapped[str] = mapped_column(String(200))
    contact_email: Mapped[str] = mapped_column(String(200))
    name_public: Mapped[bool] = mapped_column(default=False)

    # Set when a decision is final for the applicant; shadow decisions never set it.
    outcome: Mapped[str | None] = mapped_column(String(20))
    withdrawn_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    clarifications: Mapped[list["Clarification"]] = relationship(order_by="Clarification.id")

    @property
    def open_questions(self) -> int:
        return sum(1 for c in self.clarifications if c.answered_at is None)


class Clarification(Base):
    __tablename__ = "clarifications"
    id: Mapped[int] = mapped_column(primary_key=True)
    application_id: Mapped[int] = mapped_column(ForeignKey("applications.id"), index=True)
    # Automatic questions carry the finding code and are rendered in the reader's language.
    code: Mapped[str] = mapped_column(String(60), default="")
    question: Mapped[str] = mapped_column(Text, default="")
    asked_by: Mapped[str] = mapped_column(String(100))
    asked_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    answer: Mapped[str] = mapped_column(Text, default="")
    answered_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class Draft(Base):
    """An application being written in the chat. It becomes an Application when the applicant sends it."""

    __tablename__ = "application_drafts"
    id: Mapped[int] = mapped_column(primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now, index=True)
    # Detects two messages sent at once, so that neither overwrites the other.
    version: Mapped[int] = mapped_column(Integer)
    answers: Mapped[dict] = mapped_column(JSON)
    skipped: Mapped[list] = mapped_column(JSON)
    asking: Mapped[str] = mapped_column(String(40), default="")
    messages: Mapped[list] = mapped_column(JSON)
    application_id: Mapped[int | None] = mapped_column(ForeignKey("applications.id"), index=True)
    __mapper_args__ = {"version_id_col": version}
