import json
import re

import httpx
from defusedxml import ElementTree
from sqlalchemy import delete, select

from ...core.db import audit, now
from ...core.taxonomy import COUNTRIES, SECTORS, sector_from_dac
from ..intake.models import Application
from . import ledger
from .models import ExternalRecord, LedgerEntry, Peer
from .similarity import Project, compare

MAX_FEED_BYTES = 50_000_000


def public_record(application: Application, currency: str) -> dict:
    """The only fields that ever leave the private database."""
    record = {
        "title": application.title, "summary": application.summary, "sector": application.sector,
        "country": application.country, "region": application.region,
        "beneficiaries": application.beneficiaries, "amount": application.amount, "currency": currency,
        "start_date": application.start_date.isoformat(), "end_date": application.end_date.isoformat(),
    }
    if application.name_public and application.applicant_type == "organization":
        record["applicant_name"] = application.applicant_name
        record["registration_number"] = application.registration_number
    return record


def is_published(db, project_id: str) -> bool:
    return db.scalar(select(LedgerEntry.seq).where(
        LedgerEntry.project_id == project_id, LedgerEntry.type == "project.registered")) is not None


def publish(ctx, db, application: Application, actor: str) -> None:
    if is_published(db, application.project_id) or application.withdrawn_at:
        return
    ledger.append(db, ctx.ledger_key, "project.registered", application.project_id,
                  public_record(application, ctx.settings.currency))
    audit(db, actor, "registry.published", application.reference)


def on_committed(ctx, db, application, amount, actor):
    publish(ctx, db, application, actor)
    ledger.append(db, ctx.ledger_key, "funding.committed", application.project_id,
                  {"funder": ctx.settings.org_name, "amount": amount, "currency": ctx.settings.currency})


def on_withdrawn(ctx, db, application):
    if is_published(db, application.project_id):
        ledger.append(db, ctx.ledger_key, "project.withdrawn", application.project_id, {})


def on_view(ctx, db, application, view):
    view["published"] = is_published(db, application.project_id)


def projects(db) -> list[dict]:
    """Public projects of this instance, folded from the ledger."""
    result = {}
    for entry in db.scalars(select(LedgerEntry).order_by(LedgerEntry.seq)):
        if entry.type == "project.registered":
            result[entry.project_id] = {"id": entry.project_id, "record": entry.payload, "commitments": [],
                                        "withdrawn": False, "entries": []}
        project = result[entry.project_id]
        project["entries"].append(entry)
        if entry.type == "funding.committed":
            project["commitments"].append(entry.payload)
        elif entry.type == "project.withdrawn":
            project["withdrawn"] = True
    return list(result.values())


def _own(ctx, a: Application, commitments: dict) -> Project:
    return Project(key="own:" + a.reference, title=a.title, summary=a.summary, sector=a.sector, country=a.country,
                   region=a.region, amount=a.amount, currency=ctx.settings.currency,
                   applicant_name=a.applicant_name, registration_number=a.registration_number,
                   source=ctx.settings.org_name, url=f"/staff/applications/{a.id}",
                   commitments=commitments.get(a.project_id, []))


def find_duplicates(ctx, db, application: Application) -> list[dict]:
    """Compares with this instance's applications, peer registries and imported IATI activities."""
    commitments = {p["id"]: p["commitments"] for p in projects(db)}
    target = _own(ctx, application, {})
    candidates = [_own(ctx, a, commitments) for a in db.scalars(select(Application).where(
        Application.country == application.country, Application.id != application.id,
        Application.withdrawn_at.is_(None)))]
    for r in db.scalars(select(ExternalRecord).where(
            ExternalRecord.country == application.country, ExternalRecord.withdrawn.is_(False))):
        candidates.append(Project(
            key=f"{r.source}:{r.external_id}", title=r.title, summary=r.summary, sector=r.sector,
            country=r.country, region=r.region, amount=r.amount, currency=r.currency,
            applicant_name=r.applicant_name, registration_number=r.registration_number,
            source=r.source, url=r.url, commitments=r.commitments))
    matches = []
    for candidate in candidates:
        result = compare(target, candidate)
        if result and result["level"] != "none":
            matches.append({**result, "key": candidate.key, "title": candidate.title, "source": candidate.source,
                            "url": candidate.url, "commitments": candidate.commitments})
    return sorted(matches, key=lambda m: -m["score"])


# --- outside sources -------------------------------------------------------------------------

def fetch_feed(url: str) -> dict:
    with httpx.stream("GET", url.rstrip("/") + "/registry/feed.json", timeout=30) as response:
        response.raise_for_status()
        body = b""
        for chunk in response.iter_bytes():
            body += chunk
            if len(body) > MAX_FEED_BYTES:
                raise ledger.LedgerError("The feed is too large")
    return json.loads(body)


def import_feed(db, url: str, feed: dict) -> int:
    """Verifies a peer's ledger and refreshes our copy. The peer's key and history may not change."""
    if feed.get("format") != ledger.FORMAT:
        raise ledger.LedgerError("Unsupported feed format")
    entries = feed["entries"]
    try:
        ledger.verify(entries, feed["public_key"])
    except (KeyError, TypeError, ValueError) as exc:
        raise exc if isinstance(exc, ledger.LedgerError) else ledger.LedgerError("Malformed feed") from exc
    peer = db.get(Peer, url)
    if peer:
        if peer.public_key != feed["public_key"]:
            raise ledger.LedgerError("The peer's signing key changed. Confirm it with them, then remove the peer.")
        if peer.head_seq and (len(entries) < peer.head_seq or entries[peer.head_seq - 1]["hash"] != peer.head_hash):
            raise ledger.LedgerError("The peer rewrote its history")
    else:
        peer = Peer(url=url, public_key=feed["public_key"])
        db.add(peer)
    peer.org_name = str(feed["org_name"])[:200]
    peer.head_seq, peer.head_hash = len(entries), entries[-1]["hash"] if entries else ledger.GENESIS
    peer.synced_at = now()

    source, records = "peer:" + url, {}
    for e in entries:
        p = e["payload"]
        if e["type"] == "project.registered":
            if p.get("country") not in COUNTRIES or p.get("sector") not in SECTORS:
                continue
            amount = p.get("amount")
            records[e["project_id"]] = ExternalRecord(
                source=source, external_id=e["project_id"], title=str(p.get("title", "")),
                summary=str(p.get("summary", ""))[:5000], sector=p["sector"], country=p["country"],
                region=str(p.get("region", "")), amount=amount if isinstance(amount, int) else None,
                currency=str(p.get("currency", ""))[:3], applicant_name=str(p.get("applicant_name", "")),
                registration_number=str(p.get("registration_number", ""))[:80], commitments=[], withdrawn=False,
                url=url.rstrip("/") + "/registry/" + e["project_id"])
        elif e["project_id"] in records:
            record = records[e["project_id"]]
            if e["type"] == "funding.committed":
                record.commitments = record.commitments + [
                    {k: p.get(k) for k in ("funder", "amount", "currency")}]
            elif e["type"] == "project.withdrawn":
                record.withdrawn = True
    db.execute(delete(ExternalRecord).where(ExternalRecord.source == source))
    db.add_all(records.values())
    db.flush()
    return len(records)


def _narrative(node, path: str) -> str:
    found = node.find(path)
    if found is None:
        return ""
    texts = [found.text or ""] + [n.text or "" for n in found.findall("narrative")]
    return " ".join(t.strip() for t in texts if t.strip())


def import_iati(db, xml: bytes) -> int:
    """Imports IATI 2.x activities, one record per activity and recipient country."""
    count = 0
    for activity in ElementTree.fromstring(xml).iter("iati-activity"):
        identifier = (activity.findtext("iati-identifier") or "").strip()
        title = _narrative(activity, "title")
        if not identifier or not title:
            continue
        sector = "other"
        for node in activity.findall("sector"):
            if node.get("vocabulary", "1") == "1":
                sector = sector_from_dac(node.get("code", ""))
                break
        amounts, currencies, funders = 0, set(), []
        default_currency = activity.get("default-currency", "")
        for tx in activity.findall("transaction"):
            kind, value = tx.find("transaction-type"), tx.find("value")
            if kind is None or value is None or kind.get("code") != "2":  # outgoing commitment
                continue
            amounts += int(float((value.text or "0").replace(",", "")))
            currencies.add(value.get("currency") or default_currency)
        currency = currencies.pop() if len(currencies) == 1 else ""
        funder = _narrative(activity, "reporting-org")
        if amounts and currency:
            funders = [{"funder": funder, "amount": amounts, "currency": currency}]
        implementing = next((_text(o) for o in activity.findall("participating-org") if o.get("role") == "4"), "")
        for node in activity.findall("recipient-country"):
            country = (node.get("code") or "").upper()
            if country not in COUNTRIES:
                continue
            external_id = f"{identifier}/{country}"
            record = db.scalar(select(ExternalRecord).where(
                ExternalRecord.source == "iati", ExternalRecord.external_id == external_id))
            if record is None:
                record = ExternalRecord(source="iati", external_id=external_id)
                db.add(record)
            record.title, record.summary = title, _narrative(activity, "description")
            record.sector, record.country = sector, country
            record.region = _narrative(activity, "location/name")
            record.amount, record.currency = (amounts or None) if currency else None, currency[:3]
            record.applicant_name, record.commitments = implementing, funders
            count += 1
    db.flush()
    return count


def _text(node) -> str:
    return re.sub(r"\s+", " ", " ".join(t for t in node.itertext())).strip()
