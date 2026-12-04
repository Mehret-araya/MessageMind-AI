# MessageMind AI — Phase 0 Decision Log

**Project:** MessageMind AI
**Phase:** 0 — Definitions, Policy and OAuth
**Decision date:** November 28, 2026
**Status reconciled:** December 3, 2026

## Decision Summary

| ID | Decision | Approved choice |
|---|---|---|
| 001 | AI provider strategy | Provider-independent interface; qualifying free external API is conditional; use a local model if none qualifies |
| 002 | Monthly AI budget | $0 USD; no paid AI API usage |
| 003 | Gmail backfill | 90 days |
| 004 | VIP senders | University, internships, work and personal |
| 005 | Notifications | Dashboard only |
| 006 | Gmail aliases | Primary Gmail address only |
| 007 | Data retention | Local email storage, encrypted backups and explicit deletion policy |

## User Confirmation

On November 30, 2026, the user confirmed the conditional external API approach. This does not approve a provider or change the $0 monthly budget. Any external provider must meet Decision 001 and Decision 002 before use. If no provider qualifies, use a local model. Embeddings always remain local.

## Combined Privacy and Security Rules

1. No paid AI API requests or automatic paid upgrades are permitted.
2. Before using a free external provider, verify that its terms prohibit training on submitted inputs and review and accept its documented retention period.
3. Use a provider-independent AI interface. Benchmark one local pretrained model during Phase 3.
4. Send only the email content needed for an approved classification request. Never send OAuth tokens, credentials, or unrelated metadata.
5. Gmail access is limited to the exact `gmail.readonly` scope; the application must not send, modify, archive, delete, label, or mark Gmail messages as read.
6. Encrypt refresh tokens at rest. Preserve OAuth state, browser binding, and PKCE protections.
7. Store email content locally. Gmail disconnection stops synchronization but does not silently delete stored messages. The user must have an explicit local-data deletion option.
8. Never log credentials, OAuth tokens, or message bodies.

## Reconciled OAuth and Implementation Status — December 3, 2026

- The user reports completing OAuth authorization with `gmail.readonly`. The account state in PostgreSQL has not been independently checked during this documentation update.
- The backend and tests enforce the exact readonly scope, Fernet-encrypt refresh tokens, and cover OAuth state, browser binding, and PKCE protections. These implementation/test results do not independently verify the user's current connected-account state or establish long-term token validity.
- A prior progress entry records a live refresh and revocation for the then-active account on December 2; that account was subsequently disconnected. Do not treat that historical result as verification of the currently reported connection.
- No external AI provider has been selected, reviewed, approved, or configured. No provider privacy review or evaluation is claimed.
- The initial retention review found no deletion endpoint. That gap was addressed by the explicit authenticated local-data deletion operation documented in Decision 007; its tests use synthetic state and it has not been run against the application database.
- The OAuth disconnect endpoint marks the Gmail account inactive and clears its stored encrypted refresh token; it does not delete message records.

## Historical Status at the Initial Decision Date

The November 28, 2026 log recorded Google Cloud setup, OAuth authorization, and token behavior as pending. Those checkboxes described the initial state and are superseded by the implementation and user-reported status above; they are not evidence that the current account has been independently verified.

## Remaining Work

- [ ] Independently verify that the user-reported account is active in the backend, without exposing its address or any credentials in logs.
- [ ] Document the verified OAuth client and redirect configuration without recording secrets; Google Cloud Console configuration has not been independently verified in this review.
- [ ] Before enabling any external AI provider, review and accept its current no-training and retention terms and confirm its use cannot incur charges.
- [x] Implement and unit-test the explicit local-data deletion capability required by Decision 007. PostgreSQL temporary-schema integration coverage remains outstanding; no real account data has been deleted.
- [ ] Complete the Phase 0 privacy/OAuth review and record the evidence without claiming current token refresh, revocation, or long-term validity unless tested against the current connection.

**Phase 0 is not complete.** The decisions are documented, but current account state and some implementation/configuration evidence remain unverified. Local-data deletion is implemented; its PostgreSQL execution has not been integration-tested.
