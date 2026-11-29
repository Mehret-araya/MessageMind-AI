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
- Do not include credentials or OAuth tokens in application logs.

## 3. Deletion Policy

- Provide an explicit way for the user to delete stored email data.
- Delete associated embeddings when their source messages are deleted.
- Clearly document what deletion removes.
- Gmail disconnection stops synchronization but does not silently delete existing application data.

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