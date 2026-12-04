# MessageMind AI — Software Requirements Specification

**Version:** 1.0  
**Project:** MessageMind AI  
**Scope:** Personal Gmail AI Assistant

## 1. Project Overview

MessageMind AI is a personal, read-only Gmail assistant that analyzes email messages, identifies their importance, extracts deadlines, and helps the user understand which messages need attention.

## 2. Functional Requirements

### FR-01: Gmail Authentication
The system shall allow the user to connect their Gmail account through Google OAuth using the exact `gmail.readonly` scope only. OAuth state, browser binding, and PKCE protections shall remain enabled.

### FR-02: Email Synchronization
The system shall retrieve email messages from Gmail and synchronize new changes.

### FR-03: Message Storage
The system shall store individual messages and associate them with their Gmail threads in the local PostgreSQL database.

### FR-04: Message Classification
The system shall classify messages into:
- URGENT
- NORMAL
- LOW

### FR-05: Intent Detection
The system shall identify whether a message requires a response or action.

### FR-06: Deadline Extraction
The system shall identify explicit and implied deadlines and preserve supporting evidence.

### FR-07: Dynamic Priority
The system shall recalculate priority when relevant deadlines or completion states change.

### FR-08: Message Dashboard
The system shall display messages with their priority, read status, deadlines, and action state.

### FR-09: Reply Detection
The system shall identify qualifying replies from the user's sent messages in Gmail threads.

### FR-10: Manual Completion
The user shall be able to mark an action as Done or reopen it within MessageMind AI.

### FR-11: Personalization
The system shall store user corrections and evaluate retrieval-based personalization before enabling it.

### FR-12: Monitoring
The system shall report synchronization failures, processing errors, token problems, and API costs.

### FR-13: Local Data Deletion
The system shall provide an explicit way for the user to delete stored email data and associated derived data. Gmail disconnection shall stop synchronization without silently deleting locally stored messages.

## 3. Non-Functional Requirements

### NFR-01: Security
Refresh tokens shall be encrypted at rest. OAuth state, browser binding, and PKCE protections shall be preserved. Credentials, OAuth tokens, and message bodies shall never appear in application logs.

### NFR-02: Privacy
The AI layer shall remain provider-independent. The monthly AI API budget is $0; paid API use and automatic upgrades are prohibited. A free external provider may be used only if its terms explicitly prohibit training on submitted inputs and its documented retention period has been reviewed and accepted. If no provider qualifies, use a local model. Send only the email content necessary for the approved request; never send credentials, tokens, unrelated metadata, or embeddings. Embeddings shall always remain local, and one local pretrained model shall be benchmarked during Phase 3.

### NFR-03: Reliability
Synchronization failures shall be detected and recoverable.

### NFR-04: Accuracy
The AI system shall be evaluated against frozen evaluation datasets.

### NFR-05: Performance
The dashboard shall display stored messages without waiting for every AI classification request to finish.

### NFR-06: Maintainability
The backend shall use modular components with clear responsibilities.

### NFR-07: Cost Control
The monthly AI API budget shall remain $0. No request may incur a charge or automatically upgrade to paid usage.

## 4. Technology Stack

- Frontend: React + TypeScript
- Backend: Python + FastAPI
- Database: PostgreSQL + pgvector
- AI: Rules + pretrained LLM
- Gmail Integration: Gmail API + OAuth
- Background Processing: PostgreSQL job table

## 5. Scope Restrictions

The first version shall:
- Support one user's Gmail account.
- Request only the `gmail.readonly` scope and be read-only with respect to Gmail.
- Exclude Telegram integration.
- Exclude attachment content analysis.
- Exclude custom model training.
- Exclude public multi-user deployment.

## 6. Acceptance Principle

Each functional and non-functional requirement shall have a clear verification method. A feature shall only be considered complete when its relevant acceptance criteria have been successfully verified and documented.

**Document status:** Initial software requirements specification for MessageMind AI v1.