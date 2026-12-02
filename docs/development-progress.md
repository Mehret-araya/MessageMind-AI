# MessageMind AI — Development Progress

**Audit date:** December 2, 2026
**Authoritative plan:** [Project roadmap](01-project-roadmap.md), [requirements](02-requirements.md), [architecture](05-architecture.md), and accepted decision records in `decisions/`.

This status reflects verified implementation, not documentation claims alone. The initial migration was already applied before this audit; migration `002_oauth_state.sql` was applied during the OAuth implementation checkpoint.

## Phase Status

| Phase | Status | Evidence | Remaining work |
|---|---|---|---|
| 0 — Definitions, policy, and OAuth | Partial | Label/state definitions and seven decisions are documented. OAuth uses cryptographically secure state and browser binding, SHA-256-only state/binding storage, atomic state consumption, exact readonly scope validation, redirect/config validation, single-active-account protection, Fernet refresh-token encryption, and revocation-before-local-disconnect behavior. Browser OAuth start sets a host-only, HttpOnly, SameSite=Lax cookie for the 10-minute state lifetime and redirects in that same browser; HTTPS redirects set Secure, while start requests on a different host or scheme are rejected. PKCE reuses a verifier derived from validated state and browser binding for both authorization and token exchange, avoiding loss of the OAuth library's per-Flow generated verifier. Callback failures log only a fixed stage and exception type through Uvicorn's error logger. Live Google authorization remains unverified. Migrations `003` and `004` are applied and verified. | Retry from the same browser using the direct-start route, inspect sanitized callback diagnostics if it fails, then verify authorization, refresh, revocation, and reconnect. Review/document any proposed external AI provider before approval. |
| 1 — Gmail synchronization and database | Partial | The existing schema, 11 public tables, 10 named application indexes, and pgvector were verified read-only in a previous database session. Async SQLAlchemy configuration and a `SELECT 1` health endpoint were previously live-checked; database availability was not rechecked during this OAuth configuration correction. | Verify local PostgreSQL availability, then implement Gmail account synchronization, 90-day backfill, history polling, daily reconciliation, message persistence, monitoring, and recovery after OAuth is verified. |
| 2 — Evaluation datasets | Not Started | No evaluation files or datasets are present. | Create development and frozen evaluation datasets, labeling instructions, and acceptance metrics. |
| 3 — Rules + LLM | Partial | `backend/app/classification.py`, `backend/app/local_model.py`, `backend/app/evaluation.py`, `backend/app/classification_jobs.py`, `backend/app/classification_worker.py`, and [Phase 3 notes](phase-3-classification.md) implement rules, a provider interface, local-only inference, strict output/evidence checks, a FastAPI-lifespan worker, message-to-job persistence/scanning, bounded queue retries, lease heartbeats/recovery, and frozen-dataset evaluation. PostgreSQL integration tests exercise the pipeline using rolled-back temporary tables. | Migration 005 remains unapplied; the current live database check found it absent and confirmed no active or duplicate classification jobs. The project still has no Gmail synchronization call site, Phase 2 frozen datasets, or local model weights. Accuracy and model resource metrics remain unmeasured. |
| 4 — State model and dashboard | Blocked | No state engine, API resources, or frontend files exist. | Complete prerequisites; implement state transitions, urgency calculations, corrections, dashboard, and daily review. |
| 5 — Personalization | Blocked | No embedding column or personalization code exists. pgvector is enabled in the database. | Complete prerequisite phases; evaluate local embeddings and retrieval without sending embeddings externally. |
| 6 — Telegram policy review | Not Started | Telegram integration is excluded from v1. | Perform a separate policy review only; do not implement Telegram integration. |

## Current Milestone Checklist

- [x] Approved labels, state dimensions, and seven project decisions documented.
- [x] Readonly OAuth implementation, browser-bound state, encrypted token storage, and secure callback/access-log handling implemented.
- [x] OAuth start uses a same-browser redirect flow with a short-lived binding cookie and callback-origin checks.
- [x] PKCE verifier is reconstructed from the validated state and browser binding and reused during code exchange; no verifier persistence or schema migration is required.
- [x] OAuth configuration errors identify missing environment variable names without exposing values.
- [x] Align the mismatched root OAuth client ID with the backend config without changing the client secret or redirect URI; locally validate settings and the readonly authorization request.
- [x] Implement the initial Phase 3 rules/provider/evidence/retry/evaluation code and focused tests; no external model provider is enabled.
- [x] Document the Phase 3 implementation boundary, evaluation metrics, local-model setup, and outstanding gates in [Phase 3 notes](phase-3-classification.md).
- [x] Integrate the PostgreSQL classification worker with FastAPI lifespan, message persistence/enqueueing, unclassified-message reconciliation, database retries, leases, and interrupted-job recovery.
- [x] Verify end-to-end classification, duplicate suppression, retry exhaustion, and interrupted-job recovery against PostgreSQL temporary tables rolled back after each test.
- [ ] Retry OAuth using the same-browser start flow, then verify live authorization, refresh, revocation, and reconnect.
- [ ] Complete Phase 1 Gmail synchronization and persistence after OAuth is verified.
- [ ] Create and freeze the Phase 2 datasets, then benchmark the Phase 3 pipeline on the approved local model; review the 24/72-hour annotation mapping.
- [ ] Approve and apply migration 005 after the documented read-only preflight; restart the backend and verify the worker reports the schema ready.
- [ ] Complete Phase 4 state/dashboard and Phase 5 personalization.
- [ ] Complete the separate Telegram policy review; do not implement Telegram in v1.

## Functional Requirements

| Requirement | Status | Relevant files | Evidence | Remaining work |
|---|---|---|---|---|
| FR-01 Gmail authentication | Partial | `backend/app/oauth.py`, `backend/app/main.py`, `database/migrations/002_oauth_state.sql`, `database/migrations/003_oauth_browser_binding_and_account_guard.sql`, `database/migrations/004_oauth_binding_not_null.sql` | OAuth start/callback/revoke endpoints, same-browser cookie binding, server-side state expiry, state/browser-bound PKCE verifier reuse, exact `gmail.readonly` scope enforcement, redirect verification, primary-address enforcement, refresh/revoke support, Fernet refresh-token encryption, and network-only revocation outside database transactions are implemented. Callback errors distinguish code exchange, missing refresh token, and Gmail profile verification in Uvicorn error logs without logging exception messages or OAuth credentials. Live authorization and token lifecycle remain unverified. | Start from the configured callback origin in one browser, confirm the callback binding succeeds, inspect only stage/type diagnostics if exchange fails, then test token refresh/revocation/reconnect. |
| FR-02 Email synchronization | Blocked | `docs/decisions/003-gmail-backfill.md`, `database/migrations/001_initial_schema.sql` | The schema has Gmail sync state; no Gmail API or sync code exists. | After OAuth, implement the 90-day backfill, History API polling, and daily reconciliation. |
| FR-03 Message storage | Partial | `database/migrations/001_initial_schema.sql`, `backend/app/classification_jobs.py` | An atomic message/thread upsert helper can persist a synchronized message and enqueue classification; the live schema already has Gmail storage tables. | Implement and connect the actual readonly Gmail synchronization/backfill service; OAuth and Phase 1 remain incomplete. |
| FR-04 Message classification | Partial | `backend/app/classification.py`, `backend/app/local_model.py`, `backend/app/classification_worker.py`, `backend/tests/test_classification_integration.py`, [Phase 3 notes](phase-3-classification.md) | Rules and a provider-independent interface are implemented; the only provider is optional local Transformers. The FastAPI worker, safe rules fallback, strict JSON/evidence checks, queue retries/recovery, and DB persistence pass PostgreSQL temporary-schema integration tests. | Apply/verify migration 005 after approval, connect the future Gmail sync service, and benchmark on approved frozen data/model. |
| FR-05 Intent detection | Partial | `backend/app/classification.py`, `backend/app/classification_worker.py`, `backend/tests/test_classification.py` | Response requirement and action-required dimensions are independently represented and evidence-checked; completion state is kept separate. | Validate labels against reviewed data, confirm the configured user timezone, and expose results in Phase 4. |
| FR-06 Deadline extraction | Partial | `backend/app/classification.py`, `backend/tests/test_classification.py` | Explicit/implied/date-only types, source spans, relative-date parsing, timezone handling, ambiguity flags, and rejection of unsupported claims are implemented. | Evaluate exact-match and invented-deadline metrics on frozen data; document approved boundary mapping and integrate. |
| FR-07 Dynamic priority | Partial | `backend/app/classification.py`, `backend/tests/test_classification.py`, [Phase 3 notes](phase-3-classification.md) | Priority is derived independently of unread status; tests cover 24/72-hour boundaries, done-state suppression, and reply-not-done behavior. | Review boundary interpretation, measure accuracy, and add recalculation/state-change integration in Phase 4. |
| FR-08 Message dashboard | Not Started | `docs/02-requirements.md` | No frontend files or dashboard API exist. | Build the React + TypeScript dashboard after backend state/API work. |
| FR-09 Reply detection | Not Started | `docs/decisions/006-gmail-aliases.md`, `database/migrations/001_initial_schema.sql` | Primary-address policy and sent-message storage fields are documented; no detection code exists. | Implement thread-based reply detection after OAuth and sync. |
| FR-10 Manual completion | Partial | `database/migrations/001_initial_schema.sql` | Action states include `Done` and `Open`; no endpoint or UI exists. | Add safe state-change API, audit/correction handling, and UI controls. |
| FR-11 Personalization | Partial | `database/migrations/001_initial_schema.sql`, `docs/decisions/007-data-retention.md` | A corrections table and local-retention policy exist; there is no embedding storage or retrieval implementation. | Build and evaluate local-only personalization in Phase 5. |
| FR-12 Monitoring | Partial | `backend/app/main.py`, `database/migrations/001_initial_schema.sql` | The database health endpoint works; schema contains error and AI usage tables. | Add safe sync/job/error/cost reporting and runtime budget enforcement; never log secrets or message bodies. |

## Non-Functional Requirements

| Requirement | Status | Relevant files | Evidence | Remaining work |
|---|---|---|---|---|
| NFR-01 Security | Partial | `.gitignore`, `backend/app/config.py`, `backend/app/main.py`, `backend/tests/test_database.py`, `docs/05-architecture.md` | `.env` is ignored; the database password uses `SecretStr`; tests verify password masking and sanitized database errors. | Implement secure OAuth token storage and ensure future logs/errors redact sensitive content. |
| NFR-02 Privacy | Partial | `backend/app/classification.py`, `backend/app/local_model.py`, `docs/decisions/001-ai-provider-strategy.md`, `docs/decisions/002-ai-api-budget.md`, `docs/decisions/007-data-retention.md` | No external provider is enabled. The adapter loads only a user-provided local model with network downloads and remote code disabled; classification diagnostics exclude email content and secrets. | Review any future provider before implementation; test privacy and data-retention controls end-to-end before processing real mail. |
| NFR-03 Reliability | Partial | `backend/app/database.py`, `backend/app/classification_jobs.py`, `backend/app/classification_worker.py`, `backend/app/main.py`, `database/migrations/001_initial_schema.sql` | Classification uses `SKIP LOCKED`, idempotent message/job creation, bounded retries, failure records, lock heartbeats, and stale-job recovery. | Implement Gmail sync retries, history-gap recovery, daily reconciliation, and production DB monitoring; apply migration 005 only after approval. |
| NFR-04 Accuracy | Not Started | `backend/app/evaluation.py`, `backend/tests/test_classification.py`, `docs/03-label-guide.md`, `docs/02-requirements.md` | A checksum/schema-gated evaluator computes urgent precision/recall, LOW accuracy, response F1, deadline exact match, invented-deadline counts, latency, and RSS. There are no approved frozen datasets or measured project results. | Complete Phase 2 labeling/freezing, obtain the approved local model, run and review the evaluation, and verify acceptance thresholds before enabling classification. |
| NFR-05 Performance | Not Started | `docs/02-requirements.md`, `backend/app/classification_worker.py`, `backend/app/evaluation.py` | A background worker is integrated, but no project latency/resource measurements exist because the frozen datasets and local model are absent; no dashboard exists. | Measure local inference latency/resources on frozen data and ensure stored messages remain accessible independently of classification. |
| NFR-06 Maintainability | Partial | `backend/app/classification.py`, `backend/app/classification_jobs.py`, `backend/app/classification_worker.py`, `backend/app/evaluation.py`, `backend/app/local_model.py`, `backend/tests/test_classification_integration.py` | Classification, persistence, lifecycle worker, local inference, and evaluation are separated and covered by unit and PostgreSQL temporary-schema integration tests. | Apply/verify migration 005 only after rollout approval; test against the actual migrated schema and later Gmail sync implementation. |
| NFR-07 Cost control | Partial | `backend/app/local_model.py`, `backend/app/evaluation.py`, `backend/requirements-local-ai.txt`, `docs/decisions/002-ai-api-budget.md` | Only an offline local provider can be instantiated; evaluation refuses non-local providers. The $0 API budget remains in force. | Continue to prevent external API usage and verify local model resource requirements before selecting weights. |

## Verified Database and Backend State

- At the previous configuration audit, `HEAD` was `760d20c`; the current source checkout had no unrelated changes before this fix. The user-owned `web-group/` directory was not read or modified.
- Root and backend `.env` files were inspected without printing values. Their client IDs initially differed; the root client ID was aligned with the backend config without changing the secret or redirect URI. A current safe check confirms both files match for client ID, client secret, and redirect URI, the effective settings load from root `.env`, and no OAuth process-environment overrides are present in the current shell. Both files remain ignored by Git.
- The configured redirect is the expected loopback callback, and local authorization requests use the exact configured client ID and `gmail.readonly` scope. Google Cloud Console client validity and a live authorization exchange were not verified.
- At the previous audit, Docker Desktop’s Linux engine was unavailable. The root `POSTGRES_PASSWORD` was configured with a placeholder and was not changed. No Docker service was started and no database migration or volume operation was performed during that audit.
- A previous audit's `GET /health/database` returned HTTP 200 and executed `SELECT 1`; database availability was not checked during this OAuth client correction.
- Previous read-only PostgreSQL catalog queries confirmed 11 public tables, 10 indexes named with the migration's `idx_` prefix, and the `vector` extension.
- No migration was rerun and no database schema or volume was changed during this audit.
- Automated database tests now cover environment parsing, URL/password masking, invalid port input, successful `SELECT 1`, and sanitized SQLAlchemy failures.
- OAuth tests cover refresh-token encryption, tamper rejection, refresh use of the decrypted stored token, and callback persistence of Fernet ciphertext that decrypts with the configured key; they also assert tokens/secrets are absent from API responses and captured logs. Other coverage includes readonly scope generation, state/browser-bound PKCE continuity, CSRF state generation, same-browser cookie binding, stage-specific callback diagnostics, missing/invalid/expired state, origin mismatch rejection, and migration shape.
- The diagnosed code-exchange defect was loss of the PKCE verifier: `google-auth-oauthlib` generates one for the authorization URL by default, but the callback created a new `Flow` without that verifier. The fix supplies the same reproducibly derived verifier to both flows. Diagnostic warnings now use Uvicorn's configured `uvicorn.error` logger; tests verify stage/type-only output and the default logger configuration.
- The complete backend unittest suite now contains 97 tests and passes, including PostgreSQL-backed end-to-end worker tests using rolled-back temporary tables for message persistence/enqueueing, result storage, duplicate suppression, database retries/dead letters, and interrupted-job recovery. It also covers FastAPI lifespan, heartbeat-failure cancellation, migration gating, local-model fallback, and the earlier OAuth/database tests. These integration fixtures do not use Gmail data or establish classifier accuracy.
- Migration `002_oauth_state.sql` was applied to the live Docker PostgreSQL database and `oauth_authorization_states` was verified in the public schema.
- Migration `003_oauth_browser_binding_and_account_guard.sql` was applied and live-checked. It adds `browser_binding_hash`, callback indexing, and a unique partial index allowing only one active Gmail account.
- Migration `004_oauth_binding_not_null.sql` was applied and live-checked. It invalidates binding-less legacy state rows and enforces a non-null 64-character hexadecimal browser-binding hash.
- Migration `005_classification_results.sql` was added for Phase 3 persistence but has not been applied. No database or volume was changed for the Phase 3 work.
- A read-only live catalog check on December 2, 2026 confirmed the six baseline message/job tables exist, all Phase 3 result columns and the active-job unique index are absent, and no active/duplicate classification jobs exist. The database has no `schema_migrations` or `alembic_version` table; migration state is checked from the actual schema, not a ledger. The worker therefore pauses before claiming jobs until migration 005 is present.
- No frozen development/evaluation/challenge datasets or pretrained local model weights are present. Optional local AI dependencies are isolated in `backend/requirements-local-ai.txt`; no model weights were downloaded.
- The FastAPI `TestClient` emits a Starlette/httpx deprecation warning in this environment; it did not fail the health check.
- `README.md` still marks PostgreSQL setup incomplete, although the database and applied schema were verified during this audit. This progress report records the verified status.

## Human and External-Service Gates

1. In Google Cloud Console, create/configure the project, enable Gmail API, use only `gmail.readonly`, and create the OAuth client.
2. Authorize the app and confirm token refresh and revocation behavior. Do not share or commit OAuth secrets.
3. Before any external AI use, identify a candidate provider, review its current no-training and retention terms, and record approval. The approved budget remains $0; a provider choice does not authorize paid usage.

## Next Gate

The next project gate is human Google Cloud OAuth setup.

1. In Google Cloud Console, create or select a project and enable the **Gmail API**.
2. Configure the OAuth consent screen for one external test user if required by Google.
3. Add no Gmail scope manually except `https://www.googleapis.com/auth/gmail.readonly`.
4. Create a **Web application** OAuth client.
5. Add `http://127.0.0.1:8000/oauth/google/callback` as an authorized redirect URI.
6. Compare the root `.env` client ID and its paired secret locally with the same Web OAuth client in Google Cloud Console; do not share either value. Confirm the exact authorized redirect URI is `http://127.0.0.1:8000/oauth/google/callback`.
7. Generate a Fernet key locally with:
   `C:\Users\hp\Desktop\MessageMind-AI\backend\.venv\Scripts\python.exe -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`
8. Keep `.env`, client secrets, and generated tokens out of Git and chat.
9. Ensure PostgreSQL is reachable and verify `/health/database`; do not rerun already-applied migrations.
10. Start the backend, then in the browser that will complete authorization navigate directly to `http://127.0.0.1:8000/oauth/google/start` (or the configured callback origin with `/oauth/google/start`). The route sets the browser-bound cookie and redirects to Google. Do not start through PowerShell or another HTTP client and open its authorization URL in a separate browser.
11. Verify token refresh and `POST /oauth/google/revoke`, then reconnect and confirm the same primary Gmail address.

The migration and OAuth implementation have been verified locally. Real Google authorization, refresh, and revocation are not verified until you complete these steps. Do not start Gmail synchronization or external AI processing until this gate is passed. A provider for AI remains separately unapproved and the API budget remains $0.
