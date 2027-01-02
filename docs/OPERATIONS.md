# Operations and threat model

## Data boundaries
Public sandbox fixtures are fictional. The reconciliation endpoint accepts up to 500 rows per source and 256 KB request bodies; it does not persist submitted batches. Request validation errors redact rejected values. Reference and row-ID syntax are restricted and extra fields are rejected. Do not submit actual payment data.

## Deployment
Use Docker and one web process, set COOKIE_SECURE=1 for HTTPS, and configure LEDGERBRIDGE_DB to a private writable SQLite path. The default /tmp path is ephemeral. The service performs no network payment, payment credential collection, or submission. /health checks SQLite connectivity. Logs should remain free of payloads. Configure an external rate limiter for shared or real traffic.

## Case concurrency and audit
Each workspace has a random opaque token transported in an HttpOnly SameSite Strict cookie. Its SHA-256 digest identifies the workspace in the database. Session expiration is enforced for every operation. New workspaces purge expired data, and active workspaces are capped at 250. SQLite uses WAL, foreign keys and immediate transactions; every successful transition increments a case version and appends one event within the same transaction.

A transition with an outdated `expected_version` returns HTTP 409 with `detail` and `current_case`. The case comes from the same transaction that checked the version. The dashboard refreshes that card and its open audit history without submitting another action. Other HTTP 409 responses, such as an incomplete checklist, omit `current_case` so the reviewer can finish editing.

To check this in two tabs, start a workspace in the first tab and resume it in the second. Open the same case history in both tabs. Click **Start review** in each tab in turn. The second tab should show the conflict, the investigating status and exactly one start event. No additional click is needed to refresh the case.

A SHA-256 hash chain detects edits relative to the last known chain, but an attacker with database write access can rewrite the entire chain. External signed checkpoints and independently controlled immutable storage are needed for stronger guarantees.

## Financial invariants
The engine compares integer minor units by reference and currency. It does not apply an exchange rate or net currencies against one another. Ambiguous groups are never automatically resolved. Reconciliation totals include every source row including duplicates, so exceptions remain visible instead of being hidden by deduplication. A matching reference is necessary but not sufficient; gross, fees, net and currency must all agree.

## Known limitations and next milestones
Organizational authentication, role-based approval, authenticated processor integration, durable PostgreSQL, immutable external audit, distributed rate limits, structured redacted monitoring, independent penetration testing, verified recovery drills, service-level objectives, privacy/PCI scope assessment and load tests are needed before real financial use. No legal/compliance, dispute outcome, card approval or banking operation is promised.
