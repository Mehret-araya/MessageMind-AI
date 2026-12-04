# Decision 007 — Email Data Retention

**Status:** Accepted  
**Phase:** 0  
**Date:** November 28, 2026

## 1. Decision

MessageMind AI v1 will store email content and embeddings locally in its PostgreSQL database while the user continues using the application.

## 2. Data Storage Rules

### Email Content
- Store message subjects and bodies locally.
- Store sender information and Gmail message/thread identifiers.
- Keep received and sent messages to support reply detection.
- Do not automatically delete stored email bodies after 90 or 365 days.

### Embeddings
- Generate and store embeddings locally using PostgreSQL with pgvector.
- Never send embeddings to the external LLM provider.

### Backups
- Encrypt database backups.
- Restrict access to backup files.
- Never include credentials, OAuth tokens, or message bodies in application logs.

## 3. Deletion Policy

- The authenticated user can permanently delete locally stored Gmail data with
  `POST /privacy/gmail-data/delete`. The browser must send the exact configured
  frontend `Origin`, the `X-MessageMind-Action: delete-local-gmail-data` header,
  a valid short-lived OAuth-derived browser session, and the exact confirmation
  phrase `DELETE MY LOCAL GMAIL DATA`.
- Deletion is a single database transaction. It removes the account's stored
  messages and threads, cascading analysis, action states, and corrections;
  explicitly removes associated processing errors, AI usage events, sync state,
  VIP senders, and synchronization/classification jobs.
- The account row and its encrypted refresh token are preserved. The account is
  marked inactive and its last-sync timestamp is cleared so workers cannot
  resynchronize it. This operation does not revoke OAuth with Google. The user
  can separately use the same-origin, session-authenticated
  disconnect/revocation operation, which clears the stored token after Google
  revocation succeeds.
- Evidence text and source references in analyses for other messages are also
  cleared when they refer to a message being deleted.
- Gmail disconnection stops synchronization but does not silently delete
  existing application data.
- There is currently no embeddings table. Any future message-derived embedding
  storage must be included in this operation before it is enabled.

Deleting local data does not delete anything from Gmail. Reconnecting the
preserved account and explicitly requesting synchronization can import messages
again.

## 4. External AI Privacy

External AI processing must follow Decision 001:

- No provider training on submitted inputs.
- Documented and acceptable data retention.
- Minimum necessary email content only.
- Never transmit Gmail credentials or OAuth tokens.

## 5. Rationale

- Preserves historical context for classification and reply detection.
- Supports retrieval-based personalization.
- Avoids unexpected loss of useful email information.
- Gives the user control over deletion.

## 6. Future Consideration

A configurable retention period may be introduced in a future version.

**Approved policy:** Local email and embedding storage, encrypted backups and explicit deletion.

## 7. Implementation Status

The explicit local deletion endpoint and transactional operation are implemented
in `backend/app/main.py` and `backend/app/local_data.py`. The OAuth callback
issues a 15-minute signed, HttpOnly browser session in
`backend/app/session_auth.py`; deletion also requires same-origin and explicit
confirmation checks. Tests cover account isolation, associated-data cleanup,
worker race handling, idempotency, authorization, confirmation, and rollback
using an isolated fake database session, including schemas with and without
the optional classification-evidence columns. No deletion was run against the
application database or a real Gmail account; PostgreSQL temporary-schema
integration coverage remains outstanding.