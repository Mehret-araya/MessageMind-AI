# Decision 004 — VIP Senders

**Status:** Accepted  
**Phase:** 0  
**Date:** November 28, 2026

## 1. Decision

MessageMind AI v1 will support VIP sender identification using four initial categories.

## 2. VIP Categories

1. **University:** University instructors and academic offices.
2. **Internships:** Internship supervisors and recruiters.
3. **Work:** Work-related contacts.
4. **Personal:** Important personal contacts.

## 3. Implementation Rules

- The user must be able to identify and manage VIP senders.
- VIP status must be stored separately from message priority.
- VIP status may influence priority calculations.
- VIP status alone must never automatically classify a message as URGENT.
- Message content, deadlines, response requirements and action completion must still be considered.
- VIP sender identification must not override the project's priority rules.

## 4. Future Consideration

Additional VIP categories may be introduced in future versions if needed.

**Approved VIP categories:** University, internships, work and personal contacts.