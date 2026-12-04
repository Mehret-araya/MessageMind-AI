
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

Implementation is in progress; this repository is **not ready for production
deployment**.

- Phase 0 decisions, read-only OAuth code, encrypted refresh-token storage, and
browser-session protections are implemented. The current OAuth account cannot
be verified because PostgreSQL is unavailable in this environment.
- Phase 1 Gmail synchronization, background queueing, retry/recovery, and
status APIs are implemented and covered by synthetic tests. Real Gmail sync
has not been verified.
- The React + TypeScript frontend builds. Settings can show authenticated sync
status and queue a sync; inbox, message detail, manual state, and VIP APIs/UI
are still incomplete.
- Phase 3 classification is partial. Migration 005, frozen evaluation data,
local model weights, and measured evaluation results are outstanding.
- Phase 2 evaluation datasets and Phase 5 personalization are not implemented.
- A Docker Compose VPS stack has been added for Caddy HTTPS, the backend,
  frontend, and PostgreSQL. It has not been built or started because Docker is
  unavailable in the current environment. A public hostname, Google redirect
  registration, schema preflight, and encrypted-backup setup are still needed.
- Live PostgreSQL connection checks fail in the current environment.
  Container and live database behavior therefore have not been verified.

See [the VPS deployment guide](docs/deployment.md). Do not treat passing unit
tests or a successful frontend build as deployment approval. Complete the
documented OAuth, database/migration, dataset, API/UI, and public-hostname
gates first. The approved $0 AI API budget and Gmail `gmail.readonly` scope
remain in force.

## Development Principle

MessageMind AI is designed to help users manage email more effectively while preserving user control, privacy, and read-only access.
