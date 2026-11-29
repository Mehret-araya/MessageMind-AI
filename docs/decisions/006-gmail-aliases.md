# Decision 006 — Gmail Email Aliases

**Status:** Accepted  
**Phase:** 0  
**Date:** November 28, 2026

## 1. Decision

MessageMind AI v1 will use only the user's primary Gmail address for sender identity and reply detection.

## 2. Implementation Rules

- Identify the primary Gmail address from the authenticated Gmail account.
- Use this address when identifying messages sent by the user.
- Use sent messages to support reply detection.
- Do not configure additional email aliases in v1.
- Do not assume that an unrecognized sender address belongs to the user.

## 3. Rationale

- Simplifies sender identification.
- Reduces reply-detection complexity.
- Keeps the initial implementation focused.
- Makes testing and evaluation more manageable.

## 4. Future Consideration

Support for additional Gmail aliases may be added in a future version.

**Approved identity scope: Primary Gmail address only.**