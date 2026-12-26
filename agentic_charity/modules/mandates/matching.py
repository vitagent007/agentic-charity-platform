"""Mandate matching and budget allocation. Deterministic, and every number is shown to the reviewer."""
from .models import Mandate


def match(mandate: Mandate, application, risk: dict) -> dict:
    """Hard limits decide eligibility, weighted priorities decide the order."""
    reasons = []
    if application.sector not in mandate.sectors:
        reasons.append("sector")
    if mandate.countries and application.country not in mandate.countries:
        reasons.append("country")
    if application.amount < mandate.min_amount:
        reasons.append("below_min")
    if application.amount > mandate.max_amount and not mandate.allow_partial:
        reasons.append("above_max")
    if mandate.organizations_only and application.applicant_type != "organization":
        reasons.append("individual")
    outside = bool(reasons)  # no clarification can fix these
    if risk["blockers"]:
        reasons.append("blockers")
    if risk["score"] > mandate.max_risk:
        reasons.append("risk")

    components = {
        "sector": mandate.sectors.get(application.sector, 0) / 3,
        "geography": mandate.countries.get(application.country, 0) / 3 if mandate.countries else 1.0,
        "urgency": application.urgency / 3,
        "reliability": 1 - risk["score"] / 100,
    }
    total = sum(mandate.weights.values())
    points = {k: round(100 * components[k] * mandate.weights[k] / total, 1) for k in components}
    return {"mandate": mandate, "application": application, "eligible": not reasons, "outside": outside,
            "reasons": reasons, "points": points, "score": round(sum(points.values()), 1)}


def allocate(mandate: Mandate, matches: list[dict], remaining: int) -> list[dict]:
    """Goes down the ranking and proposes an amount while the budget lasts."""
    ranked = sorted((m for m in matches if m["eligible"]),
                    key=lambda m: (-m["score"], m["application"].created_at, m["application"].id))
    for m in ranked:
        wanted = min(m["application"].amount, mandate.max_amount)
        if wanted <= remaining:
            m["proposed"] = wanted
        elif mandate.allow_partial and remaining >= max(mandate.min_amount, 1):
            m["proposed"] = remaining
        else:
            m["proposed"] = 0
        remaining -= m["proposed"]
    return ranked
