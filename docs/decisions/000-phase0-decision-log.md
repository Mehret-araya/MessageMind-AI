# MessageMind AI — Phase 0 Decision Log

**Project:** MessageMind AI  
**Phase:** 0 — Definitions, Policy and OAuth  
**Date:** November 28, 2026

## Decision Summary

| ID | Decision | Approved choice |
|---|---|---|
| 001 | AI provider strategy | Conditional external API; local model evaluation in Phase 3 |
| 002 | Monthly AI budget | $0 USD |
| 003 | Gmail backfill | 90 days |
| 004 | VIP senders | University, internships, work and personal |
| 005 | Notifications | Dashboard only |
| 006 | Gmail aliases | Primary Gmail address only |
| 007 | Data retention | Local storage, encrypted backups and explicit deletion |

## User Confirmation

On November 30, 2026, the user confirmed the conditional external API approach for v1. This does not approve a specific provider or change the $0 monthly API budget. A provider may only be used after its privacy and retention terms are reviewed and it can be used without incurring charges.

## Important Combined Rules

1. No paid AI API requests are permitted under the $0 budget.
2. A free external provider must satisfy every privacy condition in Decision 001.
3. If no suitable free provider exists, evaluate local AI processing.
4. Embeddings must always remain local.
5. VIP status alone must never make a message URGENT.
6. Gmail synchronization must never modify or send messages.
7. Message bodies and embeddings must be deleted according to the explicit deletion policy.

## Outstanding Phase 0 Work

- [ ] Create Google Cloud project.
- [ ] Enable Gmail API.
- [ ] Configure OAuth consent screen.
- [ ] Configure Gmail readonly scope.
- [ ] Create OAuth client credentials.
- [ ] Test Gmail authorization.
- [ ] Verify token refresh and revocation behavior.
- [ ] Record the final OAuth configuration.

## Current Status

Seven project decisions have been selected and documented.

Google Cloud OAuth configuration is postponed and remains incomplete.

Only initial database and backend scaffolding exist. Gmail OAuth, synchronization, classification, and the dashboard have not been implemented.

**Phase 0 is not yet complete.**