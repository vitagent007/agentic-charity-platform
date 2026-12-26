"""Interface wording for the codes that modules store."""

from .core.taxonomy import country_name

FINDINGS = {
    "no_registration": "No registration number was given",
    "no_founded_year": "The founding year is unknown",
    "new_organization": "The organization is new, founded in {year}",
    "individual": "The applicant is a private person",
    "no_references": "No references or past projects were given",
    "no_website": "No website was given",
    "no_annual_budget": "The annual budget is unknown",
    "exceeds_capacity": "The request is {share}% of the organization's annual budget",
    "large_for_capacity": "The request is {share}% of the organization's annual budget",
    "no_budget": "There is no budget breakdown",
    "budget_mismatch": "Budget lines add up to {total}, but {amount} is requested",
    "high_admin_costs": "Administration takes {share}% of the budget",
    "already_started": "The start date has already passed",
    "legal_check": "{country} needs a legal check in your jurisdiction",
    "not_screened": "No watchlist is loaded, so names were not screened",
    "watchlist_match": "“{name}” is {score}% similar to “{match}” in {list}",
    "duplicate": "{score}% similar to “{title}” ({source})",
    "duplicate_funded": "{score}% similar to “{title}” ({source}), already funded: {funded}",
}

# Sent to the applicant when a check cannot be completed from the application.
QUESTIONS = {
    "no_registration": "What is your organization's registration number, and in which register can we check it?",
    "no_founded_year": "In which year was your organization founded?",
    "no_references": "Who can confirm your past work? Please name two partners or donors and a completed project.",
    "no_annual_budget": "What was your organization's budget last year?",
    "exceeds_capacity": "This request is larger than your annual budget. How will you manage a project of this size?",
    "no_budget": "Please break the requested amount down into main cost lines.",
    "budget_mismatch": "Your budget lines do not add up to the requested amount. What is the correct budget?",
    "high_admin_costs": "Administration costs are above 25%. What do they cover?",
    "already_started": "The start date has passed. Has the project started, and who has funded it so far?",
}

LABELS = {
    "food": "Food",
    "health": "Health",
    "shelter": "Shelter and essential items",
    "wash": "Water and sanitation",
    "education": "Education",
    "protection": "Protection",
    "reconstruction": "Reconstruction",
    "livelihoods": "Livelihoods",
    "logistics": "Logistics",
    "other": "Other",
    "fund": "Fund",
    "waitlist": "Waitlist",
    "clarify": "Clarify",
    "decline": "Decline",
    "geography": "Geography",
    "urgency": "Urgency",
    "reliability": "Reliability",
    "sector": "Sector",
    "goods": "Goods and materials",
    "services": "Works and services",
    "admin": "Administration",
    "project.registered": "Project registered",
    "funding.committed": "Funding committed",
    "project.withdrawn": "Project withdrawn",
    "reason.sector": "sector outside the mandate",
    "reason.country": "country outside the mandate",
    "reason.below_min": "below the smallest grant",
    "reason.above_max": "above the largest grant",
    "reason.individual": "organizations only",
    "reason.blockers": "open critical findings",
    "reason.risk": "risk above the limit",
}


def t(text: str) -> str:
    """Templates pass every label through here, so a translation has one place to hook in."""
    return LABELS.get(text, text)


def finding_text(finding: dict) -> str:
    params = dict(finding["params"])
    if "country" in params:
        params["country"] = country_name(params["country"])
    return FINDINGS[finding["code"]].format(**params)


def question_text(clarification) -> str:
    return QUESTIONS[clarification.code] if clarification.code else clarification.question
