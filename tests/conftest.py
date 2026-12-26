import io
import re
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from agentic_charity.app import create_app
from agentic_charity.config import Settings
from agentic_charity.core.db import User
from agentic_charity.core.security import hash_password
from agentic_charity.modules.assessment import watchlist
from agentic_charity.modules.mandates.models import Mandate

PASSWORD = "correct horse battery"


def payload(**changes):
    start = date.today() + timedelta(days=30)
    data = {
        "title": "Rebuilding a primary school in Homs",
        "summary": "We will rebuild eight damaged classrooms and the roof of a primary school for local children.",
        "sector": "reconstruction", "country": "SY", "region": "Homs", "beneficiaries": 600, "urgency": 3,
        "start_date": start.isoformat(), "end_date": (start + timedelta(days=100)).isoformat(), "amount": 100_000,
        "budget": {"goods": 60_000, "services": 20_000, "logistics": 10_000, "admin": 10_000},
        "applicant_type": "organization", "applicant_name": "Test Builders", "registration_number": "R-1",
        "founded_year": 2010, "annual_budget": 900_000, "website": "https://example.org",
        "references": "Two projects", "contact_name": "Secret Contact", "contact_email": "secret@example.org",
        "name_public": False, "publish_consent": True,
    }
    return {**data, **changes}


class Site:
    def __init__(self, settings):
        self.settings = settings
        self.app = create_app(settings)
        self.ctx = self.app.state.ctx
        self.client = self.new_client()

    def new_client(self):
        return TestClient(self.app)

    def db(self):
        return self.ctx.sessions()

    def post(self, path, client=None, page="/login", **data):
        client = client or self.client
        csrf = re.search(r'name="csrf" value="([^"]+)"', client.get(page).text)[1]
        return client.post(path, data={"csrf": csrf, **data}, follow_redirects=False)

    def login(self, username):
        client = self.new_client()
        assert self.post("/login", client, username=username, password=PASSWORD).status_code == 303
        return client

    def apply(self, **changes):
        response = self.client.post("/api/v1/applications", json=payload(**changes))
        assert response.status_code == 201, response.text
        return response.json()


@pytest.fixture
def make_site(tmp_path):
    count = iter(range(100))

    def make(**settings):
        folder = tmp_path / str(next(count))
        site = Site(Settings(**{"secret_key": "x" * 40, "org_name": "Test Charity", "data_dir": str(folder),
                                "database_url": f"sqlite:///{folder}/db.sqlite", **settings}))
        if "assessment" in site.ctx.enabled:
            with site.db() as db:
                db.add_all([User(username=n, role=r, password_hash=hash_password(PASSWORD))
                            for n, r in [("ann", "approver"), ("rob", "reviewer")]])
                watchlist.import_csv(db, "test", io.StringIO("id,name,aliases\n1,Ivan Bad Person,I. Badperson\n"))
                if "mandates" in site.ctx.enabled:
                    db.add(Mandate(name="Syria", budget=250_000, min_amount=1000, max_amount=200_000, max_risk=40,
                                   sectors={"reconstruction": 3, "wash": 2}, countries={"SY": 3}, created_by="ann"))
                db.commit()
        return site

    return make


@pytest.fixture
def site(make_site):
    return make_site()
