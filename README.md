
# MessageMind AI

An AI-powered personal email triage assistant that helps users understand, organize, and prioritize Gmail messages.

## Project Overview

MessageMind AI analyzes Gmail messages and helps identify:

- Email priority: URGENT, NORMAL, or LOW
- Whether a response is required
- Deadlines and relevant dates
- Whether an action is still open or completed
- Important messages that need attention

## Technology Stack

**Frontend**
- React
- TypeScript

**Backend**
- Python
- FastAPI

**Database**
- PostgreSQL
- pgvector

**Development Tools**
- Git and GitHub
- Docker and Docker Compose

## Project Structure

```text
MessageMind-AI/
├── backend/
├── frontend/
├── database/
├── docs/
│   └── decisions/
├── evaluation/
├── docker-compose.yml
└── README.md
```

## Important Project Decisions

- Gmail-only integration for v1.
- Read-only Gmail access.
- Gmail API scope: `gmail.readonly`.
- Initial email backfill: 90 days.
- AI API budget: $0 per month.
- Dashboard-only notifications.
- No sending, replying, archiving, or modifying emails.
- Email embeddings remain local.

## Current Development Status

- [x] Phase 0 project documentation prepared.
- [x] Seven major project decisions documented.
- [x] Development tools checked.
- [x] Docker Engine verified.
- [x] Docker Compose configuration created.
- [x] PostgreSQL database setup.
- [ ] Google Cloud OAuth setup and live authorization verification.
- [x] Gmail OAuth backend scaffolding and encrypted refresh-token storage.
- [ ] Gmail synchronization implementation.
- [ ] AI classification implementation.
- [ ] Dashboard implementation.

## Development Principle

MessageMind AI is designed to help users manage email more effectively while preserving user control, privacy, and read-only access.
