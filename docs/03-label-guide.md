# MessageMind AI — Message Classification Label Guide

**Version:** 1.0  
**Project:** MessageMind AI

## 1. Purpose

This document defines how MessageMind AI classifies incoming Gmail messages by priority.

## 2. Priority Categories

| Priority | Apply when | Examples |
|---|---|---|
| **URGENT** | Delay could cause a serious consequence or a near-term deadline is at risk. | An assignment due tomorrow; an interview in a few hours; an application deadline today. |
| **NORMAL** | A response or action is useful, but there is time to handle it without immediate risk. | Internship information with a future deadline; a meeting next week; a document requested within two weeks. |
| **LOW** | The message is informational, promotional, or has no meaningful action for the user. | A newsletter; a general product announcement; an update requiring no response. |

Use the message content and available thread context to judge consequence and timing. Do not assign URGENT solely because a sender is a VIP, a message is unread, or it contains forceful wording. If evidence does not support a priority, flag the message for review rather than inventing urgency.

## 3. Five Message-State Dimensions

Record each dimension separately. Priority is not a substitute for read status, response requirement, deadline, or action completion.

| Dimension | Values | Labeling guidance |
|---|---|---|
| **Read status** | Read, Unread | Reflect Gmail's current state. Reading a message does not resolve its action or change its priority. |
| **Response requirement** | Required, Not required, Unclear | Required means a reply is expected; Not required means no reply is expected; Unclear means the message does not provide enough evidence. |
| **Deadline type** | Explicit, Implied, Date only, None | Explicit is a stated deadline; Implied is a time constraint conveyed without a precise date; Date only is a relevant date with no clear deadline; None means no deadline evidence. Preserve the supporting text and date when available. |
| **Action completion** | Open, Replied, Done, Not applicable | Open means an action remains; Replied means a qualifying reply was detected; Done means the user confirmed completion; Not applicable means no action is required. |
| **Priority** | URGENT, NORMAL, LOW | Reflect the attention level supported by the message, its deadline, and outstanding action. Reassess it when relevant state changes. |

## 4. Labeling Procedure

1. Read the message and relevant thread context; do not infer facts from unrelated messages.
2. Record the five dimensions independently, using the evidence in the message or thread.
3. Preserve the exact supporting text for any extracted deadline or required action.
4. Mark uncertain response or deadline interpretation as Unclear or for review; do not guess.
5. Reassess priority when deadlines approach, new messages change the context, or an action is completed.

## 5. Important Rules

1. Reading a message must never reduce its priority.
2. An urgent message can be read or unread.
3. A reply does not automatically mean the requested action is completed.
4. The system must not invent deadlines or imply a response requirement without evidence.
5. VIP status may inform importance but must never make a message URGENT by itself.
6. Ambiguous examples in evaluation data should be marked for review rather than forced into a confident label.

## 6. Labeling Principle

Use only the defined values for the five state dimensions. Record ambiguity as a review annotation, not as an additional priority or state value.

**Document status:** v1 labeling guide.
