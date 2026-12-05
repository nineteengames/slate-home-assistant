"""Async zero-knowledge HTTP sync client for Slate's /sync routes."""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta, timezone
import logging
from typing import Any

import aiohttp

from .const import DEFAULT_SERVER_URL, HTTP_TIMEOUT_SECONDS
from .crypto import (
    InvalidInviteCodeError,
    SlateCryptoError,
    async_decrypt_data,
    async_encrypt_data,
    build_candidate_sync_keys,
    get_sync_room_id,
    validate_invite_code,
)
from .mapping import (
    SlateProjectState,
    SlateSchemaError,
    apply_add_item,
    apply_delete_items,
    apply_update_item,
    extract_project_state,
)


class SlateClientError(Exception):
    """Base error raised by SlateSyncClient."""


class SlateConnectionError(SlateClientError):
    """Raised when the Slate sync server cannot be reached or returns a server error."""


class SlateNotFoundError(SlateClientError):
    """Raised when no project exists on the server for the supplied invite code."""


class SlateDecryptionError(SlateClientError):
    """Raised when the server returned data that cannot be decrypted with the invite code."""


_LOGGER = logging.getLogger(__name__)


def _parse_utc_timestamp(raw_ts: Any) -> datetime | None:
    """Parse an ISO-8601 timestamp string into an aware UTC datetime."""
    if not raw_ts or not isinstance(raw_ts, str):
        return None
    text = raw_ts.strip()
    if not text:
        return None
    try:
        iso_text = text[:-1] + "+00:00" if text.endswith("Z") else text
        parsed = datetime.fromisoformat(iso_text)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except ValueError:
        return None


def _collect_payload_timestamps(payload: dict[str, Any] | None) -> list[str]:
    """Collect any embedded lastUpdatedAt strings inside a Slate sync payload."""
    if not isinstance(payload, dict):
        return []
    found: list[str] = []
    group = payload.get("group")
    if isinstance(group, dict) and isinstance(group.get("lastUpdatedAt"), str):
        found.append(group["lastUpdatedAt"])
    folders = payload.get("folders")
    if isinstance(folders, list):
        for folder in folders:
            if isinstance(folder, dict) and isinstance(folder.get("lastUpdatedAt"), str):
                found.append(folder["lastUpdatedAt"])
    return found


def _next_write_timestamp(
    previous_updated_at: str | None,
    payload: dict[str, Any] | None = None,
) -> str:
    """Compute a strictly-increasing ISO-8601 UTC timestamp (> max previous + 1s).

    Slate's desktop/mobile sync client ignores remote updates unless
    `cloudUpdatedAt.getTime() > localUpdatedAt.getTime() + 1000` (v1.2.0) or
    `cloudUpdatedAt.getTime() > localUpdatedAt.getTime()` (newer builds).
    """
    now = datetime.now(timezone.utc)
    candidates = [previous_updated_at, *_collect_payload_timestamps(payload)]
    latest_prev: datetime | None = None
    for raw_ts in candidates:
        parsed = _parse_utc_timestamp(raw_ts)
        if parsed is not None and (latest_prev is None or parsed > latest_prev):
            latest_prev = parsed

    if latest_prev is not None:
        min_next = latest_prev + timedelta(seconds=2)
        if now < min_next:
            now = min_next
    return now.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


class SlateSyncClient:
    """Zero-knowledge async client talking directly to Slate's existing /sync endpoints."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        invite_code: str,
        *,
        server_url: str = DEFAULT_SERVER_URL,
        preferred_folder_id: str | None = None,
        local_tz: Any | None = None,
    ) -> None:
        self._session = session
        self._raw_invite_code = invite_code
        self._sync_key = validate_invite_code(invite_code)
        self._room_id = get_sync_room_id(self._sync_key)
        self._server_url = (server_url or DEFAULT_SERVER_URL).strip().rstrip("/")
        self._preferred_folder_id = preferred_folder_id
        self._local_tz = local_tz
        self._write_lock = asyncio.Lock()

    @property
    def sync_key(self) -> str:
        """Return the active normalized sync key."""
        return self._sync_key

    @property
    def room_id(self) -> str:
        """Return the 32-char SHA-256 hex room identifier."""
        return self._room_id

    @property
    def server_url(self) -> str:
        """Return the normalized server base URL."""
        return self._server_url

    async def async_fetch_state(self) -> SlateProjectState:
        """Fetch and decrypt the latest remote Slate project snapshot."""
        candidates = build_candidate_sync_keys(self._raw_invite_code)
        if not candidates:
            raise InvalidInviteCodeError("Invalid Slate invite code")

        # Try active key first, then fall back to remaining Slate candidate keys
        ordered_candidates = [self._sync_key] + [c for c in candidates if c != self._sync_key]

        cloud_row: dict[str, Any] | None = None
        matched_key: str | None = None
        timeout = aiohttp.ClientTimeout(total=HTTP_TIMEOUT_SECONDS)

        for candidate in ordered_candidates:
            room_id = get_sync_room_id(candidate)
            url = f"{self._server_url}/sync/{room_id}"
            try:
                async with self._session.get(url, timeout=timeout) as resp:
                    if resp.status == 200:
                        cloud_row = await resp.json()
                        matched_key = candidate
                        break
                    if resp.status == 404:
                        continue
                    raise SlateConnectionError(f"Slate server returned HTTP {resp.status}")
            except (aiohttp.ClientError, asyncio.TimeoutError) as err:
                raise SlateConnectionError(f"Cannot connect to Slate server: {err}") from err

        if cloud_row is None or matched_key is None:
            raise SlateNotFoundError("Project not found on Slate sync server")

        # Lock onto the matched candidate key/room_id
        self._sync_key = matched_key
        self._room_id = get_sync_room_id(matched_key)

        encrypted_data = cloud_row.get("data")
        if not isinstance(encrypted_data, str) or not encrypted_data:
            raise SlateDecryptionError("Remote sync entry has no encrypted data")

        try:
            payload = await async_decrypt_data(encrypted_data, matched_key)
        except SlateCryptoError as err:
            raise SlateDecryptionError(str(err)) from err

        try:
            return extract_project_state(
                payload,
                str(cloud_row.get("updated_at") or ""),
                preferred_folder_id=self._preferred_folder_id,
                local_tz=self._local_tz,
            )
        except SlateSchemaError as err:
            raise SlateDecryptionError(str(err)) from err

    async def _async_push_payload(self, payload: dict[str, Any], updated_at: str) -> None:
        """Encrypt a Slate project payload in v2 format and POST it to /sync."""
        encrypted = await async_encrypt_data(payload, self._sync_key)
        url = f"{self._server_url}/sync"
        body = {
            "sync_id": self._room_id,
            "data": encrypted,
            "updated_at": updated_at,
        }
        timeout = aiohttp.ClientTimeout(total=HTTP_TIMEOUT_SECONDS)
        try:
            async with self._session.post(url, json=body, timeout=timeout) as resp:
                if resp.status != 200:
                    raise SlateConnectionError(f"Slate upload failed with HTTP {resp.status}")
                _LOGGER.debug(
                    "Pushed Slate sync update for room %s (updated_at=%s)",
                    self._room_id[:8],
                    updated_at,
                )
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            raise SlateConnectionError(f"Failed to push update to Slate server: {err}") from err

    async def async_create_item(
        self,
        *,
        summary: str,
        completed: bool = False,
        description: str | None = None,
        due: date | datetime | None = None,
    ) -> SlateProjectState:
        """Safe write cycle: fetch latest -> merge new item -> re-encrypt -> push."""
        async with self._write_lock:
            latest = await self.async_fetch_state()
            new_ts = _next_write_timestamp(latest.updated_at, latest.payload)
            updated_payload, _ = apply_add_item(
                latest.payload,
                summary=summary,
                completed=completed,
                description=description,
                due=due,
                preferred_folder_id=self._preferred_folder_id,
                timestamp_iso=new_ts,
                local_tz=self._local_tz,
            )
            await self._async_push_payload(updated_payload, new_ts)
            return extract_project_state(
                updated_payload,
                new_ts,
                preferred_folder_id=self._preferred_folder_id,
                local_tz=self._local_tz,
            )

    async def async_update_item(
        self,
        *,
        uid: str,
        summary: str | None = None,
        completed: bool | None = None,
        description: str | None = None,
        update_description: bool = False,
        due: date | datetime | None = None,
        update_due: bool = False,
    ) -> SlateProjectState:
        """Safe write cycle: fetch latest -> merge card edit/toggle -> re-encrypt -> push."""
        async with self._write_lock:
            latest = await self.async_fetch_state()
            new_ts = _next_write_timestamp(latest.updated_at, latest.payload)
            updated_payload = apply_update_item(
                latest.payload,
                uid=uid,
                summary=summary,
                completed=completed,
                description=description,
                update_description=update_description,
                due=due,
                update_due=update_due,
                preferred_folder_id=self._preferred_folder_id,
                timestamp_iso=new_ts,
                local_tz=self._local_tz,
            )
            await self._async_push_payload(updated_payload, new_ts)
            return extract_project_state(
                updated_payload,
                new_ts,
                preferred_folder_id=self._preferred_folder_id,
                local_tz=self._local_tz,
            )

    async def async_delete_items(self, uids: list[str]) -> SlateProjectState:
        """Safe write cycle: fetch latest -> remove items -> re-encrypt -> push."""
        async with self._write_lock:
            latest = await self.async_fetch_state()
            new_ts = _next_write_timestamp(latest.updated_at, latest.payload)
            updated_payload = apply_delete_items(
                latest.payload,
                uids=uids,
                preferred_folder_id=self._preferred_folder_id,
                timestamp_iso=new_ts,
            )
            await self._async_push_payload(updated_payload, new_ts)
            return extract_project_state(
                updated_payload,
                new_ts,
                preferred_folder_id=self._preferred_folder_id,
                local_tz=self._local_tz,
            )
