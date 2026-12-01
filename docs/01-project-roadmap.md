# MessageMind AI — Project Roadmap

**Last updated:** November 30, 2026

**Current phase:** Phase 0 — Definitions, policy, and OAuth

## Project Goal

Build a personal, read-only Gmail assistant that synchronizes recent email, identifies priority and required actions, extracts evidence-backed deadlines, and presents the results in a dashboard.

## Phase Overview

| Phase | Goal | Status |
|---|---|---|
| 0 — Definitions, policy, and OAuth | Settle project rules, privacy requirements, and verified Gmail authorization. | In progress; OAuth and privacy review remain. |
| 1 — Gmail synchronization and database | Connect Gmail read-only, store messages, and synchronize reliably. | Not started; initial database and backend scaffolding exist. |
| 2 — Evaluation datasets | Create and label development and frozen evaluation datasets. | Not started. |
| 3 — Rules + LLM | Implement and evaluate classification behind a provider-independent interface. | Not started. |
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
- [ ] Verify authorization with the read-only Gmail scope, token refresh, and revocation behavior.
- [ ] Document the verified OAuth configuration without recording secrets.

Phase 0 is complete only after the privacy review is documented and read-only Gmail authorization, token refresh, and revocation have been verified. Do not start Gmail synchronization or transmit email to an AI provider before these gates are met.

## Current Implementation Snapshot

- Initial PostgreSQL schema and Docker Compose configuration exist.
- A minimal FastAPI application and its dependencies exist.
- Gmail OAuth, Gmail synchronization, AI classification, and the dashboard have not been implemented.

## Next Step

Complete the remaining Phase 0 privacy and OAuth checks. Continue to Phase 1 only after the read-only authorization flow has been verified. Never commit OAuth credentials or tokens.
