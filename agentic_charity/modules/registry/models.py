from datetime import datetime

from sqlalchemy import JSON, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from ...core.db import Base, UTCDateTime, now


class LedgerEntry(Base):
    """One public, signed, hash-linked statement. Never holds personal data."""

    __tablename__ = "ledger_entries"
    seq: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    type: Mapped[str] = mapped_column(String(40))
    project_id: Mapped[str] = mapped_column(String(64), index=True)
    payload: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[str] = mapped_column(String(40))
    prev_hash: Mapped[str] = mapped_column(String(64), unique=True)
    hash: Mapped[str] = mapped_column(String(64), unique=True)
    signature: Mapped[str] = mapped_column(String(128))

    # Blockchain anchor. raw_tx is saved before broadcast so a retry resends the same transaction.
    raw_tx: Mapped[str | None] = mapped_column(Text)
    tx_hash: Mapped[str | None] = mapped_column(String(66))
    attestation_uid: Mapped[str | None] = mapped_column(String(66))


class Peer(Base):
    __tablename__ = "peers"
    url: Mapped[str] = mapped_column(String(300), primary_key=True)
    public_key: Mapped[str] = mapped_column(String(64))  # pinned on first sync
    org_name: Mapped[str] = mapped_column(String(200))
    head_seq: Mapped[int] = mapped_column()
    head_hash: Mapped[str] = mapped_column(String(64))
    synced_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


class ExternalRecord(Base):
    """A project known from outside this instance: a peer registry or IATI data."""

    __tablename__ = "external_records"
    __table_args__ = (UniqueConstraint("source", "external_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    source: Mapped[str] = mapped_column(String(300))
    external_id: Mapped[str] = mapped_column(String(300))
    title: Mapped[str] = mapped_column(Text)
    summary: Mapped[str] = mapped_column(Text, default="")
    sector: Mapped[str] = mapped_column(String(30), default="other")
    country: Mapped[str] = mapped_column(String(2), index=True)
    region: Mapped[str] = mapped_column(Text, default="")
    amount: Mapped[int | None] = mapped_column()
    currency: Mapped[str] = mapped_column(String(3), default="")
    applicant_name: Mapped[str] = mapped_column(Text, default="")
    registration_number: Mapped[str] = mapped_column(String(80), default="")
    commitments: Mapped[list] = mapped_column(JSON, default=list)
    withdrawn: Mapped[bool] = mapped_column(default=False)
    url: Mapped[str] = mapped_column(Text, default="")
