# Decision 001 — AI Provider Strategy

**Status:** Accepted
**Phase:** 0
**Date:** November 28, 2026
**Reconciled:** December 3, 2026

## 1. Decision

MessageMind AI v1 uses a provider-independent AI interface. A free external AI API may be used only after its terms explicitly prohibit training on submitted inputs and its documented data-retention period has been reviewed and accepted. The monthly AI API budget remains **$0 USD**; paid use and automatic upgrades are prohibited.

If no provider satisfies the privacy requirements and can be used without charge, use a local model. This is a conditional provider policy, not a strict local-only policy.

## 2. External Provider Requirements

Before enabling an external provider:

- Confirm its terms explicitly prohibit model training on submitted inputs.
- Document, review, and accept its data-retention period.
- Verify the selected plan and quota cannot incur charges.
- Keep the provider behind the provider-independent interface.

Send only the email content necessary for the specific approved request. Subject, sender, body, and up to five relevant earlier messages are permitted only when needed; this is a limit, not a requirement to send every field. Never send Gmail access or refresh tokens, OAuth credentials, unrelated metadata, or embeddings.

## 3. Local Model and Embeddings

- Benchmark one local pretrained model during Phase 3 against the approved development and frozen evaluation datasets.
- If no external provider qualifies, use a local model.
- Keep all embeddings local, regardless of the selected LLM.
- Do not claim local model accuracy or performance until the benchmark has actually been run and reviewed.

## 4. Current Status

No external provider has been selected, reviewed, approved, or configured. The current backend implements an optional local Transformers adapter; that implementation fact does not change the conditional policy above. No provider terms or model evaluation are claimed as reviewed or complete.

## 5. Consequences

- The AI layer can switch providers without redesigning the application.
- External email processing remains disabled until all provider and zero-cost conditions are satisfied.
- If no qualifying free provider is available, classification must use the local-model path or safe rules fallback.

**Final decision:** A qualifying free external AI API is permitted conditionally. The API budget is $0, embeddings remain local, and one local pretrained model will be benchmarked in Phase 3.
