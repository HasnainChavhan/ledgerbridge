# LedgerBridge — Payment Reconciliation & Dispute Operations

A payment-operations engineering sandbox that reconciles an internal card ledger against processor settlement records and manages fictional dispute review cases. It is designed to demonstrate financial data integrity and operational accountability rather than perform real payment authorization, fraud adjudication, credit decisions or network dispute submission.

[Live sandbox](https://ledgerbridge-byz1.onrender.com/) · [CI verification](https://github.com/HasnainChavhan/ledgerbridge/actions/workflows/ci.yml) · [Architecture and operations](docs/OPERATIONS.md)

## Investigate a settlement in one minute

1. Open the live sandbox and select **PAY-005**. Two processor rows share a reference. Both count toward the batch balance, leaving an extra $70.35. Neither is silently chosen as the correct match.
2. Run **Multi-currency exceptions** and select **PAY-016**. The ledger and processor use different currencies, so the detail view shows two independent contributions.
3. Start a dispute workspace. Try marking a case ready with an incomplete checklist, then complete the evidence and open its audit history.

## How the numbers reconcile

For each reference and currency, `variance_by_currency` records the sum of all settlement nets minus the sum of all ledger nets. A missing side contributes zero to this calculation. The separate `difference_minor` field remains null unless there is one comparable row on each side. The CSV includes both source ID lists and the per-currency breakdown.

The API returns a single `currency` only when every row for a reference uses that currency. For a mixed reference such as `PAY-016` in the multi-currency sample, `currency` is `null`. The dashboard shows all currencies in `variance_by_currency`, including any whose entries balance to zero.

The default USD batch has five exceptions. Their contributions explain the full $52.88 difference.

| Reference | Cause | USD contribution |
| --- | --- | ---: |
| PAY-005 | Repeated settlement | +70.35 |
| PAY-008 | Missing settlement | -105.27 |
| PAY-013 | Higher processing fee | -1.20 |
| PAY-020 | Incorrect settlement arithmetic | +5.00 |
| PAY-999 | Missing ledger entry | +84.00 |

## Why this exists

Merchants and payment teams need to explain the differences between transaction ledgers and bank payouts, including fees, refunds, chargebacks and missing or duplicated records. Dispute teams must track evidence requirements and response deadlines. LedgerBridge provides a reference implementation of these workflows with a deterministic engine and a dedicated operations dashboard.

Research references: [Stripe payout reporting](https://support.stripe.com/questions/payout-reporting-options), [Stripe dispute workflow](https://support.stripe.com/questions/dispute-process-and-submitting-evidence), and the [PCI SSC guidance on sensitive authentication data](https://www.pcisecuritystandards.org/faqs/1533/). The data model and implementation are original and deliberately omit PANs, card verification codes, PINs, account details and personal information. No compliance certification is claimed.

## Quick start

```bash
python -m venv .venv
# Activate .venv for your OS
pip install -r requirements-dev.txt
python -m unittest discover -s tests -v
uvicorn ledgerbridge.app:app --reload
```

Open http://127.0.0.1:8000. API schema and interactive OpenAPI docs are at /docs; liveness is at /health.

```bash
docker build -t ledgerbridge .
docker run --rm -p 8000:8000 ledgerbridge
```

## Architecture

```mermaid
flowchart LR
  UI[Operations dashboard] --> API[FastAPI]
  API --> VALID[Strict schemas and bounded requests]
  VALID --> RECON[Reconciliation engine]
  RECON --> REPORT[Currency totals / exception classification]
  VALID --> CASES[Dispute transition service]
  CASES --> DB[(SQLite isolated workspaces)]
  DB --> AUDIT[Sequence and SHA-256 chain]
  REPORT --> UI
  AUDIT --> UI
```

- **Reconciliation:** O(n + m + k log k) matching by reference. The sorted output is deterministic. Duplicate references are flagged rather than guessed. Signed integer minor units avoid binary floating-point accumulation; currencies are never aggregated without conversion. Refunds and chargebacks are negative gross entries; fees reduce settlement net.
- **Exceptions:** missing ledger, missing settlement, ambiguous duplicates, currency mismatch, gross/fee/net mismatch and arithmetic inconsistency.
- **Case operations:** isolated anonymous one-hour workspaces with cryptographically random session IDs stored as hashes; server-side SQLite transactions and foreign keys enforce scope. Valid transitions are open → investigating → ready → closed. Evidence must meet the fictional checklist before review or closure. A stale version yields HTTP 409.
- **Audit:** each state transition and audit event commit atomically. Event versions, timestamps, hashes and previous hashes detect modification within the stored chain. The verifier also checks the event count and final status against the case in one database snapshot. Anyone able to rewrite the database could replace both records.
- **Frontend:** responsive, keyboard-accessible dashboard, live computed metrics, currency-separated balances, filters, exception reason detail, CSV export, case review and audit timeline. No external UI dependencies.
- **Deployment:** pinned direct Python dependencies, non-root Docker container, dedicated health check, automated tests and CI build/smoke test. See [operational boundaries](docs/OPERATIONS.md).

## API

| Method | Endpoint | Purpose |
| --- | --- | --- |
| GET | /health | Database connectivity and service mode |
| GET | /api/sample/{scenario} | Deterministic clean, exceptions or mixed_currency batch |
| POST | /api/reconcile | Validate and reconcile bounded ledger and settlement rows |
| POST | /api/workspace | Start or resume isolated one-hour demo |
| GET | /api/cases | List session cases |
| POST | /api/cases/{case_id}/transition | Versioned review transition |
| GET | /api/cases/{case_id}/audit | Event chain and integrity result |

```bash
curl -fsS http://127.0.0.1:8000/api/sample/exceptions > /tmp/ledgerbridge-demo.json
curl -fsS -H 'Content-Type: application/json' -d @/tmp/ledgerbridge-demo.json http://127.0.0.1:8000/api/reconcile
```

The standard example includes 24 ledger records, 25 settlement rows and 25 reference groups: 20 matched and 5 exceptions. The clean scenario has 24 exact matches. The suite includes 200 seeded batch permutations and subsets, a race between eight writers, truncated audit histories, and invalid settlement arithmetic within a duplicate group. Tests additionally verify duplicate source-row rejection, strict numeric validation, currency mismatch, ordering invariance, cross-session separation, stale-version conflicts, invalid transitions, audit tamper detection and API/body-limit/security behavior.

## Production boundaries

This public sandbox is not an approved bank or card processor. It neither collects actual cardholder data nor connects to bank accounts. Workspaces expire after one hour and hosting disks may be ephemeral. Do not upload real transaction records; use the supplied fictional scenarios. Production use would need organization authentication and RBAC, tenant isolation at the database boundary, source connector authentication and signatures, independently assessed PCI/privacy scope, durable transactional storage, external immutable audit checkpoints, secret management, operational SLAs, backup/restore, rate limits, load testing and independent security review.

[Engineering portfolio](https://hasnainchavhan.github.io/) · [Deployment map](https://github.com/HasnainChavhan/HasnainChavhan.github.io/blob/main/docs/DEPLOYMENT_STATUS.md)
