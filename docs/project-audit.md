# MessageMind AI — Project Audit

**Audit date:** December 6, 2026  
**Readiness:** Prototype with substantial backend implementation; not ready for production or real mailbox synchronization.

This audit compares the current source, tests, migrations, frontend, configuration, and project requirements. Phase and FR/NFR status labels mean:

- **Partial:** implementation exists, but required integration, evaluation, UI, or operational verification is incomplete.
- **Not started:** the primary feature is absent; schema or design notes alone do not count as implementation.
- No phase or requirement is marked complete because live integration and project acceptance gates remain open.

## Phase audit

| Phase | Status | Verified implementation | Remaining acceptance work |
|---|---|---|---|
| 0 — Definitions, policy, and OAuth | Partial | Decisions, label/state definitions, readonly OAuth scope enforcement, browser-bound state, PKCE, encrypted refresh-token storage, signed application sessions, and revoke/local-delete routes exist and have mocked tests. The latest local auth change restricts inactive-account credential retries to the revoke route. | The configured `SELECT 1` health check returned unavailable. Current account and OAuth configuration could not be independently verified. Complete provider privacy review before enabling an external provider; no provider is approved. |
| 1 — Gmail synchronization and database | Partial | Source implements initial 90-day sync, Gmail History updates, thread/message persistence, queue/status routes, retries, recovery, and reconciliation. Mocked Gmail tests pass. | No live Gmail sync was performed. Twelve database integration tests were skipped because `MESSAGEMIND_TEST_DATABASE_URL` is unset. The current application schema cannot be checked while PostgreSQL is unavailable. |
| 2 — Evaluation datasets | Not started | The evaluator and label guide exist, but the repository has no development or frozen dataset artifacts. | Create, review, freeze, and checksum datasets with approved annotation rules and acceptance thresholds. |
| 3 — Rules and LLM | Partial | Deterministic classification, provider protocol, optional local Transformers adapter, strict output/evidence validation, worker, retries, and evaluation harness exist. External AI is not configured. | No frozen data, local model weights, or measured project accuracy/resource results exist. Migration 005 is present in source; its current live application state is unverified. |
| 4 — State model and dashboard | Partial | React dashboard shell, backend/database health display, and Settings sync-status/queue actions exist. Inbox and VIP pages accurately render unavailable states. | No inbox/detail/classification/VIP APIs, reply detection, action-state APIs/UI, or frontend disconnect/local-deletion controls exist. |
| 5 — Personalization | Not started | The initial schema enables pgvector and includes a corrections table. There is no embedding storage or retrieval/personalization implementation. | Implement and evaluate local-only embeddings and retrieval after prerequisites; do not send embeddings externally. |

## Functional requirement audit

The full requirement-to-file evidence matrix remains in [development progress](development-progress.md). The current outcome for every FR is:

| Requirement | Status | Audit finding |
|---|---|---|
| FR-01 Gmail authentication | Partial | OAuth protections and revoke behavior exist; current Google account/configuration is unverified. |
| FR-02 Email synchronization | Partial | Sync implementation and mocked tests exist; no real Gmail run or current database verification. |
| FR-03 Message storage | Partial | Idempotent persistence exists and has integration-test coverage, but current PostgreSQL is unavailable. |
| FR-04 Message classification | Partial | Rules and optional local model path exist; no frozen-data evaluation or verified production schema. |
| FR-05 Intent detection | Partial | Response/action dimensions and evidence checks exist; evaluation and dashboard integration remain. |
| FR-06 Deadline extraction | Partial | Parsing/evidence logic exists; frozen-data accuracy and boundary acceptance remain. |
| FR-07 Dynamic priority | Partial | Priority calculation and unit tests exist; state-change recalculation and measured accuracy remain. |
| FR-08 Message dashboard | Partial | Dashboard and Settings have limited live API integration; there is no message list/detail API or populated inbox UI. |
| FR-09 Reply detection | Not started | Sent-message storage exists, but thread reply-detection code is absent. |
| FR-10 Manual completion | Partial | State schema exists; API and user controls do not. |
| FR-11 Personalization | Partial | A correction table and policy exist; correction workflow, embeddings, retrieval, and evaluation do not. |
| FR-12 Monitoring | Partial | Health and sync status/error endpoints exist; live sync transitions and complete processing/cost dashboard integration are unverified. |
| FR-13 Local data deletion | Partial | Transactional deletion is implemented and mocked-tested, including same-session subsequent revoke. It has not been run against application data and has no frontend control. |

## Non-functional requirement audit

| Requirement | Status | Evidence and remaining work |
|---|---|---|
| NFR-01 Security | Partial | OAuth/session/origin checks, encrypted tokens, and sanitized logging have code/test coverage. Live configuration, deployment TLS/networking, and account state remain unverified. |
| NFR-02 Privacy | Partial | $0 AI API budget, no enabled provider, local-only embedding policy, and deletion code are documented. Provider terms/model benchmarking and database-level deletion verification remain. |
| NFR-03 Reliability | Partial | Queue retries, lease recovery, reconciliation, and synthetic tests exist. Live PostgreSQL/Gmail behavior remains unverified. |
| NFR-04 Accuracy | Not started | Metrics harness exists, but there are no frozen datasets or project results. |
| NFR-05 Performance | Not started | Worker and dashboard shell exist, but no model/resource measurements or message-data dashboard are available. |
| NFR-06 Maintainability | Partial | Backend concerns are modular and tested. PostgreSQL integration tests were skipped in this run; deployment is unverified. |
| NFR-07 Cost control | Partial | No external provider is enabled and the API budget is $0. Local model benchmarking and any provider-specific review are outstanding. |

## Verification performed

- From `backend`: `python -m unittest discover -s tests` — 150 tests run, 138 passed, 12 PostgreSQL integration tests skipped because `MESSAGEMIND_TEST_DATABASE_URL` was unset.
- From `backend`: `python -m unittest tests.test_oauth tests.test_local_data tests.test_gmail_sync` — focused OAuth, deletion, and sync coverage passed.
- From `frontend`: `npm.cmd run build` — TypeScript compilation and Vite production build passed. `frontend/package.json` has no test script, so no frontend unit-test suite is available.
- From `backend`: `python -m pip check` — no broken requirements found.
- `docker compose config --quiet` passed when `APP_DOMAIN` was supplied as the process-only placeholder `audit.invalid`. The real deployment domain remains unset. `docker info` could not connect to the Docker daemon; no containers were built or started.
- A read-only `SELECT 1` through the configured application engine returned `database_unavailable`. No account data was read. No migration, database write, or volume operation was performed.
- `git diff --check` passed for the implementation changes during this audit.

## UI and browser coverage

No browser automation tool is available in this environment. The app was not started in a browser, and there are no claims of click-through, console, or network-panel testing. Source review found:

- Dashboard: status refresh and OAuth-start links exist; message metrics, inbox preview, deadlines, activity, and Gmail account verification are placeholders.
- Inbox: search, filters, and priority buttons are disabled because the message API is absent.
- VIP: explanatory content only; no list or management API/control.
- Settings: sync status refresh and queue action are connected to the backend. OAuth authorization link exists. No revoke or local-data deletion control exists in the UI.
- No real OAuth-start flow, sync queue action, Gmail request, revocation, or deletion was triggered during this audit.

## Security and data consistency notes

- The source requests only `gmail.readonly`; email mutation operations are not part of the application API.
- The auth helper rejects inactive accounts by default. Only `/oauth/google/revoke` opts in to an inactive account with a stored refresh token, preserving delete-local-data → revoke in the same browser session. Revocation retains its two-transaction network boundary and compares the fetched encrypted token during the final update to protect a concurrent reconnect.
- Local deletion preserves the encrypted refresh token and account row for revocation retry, clears associated local records transactionally, and does not contact Gmail. Verification was mocked; no destructive workflow touched real data.
- Refresh tokens are Fernet-encrypted in storage and access logs have redaction coverage. Secrets and environment values were not printed in this audit.
- Live schema consistency could not be verified because PostgreSQL was unavailable. Migration files were inspected as source; none were run.

## Blockers and recommended order

1. Restore PostgreSQL and establish a dedicated test database URL; verify current schema/migration state before applying any migration.
2. Independently verify the OAuth client/redirect configuration and connected-account status without exposing credentials. Do not trigger real sync until the Phase 0 gate is cleared.
3. Build/review/freeze Phase 2 datasets and obtain an approved local model before making Phase 3 accuracy claims.
4. Implement message/detail/VIP APIs and UI, reply detection, action-state changes, and reviewed revoke/deletion UI controls.
5. Configure the actual deployment domain, encrypted backup process, and production TLS/networking; then verify the deployment on its intended host.
6. Add/evaluate Phase 5 local-only personalization after data and privacy prerequisites are complete.

The untracked `messagemind-before-migration-005.dump` backup was preserved. No frontend behavior was changed as part of this audit.
