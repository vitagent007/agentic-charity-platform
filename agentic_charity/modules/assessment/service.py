"""Rule-based risk assessment. Each check is a plain function, so a new one is one function in CHECKS.

Points are a starting heuristic, not a validated model. Calibrate them in shadow mode.
"""
import hashlib
from datetime import date

from sqlalchemy import select

from ...core.db import audit, now
from ..intake import service as intake
from ..intake.models import Application
from . import watchlist
from .models import Assessment, Resolution

POINTS = {"critical": 60, "high": 30, "medium": 12, "low": 4}


def finding(code: str, severity: str, evidence: str = "", ask: bool = False, **params) -> dict:
    key = code + (":" + hashlib.sha256(evidence.encode()).hexdigest()[:12] if evidence else "")
    return {"code": code, "severity": severity, "key": key, "ask": ask, "params": params}


def check_identity(ctx, db, a):
    if a.applicant_type == "organization":
        if not a.registration_number:
            yield finding("no_registration", "high", ask=True)
        if a.founded_year is None:
            yield finding("no_founded_year", "low", ask=True)
        elif date.today().year - a.founded_year < 2:
            yield finding("new_organization", "medium", year=a.founded_year)
    else:
        yield finding("individual", "medium")
    if not a.references:
        yield finding("no_references", "medium", ask=True)
    if not a.website:
        yield finding("no_website", "low")


def check_capacity(ctx, db, a):
    if a.applicant_type != "organization":
        return
    if not a.annual_budget:
        yield finding("no_annual_budget", "low", ask=True)
    elif a.amount > a.annual_budget:
        yield finding("exceeds_capacity", "high", ask=True, share=round(100 * a.amount / a.annual_budget))
    elif a.amount > a.annual_budget * 0.5:
        yield finding("large_for_capacity", "medium", share=round(100 * a.amount / a.annual_budget))


def check_budget(ctx, db, a):
    total = sum(a.budget.values())
    if total == 0:
        yield finding("no_budget", "high", ask=True)
        return
    if abs(total - a.amount) > max(1, a.amount * 0.01):
        yield finding("budget_mismatch", "high", ask=True, total=total, amount=a.amount)
    share = round(100 * a.budget["admin"] / total)
    if share > 25:
        yield finding("high_admin_costs", "medium", ask=True, share=share)


def check_dates(ctx, db, a):
    if a.start_date < date.today():
        yield finding("already_started", "medium", ask=True)


def check_legal(ctx, db, a):
    if a.country in ctx.settings.legal_check_countries:
        yield finding("legal_check", "critical", country=a.country)


def check_watchlists(ctx, db, a):
    size = watchlist.size(db)
    if not size:
        yield finding("not_screened", "critical")
        return
    for name in {a.applicant_name, a.contact_name}:
        for hit in watchlist.screen(db, name):
            yield finding("watchlist_match", "critical", evidence=f"{name}|{hit['list']}|{hit['id']}",
                          name=name, match=hit["name"], list=hit["list"], score=round(hit["score"] * 100))


def check_duplicates(ctx, db, a):
    if "registry" not in ctx.enabled:
        return
    from ..registry.service import find_duplicates

    for match in find_duplicates(ctx, db, a):
        funded = ", ".join(f"{c['funder']}: {c['amount']} {c['currency']}" for c in match["commitments"])
        severity = "critical" if match["level"] == "likely" else "medium"
        yield finding("duplicate_funded" if funded else "duplicate", severity,
                      evidence=f"{match['key']}|{funded}", title=match["title"], source=match["source"],
                      score=round(match["score"] * 100), funded=funded, url=match["url"])


CHECKS = [check_identity, check_capacity, check_budget, check_dates, check_legal, check_watchlists, check_duplicates]


def assess(ctx, db, application: Application, actor: str = "system") -> Assessment:
    findings = [f for check in CHECKS for f in check(ctx, db, application)]
    assessment = db.get(Assessment, application.id) or Assessment(application_id=application.id)
    assessment.findings, assessment.at = findings, now()
    db.add(assessment)
    for item in findings:
        if item["ask"]:
            intake.ask(db, application, "system", code=item["code"])
    audit(db, actor, "assessment.completed", application.reference, findings=[f["code"] for f in findings])
    db.flush()
    return assessment


def summary(db, application: Application) -> dict:
    """Risk after the reviewers' resolutions."""
    assessment = db.get(Assessment, application.id)
    resolved = {r.finding_key: r for r in db.scalars(
        select(Resolution).where(Resolution.application_id == application.id))}
    findings = [{**f, "resolution": resolved.get(f["key"])} for f in (assessment.findings if assessment else [])]
    findings.sort(key=lambda f: (f["resolution"] is not None, -POINTS[f["severity"]]))
    still_open = [f for f in findings if f["resolution"] is None]
    score = min(100, sum(POINTS[f["severity"]] for f in still_open))
    blockers = [f for f in still_open if f["severity"] == "critical"]
    return {"at": assessment.at if assessment else None, "findings": findings, "score": score,
            "blockers": blockers, "level": "high" if score >= 50 else "medium" if score >= 20 else "low"}


def resolve(db, application: Application, key: str, note: str, actor: str) -> None:
    current = summary(db, application)["findings"]
    if not any(f["key"] == key and f["resolution"] is None for f in current):
        return
    db.add(Resolution(application_id=application.id, finding_key=key, note=note, by=actor))
    audit(db, actor, "finding.resolved", application.reference, finding=key, note=note)
    db.flush()


def on_submitted(ctx, db, application):
    assess(ctx, db, application)


def on_view(ctx, db, application, view):
    view["risk"] = summary(db, application)
