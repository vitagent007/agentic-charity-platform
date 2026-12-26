from sqlalchemy import func, select, update

from ...core.db import audit
from ..assessment.service import summary
from ..intake.models import Application
from ..mandates.models import Mandate
from ..mandates.service import recommend, spent
from .models import Decision


class DecisionError(ValueError):
    pass


def get(db, application: Application, process: str) -> Decision | None:
    return db.scalar(select(Decision).where(Decision.application_id == application.id, Decision.process == process))


def _advice(ctx, db, application: Application) -> dict:
    other = db.scalar(select(Decision).where(Decision.application_id == application.id))
    if other:
        return other.advice
    result = recommend(ctx, db, application)
    result.pop("options")
    result["blockers"] = [f["code"] for f in summary(db, application)["blockers"]]
    return result


def decide(ctx, db, application: Application, process: str, outcome: str, amount: int, mandate_id: int | None,
           reason: str, actor: str, publish: bool = False) -> Decision:
    if outcome not in ("fund", "decline") or process not in ("platform", "existing"):
        raise DecisionError("Unknown decision")
    if application.withdrawn_at:
        raise DecisionError("The application was withdrawn")
    if get(db, application, process):
        raise DecisionError("This decision is already recorded")
    if outcome == "decline":
        amount, mandate_id, publish = 0, None, False
    elif not 0 < amount <= application.amount:
        raise DecisionError("The amount must be above zero and not exceed the request")

    advice = _advice(ctx, db, application)
    if process == "platform":
        if outcome == "fund":
            # Writing first takes the lock (on SQLite too), so two approvals cannot spend the same money.
            db.execute(update(Mandate).where(Mandate.id == mandate_id).values(name=Mandate.name))
            mandate = db.scalar(select(Mandate).where(Mandate.id == mandate_id, Mandate.active))
            if mandate is None:
                raise DecisionError("Choose an active mandate")
            if summary(db, application)["blockers"]:
                raise DecisionError("Resolve the critical findings first")
            if amount > mandate.budget - spent(ctx, db, mandate):
                raise DecisionError("The mandate has not enough budget left")
        if (outcome == "fund") != (advice["action"] == "fund") and not reason:
            raise DecisionError("Give a reason for going against the recommendation")
        publish = outcome == "fund" and ctx.settings.mode == "live"
    decision = Decision(application_id=application.id, process=process, outcome=outcome, amount=amount,
                        mandate_id=mandate_id if process == "platform" else None, reason=reason, by=actor,
                        advice=advice)
    db.add(decision)
    db.flush()
    audit(db, actor, f"decision.{process}", application.reference, outcome=outcome, amount=amount, reason=reason)
    # The applicant only learns of a decision that moves real money.
    if process == ("platform" if ctx.settings.mode == "live" else "existing"):
        application.outcome = outcome
    if publish:
        other = db.scalar(select(func.count()).select_from(Decision).where(
            Decision.application_id == application.id, Decision.committed))
        if not other:
            decision.committed = True
            ctx.emit("funding.committed", db, application=application, amount=amount, actor=actor)
    return decision


def on_spent(ctx, db, mandate, totals):
    totals["spent"] += db.scalar(select(func.coalesce(func.sum(Decision.amount), 0)).where(
        Decision.mandate_id == mandate.id, Decision.process == "platform"))


def on_decided(ctx, db, decided):
    decided.update(db.scalars(select(Decision.application_id).where(Decision.process == "platform")))


def on_view(ctx, db, application, view):
    view["decisions"] = {p: get(db, application, p) for p in ("platform", "existing")}
    view["mandates"] = list(db.scalars(select(Mandate).where(Mandate.active)))
    view["mode"] = ctx.settings.mode


def pilot_report(db) -> dict:
    """Compares the system's frozen advice with what the existing process decided."""
    rows = []
    for decision in db.scalars(select(Decision).where(Decision.process == "existing").order_by(Decision.id)):
        application = db.get(Application, decision.application_id)
        advice = decision.advice
        rows.append({"app": application, "existing": decision, "platform": get(db, application, "platform"),
                     "advice": advice, "agree": (advice["action"] == "fund") == (decision.outcome == "fund"),
                     "missed": decision.outcome == "fund" and bool(advice["blockers"])})
    total = len(rows)
    agreed = sum(r["agree"] for r in rows)
    return {"rows": rows, "total": total, "agreed": agreed,
            "rate": round(100 * agreed / total) if total else None,
            "only_existing": sum(r["existing"].outcome == "fund" and not r["agree"] for r in rows),
            "only_system": sum(r["existing"].outcome == "decline" and not r["agree"] for r in rows),
            "missed": sum(r["missed"] for r in rows)}
