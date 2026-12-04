# MessageMind AI — System Architecture

**Version:** 1.0

## 1. Architecture Overview

MessageMind AI uses a modular monolithic architecture with PostgreSQL-backed background workers and one PostgreSQL database.

## 2. Main Components

### Frontend — React + TypeScript
Responsibilities:
- Display the email dashboard.
- Show message priority and deadlines.
- Display read status and action completion.
- Allow the user to correct classifications.
- Display synchronization and system health.

### Backend — Python + FastAPI
Responsibilities:
- Handle application API requests.
- Manage Gmail authentication.
- Coordinate email synchronization.
- Manage AI classification.
- Calculate message priority.
- Manage user corrections.

### Gmail Integration
Responsibilities:
- Authenticate through Google OAuth.
- Retrieve messages using Gmail API.
- Synchronize new messages and changes.
- Retrieve sent messages for reply detection.
- Preserve Gmail read status without changing it.

### AI Processing
Responsibilities:
- Apply deterministic filtering rules.
- Use a provider-independent interface for pretrained-model inference.
- Use a local model if no qualifying external provider is available.
- Extract intent, response requirements and deadlines.
- Return structured JSON.
- Validate extracted deadline evidence.
- Keep embeddings local.

An external API is conditional, not required. The monthly AI API budget is $0; paid use and automatic upgrades are prohibited. A free provider may only be enabled when its terms explicitly prohibit training on submitted inputs and its documented retention period has been reviewed and accepted. Send only the email content necessary for the approved request, never credentials, tokens, unrelated metadata, or embeddings. Benchmark one local pretrained model during Phase 3.

### Database — PostgreSQL + pgvector
Responsibilities:
- Store messages and thread relationships.
- Store extracted facts and message states.
- Store synchronization history.
- Store processing jobs and errors.
- Store user corrections and future retrieval embeddings.

### Background Worker
Responsibilities:
- Process Gmail synchronization jobs.
- Process AI classification jobs.
- Retry temporary failures.
- Record failed jobs for review.

## 3. High-Level Data Flow

1. The user connects Gmail through OAuth.
2. The backend retrieves messages from Gmail.
3. Messages are stored in PostgreSQL.
4. The background worker processes messages.
5. Rules filter messages that do not need AI analysis.
6. The provider-independent AI layer extracts relevant information from eligible messages using a local model or, only after approval, a qualifying free external provider.
7. The backend validates the extracted information.
8. The priority engine calculates current priority.
9. The frontend displays the results.

## 4. Architecture Diagram

```text
                 USER
                   |
                   v
          REACT + TYPESCRIPT
              FRONTEND
                   |
                   v
            FASTAPI BACKEND
                   |
          +--------+--------+
          |                 |
          v                 v
     GMAIL API        POSTGRESQL
          |             DATABASE
          |                 |
          v                 v
    EMAIL SYNC         BACKGROUND
                        WORKER
                           |
                    +------+------+
                    |             |
                    v             v
                 RULES     PROVIDER-INDEPENDENT
                                AI INTERFACE
                                /         \
                     LOCAL PRETRAINED   APPROVED FREE
                          MODEL          EXTERNAL API
                                        (CONDITIONAL)
                           |
                           v
                  VALIDATED RESULTS
                           |
                           v
                   PRIORITY ENGINE
                           |
                           v
                    FRONTEND VIEW
```

## 5. Security Principles

- Request only the exact Gmail `gmail.readonly` OAuth scope.
- Encrypt refresh tokens at rest.
- Preserve OAuth state, browser binding, and PKCE protections.
- Never log credentials, OAuth tokens, or message bodies.
- Gmail disconnection stops synchronization but does not silently delete local messages.
- `POST /privacy/gmail-data/delete` provides explicit user-controlled deletion of local Gmail data and associated derived records. It requires a short-lived OAuth-derived browser session, same-origin request checks, and an exact confirmation phrase. The operation preserves the inactive Gmail account row and encrypted refresh token; it does not revoke OAuth with Google. The same browser session can separately use the same-origin, account-scoped revocation endpoint to revoke Google authorization and clear that token.
- Synchronization and classification workers coordinate with deletion so pending or in-flight jobs cannot recreate deleted records. Deletion does not contact Gmail or remove anything from the remote mailbox.
- Keep AI processing separate from Gmail synchronization.
- Never automatically send, delete, archive, label or mark Gmail messages as read.

## 6. Architecture Decision

The v1 system uses a modular monolith rather than microservices because it is a single-user application and does not need distributed service complexity.

**Document status:** Initial architecture specification for MessageMind AI v1.