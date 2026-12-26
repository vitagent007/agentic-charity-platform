"""The application as a conversation.

Two engines fill the same draft. "guided" asks one fixed question at a time and needs no AI service. "claude"
lets the applicant write freely and has a language model pull out the answers. Either way every value passes the
same validation as the form, and only the applicant can give consent and send the application.
"""
import logging
import re
import secrets
import threading
from dataclasses import dataclass
from datetime import date, timedelta

from pydantic import ValidationError
from sqlalchemy import delete, select

from ...core.db import now
from ...core.taxonomy import COUNTRIES, SECTORS, country_name
from ...wording import t
from . import service
from .models import Draft

log = logging.getLogger(__name__)
MAX_TEXT = 4000
MAX_MESSAGES = 160  # both sides together
KEEP_DRAFTS = timedelta(days=30)


@dataclass(frozen=True)
class Field:
    name: str
    label: str
    question: str
    kind: str = "text"  # text, long, number, date, choice, country
    optional: bool = False
    organizations_only: bool = False
    choices: tuple[tuple[str, str], ...] = ()


FIELDS = [
    Field("title", "Project title", "In one short sentence, what do you need funding for? "
          "For example: Repair the water pump in our village."),
    Field("summary", "Description", "Please describe it: what will you do, for whom and where? Two or three sentences are "
          "enough. This text will be public, so leave out names, addresses and anything that could put people at risk.", "long"),
    Field("sector", "Sector", "Which area fits best?", "choice", choices=tuple((s, t(s)) for s in SECTORS)),
    Field("country", "Country", "In which country is the project?", "country"),
    Field("region", "Region", "In which region or province? Please do not give an exact address.", optional=True),
    Field("beneficiaries", "People reached", "How many people will this help?", "number"),
    Field("urgency", "Needed", "When is the help needed?", "choice",
          choices=(("3", "Within a month"), ("2", "Within three months"), ("1", "Later"))),
    Field("start_date", "Start date", "When will the project start? For example: 2027-03-31.", "date"),
    Field("end_date", "End date", "And when will it end? For example: 2027-09-30.", "date"),
    Field("amount", "Amount requested", "How much do you ask for in total, in {currency}?", "number"),
    Field("budget_goods", "Goods and materials", "Now the budget, in {currency}. How much of the total is for goods and "
          "materials? Write 0 if nothing.", "number", optional=True),
    Field("budget_services", "Works and services", "How much is for works and services?", "number", optional=True),
    Field("budget_logistics", "Logistics", "How much is for transport and logistics?", "number", optional=True),
    Field("budget_admin", "Administration", "How much is for administration?", "number", optional=True),
    Field("applicant_type", "Who is applying", "Are you applying for an organization or as a private person?", "choice",
          choices=(("organization", "Organization"), ("individual", "Private person"))),
    Field("applicant_name", "Applicant", "What is the full name of the organization, or your own if you apply as a "
          "private person?"),
    Field("registration_number", "Registration number", "What is the organization's registration number, and in which "
          "register can we check it?", optional=True, organizations_only=True),
    Field("founded_year", "Founded in", "In which year was the organization founded?", "number", True, True),
    Field("annual_budget", "Annual budget", "What was the organization's budget last year, in {currency}?", "number", True, True),
    Field("website", "Website", "Is there a website or a public page?", optional=True),
    Field("references", "References and past projects", "Who can confirm your past work? Please name partners or donors "
          "and a completed project.", "long", optional=True),
    Field("contact_name", "Contact name", "Who should we contact? Contacts are never published."),
    Field("contact_email", "Email", "What is the contact's email address?"),
]
BY_NAME = {f.name: f for f in FIELDS}
BUDGET = [f.name for f in FIELDS if f.name.startswith("budget_")]
ERRORS = {
    "title": "Please use between 5 and 200 characters.",
    "summary": "Please write a little more, at least 50 characters.",
    "country": "I do not know that country. Please write its full English name.",
    "end_date": "Please give a valid date that is not before the start date.",
    "contact_email": "That does not look like an email address.",
    "founded_year": "Please write the year with four digits.",
}
KIND_ERRORS = {
    "number": "Please write one whole number, for example 25000.",
    "date": "Please write the date as year-month-day, for example 2027-03-31.",
    "choice": "Please choose one of the options.",
}
GREETING = "Hello! I will help you apply for funding. It takes about 15 minutes, and you can stop and return at any time."
AGENT_START = (" Tell me in your own words what you need, for whom and where. You can write in any language, and I will "
               "ask about the rest.")
DONE = "That is everything I need. Please check your application, then give your consent and send it."
UNAVAILABLE = "I could not read your message just now, so let us go one question at a time."


# --- values -----------------------------------------------------------------------------------------------------

def _number(raw: str) -> int:
    compact = re.sub(r"[\s\u00a0\u202f,']", "", raw)
    match = re.fullmatch(r"(?:[A-Za-z]{3}|[$€£])?(\d{1,12})(?:[A-Za-z]{3}|[$€£]|people|persons)?", compact)
    # Anything ambiguous ("2 million", "25.000") goes back to the person instead of being guessed.
    if not match or re.search(r",\d{1,2}(?!\d)", raw):
        raise ValueError
    return int(match[1])


def _parse(field: Field, raw: str):
    if field.kind == "number":
        return _number(raw)
    if field.kind == "date":
        return date.fromisoformat(raw).isoformat()
    if field.kind == "choice":
        for code, label in field.choices:
            if raw.casefold() in (code, label.casefold()):
                return code
        raise ValueError
    if field.kind == "country":
        for code in COUNTRIES:
            if raw.casefold() in (code.casefold(), country_name(code).casefold()):
                return code
        raise ValueError
    return raw


def as_application(values: dict, **consent) -> dict:
    data = {k: v for k, v in values.items() if k not in BUDGET}
    data["budget"] = {k.removeprefix("budget_"): values.get(k, 0) for k in BUDGET}
    return {**data, **consent}


def put(values: dict, name: str, raw: str) -> str | None:
    """Stores one answer in values, or returns what is wrong with it."""
    field = BY_NAME.get(name)
    if field is None:
        return "There is no such field."
    error = ERRORS.get(name) or KIND_ERRORS.get(field.kind) or "Please check this answer; it may be too long or too short."
    try:
        value = _parse(field, raw.strip())
    except ValueError:
        return error
    changed = {**values, name: value}
    loc = ("budget", name.removeprefix("budget_")) if name in BUDGET else (name,)
    try:
        service.ApplicationIn(**as_application(changed, publish_consent=True))
    except ValidationError as exc:
        if any(e["loc"] == loc for e in exc.errors()):
            return error
    if name in ("start_date", "end_date"):
        start, end = changed.get("start_date"), changed.get("end_date")
        if start and end and end < start:
            if name == "end_date":
                return error
            changed.pop("end_date")  # a new start date makes the old end date wrong, so ask for it again
    if changed.get("applicant_type") == "individual":
        changed = {k: v for k, v in changed.items() if not BY_NAME[k].organizations_only}
    values.clear()
    values.update(changed)
    return None


def pending(values: dict, skipped: list[str]) -> list[Field]:
    """What is still to be asked, in order."""
    result = []
    for field in FIELDS:
        if field.name in values or field.name in skipped:
            continue
        if field.organizations_only and values.get("applicant_type") == "individual":
            continue
        if field.name in BUDGET and values.get("amount") and budget_total(values) >= values["amount"]:
            continue
        result.append(field)
    return result


def budget_total(values: dict) -> int:
    return sum(values.get(k, 0) for k in BUDGET)


def is_ready(values: dict) -> bool:
    try:
        service.ApplicationIn(**as_application(values, publish_consent=True))
    except ValidationError:
        return False
    return True


def question(field: Field, settings) -> str:
    return field.question.format(currency=settings.currency)


def shown(field: Field, value) -> str:
    if field.kind == "choice":
        return dict(field.choices)[value]
    if field.kind == "country":
        return country_name(value)
    if field.kind == "number" and field.name != "founded_year":
        return f"{value:,}".replace(",", "\u00a0")
    return str(value)


# --- conversation -----------------------------------------------------------------------------------------------

def opening(settings) -> str:
    return GREETING + (AGENT_START if settings.agent == "claude" else "\n\n" + question(FIELDS[0], settings))


def start(db, settings) -> tuple[Draft, str]:
    db.execute(delete(Draft).where(Draft.updated_at < now() - KEEP_DRAFTS, Draft.application_id.is_(None)))
    token = secrets.token_urlsafe(32)
    draft = Draft(token_hash=service.hash_token(token), answers={}, skipped=[],
                  asking="" if settings.agent == "claude" else FIELDS[0].name,
                  messages=[{"role": "assistant", "text": opening(settings)}])
    db.add(draft)
    db.commit()
    return draft, token


def by_token(db, token: str) -> Draft | None:
    return db.scalar(select(Draft).where(Draft.token_hash == service.hash_token(token)))


class DailyLimit:
    """Caps paid model replies per day and process, because the chat is open to the public."""

    def __init__(self):
        self.day, self.used, self.lock = None, 0, threading.Lock()

    def take(self, limit: int) -> bool:
        with self.lock:
            if self.day != date.today():
                self.day, self.used = date.today(), 0
            self.used += 1
            return self.used <= limit


_replies = DailyLimit()


def reply(ctx, db, draft: Draft, text: str, skip: bool = False) -> None:
    """Handles one message from the applicant and stores the answer. The caller commits."""
    settings = ctx.settings
    values, skipped, asking = dict(draft.answers), list(draft.skipped), draft.asking
    text = "Skip" if skip else text.strip()[:MAX_TEXT]
    messages = [*draft.messages, {"role": "user", "text": text}]
    answer = None
    if settings.agent == "claude" and _replies.take(settings.agent_daily_limit):
        from . import agent

        db.commit()  # do not hold a database connection while the model writes
        try:
            answer = agent.respond(settings, messages, values, skipped)
            asking = ""
        except agent.AgentError as exc:
            log.warning("The intake agent is unavailable: %s", exc)
    if answer is None:
        answer, asking = _guided(settings, values, skipped, asking, text, skip)
    draft.messages = [*messages, {"role": "assistant", "text": answer}]
    draft.answers, draft.skipped, draft.asking, draft.updated_at = values, skipped, asking, now()


def _guided(settings, values, skipped, asking, text, skip) -> tuple[str, str]:
    lead = ""
    if not asking:
        lead = UNAVAILABLE + "\n\n" if settings.agent == "claude" else ""
    elif (skip or text.casefold() == "skip") and BY_NAME[asking].optional:
        values.pop(asking, None)
        if asking not in skipped:
            skipped.append(asking)
    elif error := put(values, asking, text):
        return f"{error}\n\n{question(BY_NAME[asking], settings)}", asking
    elif asking in skipped:
        skipped.remove(asking)
    todo = pending(values, skipped)
    if not todo:
        return lead + DONE, ""
    return lead + question(todo[0], settings), todo[0].name


def change(draft: Draft, name: str, settings) -> None:
    draft.asking = name
    draft.messages = [*draft.messages, {"role": "assistant", "text": question(BY_NAME[name], settings)}]
    draft.updated_at = now()
