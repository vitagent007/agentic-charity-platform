"""Explainable project similarity. No model, no network, same answer every time."""
import math
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field

POSSIBLE, LIKELY = 0.60, 0.78


@dataclass
class Project:
    key: str
    title: str
    summary: str
    sector: str
    country: str
    region: str = ""
    amount: int | None = None
    currency: str = ""
    applicant_name: str = ""
    registration_number: str = ""
    source: str = ""
    url: str = ""
    commitments: list = field(default_factory=list)


def normalise(text: str) -> str:
    text = "".join(c for c in unicodedata.normalize("NFKD", text.casefold()) if not unicodedata.combining(c))
    return " ".join(re.findall(r"\w+", text))


def _grams(text: str) -> Counter:
    counts = Counter()
    for word in normalise(text).split():
        # Word stems: tolerant to inflection without a dictionary for each language.
        if len(word) > 3 or word.isdigit():
            counts[word[:6]] += 1
    return counts


def text_similarity(a: str, b: str) -> float:
    left, right = _grams(a), _grams(b)
    if not left or not right:
        return 0.0
    dot = sum(left[k] * right[k] for k in left.keys() & right.keys())
    return dot / math.sqrt(sum(v * v for v in left.values()) * sum(v * v for v in right.values()))


def _registration(value: str) -> str:
    return re.sub(r"\W", "", value).casefold()


def compare(a: Project, b: Project) -> dict | None:
    """Returns the score with its parts, or None when the projects cannot be the same."""
    if a.country != b.country:
        return None
    parts = {
        "title": text_similarity(a.title, b.title),
        "description": text_similarity(a.summary, b.summary),
        "sector": 1.0 if a.sector == b.sector else 0.0,
    }
    weights = {"title": 0.3, "description": 0.35, "sector": 0.1}
    # Missing data is left out of the average instead of counting against a match.
    if a.region and b.region:
        parts["region"], weights["region"] = text_similarity(a.region, b.region), 0.1
    if a.amount and b.amount and a.currency == b.currency:
        parts["amount"] = min(a.amount, b.amount) / max(a.amount, b.amount)
        weights["amount"] = 0.05
    same_number = bool(a.registration_number) and _registration(a.registration_number) == _registration(b.registration_number)
    if a.applicant_name and b.applicant_name:
        parts["applicant"] = 1.0 if same_number else text_similarity(a.applicant_name, b.applicant_name)
        weights["applicant"] = 0.1
    score = sum(parts[k] * weights[k] for k in parts) / sum(weights[k] for k in parts)
    return {"score": round(score, 2), "parts": {k: round(v, 2) for k, v in parts.items()},
            "level": "likely" if score >= LIKELY else "possible" if score >= POSSIBLE else "none"}
