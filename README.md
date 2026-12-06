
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

**Audit date: December 6, 2026.** The repository has substantial backend and
frontend implementation, but it is **not ready for production deployment or
real mailbox sync**. Phase completion requires live/configuration gates as well
as code.

- Phase 0 OAuth protections and Phase 1 Gmail sync logic are implemented and
  have mocked coverage. The configured database health check is currently
  unavailable, the account and live schema cannot be verified, and no real
  Gmail synchronization was performed in this audit.
- The React + TypeScript app builds. Dashboard health checks and Settings sync
  status/queue actions are connected. Inbox, message detail, action-state, VIP
  management, disconnect, and local-deletion controls are not implemented in
  the UI; unavailable pages do not fabricate records.
- Phase 2 datasets are absent. Phase 3 rules, worker, provider interface, and
  evaluator exist, but no project accuracy results are available. Migration
  005's current application state could not be checked because PostgreSQL is
  unavailable. Phase 5 personalization is not implemented.
- Current checks: 150 backend tests ran: 138 passed and 12 PostgreSQL
  integration tests skipped; the frontend production build passed; `pip check`
  passed. The frontend has no test script. Browser automation was unavailable.
- Compose syntax validated with a temporary process-only `APP_DOMAIN` value;
  the actual domain is not configured. Docker is not running in this
  environment.

See the [full project audit](docs/project-audit.md), [development progress](docs/development-progress.md), and [VPS deployment guide](docs/deployment.md). Passing tests or a frontend build does not establish deployment readiness. The $0 AI API budget and Gmail `gmail.readonly` scope remain in force.

## Development Principle

MessageMind AI is designed to help users manage email more effectively while preserving user control, privacy, and read-only access.
