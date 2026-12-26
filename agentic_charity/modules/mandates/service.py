import re

from sqlalchemy import select

from ...core.taxonomy import COUNTRIES
from ..assessment.service import summary
from ..intake.models import Application
from .matching import allocate, match
from .models import Mandate


def parse_countries(raw: str) -> dict[str, int]:
    """'SY:3, TR:2, LB' -> priorities; a code without a number gets 2."""
    result = {}
    for part in re.split(r"[,;\s]+", raw.strip()):
        if not part:
            continue
        code, _, priority = part.upper().partition(":")
        if code not in COUNTRIES or priority not in ("", "1", "2", "3"):
            raise ValueError(part)
        result[code] = int(priority or 2)
    return result


def spent(ctx, db, mandate: Mandate) -> int:
    totals = {"spent": 0}
    ctx.emit("mandate.spent", db, mandate=mandate, totals=totals)
    return totals["spent"]


def pool(ctx, db) -> list[Application]:
    """Applications still waiting for a decision."""
    applications = list(db.scalars(select(Application).where(Application.withdrawn_at.is_(None))))
    decided = set()
    ctx.emit("applications.decided", db, decided=decided)
    return [a for a in applications if a.id not in decided]


def plan(ctx, db, mandate: Mandate) -> dict:
    remaining = mandate.budget - spent(ctx, db, mandate)
    matches = [match(mandate, a, summary(db, a)) for a in pool(ctx, db)]
    ranked = allocate(mandate, matches, remaining)
    rest = sorted((m for m in matches if not m["eligible"]), key=lambda m: (m["outside"], -m["score"]))
    return {"mandate": mandate, "remaining": remaining, "ranked": ranked, "rest": rest}


def recommend(ctx, db, application: Application, cache: dict | None = None) -> dict:
    """Best option across active mandates: fund, waitlist, clarify or decline.

    A page listing many applications passes one cache, so each mandate is planned once.
    """
    cache = {} if cache is None else cache
    options, best = [], {"action": "decline", "mandate_id": None, "mandate": "", "amount": 0, "score": 0}
    order = {"fund": 3, "waitlist": 2, "clarify": 1, "decline": 0}
    for mandate in db.scalars(select(Mandate).where(Mandate.active)):
        result = cache.get(mandate.id) or cache.setdefault(mandate.id, plan(ctx, db, mandate))
        m = next((x for x in result["ranked"] + result["rest"] if x["application"].id == application.id), None)
        if m is None:
            continue
        action = ("decline" if m["outside"] else "clarify") if not m["eligible"] else \
            "fund" if m["proposed"] else "waitlist"
        options.append({**m, "action": action})
        candidate = {"action": action, "mandate_id": mandate.id, "mandate": mandate.name,
                     "amount": m.get("proposed", 0), "score": m["score"]}
        if (order[action], m["score"]) > (order[best["action"]], best["score"]):
            best = candidate
    if best["action"] == "decline":
        best.update(mandate_id=None, mandate="", score=0)
    return {**best, "options": sorted(options, key=lambda o: (-order[o["action"]], -o["score"]))}


def on_view(ctx, db, application, view):
    view["recommendation"] = recommend(ctx, db, application, view.get("plans"))
