"""Name screening against lists the operator imports (sanctions, internal exclusions).

CSV columns: id, name, aliases (separated by ';'). OpenSanctions targets.simple.csv
fits as is, but screening grantees with OpenSanctions data needs their licence.
"""
import csv
from difflib import SequenceMatcher

from sqlalchemy import delete, func, select

from ..registry.similarity import normalise
from .models import WatchlistEntry, WatchlistToken

THRESHOLD = 0.87
LEGAL_FORMS = {"ltd", "llc", "inc", "ngo", "foundation", "fund", "charity", "association", "organization",
               "organisation", "the", "of", "for", "and"}


def _tokens(name: str) -> list[str]:
    tokens = normalise(name).split()
    return sorted([t for t in tokens if t not in LEGAL_FORMS] or tokens)


def import_csv(db, list_name: str, lines) -> int:
    """Replaces the whole list, so removed entries stop matching."""
    reader = csv.DictReader(lines)
    if not reader.fieldnames or not {"id", "name"} <= set(reader.fieldnames):
        raise ValueError("The CSV needs 'id' and 'name' columns")
    old = select(WatchlistEntry.id).where(WatchlistEntry.list_name == list_name)
    db.execute(delete(WatchlistToken).where(WatchlistToken.watchlist_id.in_(old)))
    db.execute(delete(WatchlistEntry).where(WatchlistEntry.list_name == list_name))
    count = 0
    for row in reader:
        for name in {row["name"], *(row.get("aliases") or "").split(";")}:
            tokens = _tokens(name or "")
            if not tokens:
                continue
            entry = WatchlistEntry(list_name=list_name, entry_id=row["id"], name=name.strip(), normalised=" ".join(tokens))
            db.add(entry)
            db.flush()
            db.add_all(WatchlistToken(token=t[:60], watchlist_id=entry.id) for t in set(tokens))
        count += 1
    if not count:
        raise ValueError("The CSV has no entries")
    db.flush()
    return count


def size(db) -> int:
    return db.scalar(select(func.count(func.distinct(WatchlistEntry.entry_id))))


def screen(db, name: str) -> list[dict]:
    tokens = _tokens(name)
    query, hits = " ".join(tokens), {}
    candidates = db.scalars(select(WatchlistEntry).where(WatchlistEntry.id.in_(
        select(WatchlistToken.watchlist_id).where(WatchlistToken.token.in_([t[:60] for t in tokens])))))
    for entry in candidates:
        score = SequenceMatcher(None, query, entry.normalised, autojunk=False).ratio()
        if score >= THRESHOLD and score > hits.get(entry.entry_id, {"score": 0})["score"]:
            hits[entry.entry_id] = {"list": entry.list_name, "id": entry.entry_id, "name": entry.name,
                                    "score": round(score, 2)}
    return sorted(hits.values(), key=lambda h: -h["score"])
