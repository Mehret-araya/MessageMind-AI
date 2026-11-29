# MessageMind AI — Message Classification Label Guide

**Version:** 1.0  
**Project:** MessageMind AI

## 1. Purpose

This document defines how MessageMind AI classifies incoming Gmail messages by priority.

## 2. Priority Categories

### URGENT
A message requiring prompt attention because delaying action could cause a serious problem or missed deadline.

Examples:
- University assignment submission due tomorrow.
- Job interview scheduled in a few hours.
- Important application deadline ending today.

### NORMAL
A message requiring attention, but there is sufficient time to respond or take action.

Examples:
- Internship application information with a future deadline.
- University meeting announcement for next week.
- Request to submit a document within two weeks.

### LOW
A message that is mainly informational, promotional, or does not require meaningful action.

Examples:
- Newsletter and promotional emails.
- General product announcements.
- Informational updates requiring no response.

## 3. Independent Message Dimensions

Priority must remain separate from:

- **Read status:** Read or Unread.
- **Response requirement:** Required, Not required, or Unclear.
- **Deadline:** Explicit, Implied, Date only, or None.
- **Action completion:** Open, Replied, Done, or Not applicable.

## 4. Important Rules

1. Reading a message must never reduce its priority.
2. An urgent message can be read or unread.
3. A reply does not automatically mean the requested action is completed.
4. The system must not invent deadlines.
5. Unclear messages should be marked for review.
6. Priority can change as deadlines approach or actions are completed.

## 5. Labeling Principle

When uncertain, choose Ambiguous for evaluation rather than guessing.

**Document status:** Initial classification guide for MessageMind AI v1.