# MessageMind AI — Data Dictionary

**Version:** 1.0

## 1. Purpose

This document defines the five independent dimensions used to represent the state of each Gmail message.

## 2. Message State Dimensions

| Dimension | Allowed Values | Meaning |
|---|---|---|
| Read Status | Read, Unread | Whether the message has been read in Gmail |
| Response Requirement | Required, Not required, Unclear | Whether a response is expected |
| Deadline | Explicit, Implied, Date only, None | The type of deadline identified |
| Action Completion | Open, Replied, Done, Not applicable | Whether the required action is completed |
| Priority | URGENT, NORMAL, LOW | The current attention level |

## 3. Important Rules

### Read Status
- Retrieved from Gmail's UNREAD label.
- The application must never change Gmail's read status.
- Read status must never affect priority.

### Response Requirement
- Extracted by the AI.
- Must distinguish between an expected response and informational content.
- Unclear cases must be flagged for review.

### Deadline
- Store the deadline date and time when available.
- Store the original evidence message ID and evidence text.
- Never invent a deadline.
- A later message can supersede an earlier deadline.

### Action Completion
- Open: Action still needs attention.
- Replied: A qualifying reply was detected.
- Done: The user manually confirms completion.
- Not applicable: No action is required.

### Priority
- Calculated dynamically.
- Considers importance, deadlines, remaining time, response requirements, completion and user rules.
- Reading a message never lowers its priority.

## 4. Core Design Principle

These five dimensions must remain independent. Priority is calculated from relevant information; it must not be confused with read status or action completion.

**Document status:** Initial data dictionary for MessageMind AI v1.