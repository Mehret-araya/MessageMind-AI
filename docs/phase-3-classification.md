# Phase 3 — Rules and Provider-Independent AI Classification

## Status

The Phase 3 implementation is partial. Deterministic rules, a provider protocol,
strict structured output validation, source-bound evidence, relative-date
interpretation, bounded retries, sanitized dead-letter handling, and a
frozen-dataset evaluation harness are implemented in `backend/app/`.

The repository now contains a checksum-frozen, entirely synthetic benchmark at
`backend/evaluation/synthetic_classification_v1.jsonl`. It covers the supported
topic labels and separate response, deadline, and priority labels. It is a
smoke/regression benchmark, not a representative estimate of performance on
real mail. No pretrained model weights are included. Therefore, accuracy on
real mail and model latency/resource targets have not been measured. Migration
`database/migrations/005_classification_results.sql` is present in source. Its
current live application state could not be verified in the December 6, 2026
audit because PostgreSQL was unavailable. A historical read-only catalog check
found the migration columns/index absent at that time. The worker detects the
required schema and pauses without claiming jobs until it is present. Migration
application remains an explicit rollout operation.

## Classification contract

The backend classifies one target message at a time. It may use no more than
five earlier messages from the same thread. Context is checked for thread ID,
message ID, timestamp ordering, and timezone validity. Common quoted-text
formats are separated into context; quoted material cannot serve as evidence
for the target message.

The five state dimensions remain separate:

1. Read status comes from Gmail synchronization input and is not requested from
   the model.
2. Response requirement is `Required`, `Not required`, or `Unclear`.
3. Deadline is represented by type, timezone-aware timestamp when parseable,
   and a source evidence span.
4. Action completion remains application-owned (`Open`, `Replied`, `Done`, or
   `Not applicable`) and a detected reply does not mark an action `Done`.
5. Priority is calculated from validated action, deadline, and response
   signals; unread state alone never raises priority.

Model output is parsed as strict JSON with duplicate-key and extra-field
rejection. Pydantic schema validation is followed by evidence-span validation
against the unquoted source text. Unsupported or ambiguous date claims are
flagged and rejected rather than inferred. Relative dates use the message
timestamp and an explicitly supplied IANA timezone.

The current 24/72-hour interpretation is: an actionable explicit or implied
deadline within 24 hours is urgent; within 24–72 hours is normal; beyond 72
hours remains normal when an action is required. A date-only item is urgent
within 24 hours only when it also requires action, normal through 72 hours, and
otherwise low when there is no action. A completed or non-applicable action is
low. Serious consequence language can raise an outstanding action to urgent.
The label guide does not specify every boundary mapping, so these implementation
details must be reviewed against the Phase 2 annotation policy before dataset
freeze and acceptance evaluation.

## Provider, privacy, and cost boundary

`ClassificationProvider` is replaceable, and the current implementation has
an optional local Transformers adapter. It loads a user-provided model directory with
`local_files_only=True`, disables remote code, requests safetensors, and runs on
CPU. It does not download model weights. Optional model dependencies are listed
in `backend/requirements-local-ai.txt`; they are not part of the default
backend requirements.

No external AI provider is configured or called. This is the current
implementation status, not a local-only policy. A free external provider may
only be enabled if its terms explicitly prohibit training on submitted inputs,
its documented retention period is reviewed and accepted, and its use cannot
incur charges. The monthly AI API budget remains $0; if no provider qualifies,
use a local model. Send only necessary email content to an approved provider;
never send credentials, tokens, unrelated metadata, or embeddings. Embeddings
always remain local, and one local pretrained model must be benchmarked during
Phase 3. Logs contain only fixed failure-stage and exception-type metadata;
they do not include email text, model output, credentials, or tokens.

## Jobs and persistence

`backend/app/classification_jobs.py` atomically upserts a synchronized Gmail
message/thread and creates its classification job. A reconciliation query also
queues any persisted message that has neither analysis nor a prior job. Job
insertion uses a transaction-scoped advisory lock plus existence checks; the
migration's partial unique index is an additional active-job guard.

`backend/app/classification_worker.py` runs in FastAPI's lifespan, claims with
`FOR UPDATE SKIP LOCKED`, heartbeats active leases, and retries transient
failures through the PostgreSQL queue with bounded exponential delays.
Interrupted processing jobs are recovered after lease expiry; exhausted jobs
are dead-lettered and written to `processing_errors` using fixed, sanitized
messages. Analysis persistence and job completion commit in one transaction
and verify the worker still owns the job lease. The worker does not hold a
database transaction during inference.

When no model path is configured or local weights/dependencies are unavailable,
clear deterministic rules still run. Other cases receive a conservative
`Unclear`/low-priority result flagged for human review; the fallback does not
infer a response, deadline, or completed action. The optional
`CLASSIFICATION_MODEL_PATH` setting points to a preexisting local model, and
`CLASSIFICATION_TIMEZONE` defaults to `UTC`. No model weights are downloaded.

Phase 1 now provides a readonly Gmail synchronization service and queue worker
in `backend/app/gmail_sync.py` and `backend/app/gmail_sync_worker.py`. The
service uses the existing persistence helper to atomically store synchronized
messages and enqueue classification. Its behavior has been tested with
synthetic Gmail responses and PostgreSQL temporary tables; no real Gmail
synchronization has been performed.

Migration 005 adds classification result/evidence columns and an active-job
uniqueness index. It was reviewed against the live baseline schema and the
duplicate-job preflight; it is intentionally unapplied. Integration tests use
PostgreSQL temporary tables and roll back their setup/data; they do not alter
the application schema or apply migration 005.

## Frozen evaluation

The evaluator accepts newline-delimited JSON cases with `input` as a
`MessageContext` and `expected` containing `topic_category`, `priority`,
`response_requirement`, `deadline_type`, and timezone-aware `deadline_at` (or
`null`). It checks the complete file's SHA-256 and rejects duplicate target
message IDs. It reports topic macro precision/recall/F1, priority accuracy and
urgent precision/recall/F1, response accuracy and required-response F1, and
deadline detection accuracy/precision/recall/F1 plus exact-match accuracy.
The topic baseline is a separate deterministic function and does not alter
priority or response decisions. Priority metrics are evaluated at each
message's timestamp so the frozen results do not drift as calendar time passes.
Topic is not persisted: the current database schema has no topic column, and
no migration was added.

Run the deterministic baseline from `backend` without a model:

```powershell
python -m app.evaluation `
  --dataset evaluation/synthetic_classification_v1.jsonl `
  --sha256 (Get-Content evaluation/synthetic_classification_v1.sha256) `
  --rules-only
```

After a reviewed local model is available, evaluate it on the same frozen data
without downloading model weights:

```powershell
.\.venv\Scripts\python.exe -m app.evaluation `
  --dataset <frozen-dataset.jsonl> `
  --sha256 <approved-sha256> `
  --model-path <existing-local-model-directory>
```

The report includes urgent precision and recall, LOW-vs-not-LOW accuracy,
required-response F1, deadline exact-match accuracy, rejected/invented
deadline-claim count, per-record pipeline latency, and process RSS measurements
when optional `psutil` is installed. No numeric metric should be reported as a
project result until the approved frozen dataset and intended local model are
actually evaluated. This harness reports pipeline performance, including
deterministic rules, rather than a separately isolated LLM-only score.

## Verification boundary

Automated tests cover schema and duplicate-key rejection, evidence and quoted
text handling, timezone-aware relative dates, 24/72-hour priority boundaries,
bounded retries and dead-letter results, SQL job claiming/persistence helpers,
dataset checksum/schema validation, and metric calculation. They use synthetic
test fixtures only; they do not establish project accuracy or live PostgreSQL
compatibility. Full backend tests and static checks are recorded in
`development-progress.md`.
