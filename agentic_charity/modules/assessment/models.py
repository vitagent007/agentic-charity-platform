from datetime import datetime

from sqlalchemy import JSON, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from ...core.db import Base, UTCDateTime, now


class Assessment(Base):
    __tablename__ = "assessments"
    application_id: Mapped[int] = mapped_column(ForeignKey("applications.id"), primary_key=True)
    at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    findings: Mapped[list] = mapped_column(JSON, default=list)


class Resolution(Base):
    """A reviewer's judgement on one finding. The key includes the evidence, so new evidence reopens it."""

    __tablename__ = "resolutions"
    __table_args__ = (UniqueConstraint("application_id", "finding_key"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    application_id: Mapped[int] = mapped_column(ForeignKey("applications.id"), index=True)
    finding_key: Mapped[str] = mapped_column(String(100))
    note: Mapped[str] = mapped_column(Text)
    by: Mapped[str] = mapped_column(String(100))
    at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


class WatchlistEntry(Base):
    __tablename__ = "watchlist_entries"
    id: Mapped[int] = mapped_column(primary_key=True)
    list_name: Mapped[str] = mapped_column(String(100), index=True)
    entry_id: Mapped[str] = mapped_column(String(200))
    name: Mapped[str] = mapped_column(Text)
    normalised: Mapped[str] = mapped_column(Text)


class WatchlistToken(Base):
    __tablename__ = "watchlist_tokens"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    token: Mapped[str] = mapped_column(String(60), index=True)
    watchlist_id: Mapped[int] = mapped_column(ForeignKey("watchlist_entries.id", ondelete="CASCADE"), index=True)
