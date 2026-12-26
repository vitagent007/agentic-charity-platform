import re

import pytest
from sqlalchemy import select

from agentic_charity.config import Settings
from agentic_charity.core.modules import load_modules
from agentic_charity.modules.assessment.service import assess, resolve, summary
from agentic_charity.modules.decisions.models import Decision
from agentic_charity.modules.decisions.service import DecisionError, decide, pilot_report
from agentic_charity.modules.intake.models import Application
from agentic_charity.modules.mandates.models import Mandate
from agentic_charity.modules.mandates.service import parse_countries, plan, recommend

from .conftest import payload


def codes(site, app_id=1):
    with site.db() as db:
        return {f["code"] for f in summary(db, db.get(Application, app_id))["findings"]}


def test_web_application_end_to_end(site):
    form = {k: str(v) for k, v in payload(registration_number="").items() if k not in ("budget", "name_public")}
    form |= {"budget_goods": "50 000", "budget_admin": "50000", "publish_consent": "on"}
    response = site.post("/apply/form", page="/apply/form", **form)
    assert response.status_code == 303
    page = site.client.get(response.headers["location"])
    assert "Your answers are needed" in page.text and "registration number" in page.text
    question = re.search(r'name="clarification_id" value="(\d+)"', page.text)[1]
    status = response.headers["location"].split("?")[0]
    site.post(status + "/answer", page=status, clarification_id=question, text="R-77 <b>x</b>")
    staff = site.login("rob").get("/staff/applications/1").text
    assert "R-77 &lt;b&gt;" in staff and "50% of the budget" not in staff.replace("takes 50%", "")
    assert {"no_registration", "high_admin_costs"} <= codes(site)


def test_invalid_form_keeps_input_and_marks_fields(site):
    response = site.post("/apply/form", page="/apply/form", title="Hey", summary="short", amount="abc")
    assert response.status_code == 422 and 'value="abc"' in response.text and "Check this field" in response.text


@pytest.mark.parametrize("bad", [{"country": "XX"}, {"sector": "war"}, {"amount": 0}, {"publish_consent": False},
                                 {"end_date": "2000-01-01"}, {"contact_email": "no"}, {"unknown": 1}])
def test_api_rejects_bad_input(site, bad):
    assert site.client.post("/api/v1/applications", json=payload(**bad)).status_code == 422


def test_access_control(site):
    site.apply()
    for path in ["/staff", "/staff/applications/1", "/staff/mandates", "/staff/pilot", "/staff/pilot.csv", "/staff/watchlists"]:
        assert site.client.get(path, follow_redirects=False).headers["location"] == "/login"
    reviewer, page = site.login("rob"), "/staff/applications/1"
    assert site.post(page + "/decide", reviewer, page, process="platform", outcome="decline", reason="x").status_code == 403
    assert site.post(page + "/publish", reviewer, page).status_code == 403
    assert site.login("ann").post(page + "/publish", data={"csrf": "wrong"}).status_code == 403
    assert site.client.get("/status/guess").status_code == 404


def test_login_lockout(site):
    results = [site.post("/login", username="ann", password="no").status_code for _ in range(6)]
    assert results == [401] * 5 + [429]


def test_watchlist_blocks_and_new_evidence_reopens(site):
    site.apply(contact_name="Ivan  BÁD Person")
    with site.db() as db:
        a = db.get(Application, 1)
        risk = summary(db, a)
        assert [f["code"] for f in risk["blockers"]] == ["watchlist_match"]
        resolve(db, a, risk["blockers"][0]["key"], "Different birth date", "rob")
        assess(site.ctx, db, a)
        assert not summary(db, a)["blockers"]
        a.applicant_name = "Ivan Bad Person"
        assess(site.ctx, db, a)
        assert len(summary(db, a)["blockers"]) == 1


def test_missing_watchlist_blocks(make_site):
    site = make_site(modules=["intake", "assessment"])
    with site.db() as db:
        from agentic_charity.modules.assessment.models import WatchlistEntry, WatchlistToken
        db.query(WatchlistToken).delete(), db.query(WatchlistEntry).delete(), db.commit()
    site.apply()
    assert "not_screened" in codes(site)


def test_allocation_order_budget_and_limits(site):
    site.apply(urgency=1, title="School in the first town", summary="Alpha " * 20, amount=100_000, region="A")
    site.apply(urgency=3, title="Bridge over a small river", summary="Bravo " * 20, amount=200_000, region="B",
               budget={"goods": 200_000})
    site.apply(sector="health", title="Clinic for everyone here", summary="Charlie " * 20)
    with site.db() as db:
        result = plan(site.ctx, db, db.get(Mandate, 1))
        assert [(m["application"].id, m["proposed"]) for m in result["ranked"]] == [(2, 200_000), (1, 0)]
        assert result["rest"][0]["reasons"] == ["sector"]
        assert [recommend(site.ctx, db, db.get(Application, i))["action"] for i in (1, 2, 3)] == ["waitlist", "fund", "decline"]
        db.get(Mandate, 1).allow_partial = True
        assert [m["proposed"] for m in plan(site.ctx, db, db.get(Mandate, 1))["ranked"]] == [200_000, 50_000]


def test_decision_rules(site):
    site.apply()
    site.apply(title="Bridge over a small river", summary="Bravo " * 20, amount=200_000, budget={"goods": 200_000})
    with site.db() as db:
        one, two = db.get(Application, 1), db.get(Application, 2)
        with pytest.raises(DecisionError, match="exceed"):
            decide(site.ctx, db, one, "platform", "fund", 100_001, 1, "r", "ann")
        decide(site.ctx, db, one, "platform", "fund", 100_000, 1, "agreed", "ann")
        with pytest.raises(DecisionError, match="already"):
            decide(site.ctx, db, one, "platform", "decline", 0, None, "r", "ann")
        with pytest.raises(DecisionError, match="budget"):
            decide(site.ctx, db, two, "platform", "fund", 200_000, 1, "r", "ann")
        assert one.outcome is None  # shadow: the applicant is not told


def test_critical_finding_blocks_funding(site):
    site.apply(applicant_name="Ivan Bad Person")
    client, page = site.login("ann"), "/staff/applications/1"
    response = site.post(page + "/decide", client, page, process="platform", outcome="fund", amount="1000", mandate_id="1", reason="x")
    assert response.status_code == 409 and "critical" in response.text


def test_pilot_compares_frozen_advice(site):
    site.apply()
    with site.db() as db:
        a = db.get(Application, 1)
        decide(site.ctx, db, a, "existing", "decline", 0, None, "", "ann")
        db.get(Mandate, 1).active = False
        db.flush()
        decide(site.ctx, db, a, "platform", "decline", 0, None, "changed", "ann")
        report = pilot_report(db)
        assert (report["total"], report["agreed"], report["only_system"]) == (1, 0, 1)
        assert a.outcome == "decline"
        db.commit()
    client = site.login("rob")
    assert client.get("/staff/pilot").status_code == 200
    assert "fund,Syria,100000" in client.get("/staff/pilot.csv").text


def test_csv_export_neutralises_formulas(site):
    site.apply(title='=HYPERLINK("http://x")')
    with site.db() as db:
        decide(site.ctx, db, db.get(Application, 1), "existing", "decline", 0, None, "", "ann")
        db.commit()
    assert "\"'=HYPERLINK" in site.login("rob").get("/staff/pilot.csv").text


def test_mandate_form(site):
    client, page = site.login("ann"), "/staff/mandates/new"
    good = dict(name="Food first", budget="1000", max_amount="500", countries="sy:3, TR", sector_food="3")
    assert site.post(page, client, page, **good).status_code == 303
    with site.db() as db:
        assert db.scalars(select(Mandate)).all()[-1].countries == {"SY": 3, "TR": 2}
    for bad in ({"countries": "Syria"}, {"max_amount": "0"}, {"sector_food": "9"}, {"budget": "x"}):
        assert site.post(page, client, page, **{**good, **bad}).status_code == 422
    assert parse_countries("") == {}


def test_modules_can_be_switched_off(make_site):
    site = make_site(modules=["intake"])
    site.apply()
    assert site.client.get("/registry").status_code == 404
    assert site.client.get("/").status_code == 200
    with pytest.raises(ValueError, match="requires"):
        load_modules(["intake", "decisions"])
    with pytest.raises(ValueError, match="SECRET_KEY"):
        Settings(secret_key="short")


def test_two_approvals_cannot_overspend(site):
    """Both approvers start before either commits."""
    import threading
    for i, word in enumerate(["Alpha", "Bravo"]):
        site.apply(title=f"{word} building works", summary=f"{word} " * 20, amount=200_000, budget={"goods": 200_000})
    barrier, results = threading.Barrier(2), []

    def approve(app_id):
        with site.db() as db:
            a = db.get(Application, app_id)
            barrier.wait()
            try:
                decide(site.ctx, db, a, "platform", "fund", 200_000, 1, "agreed", "ann")
                db.commit()
                results.append("ok")
            except DecisionError:
                results.append("refused")

    threads = [threading.Thread(target=approve, args=(i,)) for i in (1, 2)]
    [t.start() for t in threads], [t.join() for t in threads]
    assert sorted(results) == ["ok", "refused"]
    with site.db() as db:
        assert len(db.scalars(select(Decision)).all()) == 1


def test_every_page_renders(make_site):
    from agentic_charity.demo import seed
    site = make_site(modules=["intake", "registry", "assessment", "mandates", "decisions"])
    with site.db() as db:
        from agentic_charity.core.db import User
        db.query(User).delete(), db.commit()
        message = seed(site.ctx, db)
    client = site.new_client()
    import tests.conftest as c
    old, c.PASSWORD = c.PASSWORD, message.rsplit(" ", 1)[1]
    try:
        client = site.login("demo")
    finally:
        c.PASSWORD = old
    for path in ["/", "/apply", "/apply/form", "/registry", "/staff", "/staff/mandates", "/staff/mandates/new", "/staff/mandates/2",
                 "/staff/pilot", "/staff/watchlists", *[f"/staff/applications/{i}" for i in range(1, 8)]]:
        assert client.get(path).status_code == 200, path


def test_every_code_has_wording():
    from pathlib import Path
    import agentic_charity
    from agentic_charity.wording import FINDINGS, LABELS, QUESTIONS
    root = Path(agentic_charity.__file__).parent
    checks = (root / "modules/assessment/service.py").read_text()
    assert set(re.findall(r'finding\("(\w+)"', checks)) <= FINDINGS.keys()
    assert set(re.findall(r'finding\("(\w+)", "\w+", ask=True', checks)) <= QUESTIONS.keys()
    reasons = re.findall(r'reasons\.append\("(\w+)"\)', (root / "modules/mandates/matching.py").read_text())
    assert reasons and {"reason." + r for r in reasons} <= LABELS.keys()
