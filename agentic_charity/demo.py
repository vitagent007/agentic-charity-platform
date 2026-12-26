"""Fictional data for trying the system. Every organization, person and project here is invented."""
import io
import secrets
from datetime import date, timedelta

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from sqlalchemy import select

from .core.db import Base, User, make_session_factory
from .core.security import hash_password
from .modules.assessment import watchlist
from .modules.decisions import service as decisions
from .modules.intake import service as intake
from .modules.intake.models import Application
from .modules.mandates.models import Mandate
from .modules.registry import ledger
from .modules.registry import service as registry

WATCHLIST = "id,name,aliases\nDEMO-1,Northern Gate Trading Foundation,North Gate Trading\nDEMO-2,Example Blocked Person,\n"

WATER = ("Repair of the pumping station and drinking water network in rural Aleppo",
         "We will repair one pumping station, replace four kilometres of pipes and train eight local operators, so that "
         "families returning to the villages have safe drinking water at home every day.")


def _application(title, summary, sector, country, region, people, urgency, amount, name, **extra):
    start = date.today() + timedelta(days=30)
    values = dict(
        title=title, summary=summary, sector=sector, country=country, region=region, beneficiaries=people,
        urgency=urgency, amount=amount, start_date=start, end_date=start + timedelta(days=180),
        budget={"goods": amount * 6 // 10, "services": amount * 2 // 10, "logistics": amount // 10,
                "admin": amount - amount * 6 // 10 - amount * 2 // 10 - amount // 10},
        applicant_type="organization", applicant_name=name, registration_number="DEMO-" + secrets.token_hex(3),
        founded_year=2012, annual_budget=amount * 4, website="https://example.org",
        references="Two completed projects, reports available on request.", contact_name="Demo Contact",
        contact_email="contact@example.org", name_public=True, publish_consent=True)
    return intake.ApplicationIn(**{**values, **extra})


def seed(ctx, db) -> str:
    if db.scalar(select(Application)) or db.scalar(select(User)):
        return "The database is not empty, nothing was changed"
    missing = {"registry", "assessment", "mandates", "decisions"} - ctx.enabled
    if missing:
        return "The demo needs all modules"
    password = secrets.token_urlsafe(12)
    db.add_all([User(username="demo", role="approver", password_hash=hash_password(password)),
                User(username="reviewer", role="reviewer", password_hash=hash_password(password))])
    watchlist.import_csv(db, "Demo list", io.StringIO(WATCHLIST))

    db.add_all([
        Mandate(name="Syria recovery", purpose="Bring homes, water and schools back for returning families.",
                budget=600_000, min_amount=10_000, max_amount=300_000, allow_partial=True, max_risk=40,
                sectors={"reconstruction": 3, "wash": 3, "education": 2, "shelter": 2}, countries={"SY": 3},
                created_by="demo"),
        Mandate(name="Emergency aid", purpose="Food and health in the first weeks of a crisis.",
                budget=250_000, min_amount=5_000, max_amount=100_000, max_risk=50,
                sectors={"food": 3, "health": 3, "shelter": 2}, created_by="demo",
                weights={"sector": 25, "geography": 10, "urgency": 45, "reliability": 20})])

    # Another charity's registry that already funds the water project.
    other = make_session_factory("sqlite://")
    Base.metadata.create_all(other.kw["bind"])
    key, project = Ed25519PrivateKey.generate(), secrets.token_hex(32)
    with other() as peer:
        ledger.append(peer, key, "project.registered", project, {
            "title": "Repair of the pumping station and water network in rural Aleppo",
            "summary": "Repair of one pumping station, replacement of four kilometres of pipes and training of eight local "
                       "operators, so that families returning to the villages have safe drinking water every day.",
            "sector": "wash", "country": "SY", "region": "Aleppo", "amount": 175_000, "currency": "USD",
            "beneficiaries": 9000, "start_date": "2027-01-10", "end_date": "2027-07-10"})
        ledger.append(peer, key, "funding.committed", project,
                      {"funder": "Demo Partner Fund", "amount": 175_000, "currency": "USD"})
        registry.import_feed(db, "https://partner.example", ledger.feed(peer, key, "Demo Partner Fund"))

    applications = [intake.submit(ctx, db, data)[0] for data in [
        _application("Rebuilding a primary school in Homs", "We will rebuild eight damaged classrooms, the roof and the "
                     "sanitary block of a primary school, so that children can study in one shift again.",
                     "reconstruction", "SY", "Homs", 640, 2, 240_000, "Demo School Builders"),
        _application(*WATER, "wash", "SY", "Aleppo", 9000, 3, 180_000, "Demo Water Initiative"),
        _application("Winter food parcels for displaced families in Idlib", "We will deliver food parcels for three "
                     "winter months to displaced families living in camps, with priority for households with small children.",
                     "food", "SY", "Idlib", 5200, 3, 90_000, "Demo Food Relief"),
        _application("Mobile clinic for remote mountain villages", "A mobile clinic with a doctor and a nurse will visit "
                     "twelve remote villages every week and provide basic care, vaccination and referrals.",
                     "health", "NP", "Karnali", 7800, 2, 70_000, "Demo Mountain Health", founded_year=date.today().year - 1),
        _application("Roof repairs before the rainy season", "We will repair the roofs of one hundred and twenty family "
                     "houses damaged by shelling, using local builders and materials from the region.",
                     "shelter", "SY", "Daraa", 700, 3, 130_000, "Demo Homes", registration_number="", annual_budget=100_000),
        _application("Emergency medical supplies for two hospitals", "Purchase and delivery of surgical kits, antibiotics "
                     "and dressings for two public hospitals that treat patients free of charge.",
                     "health", "SD", "Kassala", 15_000, 3, 95_000, "Northern Gate Trading"),
        _application("Digital museum of local history", "We will scan archive photographs, record interviews and open an "
                     "online museum of local history for schools and visitors.",
                     "other", "RS", "Vojvodina", 3000, 1, 40_000, "Demo Heritage Club"),
    ]]
    db.flush()
    for application in applications[:3]:
        registry.publish(ctx, db, application, "demo")
    record = lambda a, outcome, amount=0: decisions.decide(ctx, db, a, "existing", outcome, amount, None, "", "demo")
    record(applications[0], "fund", 240_000)
    record(applications[1], "fund", 180_000)
    record(applications[2], "decline")
    record(applications[6], "decline")
    db.commit()
    return f"Demo is ready. Sign in as 'demo' (approver) or 'reviewer', password: {password}"
