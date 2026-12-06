# MessageMind AI — Project Roadmap

**Last updated:** December 6, 2026

**Current phase:** Phase 0 — Definitions, policy, and OAuth

## Project Goal

Build a personal, read-only Gmail assistant that synchronizes recent email, identifies priority and required actions, extracts evidence-backed deadlines, and presents the results in a dashboard.

## Phase Overview

| Phase | Goal | Status |
|---|---|---|
| 0 — Definitions, policy, and OAuth | Settle project rules, privacy requirements, and verified Gmail authorization. | **Partial.** Decisions and OAuth protections are implemented and tested. Current database health, connected-account state, and current OAuth configuration could not be independently verified; provider privacy review is outstanding. |
| 1 — Gmail synchronization and database | Connect Gmail read-only, store messages, and synchronize reliably. | **Partial.** Backfill, history sync, queue/retry/recovery, persistence, and status code have mocked coverage. No real Gmail sync was performed; current PostgreSQL health is unavailable and database integration tests are skipped without a dedicated test URL. |
| 2 — Evaluation datasets | Create and label development and frozen evaluation datasets. | **Not started.** No project datasets or frozen labels are present. |
| 3 — Rules + LLM | Implement and evaluate classification behind a provider-independent interface. | **Partial.** Rules, a provider protocol, optional local adapter, worker, evidence checks, and evaluator exist. No frozen datasets, model weights, or project evaluation results are available. Migration 005's current database state could not be verified. |
| 4 — State model and dashboard | Build the urgency engine and React interface. | **Partial.** Dashboard shell, health display, and Settings sync status/queue are connected. Inbox and VIP are unavailable placeholders; message, detail, action-state, and VIP APIs/UI are absent. |
| 5 — Personalization | Evaluate retrieval-based personalization using local embeddings. | **Not started.** No embedding storage or retrieval implementation exists. |

## Settled Decisions

The approved decisions are recorded in [the Phase 0 decision log](decisions/000-phase0-decision-log.md).

| Decision | Approved choice |
|---|---|
| AI provider approach | Provider-independent interface. A qualifying free external provider is conditionally permitted; use a local model if none qualifies. The user confirmed the conditional external approach on November 30, 2026; no provider is approved. |
| Monthly AI API budget | $0 USD. Paid usage and automatic upgrades are prohibited. |
| Gmail backfill | Up to 90 days initially. |
| VIP senders | University, internship, work, and personal contacts; VIP status alone never makes a message urgent. |
| Notifications | Dashboard only. |
| Gmail aliases | Primary Gmail address only. |
| Data retention | Store email and embeddings locally; encrypt backups and provide explicit deletion. |

The monthly AI API budget is $0; paid use and automatic upgrades are prohibited. Before using a free external provider, verify that its terms explicitly prohibit training on submitted inputs and review and accept its documented retention period. If no provider qualifies, use a local model. Keep the AI layer provider-independent, send only necessary email content, never send credentials, tokens, or unrelated metadata, and keep embeddings local. Benchmark one local pretrained model during Phase 3.

## Phase 0 — Acceptance Checklist

- [x] Define URGENT, NORMAL, and LOW in the [label guide](03-label-guide.md).
- [x] Define the five independent message-state dimensions in the [data dictionary](04-data-dictionary.md).
- [x] Record the seven project decisions, including the $0 budget and 90-day backfill.
- [x] Document the conditional provider policy, $0 budget, local fallback, and local-only embeddings. No provider is approved.
- [ ] Before enabling any external provider, review its no-training terms, documented retention, and zero-cost terms.
- [ ] Independently verify Google Cloud client, consent, and redirect configuration without exposing credentials.
- [x] Backend code and tests enforce the exact `gmail.readonly` scope and cover OAuth state, browser binding, and PKCE.
- [x] Backend code and tests cover Fernet encryption of refresh tokens at rest.
- [x] Document the user's report of successful authorization and the reported account address; do not treat it as an independent database check.
- [ ] Independently verify that the reported account is active in the backend.
- [x] Record the historical December 2 live refresh check and application revocation for the then-active account; it was subsequently disconnected. These results do not verify the currently reported connection.
- [ ] Document the verified current OAuth configuration without recording secrets.
- [x] Document local retention, explicit deletion policy, disconnect behavior, and logging exclusions.
- [x] Implement and test explicit deletion of stored local email and associated derived data; see Decision 007 and development progress.

Phase 0 remains incomplete until the current reported account state and OAuth configuration are independently verified and the remaining privacy/OAuth review is recorded. Do not start Gmail synchronization before this gate. External AI use additionally requires provider-specific approval; no provider has been evaluated or approved.

## Current Implementation Snapshot

- Initial PostgreSQL schema and Docker Compose configuration exist.
- A minimal FastAPI application and its dependencies exist.
- The user previously reported successful OAuth authorization with `gmail.readonly`; current account verification could not be completed because the database health query returned unavailable on December 6, 2026.
- Phase 1 now includes an explicit sync-queue endpoint, encrypted-token refresh use, 90-day backfill, paginated Gmail History API updates, daily reconciliation, expired-history recovery, retry/status handling, and idempotent message/thread persistence connected to classification jobs. Verification used synthetic Gmail responses and PostgreSQL temporary tables only; no real Gmail request was made.
- The React frontend production build passes. Settings can read authenticated sync status and queue a sync. Inbox and VIP pages are placeholders; message detail, action-state, VIP data, disconnect, and deletion controls are not available in the UI.
- Phase 3 includes rules, a provider-independent interface, an optional local adapter, worker, and evaluator; no external provider is enabled. No frozen datasets, local model weights, or project evaluation results are available. Migration 005 exists in source, but the current live schema could not be checked. Local deletion is implemented and mocked-tested; it was not run against application data. See [Phase 3 notes](phase-3-classification.md) and [development progress](development-progress.md).
- Compose syntax validates with a temporary process-only `APP_DOMAIN` placeholder. No real domain is configured. Docker is not running; no containers were built or started. The configured database health check returned unavailable. This checkout is not deployment-ready. See [the VPS deployment guide](deployment.md) and [the full project audit](project-audit.md).

## Next Step

Restore PostgreSQL availability and verify the current OAuth account/configuration before any real mailbox sync. Complete the Phase 0 privacy review. Create and freeze Phase 2 datasets before evaluating Phase 3; then implement missing Phase 4 APIs/UI and Phase 5 personalization. Configure the deployment hostname and encrypted backup plan. Keep the AI API budget at $0.
