import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from .classification import (
    ActionCompletion,
    Classification,
    ClassificationProvider,
    DeadLetter,
    MessageContext,
    PreviousMessage,
    classify_with_retries,
)


@dataclass(frozen=True)
class ClassificationJob:
    job_id: str
    payload: dict[str, Any]
    attempts: int
    max_attempts: int
    worker_id: str


class GmailAccountNotActiveError(RuntimeError):
    pass


class SyncedGmailMessage(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    account_id: str
    gmail_thread_id: str = Field(min_length=1, max_length=500)
    gmail_message_id: str = Field(min_length=1, max_length=500)
    sender_email: str = Field(min_length=1, max_length=500)
    recipient_emails: list[str] = Field(default_factory=list, max_length=500)
    subject: str = Field(default="", max_length=2000)
    body_text: str = Field(default="", max_length=100000)
    received_at: datetime
    is_sent_by_user: bool = False
    is_unread: bool = False
    gmail_labels: list[str] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def validate_database_values(self):
        UUID(self.account_id)
        if self.received_at.tzinfo is None or self.received_at.utcoffset() is None:
            raise ValueError("Gmail message timestamp must be timezone-aware")
        return self


async def enqueue_classification_job(session, message_id: str) -> str | None:
    message_uuid = UUID(message_id)
    message_uuid_string = str(message_uuid)
    account = (
        await session.execute(
            text(
                """
                SELECT account.id
                FROM gmail_accounts AS account
                JOIN gmail_messages AS message
                  ON message.account_id = account.id
                WHERE message.id = :message_id
                FOR UPDATE OF account
                """
            ),
            {"message_id": message_uuid},
        )
    ).mappings().first()
    if account is None:
        await session.rollback()
        return None

    await session.execute(
        text(
            """
            SELECT pg_advisory_xact_lock(
                hashtext(CAST(:message_id AS text))::bigint
            )
            """
        ),
        {"message_id": message_uuid_string},
    )
    result = await session.execute(
        text(
            """
            INSERT INTO background_jobs (job_type, payload, status)
            SELECT
                'classification',
                jsonb_build_object(
                    'message_id', CAST(:message_id AS text)
                ),
                'pending'
            WHERE NOT EXISTS (
                SELECT 1
                FROM background_jobs
                WHERE job_type = 'classification'
                  AND payload ->> 'message_id' = CAST(:message_id AS text)
            )
              AND EXISTS (
                  SELECT 1
                  FROM gmail_messages
                  WHERE id = CAST(:message_id AS uuid)
              )
              AND NOT EXISTS (
                SELECT 1
                FROM message_analysis
                WHERE message_id = CAST(:message_id AS uuid)
            )
            RETURNING id
            """
        ),
        {"message_id": message_uuid_string},
    )
    row = result.mappings().first()
    return str(row["id"]) if row else None


async def persist_synced_gmail_message(
    session,
    message: SyncedGmailMessage,
) -> tuple[str, str | None]:
    account_id = UUID(message.account_id)
    try:
        account_result = await session.execute(
            text(
                """
                SELECT id
                FROM gmail_accounts
                WHERE id = :account_id
                  AND is_active = TRUE
                FOR UPDATE
                """
            ),
            {"account_id": account_id},
        )
        if account_result.mappings().first() is None:
            await session.rollback()
            raise GmailAccountNotActiveError

        thread_result = await session.execute(
            text(
                """
                INSERT INTO gmail_threads (
                    account_id, gmail_thread_id, subject, latest_message_at
                )
                VALUES (
                    :account_id, :gmail_thread_id, :subject, :received_at
                )
                ON CONFLICT (account_id, gmail_thread_id) DO UPDATE SET
                    subject = COALESCE(EXCLUDED.subject, gmail_threads.subject),
                    latest_message_at = GREATEST(
                        COALESCE(
                            gmail_threads.latest_message_at,
                            EXCLUDED.latest_message_at
                        ),
                        EXCLUDED.latest_message_at
                    ),
                    updated_at = NOW()
                RETURNING id
                """
            ),
            {
                "account_id": account_id,
                "gmail_thread_id": message.gmail_thread_id,
                "subject": message.subject,
                "received_at": message.received_at,
            },
        )
        thread_id = thread_result.mappings().first()["id"]
        message_result = await session.execute(
            text(
                """
                INSERT INTO gmail_messages (
                    account_id, thread_id, gmail_message_id, sender_email,
                    recipient_emails, subject, body_text, received_at,
                    is_sent_by_user, is_unread, gmail_labels
                )
                VALUES (
                    :account_id, :thread_id, :gmail_message_id, :sender_email,
                    :recipient_emails, :subject, :body_text, :received_at,
                    :is_sent_by_user, :is_unread, :gmail_labels
                )
                ON CONFLICT (account_id, gmail_message_id) DO UPDATE SET
                    thread_id = EXCLUDED.thread_id,
                    sender_email = EXCLUDED.sender_email,
                    recipient_emails = EXCLUDED.recipient_emails,
                    subject = EXCLUDED.subject,
                    body_text = EXCLUDED.body_text,
                    received_at = EXCLUDED.received_at,
                    is_sent_by_user = EXCLUDED.is_sent_by_user,
                    is_unread = EXCLUDED.is_unread,
                    gmail_labels = EXCLUDED.gmail_labels,
                    updated_at = NOW()
                RETURNING id
                """
            ),
            {
                "account_id": account_id,
                "thread_id": thread_id,
                "gmail_message_id": message.gmail_message_id,
                "sender_email": message.sender_email,
                "recipient_emails": message.recipient_emails,
                "subject": message.subject,
                "body_text": message.body_text,
                "received_at": message.received_at,
                "is_sent_by_user": message.is_sent_by_user,
                "is_unread": message.is_unread,
                "gmail_labels": message.gmail_labels,
            },
        )
        message_id = str(message_result.mappings().first()["id"])
        job_id = await enqueue_classification_job(session, message_id)
        await session.commit()
        return message_id, job_id
    except SQLAlchemyError:
        await session.rollback()
        raise


async def enqueue_unclassified_messages(
    session,
    *,
    limit: int = 100,
) -> int:
    if limit < 1:
        raise ValueError("classification enqueue limit must be positive")
    try:
        result = await session.execute(
            text(
                """
                SELECT message.id::text AS message_id
                FROM gmail_messages AS message
                LEFT JOIN message_analysis AS analysis
                  ON analysis.message_id = message.id
                WHERE analysis.message_id IS NULL
                  AND NOT EXISTS (
                      SELECT 1
                      FROM background_jobs AS job
                      WHERE job.job_type = 'classification'
                        AND job.payload ->> 'message_id' = message.id::text
                  )
                ORDER BY message.received_at, message.id
                LIMIT :limit
                """
            ),
            {"limit": limit},
        )
        message_ids = [row["message_id"] for row in result.mappings().all()]
        created = 0
        for message_id in message_ids:
            created += int(
                await enqueue_classification_job(session, message_id) is not None
            )
        await session.commit()
        return created
    except SQLAlchemyError:
        await session.rollback()
        raise


async def claim_next_classification_job(
    session,
    worker_id: str,
) -> ClassificationJob | None:
    result = await session.execute(
        text(
            """
            WITH candidate AS (
                SELECT id
                FROM background_jobs
                WHERE job_type = 'classification'
                  AND status = 'pending'
                  AND available_at <= NOW()
                  AND attempts < max_attempts
                ORDER BY available_at, created_at
                FOR UPDATE SKIP LOCKED
                LIMIT 1
            )
            UPDATE background_jobs AS job
            SET status = 'processing',
                attempts = attempts + 1,
                locked_at = NOW(),
                locked_by = :worker_id,
                updated_at = NOW()
            FROM candidate
            WHERE job.id = candidate.id
            RETURNING job.id, job.payload, job.attempts, job.max_attempts
            """
        ),
        {"worker_id": worker_id},
    )
    row = result.mappings().first()
    await session.commit()
    if row is None:
        return None

    payload = row["payload"]
    if isinstance(payload, str):
        payload = json.loads(payload)
    return ClassificationJob(
        job_id=str(row["id"]),
        payload=payload,
        attempts=row["attempts"],
        max_attempts=row["max_attempts"],
        worker_id=worker_id,
    )


async def classification_schema_ready(session) -> bool:
    result = await session.execute(
        text(
            """
            SELECT
                (
                    SELECT COUNT(*)
                    FROM pg_attribute
                    WHERE attrelid = to_regclass('message_analysis')
                      AND attname::text = ANY(CAST(:required_columns AS text[]))
                      AND NOT attisdropped
                ) = :required_column_count
                AND EXISTS (
                    SELECT 1
                    FROM pg_index AS classification_index
                    JOIN pg_class AS index_relation
                      ON index_relation.oid = classification_index.indexrelid
                    WHERE index_relation.relname =
                        'uq_background_jobs_active_classification_message'
                      AND classification_index.indisunique
                      AND pg_table_is_visible(index_relation.oid)
                ) AS ready
            """
        ),
        {
            "required_columns": [
                "priority",
                "action_required",
                "response_evidence_message_id",
                "response_evidence_text",
                "action_evidence_message_id",
                "action_evidence_text",
                "priority_evidence_message_id",
                "priority_evidence_text",
                "review_flags",
                "classification_source",
            ],
            "required_column_count": 10,
        },
    )
    return bool(result.scalar_one())


async def heartbeat_classification_job(
    session,
    job: ClassificationJob,
) -> bool:
    result = await session.execute(
        text(
            """
            UPDATE background_jobs
            SET locked_at = NOW(),
                updated_at = NOW()
            WHERE id = :job_id
              AND status = 'processing'
              AND locked_by = :worker_id
            RETURNING id
            """
        ),
        {"job_id": UUID(job.job_id), "worker_id": job.worker_id},
    )
    renewed = result.mappings().first() is not None
    await session.commit()
    return renewed


async def recover_interrupted_classification_jobs(
    session,
    *,
    lease_timeout_seconds: int,
    retry_base_seconds: int = 30,
    retry_max_seconds: int = 3600,
) -> int:
    if lease_timeout_seconds < 1:
        raise ValueError("classification lease timeout must be positive")
    result = await session.execute(
        text(
            """
            WITH stale_jobs AS (
                SELECT id, payload, attempts, max_attempts
                FROM background_jobs
                WHERE job_type = 'classification'
                  AND status = 'processing'
                  AND (
                      locked_at IS NULL
                      OR locked_at <= NOW()
                          - (:lease_timeout_seconds * INTERVAL '1 second')
                  )
                ORDER BY locked_at NULLS FIRST, created_at
                FOR UPDATE SKIP LOCKED
            )
            UPDATE background_jobs AS job
            SET status = CASE
                    WHEN stale_jobs.attempts >= stale_jobs.max_attempts
                        THEN 'dead_letter'
                    ELSE 'pending'
                END,
                available_at = CASE
                    WHEN stale_jobs.attempts >= stale_jobs.max_attempts
                        THEN job.available_at
                    ELSE NOW() + (
                        LEAST(
                            :retry_max_seconds,
                            :retry_base_seconds
                                * (2 ^ LEAST(stale_jobs.attempts - 1, 10))
                        ) * INTERVAL '1 second'
                    )
                END,
                locked_at = NULL,
                locked_by = NULL,
                last_error = CASE
                    WHEN stale_jobs.attempts >= stale_jobs.max_attempts
                        THEN 'classification_worker_interrupted_max_attempts'
                    ELSE 'classification_worker_interrupted'
                END,
                updated_at = NOW()
            FROM stale_jobs
            WHERE job.id = stale_jobs.id
            RETURNING job.id::text AS job_id, job.payload, job.status
            """
        ),
        {
            "lease_timeout_seconds": lease_timeout_seconds,
            "retry_base_seconds": retry_base_seconds,
            "retry_max_seconds": retry_max_seconds,
        },
    )
    recovered_jobs = result.mappings().all()
    try:
        for recovered in recovered_jobs:
            payload = recovered["payload"]
            if isinstance(payload, str):
                payload = json.loads(payload)
            try:
                message_id = str(UUID(payload.get("message_id")))
            except (ValueError, TypeError, AttributeError):
                message_id = None
            terminal = recovered["status"] == "dead_letter"
            await session.execute(
                text(
                    """
                    INSERT INTO processing_errors (
                        job_id, message_id, error_type, error_message, retryable
                    )
                    VALUES (
                        :job_id,
                        :message_id,
                        'WorkerInterrupted',
                        'Classification worker was interrupted.',
                        :retryable
                    )
                    """
                ),
                {
                    "job_id": UUID(recovered["job_id"]),
                    "message_id": UUID(message_id) if message_id else None,
                    "retryable": not terminal,
                },
            )
        await session.commit()
    except SQLAlchemyError:
        await session.rollback()
        raise
    return len(recovered_jobs)


async def record_classification_failure(
    session,
    job: ClassificationJob,
    dead_letter: DeadLetter,
    *,
    retry_base_seconds: int = 30,
    retry_max_seconds: int = 3600,
) -> bool:
    retryable = dead_letter.retryable and job.attempts < job.max_attempts
    retry_delay = min(
        retry_max_seconds,
        retry_base_seconds * (2 ** min(max(job.attempts - 1, 0), 10)),
    )
    try:
        try:
            message_id = UUID(dead_letter.message_id)
        except (ValueError, TypeError, AttributeError):
            message_id = None
        if message_id is not None:
            message_result = await session.execute(
                text(
                    """
                    SELECT account.id
                    FROM gmail_accounts AS account
                    JOIN gmail_messages AS message
                      ON message.account_id = account.id
                    WHERE message.id = :message_id
                    FOR UPDATE OF account
                    """
                ),
                {"message_id": message_id},
            )
            if message_result.mappings().first() is None:
                await session.rollback()
                return False

        result = await session.execute(
            text(
                """
                UPDATE background_jobs
                SET status = :status,
                    available_at = CASE
                        WHEN :retryable
                            THEN NOW() + (:retry_delay * INTERVAL '1 second')
                        ELSE available_at
                    END,
                    attempts = GREATEST(attempts, :attempts),
                    locked_at = NULL,
                    locked_by = NULL,
                    last_error = :safe_error,
                    updated_at = NOW()
                WHERE id = :job_id
                  AND status = 'processing'
                  AND locked_by = :worker_id
                RETURNING id
                """
            ),
            {
                "status": "pending" if retryable else "dead_letter",
                "retryable": retryable,
                "retry_delay": retry_delay,
                "attempts": job.attempts,
                "safe_error": (
                    "classification_retry_scheduled"
                    if retryable
                    else "classification_failed"
                ),
                "job_id": UUID(job.job_id),
                "worker_id": job.worker_id,
            },
        )
        if result.mappings().first() is None:
            await session.rollback()
            raise ClassificationJobLeaseLost("classification job lease was lost")
        await session.execute(
            text(
                """
                INSERT INTO processing_errors (
                    job_id, message_id, error_type, error_message, retryable
                )
                VALUES (
                    :job_id,
                    :message_id,
                    :error_type,
                    'Classification attempt failed.',
                    :retryable
                )
                """
            ),
            {
                "job_id": UUID(job.job_id),
                "message_id": message_id,
                "error_type": dead_letter.error_type,
                "retryable": retryable,
            },
        )
        await session.commit()
        return retryable
    except SQLAlchemyError:
        await session.rollback()
        raise


class ClassificationJobLeaseLost(RuntimeError):
    pass


async def load_message_context(
    session_factory,
    message_id: str,
    *,
    timezone_name: str,
) -> MessageContext | None:
    message_uuid = UUID(message_id)
    async with session_factory() as session:
        result = await session.execute(
            text(
                """
                SELECT
                    message.id::text AS message_id,
                    message.thread_id::text AS thread_id,
                    message.sender_email,
                    message.subject,
                    message.body_text,
                    message.received_at,
                    message.is_unread,
                    message.is_sent_by_user,
                    message.gmail_labels,
                    action.completion_status
                FROM gmail_messages AS message
                LEFT JOIN message_action_states AS action
                  ON action.message_id = message.id
                WHERE message.id = :message_id
                """
            ),
            {"message_id": message_uuid},
        )
        target = result.mappings().first()
        if target is None:
            return None

        prior_result = await session.execute(
            text(
                """
                SELECT
                    id::text AS message_id,
                    thread_id::text AS thread_id,
                    sender_email,
                    subject,
                    body_text,
                    received_at,
                    is_sent_by_user
                FROM gmail_messages
                WHERE thread_id = :thread_id
                  AND received_at < :received_at
                ORDER BY received_at DESC
                LIMIT 5
                """
            ),
            {
                "thread_id": UUID(target["thread_id"]),
                "received_at": target["received_at"],
            },
        )
        prior_rows = prior_result.mappings().all()

    completion = target["completion_status"]
    return MessageContext(
        message_id=target["message_id"],
        thread_id=target["thread_id"],
        sender_email=target["sender_email"] or "",
        subject=target["subject"] or "",
        body_text=target["body_text"] or "",
        received_at=target["received_at"],
        is_unread=target["is_unread"],
        is_sent_by_user=target["is_sent_by_user"],
        gmail_labels=target["gmail_labels"] or [],
        timezone_name=timezone_name,
        previous_messages=[
            PreviousMessage(
                message_id=row["message_id"],
                thread_id=row["thread_id"],
                sender_email=row["sender_email"] or "",
                subject=row["subject"] or "",
                body_text=row["body_text"] or "",
                received_at=row["received_at"],
                is_sent_by_user=row["is_sent_by_user"],
            )
            for row in prior_rows
        ],
        existing_action_completion=(
            ActionCompletion(completion) if completion is not None else None
        ),
    )


def _evidence_parameters(evidence):
    if evidence is None:
        return None, None
    return UUID(evidence.message_id), evidence.quote


async def persist_classification(
    session,
    result: Classification,
    *,
    commit: bool = True,
) -> None:
    response_evidence_id, response_evidence_text = _evidence_parameters(
        result.response_evidence
    )
    deadline_evidence_id, deadline_evidence_text = _evidence_parameters(
        result.deadline_evidence
    )
    action_evidence_id, action_evidence_text = _evidence_parameters(
        result.action_evidence
    )
    priority_evidence_id, priority_evidence_text = _evidence_parameters(
        result.priority_evidence
    )
    parameters = {
        "message_id": UUID(result.message_id),
        "response_requirement": result.response_requirement.value,
        "response_evidence_message_id": response_evidence_id,
        "response_evidence_text": response_evidence_text,
        "deadline_type": result.deadline_type.value,
        "deadline_at": result.deadline_at,
        "deadline_timezone": result.deadline_timezone,
        "deadline_evidence_message_id": deadline_evidence_id,
        "deadline_evidence_text": deadline_evidence_text,
        "action_required": result.action_required,
        "action_evidence_message_id": action_evidence_id,
        "action_evidence_text": action_evidence_text,
        "priority": result.priority.value,
        "priority_evidence_message_id": priority_evidence_id,
        "priority_evidence_text": priority_evidence_text,
        "review_flags": [flag.value for flag in result.review_flags],
        "classification_source": result.provider,
        "ai_provider": result.provider,
        "model_name": result.model_name,
        "classification_confidence": result.confidence,
        "suspicious_for_review": result.suspicious_for_review,
        "action_completion": result.action_completion.value,
    }

    try:
        await session.execute(
            text(
                """
                INSERT INTO message_analysis (
                    message_id,
                    response_requirement,
                    response_evidence_message_id,
                    response_evidence_text,
                    deadline_type,
                    deadline_at,
                    deadline_timezone,
                    deadline_evidence_message_id,
                    deadline_evidence_text,
                    action_required,
                    action_evidence_message_id,
                    action_evidence_text,
                    priority,
                    priority_evidence_message_id,
                    priority_evidence_text,
                    review_flags,
                    classification_source,
                    ai_provider,
                    model_name,
                    classification_confidence,
                    suspicious_for_review,
                    analyzed_at,
                    updated_at
                )
                VALUES (
                    :message_id,
                    :response_requirement,
                    :response_evidence_message_id,
                    :response_evidence_text,
                    :deadline_type,
                    :deadline_at,
                    :deadline_timezone,
                    :deadline_evidence_message_id,
                    :deadline_evidence_text,
                    :action_required,
                    :action_evidence_message_id,
                    :action_evidence_text,
                    :priority,
                    :priority_evidence_message_id,
                    :priority_evidence_text,
                    :review_flags,
                    :classification_source,
                    :ai_provider,
                    :model_name,
                    :classification_confidence,
                    :suspicious_for_review,
                    NOW(),
                    NOW()
                )
                ON CONFLICT (message_id) DO UPDATE SET
                    response_requirement = EXCLUDED.response_requirement,
                    response_evidence_message_id =
                        EXCLUDED.response_evidence_message_id,
                    response_evidence_text = EXCLUDED.response_evidence_text,
                    deadline_type = EXCLUDED.deadline_type,
                    deadline_at = EXCLUDED.deadline_at,
                    deadline_timezone = EXCLUDED.deadline_timezone,
                    deadline_evidence_message_id =
                        EXCLUDED.deadline_evidence_message_id,
                    deadline_evidence_text = EXCLUDED.deadline_evidence_text,
                    action_required = EXCLUDED.action_required,
                    action_evidence_message_id = EXCLUDED.action_evidence_message_id,
                    action_evidence_text = EXCLUDED.action_evidence_text,
                    priority = EXCLUDED.priority,
                    priority_evidence_message_id =
                        EXCLUDED.priority_evidence_message_id,
                    priority_evidence_text = EXCLUDED.priority_evidence_text,
                    review_flags = EXCLUDED.review_flags,
                    classification_source = EXCLUDED.classification_source,
                    ai_provider = EXCLUDED.ai_provider,
                    model_name = EXCLUDED.model_name,
                    classification_confidence =
                        EXCLUDED.classification_confidence,
                    suspicious_for_review = EXCLUDED.suspicious_for_review,
                    analyzed_at = NOW(),
                    updated_at = NOW()
                """
            ),
            parameters,
        )
        await session.execute(
            text(
                """
                INSERT INTO message_action_states (message_id, completion_status)
                VALUES (:message_id, :action_completion)
                ON CONFLICT (message_id) DO NOTHING
                """
            ),
            {
                "message_id": parameters["message_id"],
                "action_completion": parameters["action_completion"],
            },
        )
        if commit:
            await session.commit()
    except SQLAlchemyError:
        await session.rollback()
        raise


async def persist_dead_letter(
    session,
    job_id: str,
    dead_letter: DeadLetter,
) -> None:
    try:
        await session.execute(
            text(
                """
                UPDATE background_jobs
                SET status = 'dead_letter',
                    attempts = GREATEST(attempts, :attempts),
                    locked_at = NULL,
                    locked_by = NULL,
                    last_error = 'classification_failed',
                    updated_at = NOW()
                WHERE id = :job_id
                """
            ),
            {
                "job_id": UUID(job_id),
                "attempts": dead_letter.attempts,
            },
        )
        try:
            message_id = str(UUID(dead_letter.message_id))
        except (TypeError, ValueError):
            message_id = None
        await session.execute(
            text(
                """
                INSERT INTO processing_errors (
                    job_id,
                    message_id,
                    error_type,
                    error_message,
                    retryable
                )
                VALUES (
                    :job_id,
                    :message_id,
                    :error_type,
                    'Classification failed after bounded retries.',
                    FALSE
                )
                """
            ),
            {
                "job_id": UUID(job_id),
                "message_id": UUID(message_id) if message_id else None,
                "error_type": dead_letter.error_type,
            },
        )
        await session.commit()
    except SQLAlchemyError:
        await session.rollback()
        raise


async def process_claimed_classification_job(
    session_factory,
    job: ClassificationJob,
    provider: ClassificationProvider | None,
    *,
    timezone_name: str,
    retry_base_seconds: int = 30,
) -> Classification | DeadLetter:
    raw_message_id = job.payload.get("message_id")
    try:
        message_id = str(UUID(raw_message_id))
    except (ValueError, TypeError, AttributeError):
        outcome = DeadLetter(
            message_id="unknown",
            attempts=0,
            error_type="InvalidClassificationJob",
        )
    else:
        context = await load_message_context(
            session_factory,
            message_id,
            timezone_name=timezone_name,
        )
        if context is None:
            outcome = DeadLetter(
                message_id=message_id,
                attempts=0,
                error_type="MessageNotFound",
            )
        else:
            outcome = await classify_with_retries(
                context,
                provider,
                max_attempts=1,
            )

    async with session_factory() as session:
        if isinstance(outcome, DeadLetter):
            await record_classification_failure(
                session,
                job,
                outcome,
                retry_base_seconds=retry_base_seconds,
            )
        else:
            await persist_classification(session, outcome, commit=False)
            completed = await session.execute(
                text(
                    """
                    UPDATE background_jobs
                    SET status = 'completed',
                        completed_at = NOW(),
                        locked_at = NULL,
                        locked_by = NULL,
                        last_error = NULL,
                        updated_at = NOW()
                    WHERE id = :job_id
                      AND status = 'processing'
                      AND locked_by = :worker_id
                    RETURNING id
                    """
                ),
                {"job_id": UUID(job.job_id), "worker_id": job.worker_id},
            )
            if completed.mappings().first() is None:
                await session.rollback()
                raise ClassificationJobLeaseLost("classification job lease was lost")
            await session.commit()
    return outcome
