# MessageMind AI — Project Roadmap

**Last updated:** December 3, 2026

**Current phase:** Phase 0 — Definitions, policy, and OAuth

## Project Goal

Build a personal, read-only Gmail assistant that synchronizes recent email, identifies priority and required actions, extracts evidence-backed deadlines, and presents the results in a dashboard.

## Phase Overview

| Phase | Goal | Status |
|---|---|---|
| 0 — Definitions, policy, and OAuth | Settle project rules, privacy requirements, and verified Gmail authorization. | In progress; the user reports successful authorization, but the current account cannot be independently checked because PostgreSQL is unavailable. |
| 1 — Gmail synchronization and database | Connect Gmail read-only, store messages, and synchronize reliably. | Partial; synchronization code, authenticated queue/status APIs, and mocked/PostgreSQL temporary-schema tests exist, but real Gmail synchronization has not been run. |
| 2 — Evaluation datasets | Create and label development and frozen evaluation datasets. | Not started. |
| 3 — Rules + LLM | Implement and evaluate classification behind a provider-independent interface. | Partial implementation; frozen-data evaluation and runtime integration remain blocked on prerequisites. |
| 4 — State model and dashboard | Build the urgency engine and React interface. | Partial; React shell and authenticated sync controls exist, but inbox/detail/state/VIP APIs and UI remain incomplete. |
| 5 — Personalization | Evaluate retrieval-based personalization using local embeddings. | Not started. |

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
- The user reports successful OAuth authorization with `gmail.readonly`; account verification could not be completed because the current database connection was refused.
- Phase 1 now includes an explicit sync-queue endpoint, encrypted-token refresh use, 90-day backfill, paginated Gmail History API updates, daily reconciliation, expired-history recovery, retry/status handling, and idempotent message/thread persistence connected to classification jobs. Verification used synthetic Gmail responses and PostgreSQL temporary tables only; no real Gmail request was made.
- The React frontend builds. Settings can read authenticated sync status and queue a sync. Inbox, message detail, action-state, and VIP data remain unavailable until their APIs and UI are implemented.
- Phase 3 includes a provider-independent interface and an optional local model adapter/evaluator; no external provider is configured or enabled. The approved policy still permits a qualifying free provider conditionally. Migration 005 remains unapplied; no frozen datasets or local model weights are available, so no project evaluation results exist. Explicit local data deletion is implemented and supports both the baseline schema and the optional classification-evidence columns. See [Phase 3 notes](phase-3-classification.md) and [development progress](development-progress.md).
- A parameterized Docker Compose VPS stack now defines Caddy HTTPS, backend, frontend, and PostgreSQL services. It has not been built or started because Docker is unavailable; a public hostname, Google redirect registration, schema preflight, and encrypted-backup plan remain. The live database connection was refused during the latest audit, so this checkout is not yet deployment-ready. See [the VPS deployment guide](deployment.md).

## Next Step

Restore PostgreSQL availability, independently verify the user-reported active OAuth account, and complete the remaining Phase 0 review before starting a real mailbox sync. No provider-specific review is claimed; complete one before enabling an external provider. Explicit local-data deletion is implemented but has not been run against the application database; PostgreSQL integration tests were skipped without a dedicated test database. Real Gmail synchronization and Phase 3 classification have not been verified. Select a deployment target before adding production container/proxy configuration. Keep the AI API budget at $0.
