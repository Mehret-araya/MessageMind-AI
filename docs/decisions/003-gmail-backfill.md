# Decision 003 — Gmail Backfill Period

**Status:** Accepted  
**Phase:** 0  
**Date:** November 28, 2026

## 1. Decision

MessageMind AI v1 will initially synchronize up to **90 days of Gmail history**.

## 2. Implementation Rules

- Import messages from the previous 90 days during initial synchronization.
- Include both received and sent messages.
- Preserve Gmail message IDs and thread IDs.
- Store messages individually and link them to their corresponding threads.
- After initial backfill, use Gmail History API synchronization to detect changes.
- Prevent duplicate message records.
- Implement recovery and reconciliation procedures for synchronization gaps.

## 3. Rationale

- Reduces initial synchronization time.
- Limits database storage requirements.
- Reduces the amount of historical email content requiring processing.
- Provides sufficient recent context for the initial v1 implementation.

## 4. Future Consideration

The backfill period may be increased in a future version if additional historical data becomes necessary.

**Approved initial backfill period: 90 days.**