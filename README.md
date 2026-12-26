# Agentic Charity Platform

**Open Source**

A modular decision system for charitable funding. It takes applications, checks risks and duplicates,
matches projects to donor mandates, and keeps a public signed registry. It can run beside your current process
before you rely on it.

**Status: early version 0.1.** Use it in shadow mode. It has had no external security audit.

## Try it

```bash
cp .env.example .env
sed -i "s/^AGENTIC_CHARITY_SECRET_KEY=.*/AGENTIC_CHARITY_SECRET_KEY=$(openssl rand -hex 32)/" .env
docker compose up -d --build
docker compose exec app agentic-charity demo                       # fictional data, prints a password
# or, for real use:
docker compose exec app agentic-charity create-user anna --role approver
```

Open http://localhost:8000. Without Docker: `pip install -e ".[chain]"`, export the same variables (use a local
path for `AGENTIC_CHARITY_DATA_DIR` and the database), then run `uvicorn agentic_charity.app:create_app --factory`.

## Modules

| Module | What it does | Needs |
| --- | --- | --- |
| `intake` | Public form, `POST /api/v1/applications`, private status page, clarifying questions | |
| `registry` | Signed public ledger, exchange with other instances, IATI import, duplicate search, blockchain anchor | intake |
| `assessment` | Rule-based risk checks, watchlist screening, reviewer resolutions | intake |
| `mandates` | Donor priorities and limits, ranking, funding plan | intake, assessment |
| `decisions` | Human decisions, shadow and live modes, comparison report | intake, assessment, mandates |

Choose them with `AGENTIC_CHARITY_MODULES`. A module is a package in `agentic_charity/modules` that exposes `MODULE`
(router, requirements, event handlers). To add a risk check, write one function and add it to `CHECKS` in
`assessment/service.py`.

## Rules the code enforces

- People decide. The system recommends, and an `approver` records every decision.
- A critical finding (possible watchlist match, likely duplicate, no list loaded) blocks funding until a person resolves it with a note.
- In shadow mode, platform decisions commit no money and are not shown to applicants.
- Contact details never enter the registry. An organization's name is published only if it agrees.
- Publishing is a manual step, because public records cannot be recalled.

## Duplicate detection

Put peers in `AGENTIC_CHARITY_PEERS` and run `agentic-charity sync-peers` on a schedule. Each feed is verified, and a peer that
changes its key or history is refused. `agentic-charity import-iati file.xml` adds activities published in the IATI standard.
Similarity compares words, so it **does not find the same project described in two different languages**.

## Blockchain anchor

With `AGENTIC_CHARITY_ANCHOR=eas`, `agentic-charity anchor` writes one [EAS](https://attest.org) attestation per ledger entry:
its hash, project id, type and link. The text itself stays off-chain. The defaults point to the Base Sepolia testnet. Use a
dedicated key with a small balance.

## Watchlists

Load CSV files with `id,name,aliases`. No list is bundled. OpenSanctions' `targets.simple.csv` has the right columns, but
its data is not free for grantee screening: see [their terms](https://www.opensanctions.org/docs/commercial/exemption/).
A match is a lead for a person to check, never proof.

## Before real use

- Put it behind HTTPS, set `AGENTIC_CHARITY_COOKIE_SECURE=true`, and add rate and body size limits at the proxy.
- Back up `/data`. It holds the database and `ledger.key`; without the key you cannot continue your ledger.
- Get legal advice on data protection and sanctions rules. Set `AGENTIC_CHARITY_LEGAL_CHECK_COUNTRIES` to match.
- Risk points and similarity thresholds are starting values, not a validated model. Calibrate them in the pilot.

Not there yet: email notifications, file uploads, database migrations, two-person approval, several currencies, proactive
project discovery.

## Development

```bash
pip install -e ".[dev]" && pytest
```

Licence: Apache-2.0. `tests/fixtures/eas_contracts.json` contains EAS contracts under the MIT licence.
