import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
import logging
from typing import Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Query, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from .access_logging import install_uvicorn_access_log_filter
from .config import settings
from .database import async_session_factory, engine, get_session
from .classification_worker import ClassificationWorker
from .local_data import (
    LocalGmailAccountNotFound,
    delete_local_gmail_data as delete_stored_gmail_data,
)
from .gmail_sync import GmailSyncError
from .gmail_sync_worker import (
    GmailSyncWorker,
    enqueue_gmail_sync_job,
    gmail_sync_status,
)
from .oauth import (
    GMAIL_READONLY_SCOPE,
    OAUTH_COOKIE_NAME,
    OAUTH_STATE_TTL_SECONDS,
    OAuthConfigurationError,
    OAuthRefreshTokenMissingError,
    OAuthStateError,
    authorization_url,
    create_authorization_state,
    create_browser_binding,
    derive_pkce_code_verifier,
    encrypt_refresh_token,
    exchange_authorization_code,
    gmail_primary_address,
    missing_oauth_settings,
    revoke_credentials,
    validate_authorization_code,
    validate_authorization_state,
    validate_browser_binding,
)
from .session_auth import (
    APP_SESSION_COOKIE_NAME,
    APP_SESSION_TTL_SECONDS,
    AppSessionConfigurationError,
    create_app_session,
    validate_app_session,
)

install_uvicorn_access_log_filter()
logger = logging.getLogger("uvicorn.error")
DATABASE_ERRORS = (SQLAlchemyError, OSError)
DELETE_LOCAL_GMAIL_DATA_CONFIRMATION = "DELETE MY LOCAL GMAIL DATA"
DELETE_LOCAL_GMAIL_DATA_ACTION = "delete-local-gmail-data"
MESSAGE_FILTERS_SQL = """
    message.account_id = :account_id
    AND (
        CAST(:priority AS TEXT) IS NULL
        OR analysis.priority = CAST(:priority AS TEXT)
    )
    AND (
        CAST(:response_requirement AS TEXT) IS NULL
        OR analysis.response_requirement = CAST(:response_requirement AS TEXT)
    )
    AND (
        CAST(:reply_status AS TEXT) IS NULL
        OR COALESCE(action.completion_status, 'Open') = CAST(:reply_status AS TEXT)
    )
    AND (
        CAST(:unread AS BOOLEAN) IS NULL
        OR message.is_unread = CAST(:unread AS BOOLEAN)
    )
    AND (
        CAST(:search AS TEXT) IS NULL
        OR message.sender_email ILIKE CAST(:search AS TEXT)
        OR COALESCE(message.subject, '') ILIKE CAST(:search AS TEXT)
    )
"""


class LocalGmailDataDeletionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    confirmation: Literal[DELETE_LOCAL_GMAIL_DATA_CONFIRMATION] = Field(
        description=(
            "Must exactly equal DELETE MY LOCAL GMAIL DATA to confirm "
            "permanent local deletion."
        )
    )


@asynccontextmanager
async def lifespan(application: FastAPI):
    worker = ClassificationWorker(
        async_session_factory,
        model_path=settings.classification_model_path,
        timezone_name=settings.classification_timezone,
    )
    sync_worker = GmailSyncWorker(async_session_factory)
    worker_task = asyncio.create_task(worker.run(), name="classification-worker")
    sync_worker_task = asyncio.create_task(
        sync_worker.run(),
        name="gmail-sync-worker",
    )
    application.state.classification_worker = worker
    application.state.gmail_sync_worker = sync_worker
    try:
        yield
    finally:
        worker.stop()
        sync_worker.stop()
        try:
            await worker_task
            await sync_worker_task
        finally:
            await engine.dispose()


app = FastAPI(
    title="MessageMind AI",
    description="A personal AI-powered email triage assistant.",
    version="0.1.0",
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.frontend_origin],
    allow_credentials=True,
    allow_methods=["GET", "POST"],
    allow_headers=["Accept"],
)


def oauth_cookie_is_secure() -> bool:
    return settings.oauth_cookie_secure or settings.google_oauth_redirect_uri.startswith(
        "https://"
    )


def oauth_start_origin_matches_callback(request: Request) -> bool:
    callback = urlsplit(settings.google_oauth_redirect_uri)
    return (
        request.url.scheme == callback.scheme
        and request.url.hostname == callback.hostname
    )


def log_oauth_callback_failure(stage: str, exc: Exception) -> None:
    cause = exc.__cause__
    exception_type = type(cause if cause is not None else exc).__name__
    logger.warning(
        "OAuth callback failed stage=%s exception_type=%s",
        stage,
        exception_type,
    )


def ensure_primary_account(existing: list[dict], email_address: str) -> None:
    if len(existing) > 1:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"status": "multiple_active_accounts_not_supported"},
        )
    if existing and existing[0]["email_address"].lower() != email_address:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"status": "different_primary_gmail_account"},
        )


async def authenticated_account_id(
    request: Request,
    *,
    allow_inactive_with_credentials: bool = False,
):
    account_id = validate_app_session(
        request.cookies.get(APP_SESSION_COOKIE_NAME)
    )
    if account_id is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"status": "application_session_required"},
        )
    async for session in get_session():
        try:
            account = (
                await session.execute(
                    text(
                        """
                        SELECT is_active, encrypted_refresh_token
                        FROM gmail_accounts
                        WHERE id = :account_id
                        """
                    ),
                    {"account_id": account_id},
                )
            ).mappings().first()
        except DATABASE_ERRORS:
            await session.rollback()
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={"status": "database_unavailable"},
            ) from None
        if account is None or (
            not account.get("is_active", True)
            and not (
                allow_inactive_with_credentials
                and account.get("encrypted_refresh_token", "")
            )
        ):
            await session.rollback()
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"status": "application_session_required"},
            )
        await session.rollback()
        break
    return account_id


@app.get("/health")
async def health_check():
    return {
        "status": "healthy",
        "application": "MessageMind AI",
    }


@app.get("/health/database")
async def database_health_check():
    try:
        async with engine.connect() as connection:
            await connection.execute(text("SELECT 1"))
    except DATABASE_ERRORS:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"status": "unhealthy", "database": "unavailable"},
        ) from None

    return {
        "status": "healthy",
        "database": "available",
    }


@app.get("/dashboard/stats")
async def dashboard_statistics(request: Request):
    account_id = await authenticated_account_id(request)
    query = text(
        """
        SELECT
            COUNT(*) AS total_messages,
            COUNT(DISTINCT message.thread_id) AS unique_threads,
            COUNT(*) FILTER (
                WHERE analysis.classification_source IN ('rules', 'local')
            ) AS classified_messages,
            COUNT(*) FILTER (
                WHERE analysis.classification_source IS NULL
            ) AS unclassified_messages,
            COUNT(*) FILTER (
                WHERE analysis.priority = 'URGENT'
            ) AS urgent_messages,
            COUNT(*) FILTER (
                WHERE analysis.response_requirement = 'Required'
                  AND COALESCE(action.completion_status, 'Open') = 'Open'
            ) AS needs_reply,
            COUNT(*) FILTER (
                WHERE analysis.deadline_at >= NOW()
                  AND COALESCE(action.completion_status, 'Open')
                      NOT IN ('Replied', 'Done', 'Not applicable')
            ) AS upcoming_deadlines,
            COUNT(*) FILTER (WHERE message.is_unread = TRUE) AS unread_messages
        FROM gmail_messages AS message
        LEFT JOIN message_analysis AS analysis
          ON analysis.message_id = message.id
        LEFT JOIN message_action_states AS action
          ON action.message_id = message.id
        WHERE message.account_id = :account_id
        """
    )
    async for session in get_session():
        try:
            row = (await session.execute(query, {"account_id": account_id})).mappings().one()
        except DATABASE_ERRORS:
            await session.rollback()
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={"status": "database_unavailable"},
            ) from None
        break
    return {key: int(value or 0) for key, value in row.items()}


@app.get("/messages")
async def list_messages(
    request: Request,
    priority: Literal["URGENT", "NORMAL", "LOW"] | None = None,
    response_requirement: Literal["Required", "Not required", "Unclear"] | None = None,
    reply_status: Literal["Open", "Replied", "Done", "Not applicable"] | None = None,
    unread: bool | None = None,
    q: str | None = Query(default=None, min_length=1, max_length=200),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
):
    account_id = await authenticated_account_id(request)
    search = f"%{q.strip()}%" if q and q.strip() else None
    parameters = {
        "account_id": account_id,
        "priority": priority,
        "response_requirement": response_requirement,
        "reply_status": reply_status,
        "unread": unread,
        "search": search,
    }
    count_query = text(
        f"""
        SELECT COUNT(*) AS total
        FROM gmail_messages AS message
        LEFT JOIN message_analysis AS analysis
          ON analysis.message_id = message.id
        LEFT JOIN message_action_states AS action
          ON action.message_id = message.id
        WHERE {MESSAGE_FILTERS_SQL}
        """
    )
    messages_query = text(
        f"""
        SELECT
            message.id::text AS id,
            message.sender_email AS sender,
            message.subject,
            message.received_at,
            message.is_unread,
            analysis.classification_source AS classification_source,
            analysis.classification_confidence AS classification_confidence,
            analysis.response_requirement,
            analysis.deadline_type,
            analysis.deadline_at,
            analysis.priority AS urgency,
            COALESCE(action.completion_status, 'Open') AS reply_status
        FROM gmail_messages AS message
        LEFT JOIN message_analysis AS analysis
          ON analysis.message_id = message.id
        LEFT JOIN message_action_states AS action
          ON action.message_id = message.id
        WHERE {MESSAGE_FILTERS_SQL}
        ORDER BY message.received_at DESC, message.id DESC
        LIMIT :limit OFFSET :offset
        """
    )
    async for session in get_session():
        try:
            total = (
                await session.execute(count_query, parameters)
            ).mappings().one()["total"]
            rows = (
                await session.execute(
                    messages_query,
                    {**parameters, "limit": limit, "offset": offset},
                )
            ).mappings().all()
        except DATABASE_ERRORS:
            await session.rollback()
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={"status": "database_unavailable"},
            ) from None
        break
    return {
        "items": [dict(row) for row in rows],
        "total": int(total),
        "limit": limit,
        "offset": offset,
        "has_more": offset + len(rows) < total,
    }


@app.get("/sync/google/status")
async def google_sync_status(request: Request):
    account_id = await authenticated_account_id(
        request,
        allow_inactive_with_credentials=True,
    )
    async for session in get_session():
        try:
            sync_status = await gmail_sync_status(session, account_id)
        except DATABASE_ERRORS:
            await session.rollback()
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={"status": "database_unavailable"},
            ) from None
        except GmailSyncError as exc:
            if exc.code != "multiple_active_accounts_not_supported":
                raise
            await session.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"status": "multiple_active_accounts_not_supported"},
            ) from None
        break
    return sync_status


@app.post("/sync/google", status_code=status.HTTP_202_ACCEPTED)
async def request_google_sync(request: Request):
    if request.headers.get("origin") != settings.frontend_origin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"status": "same_origin_request_required"},
        )
    account_id = await authenticated_account_id(request)
    async for session in get_session():
        try:
            accounts = (
                await session.execute(
                    text(
                        """
                        SELECT id::text AS account_id
                        FROM gmail_accounts
                        WHERE id = :account_id
                          AND is_active = TRUE
                        LIMIT 2
                        """
                    ),
                    {"account_id": account_id},
                )
            ).mappings().all()
            if not accounts:
                await session.rollback()
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail={"status": "gmail_not_connected"},
                )
            if len(accounts) > 1:
                await session.rollback()
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail={"status": "multiple_active_accounts_not_supported"},
                )
            job_id = await enqueue_gmail_sync_job(
                session,
                accounts[0]["account_id"],
            )
            if job_id is None:
                active_account = (
                    await session.execute(
                        text(
                            """
                            SELECT id
                            FROM gmail_accounts
                            WHERE id::text = :account_id
                              AND is_active = TRUE
                            """
                        ),
                        {"account_id": accounts[0]["account_id"]},
                    )
                ).mappings().first()
                if active_account is None:
                    await session.rollback()
                    raise HTTPException(
                        status_code=status.HTTP_404_NOT_FOUND,
                        detail={"status": "gmail_not_connected"},
                    )
            await session.commit()
        except HTTPException:
            raise
        except DATABASE_ERRORS:
            await session.rollback()
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={"status": "database_unavailable"},
            ) from None
        break

    return {
        "status": "queued" if job_id is not None else "already_queued",
    }


@app.get("/oauth/google/start")
async def start_google_oauth(request: Request):
    if not oauth_start_origin_matches_callback(request):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"status": "oauth_start_origin_mismatch"},
        )

    try:
        state, state_hash = create_authorization_state()
        binding, binding_hash = create_browser_binding()
        code_verifier = derive_pkce_code_verifier(state, binding)
        url = authorization_url(state, code_verifier)
    except OAuthConfigurationError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "status": "oauth_not_configured",
                "missing_settings": list(missing_oauth_settings()),
            },
        ) from None

    async for session in get_session():
        try:
            await session.execute(
                text(
                    """
                    INSERT INTO oauth_authorization_states
                        (state_hash, browser_binding_hash, redirect_uri, expires_at)
                    VALUES
                        (:state_hash, :binding_hash, :redirect_uri, :expires_at)
                    """
                ),
                {
                    "state_hash": state_hash,
                    "binding_hash": binding_hash,
                    "redirect_uri": settings.google_oauth_redirect_uri,
                    "expires_at": datetime.now(UTC)
                    + timedelta(seconds=OAUTH_STATE_TTL_SECONDS),
                },
            )
            await session.commit()
        except DATABASE_ERRORS:
            await session.rollback()
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={"status": "database_unavailable"},
            ) from None
        break

    response = RedirectResponse(
        url,
        status_code=status.HTTP_302_FOUND,
        headers={
            "Cache-Control": "no-store",
            "Pragma": "no-cache",
            "Referrer-Policy": "no-referrer",
        },
    )
    response.set_cookie(
        key=OAUTH_COOKIE_NAME,
        value=binding,
        httponly=True,
        secure=oauth_cookie_is_secure(),
        samesite="lax",
        max_age=OAUTH_STATE_TTL_SECONDS,
        path="/",
    )
    return response


async def consume_oauth_state(
    session,
    state_hash: str,
    binding_hash: str,
):
    consumed = (
        await session.execute(
            text(
                """
                UPDATE oauth_authorization_states
                SET consumed_at = NOW()
                WHERE state_hash = :state_hash
                  AND browser_binding_hash = :binding_hash
                  AND redirect_uri = :redirect_uri
                  AND consumed_at IS NULL
                  AND expires_at > NOW()
                RETURNING id, redirect_uri
                """
            ),
            {
                "state_hash": state_hash,
                "binding_hash": binding_hash,
                "redirect_uri": settings.google_oauth_redirect_uri,
            },
        )
    ).mappings().first()
    await session.commit()
    if consumed is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"status": "invalid_expired_reused_or_mismatched_state"},
        )
    return consumed


@app.get("/oauth/google/callback")
async def google_oauth_callback(
    request: Request,
    response: Response,
    state: str | None = None,
    code: str | None = None,
    error: str | None = None,
):
    binding = request.cookies.get(OAUTH_COOKIE_NAME)
    try:
        if not isinstance(state, str) or not isinstance(binding, str):
            raise OAuthStateError("OAuth state or browser binding is missing")
        state_hash = validate_authorization_state(state)
        binding_hash = validate_browser_binding(binding)
        code_verifier = derive_pkce_code_verifier(state, binding)
    except OAuthStateError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"status": "invalid_or_missing_oauth_binding"},
        ) from None

    async for session in get_session():
        try:
            await consume_oauth_state(session, state_hash, binding_hash)
        except HTTPException:
            await session.rollback()
            raise
        except DATABASE_ERRORS:
            await session.rollback()
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={"status": "database_unavailable"},
            ) from None
        break

    response.delete_cookie(
        key=OAUTH_COOKIE_NAME,
        httponly=True,
        secure=oauth_cookie_is_secure(),
        samesite="lax",
    )

    if error:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"status": "authorization_denied"},
        )
    if not code:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"status": "authorization_failed"},
        )

    try:
        code = validate_authorization_code(code)
        credentials = exchange_authorization_code(code, code_verifier)
    except OAuthRefreshTokenMissingError as exc:
        log_oauth_callback_failure("missing_refresh_token", exc)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"status": "oauth_exchange_failed"},
        ) from None
    except OAuthStateError as exc:
        log_oauth_callback_failure("authorization_code_exchange", exc)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"status": "oauth_exchange_failed"},
        ) from None
    except OAuthConfigurationError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"status": "oauth_not_configured"},
        ) from None

    refresh_token = credentials.refresh_token
    if not refresh_token:
        log_oauth_callback_failure(
            "missing_refresh_token",
            OAuthRefreshTokenMissingError("Google did not return a refresh token"),
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"status": "oauth_exchange_failed"},
        ) from None

    try:
        email_address = gmail_primary_address(credentials)
    except OAuthStateError as exc:
        log_oauth_callback_failure("gmail_profile_verification", exc)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"status": "oauth_exchange_failed"},
        ) from None

    try:
        encrypted_refresh_token = encrypt_refresh_token(refresh_token)
    except OAuthConfigurationError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"status": "oauth_not_configured"},
        ) from None

    async for session in get_session():
        try:
            existing = (
                await session.execute(
                    text(
                        """
                        SELECT id, email_address
                        FROM gmail_accounts
                        WHERE is_active = TRUE
                        FOR UPDATE
                        """
                    )
                )
            ).mappings().all()
            ensure_primary_account(existing, email_address)

            account = (
                await session.execute(
                    text(
                        """
                        INSERT INTO gmail_accounts
                            (email_address, encrypted_refresh_token, is_active)
                        VALUES (:email_address, :refresh_token, TRUE)
                        ON CONFLICT (email_address)
                        DO UPDATE SET
                            encrypted_refresh_token = EXCLUDED.encrypted_refresh_token,
                            is_active = TRUE,
                            updated_at = NOW()
                        RETURNING id
                        """
                    ),
                    {
                        "email_address": email_address,
                        "refresh_token": encrypted_refresh_token,
                    },
                )
            ).mappings().first()

            await session.execute(
                text(
                    """
                    INSERT INTO gmail_sync_state
                        (account_id, initial_backfill_completed)
                    VALUES (:account_id, FALSE)
                    ON CONFLICT (account_id)
                    DO NOTHING
                    """
                ),
                {"account_id": account["id"]},
            )
            app_session_token = create_app_session(account["id"])
            await session.commit()
        except HTTPException:
            await session.rollback()
            raise
        except IntegrityError:
            await session.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"status": "primary_gmail_account_already_connected"},
            ) from None
        except AppSessionConfigurationError:
            await session.rollback()
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={"status": "oauth_not_configured"},
            ) from None
        except DATABASE_ERRORS:
            await session.rollback()
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={"status": "database_unavailable"},
            ) from None
        break

    response.set_cookie(
        key=APP_SESSION_COOKIE_NAME,
        value=app_session_token,
        httponly=True,
        secure=oauth_cookie_is_secure(),
        samesite="strict",
        max_age=APP_SESSION_TTL_SECONDS,
        path="/",
    )
    response.headers["Cache-Control"] = "no-store"
    return {
        "status": "connected",
        "email_address": email_address,
        "scope": GMAIL_READONLY_SCOPE,
    }


@app.post(
    "/privacy/gmail-data/delete",
    summary="Permanently delete locally stored Gmail data",
)
async def delete_local_gmail_data_endpoint(
    request: Request,
    payload: LocalGmailDataDeletionRequest,
):
    if request.headers.get("origin") != settings.frontend_origin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"status": "same_origin_request_required"},
        )
    if request.headers.get("x-messagemind-action") != DELETE_LOCAL_GMAIL_DATA_ACTION:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"status": "explicit_action_header_required"},
        )

    account_id = await authenticated_account_id(request)
    async for session in get_session():
        try:
            await delete_stored_gmail_data(session, account_id)
        except LocalGmailAccountNotFound:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"status": "gmail_account_not_found"},
            ) from None
        except DATABASE_ERRORS:
            await session.rollback()
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={"status": "database_unavailable"},
            ) from None
        break

    return {"status": "deleted"}


@app.post("/oauth/google/revoke")
async def revoke_google_oauth(request: Request, response: Response):
    if request.headers.get("origin") != settings.frontend_origin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"status": "same_origin_request_required"},
        )
    account_id = await authenticated_account_id(
        request,
        allow_inactive_with_credentials=True,
    )
    encrypted_refresh_token = None

    async for session in get_session():
        try:
            account = (
                await session.execute(
                    text(
                        """
                        SELECT id, encrypted_refresh_token
                        FROM gmail_accounts
                        WHERE id = :account_id
                          AND encrypted_refresh_token <> ''
                        """
                    ),
                    {"account_id": account_id},
                )
            ).mappings().all()
            if not account:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail={"status": "gmail_not_connected"},
                )
            account_id = account[0]["id"]
            encrypted_refresh_token = account[0]["encrypted_refresh_token"]
            await session.commit()
        except HTTPException:
            await session.rollback()
            raise
        except DATABASE_ERRORS:
            await session.rollback()
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={"status": "database_unavailable"},
            ) from None
        break

    try:
        await asyncio.to_thread(revoke_credentials, encrypted_refresh_token)
    except OAuthStateError:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail={"status": "revocation_not_confirmed"},
        ) from None

    async for session in get_session():
        try:
            updated = (
                await session.execute(
                    text(
                        """
                        UPDATE gmail_accounts
                        SET is_active = FALSE,
                            encrypted_refresh_token = '',
                            updated_at = NOW()
                        WHERE id = :id
                          AND encrypted_refresh_token = :encrypted_refresh_token
                        RETURNING id
                        """
                    ),
                    {
                        "id": account_id,
                        "encrypted_refresh_token": encrypted_refresh_token,
                    },
                )
            ).mappings().first()
            await session.commit()
            if updated is None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail={"status": "gmail_account_changed_during_revocation"},
                )
        except HTTPException:
            await session.rollback()
            raise
        except DATABASE_ERRORS:
            await session.rollback()
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={
                    "status": "remote_revoked_local_disconnect_unconfirmed"
                },
            ) from None
        break

    response.delete_cookie(
        key=APP_SESSION_COOKIE_NAME,
        httponly=True,
        secure=oauth_cookie_is_secure(),
        samesite="strict",
        path="/",
    )
    response.headers["Cache-Control"] = "no-store"
    return {"status": "disconnected"}
