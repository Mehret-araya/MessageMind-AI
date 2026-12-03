# MessageMind AI — Project Roadmap

**Last updated:** December 3, 2026

**Current phase:** Phase 0 — Definitions, policy, and OAuth

## Project Goal

Build a personal, read-only Gmail assistant that synchronizes recent email, identifies priority and required actions, extracts evidence-backed deadlines, and presents the results in a dashboard.

## Phase Overview

| Phase | Goal | Status |
|---|---|---|
| 0 — Definitions, policy, and OAuth | Settle project rules, privacy requirements, and verified Gmail authorization. | In progress; the user reports reconnection with the exact read-only scope, while the remaining privacy review and independent account-state verification are pending. |
| 1 — Gmail synchronization and database | Connect Gmail read-only, store messages, and synchronize reliably. | Partial; synchronization code and mocked/PostgreSQL temporary-schema tests exist, but real Gmail synchronization has not been run. |
| 2 — Evaluation datasets | Create and label development and frozen evaluation datasets. | Not started. |
| 3 — Rules + LLM | Implement and evaluate classification behind a provider-independent interface. | Partial implementation; frozen-data evaluation and runtime integration remain blocked on prerequisites. |
| 4 — State model and dashboard | Build the urgency engine and React interface. | Not started. |
| 5 — Personalization | Evaluate retrieval-based personalization using local embeddings. | Not started. |

## Settled Decisions

The approved decisions are recorded in [the Phase 0 decision log](decisions/000-phase0-decision-log.md).

| Decision | Approved choice |
|---|---|
| LLM approach | Conditional external API behind a provider-independent interface. The user confirmed this approach on November 30, 2026; no provider is approved yet. |
| Monthly AI API budget | $0 USD. Paid usage and automatic upgrades are prohibited. |
| Gmail backfill | Up to 90 days initially. |
| VIP senders | University, internship, work, and personal contacts; VIP status alone never makes a message urgent. |
| Notifications | Dashboard only. |
| Gmail aliases | Primary Gmail address only. |
| Data retention | Store email and embeddings locally; encrypt backups and provide explicit deletion. |

An external provider may only be considered after its current data-use, training, privacy, and retention terms are reviewed and a free option is verified. Do not send email content to an unapproved provider. Embeddings remain local.

## Phase 0 — Acceptance Checklist

- [x] Define URGENT, NORMAL, and LOW in the [label guide](03-label-guide.md).
- [x] Define the five independent message-state dimensions in the [data dictionary](04-data-dictionary.md).
- [x] Record the seven project decisions, including the $0 budget and 90-day backfill.
- [x] Confirm the conditional external API approach without approving a provider.
- [ ] Review Google OAuth requirements and identify a provider option whose current privacy terms satisfy the project rules.
- [ ] Create a Google Cloud project, enable the Gmail API, and configure the OAuth consent screen.
- [ ] Create local OAuth client credentials; keep credentials and tokens out of source control and logs.
- [x] User confirmed a successful OAuth callback; the backend enforces the `gmail.readonly` scope.
- [x] Verify token refresh without exposing the stored credential.
- [x] Verify revocation and local disconnect; the user has since reported reconnecting.
- [x] User reports a successful reconnection response with `status: connected` and the exact `gmail.readonly` scope; this implementation did not independently verify account state or contact Gmail.
- [ ] Document the verified OAuth configuration without recording secrets.

Phase 0 is complete only after the privacy review is documented and read-only Gmail authorization, token refresh, and revocation have been verified. Do not start Gmail synchronization or transmit email to an AI provider before these gates are met.

## Current Implementation Snapshot

- Initial PostgreSQL schema and Docker Compose configuration exist.
- A minimal FastAPI application and its dependencies exist.
- The user confirmed the OAuth callback and now reports a successful connected response with `gmail.readonly`; account state was not independently checked during this implementation, so Phase 0 remains incomplete pending the privacy review.
- Phase 1 now includes an explicit sync-queue endpoint, encrypted-token refresh use, 90-day backfill, paginated Gmail History API updates, daily reconciliation, expired-history recovery, retry/status handling, and idempotent message/thread persistence connected to classification jobs. Verification used synthetic Gmail responses and PostgreSQL temporary tables only; no real Gmail request was made.
- The React dashboard exists, but message, detail, action-state, and VIP data remain unavailable until their APIs are implemented.
- Phase 3 includes a FastAPI-lifespan PostgreSQL worker, idempotent enqueue/persistence helpers, retry/recovery handling, deterministic fallback, and a local-only model adapter/evaluator. Migration 005 remains unapplied; no frozen datasets or local model weights are available, so no project evaluation results exist. See [Phase 3 notes](phase-3-classification.md) and [development progress](development-progress.md).

## Next Step

Complete and document the remaining Phase 0 privacy/OAuth review before starting a real mailbox sync. Then use `POST /sync/google` to queue the initial sync and `GET /sync/google/status` to monitor it. Real Gmail synchronization and Phase 3 classification have not been verified; keep external AI disabled and the monthly budget at $0.
