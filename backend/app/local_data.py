from uuid import UUID

from sqlalchemy import bindparam, text


_EVIDENCE_COLUMN_PAIRS = (
    ("deadline_evidence_message_id", "deadline_evidence_text"),
    ("response_evidence_message_id", "response_evidence_text"),
    ("action_evidence_message_id", "action_evidence_text"),
    ("priority_evidence_message_id", "priority_evidence_text"),
)


class LocalGmailAccountNotFound(LookupError):
    pass


def _expanding_statement(statement: str, *parameter_names: str):
    return text(statement).bindparams(
        *(bindparam(name, expanding=True) for name in parameter_names)
    )


async def delete_local_gmail_data(session, account_id: UUID) -> None:
    try:
        account = (
            await session.execute(
                text(
                    """
                    SELECT id
                    FROM gmail_accounts
                    WHERE id = :account_id
                    FOR UPDATE
                    """
                ),
                {"account_id": account_id},
            )
        ).mappings().first()
        if account is None:
            raise LocalGmailAccountNotFound

        await session.execute(
            text(
                """
                UPDATE gmail_accounts
                SET is_active = FALSE,
                    last_synced_at = NULL,
                    updated_at = NOW()
                WHERE id = :account_id
                """
            ),
            {"account_id": account_id},
        )

        message_rows = (
            await session.execute(
                text(
                    """
                    SELECT id
                    FROM gmail_messages
                    WHERE account_id = :account_id
                    """
                ),
                {"account_id": account_id},
            )
        ).mappings().all()
        message_ids = [UUID(str(row["id"])) for row in message_rows]
        message_id_text = [str(message_id) for message_id in message_ids]

        if message_ids:
            evidence_columns = {
                row["column_name"]
                for row in (
                    await session.execute(
                        text(
                            """
                            SELECT column_name
                            FROM information_schema.columns
                            WHERE table_schema = current_schema()
                              AND table_name = 'message_analysis'
                              AND column_name IN (
                                  'deadline_evidence_message_id',
                                  'deadline_evidence_text',
                                  'response_evidence_message_id',
                                  'response_evidence_text',
                                  'action_evidence_message_id',
                                  'action_evidence_text',
                                  'priority_evidence_message_id',
                                  'priority_evidence_text'
                              )
                            """
                        )
                    )
                ).mappings().all()
            }
            available_pairs = [
                (message_column, text_column)
                for message_column, text_column in _EVIDENCE_COLUMN_PAIRS
                if message_column in evidence_columns
                and text_column in evidence_columns
            ]
            if available_pairs:
                assignments = ", ".join(
                    f"{message_column} = NULL, {text_column} = NULL"
                    for message_column, text_column in available_pairs
                )
                predicates = " OR ".join(
                    f"{message_column} IN :message_ids"
                    for message_column, _ in available_pairs
                )
                await session.execute(
                    _expanding_statement(
                        f"""
                        UPDATE message_analysis
                        SET {assignments}
                        WHERE {predicates}
                        """,
                        "message_ids",
                    ),
                    {"message_ids": message_ids},
                )

        if message_id_text:
            job_query = _expanding_statement(
                """
                SELECT id
                FROM background_jobs
                WHERE (
                    job_type = 'gmail_sync'
                    AND payload ->> 'account_id' = :account_id_text
                )
                OR (
                    job_type = 'classification'
                    AND payload ->> 'message_id' IN :message_id_text
                )
                """,
                "message_id_text",
            )
            job_parameters = {
                "account_id_text": str(account_id),
                "message_id_text": message_id_text,
            }
        else:
            job_query = text(
                """
                SELECT id
                FROM background_jobs
                WHERE job_type = 'gmail_sync'
                  AND payload ->> 'account_id' = :account_id_text
                """
            )
            job_parameters = {"account_id_text": str(account_id)}
        job_rows = (
            await session.execute(job_query, job_parameters)
        ).mappings().all()
        job_ids = [UUID(str(row["id"])) for row in job_rows]

        error_conditions = []
        error_parameters = {}
        if message_ids:
            error_conditions.append("message_id IN :message_ids")
            error_parameters["message_ids"] = message_ids
        if job_ids:
            error_conditions.append("job_id IN :job_ids")
            error_parameters["job_ids"] = job_ids
        if error_conditions:
            await session.execute(
                _expanding_statement(
                    "DELETE FROM processing_errors WHERE "
                    + " OR ".join(error_conditions),
                    *error_parameters,
                ),
                error_parameters,
            )
        if message_ids:
            await session.execute(
                _expanding_statement(
                    "DELETE FROM ai_usage_events WHERE message_id IN :message_ids",
                    "message_ids",
                ),
                {"message_ids": message_ids},
            )
        if job_ids:
            await session.execute(
                _expanding_statement(
                    "DELETE FROM background_jobs WHERE id IN :job_ids",
                    "job_ids",
                ),
                {"job_ids": job_ids},
            )
        await session.execute(
            text("DELETE FROM gmail_messages WHERE account_id = :account_id"),
            {"account_id": account_id},
        )
        await session.execute(
            text("DELETE FROM gmail_threads WHERE account_id = :account_id"),
            {"account_id": account_id},
        )
        await session.execute(
            text("DELETE FROM gmail_sync_state WHERE account_id = :account_id"),
            {"account_id": account_id},
        )
        await session.execute(
            text("DELETE FROM vip_senders WHERE account_id = :account_id"),
            {"account_id": account_id},
        )
        await session.commit()
    except Exception:
        await session.rollback()
        raise
