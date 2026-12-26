import hashlib
import secrets
from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator
from sqlalchemy import select

from ...core.db import audit, now
from ...core.taxonomy import COUNTRIES, SECTORS
from .models import Application, Clarification

MAX_AMOUNT = 1_000_000_000


def text(minimum: int, maximum: int):
    return Annotated[str, StringConstraints(strip_whitespace=True, min_length=minimum, max_length=maximum)]


class Budget(BaseModel):
    model_config = ConfigDict(extra="forbid")
    goods: int = Field(0, ge=0, le=MAX_AMOUNT)
    services: int = Field(0, ge=0, le=MAX_AMOUNT)
    logistics: int = Field(0, ge=0, le=MAX_AMOUNT)
    admin: int = Field(0, ge=0, le=MAX_AMOUNT)


class ApplicationIn(BaseModel):
    """The single validation contract for the web form and the API."""

    model_config = ConfigDict(extra="forbid")
    title: text(5, 200)
    summary: text(50, 5000)
    sector: str
    country: str
    region: text(0, 120) = ""
    beneficiaries: int = Field(ge=1, le=100_000_000)
    urgency: int = Field(ge=1, le=3)
    start_date: date
    end_date: date
    amount: int = Field(ge=1, le=MAX_AMOUNT)
    budget: Budget
    applicant_type: Literal["organization", "individual"]
    applicant_name: text(2, 200)
    registration_number: text(0, 80) = ""
    founded_year: int | None = Field(None, ge=1700, le=2200)
    annual_budget: int | None = Field(None, ge=0, le=MAX_AMOUNT)
    website: text(0, 300) = ""
    references: text(0, 3000) = ""
    contact_name: text(2, 200)
    contact_email: Annotated[str, StringConstraints(
        strip_whitespace=True, max_length=200, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")]
    name_public: bool = False
    publish_consent: Literal[True]

    @field_validator("sector")
    @classmethod
    def _sector(cls, value):
        if value not in SECTORS:
            raise ValueError("unknown sector")
        return value

    @field_validator("country")
    @classmethod
    def _country(cls, value):
        if value.upper() not in COUNTRIES:
            raise ValueError("unknown country code")
        return value.upper()

    @field_validator("website")
    @classmethod
    def _website(cls, value):
        if value and not value.startswith(("http://", "https://")):
            value = "https://" + value
        return value

    @model_validator(mode="after")
    def _dates(self):
        if self.end_date < self.start_date:
            raise ValueError("end date is before start date")
        return self


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def submit(ctx, db, data: ApplicationIn, token: str | None = None) -> tuple[Application, str]:
    """The chat passes its own token, so one private link works before and after sending."""
    token = token or secrets.token_urlsafe(32)
    values = data.model_dump(exclude={"publish_consent", "budget"})
    application = Application(
        **values,
        budget=data.budget.model_dump(),
        reference="A-" + secrets.token_hex(4).upper(),
        project_id=secrets.token_hex(32),
        token_hash=hash_token(token),
    )
    db.add(application)
    db.flush()
    audit(db, "applicant", "application.submitted", application.reference)
    ctx.emit("application.submitted", db, application=application)
    return application, token


def by_token(db, token: str) -> Application | None:
    return db.scalar(select(Application).where(Application.token_hash == hash_token(token)))


def ask(db, application: Application, actor: str, code: str = "", question: str = "") -> None:
    if code and any(c.code == code for c in application.clarifications):
        return
    application.clarifications.append(Clarification(code=code, question=question, asked_by=actor))
    db.flush()


def answer(ctx, db, application: Application, clarification_id: int, answer_text: str) -> bool:
    for item in application.clarifications:
        if item.id == clarification_id and item.answered_at is None:
            item.answer, item.answered_at = answer_text, now()
            audit(db, "applicant", "clarification.answered", application.reference, question=item.id)
            return True
    return False


def withdraw(ctx, db, application: Application) -> None:
    if application.withdrawn_at is None:
        application.withdrawn_at = now()
        audit(db, "applicant", "application.withdrawn", application.reference)
        ctx.emit("application.withdrawn", db, application=application)
