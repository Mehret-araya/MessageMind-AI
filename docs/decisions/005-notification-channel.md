# Decision 005 — Notification Channel

**Status:** Accepted  
**Phase:** 0  
**Date:** November 28, 2026

## 1. Decision

MessageMind AI v1 will use the application dashboard as its only notification channel.

## 2. Implementation Rules

- Display urgent and important messages in the dashboard.
- Show message priority, deadlines and response requirements.
- Allow the user to review outstanding actions.
- Do not implement browser or desktop notifications in v1.
- Do not send notification emails in v1.
- Dashboard updates must reflect the latest synchronized message state.

## 3. Rationale

- Reduces implementation complexity.
- Avoids additional notification permissions and integrations.
- Keeps v1 focused on reliable email synchronization and classification.
- Makes the application easier to test.

## 4. Future Consideration

Desktop or email notifications may be considered in a future version after the core dashboard is reliable.

**Approved notification channel: Dashboard only.**