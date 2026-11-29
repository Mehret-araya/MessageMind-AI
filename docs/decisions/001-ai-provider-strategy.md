# Decision 001 — AI Provider Strategy

**Status:** Accepted  
**Phase:** 0  
**Date:** November 28, 2026

## 1. Decision

MessageMind AI v1 may use an external AI API, provided that the provider satisfies the privacy requirements below.

## 2. Privacy Requirements

Before selecting an external provider:

- Its API terms must explicitly state that submitted inputs are not used for model training.
- Its data-retention period must be documented and reviewed.
- The retention policy must be acceptable before the provider is approved.

Only the following information may be sent to the AI provider:

- Message subject
- Sender
- Message body
- Limited thread context (up to five relevant prior messages)

Never send:

- Gmail access tokens
- Gmail refresh tokens
- OAuth credentials
- Unrelated email metadata

## 3. Provider-Independent Architecture

The AI layer must be designed so that the external provider can be replaced without redesigning the application.

## 4. Local Model Evaluation

During Phase 3, one local model will be tested against the same development and frozen evaluation datasets used for the external model.

If the local model meets the project's acceptance targets, switching to local-only AI processing may be considered.

## 5. Embeddings

All embeddings must remain local, regardless of which LLM is selected.

## 6. Consequences

- No external provider is approved until its privacy and retention terms are reviewed.
- Provider-specific implementation must remain isolated behind a common interface.
- Local model evaluation is required during Phase 3.

**Final decision:** External AI API is permitted conditionally for v1. Local model evaluation is planned for Phase 3.