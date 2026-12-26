import copy
import json
from pathlib import Path

import pytest

from agentic_charity.modules.assessment.service import summary
from agentic_charity.modules.decisions.service import decide
from agentic_charity.modules.intake.models import Application
from agentic_charity.modules.registry import ledger, service
from agentic_charity.modules.registry.similarity import Project, compare

IATI = b"""<iati-activities version="2.03"><iati-activity default-currency="USD">
<iati-identifier>XM-1</iati-identifier><reporting-org><narrative>Big Donor</narrative></reporting-org>
<title><narrative>Rebuilding of a primary school, Homs</narrative></title>
<description><narrative>Rebuild eight damaged classrooms and the roof of a primary school for local children.</narrative></description>
<recipient-country code="SY"/><sector vocabulary="1" code="73010"/>
<transaction><transaction-type code="2"/><value>95000.50</value></transaction>
<transaction><transaction-type code="3"/><value>10</value></transaction>
</iati-activity></iati-activities>"""


def test_public_record_never_contains_contacts(site):
    created = site.apply()
    site.post("/staff/applications/1/publish", site.login("ann"), "/staff/applications/1")
    text = site.client.get("/registry/feed.json").text + site.client.get("/registry/" + created["project_id"]).text
    assert "Rebuilding a primary school" in text
    for private in ("Secret Contact", "secret@example.org", "Test Builders", "R-1\"", created["reference"]):
        assert private not in text
    assert site.client.get("/registry/verify").json() == {"valid": True, "entries": 1}


def test_tampering_is_detected(site):
    site.apply()
    with site.db() as db:
        service.publish(site.ctx, db, db.get(Application, 1), "ann")
        service.on_committed(site.ctx, db, db.get(Application, 1), 5, "ann")
        feed = ledger.feed(db, site.ctx.ledger_key, "x")
    ledger.verify(feed["entries"], feed["public_key"])
    for change in (lambda e: e[1]["payload"].update(amount=6), lambda e: e.pop(0), lambda e: e.reverse(),
                   lambda e: e[1].update(signature=e[0]["signature"])):
        entries = copy.deepcopy(feed["entries"])
        change(entries)
        with pytest.raises(ledger.LedgerError):
            ledger.verify(entries, feed["public_key"])


def test_same_project_funded_elsewhere_is_blocked(make_site):
    """Two charities, one project: the second one is warned before it pays."""
    first, second = make_site(mode="live", org_name="First Fund"), make_site()
    first.apply()
    with first.db() as db:
        decide(first.ctx, db, db.get(Application, 1), "platform", "fund", 100_000, 1, "agreed", "ann")
        assert db.get(Application, 1).outcome == "fund"
        db.commit()
    feed = first.client.get("/registry/feed.json").json()
    with second.db() as db:
        assert service.import_feed(db, "https://first.example", feed) == 1
        db.commit()
    second.apply(title="Primary school rebuilding in Homs", amount=110_000, budget={"goods": 110_000}, summary=
                 "Our team will rebuild eight damaged classrooms and the roof of the primary school for local children in Homs.")
    with second.db() as db:
        blockers = summary(db, db.get(Application, 1))["blockers"]
        assert [b["code"] for b in blockers] == ["duplicate_funded"]
        assert "First Fund: 100000 USD" in blockers[0]["params"]["funded"]


def test_peer_cannot_change_key_or_history(make_site):
    peer, site = make_site(), make_site()
    peer.apply()
    with peer.db() as db:
        service.publish(peer.ctx, db, db.get(Application, 1), "ann")
        db.commit()
    feed = peer.client.get("/registry/feed.json").json()
    other = ledger.load_key(site.settings.data_dir)
    with site.db() as db, peer.db() as pdb:
        service.import_feed(db, "u", feed)
        service.import_feed(db, "u", feed)  # repeatable
        with pytest.raises(ledger.LedgerError, match="rewrote"):
            service.import_feed(db, "u", {**feed, "entries": []})
        with pytest.raises(ledger.LedgerError):
            service.import_feed(db, "u", {**feed, "public_key": ledger.public_hex(other)})
        with pytest.raises(ledger.LedgerError):
            service.import_feed(db, "v", {**feed, "entries": [{"seq": 1}]})


def test_withdrawn_project_is_marked(site):
    created = site.apply()
    with site.db() as db:
        service.publish(site.ctx, db, db.get(Application, 1), "ann")
        db.commit()
    path = created["status_url"].removeprefix("http://localhost:8000")
    site.post(path + "/withdraw", page=path)
    assert "Withdrawn" in site.client.get("/registry").text


def test_iati_import_feeds_duplicate_check(site):
    with site.db() as db:
        assert service.import_iati(db, IATI) == 1 and service.import_iati(db, IATI) == 1
        db.commit()
    site.apply()
    with site.db() as db:
        found = [f for f in summary(db, db.get(Application, 1))["findings"] if f["code"] == "duplicate_funded"]
        assert found[0]["params"]["funded"] == "Big Donor: 95000 USD"


# Pairs: same project reworded, and different projects that share place and topic.
SAME = [
    (("Rebuilding a primary school in Homs", "We will rebuild eight damaged classrooms and the roof of a primary school"),
     ("Primary school in Homs: rebuilding", "Rebuild the roof and eight damaged classrooms of the primary school")),
    (("Réparation de la station de pompage à Alep", "Nous réparerons la station de pompage et remplacerons quatre kilomètres de conduites"),
     ("Station de pompage à Alep : réparation", "Réparer la station de pompage et remplacer quatre kilomètres de conduites")),
]
DIFFERENT = [
    (("Rebuilding a primary school in Homs", "We will rebuild eight damaged classrooms and the roof of a primary school"),
     ("Rebuilding a bakery in Homs", "We will rebuild a bakery that supplies bread to four districts and train ten bakers")),
    (("Food parcels for families in Idlib", "Monthly food parcels for displaced families in camps during winter"),
     ("Winter clothes for children in Idlib", "Warm jackets and boots for school children living in camps")),
]


def project(pair):
    return Project("k", pair[0], pair[1], "reconstruction", "SY")


@pytest.mark.parametrize("a,b", SAME)
def test_similarity_finds_reworded(a, b):
    assert compare(project(a), project(b))["level"] != "none"


@pytest.mark.parametrize("a,b", DIFFERENT)
def test_similarity_ignores_different(a, b):
    assert compare(project(a), project(b))["level"] == "none"


def test_anchor_on_real_eas_contracts(make_site):
    """Deploys the published EAS bytecode to an in-memory EVM and anchors a ledger entry."""
    pytest.importorskip("eth_tester")
    from eth_account import Account
    from web3 import EthereumTesterProvider, Web3
    from agentic_charity.modules.registry.anchor import EASAnchor, anchor_pending

    w3 = Web3(EthereumTesterProvider())
    contracts = json.loads((Path(__file__).parent / "fixtures/eas_contracts.json").read_text())
    boss, account = w3.eth.accounts[0], Account.create()

    def deploy(name, *args):
        contract = w3.eth.contract(abi=contracts[name]["abi"], bytecode=contracts[name]["bytecode"])
        return w3.eth.wait_for_transaction_receipt(contract.constructor(*args).transact({"from": boss}))["contractAddress"]

    registry = deploy("SchemaRegistry")
    eas = deploy("EAS", registry)
    w3.eth.send_transaction({"from": boss, "to": account.address, "value": 10**18})
    site = make_site(anchor="eas", chain_id=w3.eth.chain_id, chain_private_key=account.key.hex(),
                     eas_address=eas, eas_schema_registry=registry)
    created = site.apply()
    with site.db() as db:
        service.publish(site.ctx, db, db.get(Application, 1), "ann")
        db.commit()
        anchor = EASAnchor(site.settings, w3)
        assert anchor_pending(db, anchor) == 1
        nonce = w3.eth.get_transaction_count(account.address)
        assert anchor_pending(db, anchor) == 0  # nothing is sent twice
        entry = db.get(service.LedgerEntry, 1)
        # A crash after broadcast must find the same transaction, not send another.
        uid, entry.attestation_uid = entry.attestation_uid, None
        anchor.anchor(db, entry)
        assert entry.attestation_uid == uid and w3.eth.get_transaction_count(account.address) == nonce
    on_chain = w3.eth.contract(eas, abi=contracts["EAS"]["abi"]).functions.getAttestation(uid).call()
    digest, project_id, kind, uri = w3.codec.decode(["bytes32", "bytes32", "string", "string"], on_chain[-1])
    assert (digest.hex(), project_id.hex(), kind) == (entry.hash, created["project_id"], "project.registered")
    assert uri.endswith("/registry/" + created["project_id"])
