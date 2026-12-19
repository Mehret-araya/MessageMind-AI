import asyncio
from collections.abc import Callable
from datetime import UTC, datetime
import json
from email.header import decode_header, make_header
from email.message import Message
from email.utils import getaddresses, parseaddr
from html.parser import HTMLParser
import logging
from typing import Any
from uuid import UUID

from google.auth.exceptions import RefreshError, TransportError
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from pydantic import ValidationError
import requests
from sqlalchemy import text

from .classification_jobs import (
    GmailAccountNotActiveError,
    SyncedGmailMessage,
    persist_synced_gmail_message,
)
from .oauth import OAuthConfigurationError, OAuthStateError, refresh_credentials


INITIAL_BACKFILL_QUERY = "newer_than:90d"
GMAIL_PAGE_SIZE = 500
MAX_STORED_BODY_CHARS = 100_000
logger = logging.getLogger("uvicorn.error")

GOOGLE_GMAIL_ERROR_CATEGORIES = {
    "accessNotConfigured": "gmail_api_disabled",
    "insufficientPermissions": "gmail_insufficient_permissions",
    "rateLimitExceeded": "gmail_api_rate_limited",
    "userRateLimitExceeded": "gmail_api_rate_limited",
    "dailyLimitExceeded": "gmail_api_rate_limited",
    "quotaExceeded": "gmail_api_rate_limited",
    "backendError": "gmail_api_server_error",
    "internalError": "gmail_api_server_error",
}


def _allowlisted_google_error_reason(error: HttpError) -> str | None:
    try:
        payload = json.loads(error.content)
    except (TypeError, ValueError, UnicodeDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    error_payload = payload.get("error")
    if not isinstance(error_payload, dict):
        return None
    details = error_payload.get("errors")
    if not isinstance(details, list):
        return None
    for detail in details:
        reason = detail.get("reason") if isinstance(detail, dict) else None
        if reason in GOOGLE_GMAIL_ERROR_CATEGORIES:
            return reason
    return None


class GmailSyncError(RuntimeError):
    def __init__(self, code: str, *, retryable: bool):
        super().__init__(code)
        self.code = code
        self.retryable = retryable


class GmailHistoryExpired(GmailSyncError):
    def __init__(self):
        super().__init__("gmail_history_expired", retryable=True)


class GmailResourceNotFound(Exception):
    pass


class _PlainTextHTMLParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._ignored_depth = 0

    def handle_starttag(self, tag, attrs):
        if tag.lower() in {"script", "style"}:
            self._ignored_depth += 1

    def handle_endtag(self, tag):
        if tag.lower() in {"script", "style"} and self._ignored_depth:
            self._ignored_depth -= 1

    def handle_data(self, data):
        if not self._ignored_depth:
            self.parts.append(data)


def build_gmail_service(encrypted_refresh_token: str):
    credentials = refresh_credentials(encrypted_refresh_token)
    return build(
        "gmail",
        "v1",
        credentials=credentials,
        cache_discovery=False,
    )


def _header_value(headers: list[dict[str, Any]], name: str) -> str:
    value = next(
        (
            header.get("value", "")
            for header in headers
            if isinstance(header, dict)
            and isinstance(header.get("name"), str)
            and header["name"].lower() == name.lower()
        ),
        "",
    )
    if not isinstance(value, str):
        return ""
    try:
        return str(make_header(decode_header(value)))
    except (LookupError, UnicodeError, ValueError):
        return value


def _decode_part_data(data: str, charset: str | None) -> str:
    import base64

    try:
        raw = base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))
    except (ValueError, TypeError) as exc:
        raise GmailSyncError("invalid_gmail_message", retryable=False) from exc

    try:
        return raw.decode(charset or "utf-8", errors="replace")
    except LookupError:
        return raw.decode("utf-8", errors="replace")


def _collect_body_parts(payload: dict[str, Any]) -> tuple[list[str], list[str]]:
    plain_text: list[str] = []
    html_text: list[str] = []

    def visit(part: dict[str, Any]) -> None:
        if part.get("filename"):
            return
        mime_type = part.get("mimeType")
        body = part.get("body")
        if isinstance(body, dict) and isinstance(body.get("data"), str):
            content_type = Message()
            content_type["content-type"] = mime_type or "text/plain"
            for header in part.get("headers", []):
                if (
                    isinstance(header, dict)
                    and header.get("name", "").lower() == "content-type"
                    and isinstance(header.get("value"), str)
                ):
                    content_type.replace_header("content-type", header["value"])
                    break
            charset = content_type.get_content_charset()
            decoded = _decode_part_data(body["data"], charset)
            if mime_type == "text/plain":
                plain_text.append(decoded)
            elif mime_type == "text/html":
                parser = _PlainTextHTMLParser()
                parser.feed(decoded)
                html_text.append("".join(parser.parts))

        children = part.get("parts", [])
        if isinstance(children, list):
            for child in children:
                if isinstance(child, dict):
                    visit(child)

    visit(payload)
    return plain_text, html_text


def _extract_body_text(payload: dict[str, Any]) -> str:
    plain_text, html_text = _collect_body_parts(payload)
    parts = plain_text or html_text
    return "\n".join(part for part in parts if part).strip()[
        :MAX_STORED_BODY_CHARS
    ]


def normalize_gmail_message(
    raw_message: dict[str, Any],
    *,
    account_id: str,
) -> SyncedGmailMessage:
    try:
        gmail_message_id = raw_message["id"]
        gmail_thread_id = raw_message["threadId"]
        payload = raw_message["payload"]
        if not all(
            isinstance(value, str) and value
            for value in (gmail_message_id, gmail_thread_id)
        ) or not isinstance(payload, dict):
            raise ValueError("invalid message envelope")

        headers = payload.get("headers", [])
        if not isinstance(headers, list):
            raise ValueError("invalid message headers")
        sender_email = parseaddr(_header_value(headers, "From"))[1].strip().lower()
        if not sender_email:
            raise ValueError("missing sender")

        recipient_headers = [
            _header_value(headers, header_name)
            for header_name in ("To", "Cc", "Bcc")
        ]
        recipients = getaddresses(
            [header for header in recipient_headers if header]
        )
        recipient_emails = sorted(
            {
                address.strip().lower()
                for _, address in recipients
                if address.strip()
            }
        )

        internal_date = raw_message.get("internalDate")
        if not isinstance(internal_date, (str, int)):
            raise ValueError("missing internal date")
        received_at = datetime.fromtimestamp(int(internal_date) / 1000, tz=UTC)
        labels = raw_message.get("labelIds", [])
        if not isinstance(labels, list) or not all(
            isinstance(label, str) for label in labels
        ):
            raise ValueError("invalid message labels")

        return SyncedGmailMessage(
            account_id=account_id,
            gmail_thread_id=gmail_thread_id,
            gmail_message_id=gmail_message_id,
            sender_email=sender_email,
            recipient_emails=recipient_emails,
            subject=_header_value(headers, "Subject")[:2000],
            body_text=_extract_body_text(payload),
            received_at=received_at,
            is_sent_by_user="SENT" in labels,
            is_unread="UNREAD" in labels,
            gmail_labels=labels,
        )
    except GmailSyncError:
        raise
    except (
        KeyError,
        OSError,
        TypeError,
        ValueError,
        OverflowError,
        ValidationError,
    ) as exc:
        raise GmailSyncError("invalid_gmail_message", retryable=False) from exc


class GmailSynchronizer:
    def __init__(
        self,
        session_factory,
        *,
        service_factory: Callable[[str], Any] = build_gmail_service,
    ):
        self.session_factory = session_factory
        self.service_factory = service_factory

    async def sync_account(self, account_id: str, *, mode: str = "manual") -> int:
        try:
            account_uuid = UUID(account_id)
        except (TypeError, ValueError) as exc:
            raise GmailSyncError("invalid_account_id", retryable=False) from exc
        if mode not in {"manual", "reconcile"}:
            raise GmailSyncError("invalid_sync_mode", retryable=False)

        account, state = await self._load_account_and_state(account_uuid)
        try:
            service = await asyncio.to_thread(
                self.service_factory,
                account["encrypted_refresh_token"],
            )
        except OAuthConfigurationError as exc:
            raise GmailSyncError("oauth_not_configured", retryable=False) from exc
        except OAuthStateError as exc:
            cause = exc.__cause__
            retryable = isinstance(cause, (TransportError, requests.RequestException))
            code = (
                "oauth_refresh_unavailable"
                if retryable
                else "oauth_refresh_rejected"
            )
            raise GmailSyncError(code, retryable=retryable) from None
        except (OSError, requests.RequestException, TransportError) as exc:
            raise GmailSyncError(
                "oauth_refresh_unavailable",
                retryable=True,
            ) from exc

        if not state["initial_backfill_completed"] or mode == "reconcile":
            cursor, message_count = await self._reconcile(
                service,
                account_uuid,
            )
            await self._save_success(
                account_uuid,
                cursor,
                initial_backfill_completed=True,
                reconciliation=True,
            )
            return message_count

        try:
            cursor, message_count = await self._sync_history(
                service,
                account_uuid,
                state["history_id"],
            )
            await self._save_success(
                account_uuid,
                cursor,
                initial_backfill_completed=True,
                reconciliation=False,
            )
            return message_count
        except GmailHistoryExpired:
            cursor, message_count = await self._reconcile(
                service,
                account_uuid,
            )
            await self._save_success(
                account_uuid,
                cursor,
                initial_backfill_completed=True,
                reconciliation=True,
            )
            return message_count

    async def _load_account_and_state(self, account_id: UUID):
        async with self.session_factory() as session:
            account_result = await session.execute(
                text(
                    """
                    SELECT encrypted_refresh_token
                    FROM gmail_accounts
                    WHERE id = :account_id
                      AND is_active = TRUE
                    FOR UPDATE
                    """
                ),
                {"account_id": account_id},
            )
            account = account_result.mappings().first()
            if account is None:
                raise GmailSyncError("gmail_account_not_connected", retryable=False)

            await session.execute(
                text(
                    """
                    INSERT INTO gmail_sync_state (account_id)
                    VALUES (:account_id)
                    ON CONFLICT (account_id) DO NOTHING
                    """
                ),
                {"account_id": account_id},
            )
            state_result = await session.execute(
                text(
                    """
                    SELECT history_id, initial_backfill_completed
                    FROM gmail_sync_state
                    WHERE account_id = :account_id
                    """
                ),
                {"account_id": account_id},
            )
            state = state_result.mappings().first()
            await session.commit()

        if state is None:
            raise GmailSyncError("gmail_sync_state_unavailable", retryable=True)
        return account, state

    async def _execute(self, request):
        try:
            return await asyncio.to_thread(request.execute)
        except HttpError as exc:
            response = getattr(exc, "resp", None)
            status_code = getattr(response, "status", None)
            reason = _allowlisted_google_error_reason(exc)
            logger.warning(
                "Gmail API request rejected status=%s reason=%s",
                status_code if isinstance(status_code, int) else "unknown",
                reason or "unclassified",
            )
            if status_code == 404:
                raise GmailResourceNotFound from None
            if status_code == 429:
                raise GmailSyncError(
                    "gmail_api_rate_limited",
                    retryable=True,
                ) from None
            if isinstance(status_code, int) and status_code >= 500:
                raise GmailSyncError(
                    "gmail_api_server_error",
                    retryable=True,
                ) from None
            category = GOOGLE_GMAIL_ERROR_CATEGORIES.get(reason)
            raise GmailSyncError(
                category or "gmail_api_rejected",
                retryable=False,
            ) from None
        except RefreshError:
            raise GmailSyncError("oauth_refresh_rejected", retryable=False) from None
        except (TransportError, requests.RequestException, OSError) as exc:
            raise GmailSyncError("gmail_api_unavailable", retryable=True) from exc

    async def _profile_history_id(self, service) -> str:
        try:
            profile = await self._execute(
                service.users().getProfile(userId="me")
            )
        except GmailResourceNotFound:
            raise GmailSyncError(
                "gmail_profile_unavailable",
                retryable=False,
            ) from None
        history_id = profile.get("historyId") if isinstance(profile, dict) else None
        if not isinstance(history_id, str) or not history_id.isdigit():
            raise GmailSyncError("invalid_gmail_profile", retryable=False)
        return history_id

    async def _reconcile(self, service, account_id: UUID) -> tuple[str, int]:
        for attempt in range(2):
            start_history_id = await self._profile_history_id(service)
            message_count = await self._backfill(service, account_id)
            try:
                cursor, changed_count = await self._sync_history(
                    service,
                    account_id,
                    start_history_id,
                )
                return cursor, message_count + changed_count
            except GmailHistoryExpired:
                if attempt:
                    raise
        raise GmailHistoryExpired()

    async def _backfill(self, service, account_id: UUID) -> int:
        page_token = None
        seen_page_tokens: set[str] = set()
        seen_message_ids: set[str] = set()
        persisted = 0

        while True:
            arguments = {
                "userId": "me",
                "q": INITIAL_BACKFILL_QUERY,
                "maxResults": GMAIL_PAGE_SIZE,
            }
            if page_token is not None:
                arguments["pageToken"] = page_token
            page = await self._execute(
                service.users().messages().list(**arguments)
            )
            if not isinstance(page, dict):
                raise GmailSyncError("invalid_gmail_response", retryable=False)
            messages = page.get("messages", [])
            if not isinstance(messages, list):
                raise GmailSyncError("invalid_gmail_response", retryable=False)

            for reference in messages:
                if not isinstance(reference, dict):
                    raise GmailSyncError("invalid_gmail_response", retryable=False)
                message_id = reference.get("id")
                if not isinstance(message_id, str) or not message_id:
                    raise GmailSyncError("invalid_gmail_response", retryable=False)
                if message_id in seen_message_ids:
                    continue
                seen_message_ids.add(message_id)
                persisted += int(
                    await self._fetch_and_persist(
                        service,
                        account_id,
                        message_id,
                    )
                )

            page_token = page.get("nextPageToken")
            if page_token is None:
                break
            if not isinstance(page_token, str) or page_token in seen_page_tokens:
                raise GmailSyncError("invalid_gmail_pagination", retryable=False)
            seen_page_tokens.add(page_token)

        return persisted

    async def _sync_history(
        self,
        service,
        account_id: UUID,
        start_history_id: str | None,
    ) -> tuple[str, int]:
        if not isinstance(start_history_id, str) or not start_history_id.isdigit():
            raise GmailHistoryExpired()

        page_token = None
        seen_page_tokens: set[str] = set()
        changed_message_ids: list[str] = []
        seen_message_ids: set[str] = set()
        current_history_id = start_history_id

        while True:
            arguments = {
                "userId": "me",
                "startHistoryId": start_history_id,
            }
            if page_token is not None:
                arguments["pageToken"] = page_token
            try:
                page = await self._execute(
                    service.users().history().list(**arguments)
                )
            except GmailResourceNotFound:
                raise GmailHistoryExpired() from None

            if not isinstance(page, dict):
                raise GmailSyncError("invalid_gmail_response", retryable=False)
            page_history_id = page.get("historyId")
            if not isinstance(page_history_id, str) or not page_history_id.isdigit():
                raise GmailSyncError("invalid_gmail_response", retryable=False)
            current_history_id = page_history_id
            history = page.get("history", [])
            if not isinstance(history, list):
                raise GmailSyncError("invalid_gmail_response", retryable=False)

            for event in history:
                if not isinstance(event, dict):
                    raise GmailSyncError("invalid_gmail_response", retryable=False)
                references = []
                for event_name in (
                    "messages",
                    "messagesAdded",
                    "labelsAdded",
                    "labelsRemoved",
                ):
                    event_messages = event.get(event_name, [])
                    if not isinstance(event_messages, list):
                        raise GmailSyncError(
                            "invalid_gmail_response",
                            retryable=False,
                        )
                    for item in event_messages:
                        if not isinstance(item, dict):
                            continue
                        message = item.get("message", item)
                        if isinstance(message, dict):
                            references.append(message)

                for reference in references:
                    message_id = reference.get("id")
                    if (
                        isinstance(message_id, str)
                        and message_id
                        and message_id not in seen_message_ids
                    ):
                        seen_message_ids.add(message_id)
                        changed_message_ids.append(message_id)

            page_token = page.get("nextPageToken")
            if page_token is None:
                break
            if not isinstance(page_token, str) or page_token in seen_page_tokens:
                raise GmailSyncError("invalid_gmail_pagination", retryable=False)
            seen_page_tokens.add(page_token)

        persisted = 0
        for message_id in changed_message_ids:
            persisted += int(
                await self._fetch_and_persist(
                    service,
                    account_id,
                    message_id,
                )
            )
        return current_history_id, persisted

    async def _fetch_and_persist(
        self,
        service,
        account_id: UUID,
        message_id: str,
    ) -> bool:
        try:
            raw_message = await self._execute(
                service.users()
                .messages()
                .get(userId="me", id=message_id, format="full")
            )
        except GmailResourceNotFound:
            return False
        if not isinstance(raw_message, dict):
            raise GmailSyncError("invalid_gmail_response", retryable=False)

        message = normalize_gmail_message(
            raw_message,
            account_id=str(account_id),
        )
        async with self.session_factory() as session:
            try:
                await persist_synced_gmail_message(session, message)
            except GmailAccountNotActiveError:
                raise GmailSyncError(
                    "gmail_account_not_connected",
                    retryable=False,
                ) from None
        return True

    async def _save_success(
        self,
        account_id: UUID,
        history_id: str,
        *,
        initial_backfill_completed: bool,
        reconciliation: bool,
    ) -> None:
        async with self.session_factory() as session:
            await session.execute(
                text(
                    """
                    UPDATE gmail_sync_state
                    SET history_id = :history_id,
                        initial_backfill_completed = :initial_backfill_completed,
                        last_successful_sync_at = NOW(),
                        last_reconciliation_at = CASE
                            WHEN :reconciliation THEN NOW()
                            ELSE last_reconciliation_at
                        END,
                        last_error = NULL,
                        updated_at = NOW()
                    WHERE account_id = :account_id
                    """
                ),
                {
                    "account_id": account_id,
                    "history_id": history_id,
                    "initial_backfill_completed": initial_backfill_completed,
                    "reconciliation": reconciliation,
                },
            )
            await session.execute(
                text(
                    """
                    UPDATE gmail_accounts
                    SET last_synced_at = NOW(),
                        updated_at = NOW()
                    WHERE id = :account_id
                      AND is_active = TRUE
                    """
                ),
                {"account_id": account_id},
            )
            await session.commit()
