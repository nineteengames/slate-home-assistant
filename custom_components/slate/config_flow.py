"""UI Config Flow and Options Flow for the Slate integration."""

from __future__ import annotations

import logging
from typing import Any
from urllib.parse import urlparse

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util import dt as dt_util

from .client import (
    SlateConnectionError,
    SlateDecryptionError,
    SlateNotFoundError,
    SlateSyncClient,
)
from .const import (
    CONF_CUSTOM_NAME,
    CONF_FOLDER_ID,
    CONF_INVITE_CODE,
    CONF_SCAN_INTERVAL,
    CONF_SERVER_URL,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_SERVER_URL,
    DOMAIN,
    MAX_SCAN_INTERVAL,
    MIN_SCAN_INTERVAL,
)
from .crypto import InvalidInviteCodeError, is_team_invite_code, validate_invite_code

_LOGGER = logging.getLogger(__name__)


def _validate_server_url(raw_url: str | None) -> str:
    """Validate and normalize the Slate sync server base URL."""
    url = (raw_url or DEFAULT_SERVER_URL).strip().rstrip("/")
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("invalid_url")
    return url


def _build_unique_id(server_url: str, room_id: str) -> str:
    """Build a deterministic unique ID per (server, room) to prevent duplicate entries."""
    return f"{server_url.lower()}::{room_id.lower()}"


class SlateConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a UI config flow for adding a Slate to-do project."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> SlateOptionsFlow:
        """Return the options flow handler."""
        return SlateOptionsFlow(config_entry)

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the initial step where the user enters a Slate invite/sync code."""
        errors: dict[str, str] = {}

        if user_input is not None:
            raw_code = str(user_input.get(CONF_INVITE_CODE, "")).strip()
            custom_name = str(user_input.get(CONF_CUSTOM_NAME, "")).strip()
            raw_server_url = str(user_input.get(CONF_SERVER_URL, DEFAULT_SERVER_URL)).strip()
            scan_interval = int(user_input.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL))

            try:
                server_url = _validate_server_url(raw_server_url)
            except ValueError:
                errors[CONF_SERVER_URL] = "invalid_url"
                server_url = DEFAULT_SERVER_URL

            if not errors:
                if is_team_invite_code(raw_code):
                    errors[CONF_INVITE_CODE] = "team_code_unsupported"
                else:
                    try:
                        validate_invite_code(raw_code)
                    except InvalidInviteCodeError:
                        errors[CONF_INVITE_CODE] = "invalid_code"

            if not errors:
                session = async_get_clientsession(self.hass)
                client = SlateSyncClient(
                    session=session,
                    invite_code=raw_code,
                    server_url=server_url,
                    local_tz=dt_util.get_default_time_zone(),
                )
                try:
                    state = await client.async_fetch_state()
                except InvalidInviteCodeError:
                    errors[CONF_INVITE_CODE] = "invalid_code"
                except SlateNotFoundError:
                    errors["base"] = "project_not_found"
                except SlateDecryptionError:
                    errors["base"] = "decryption_failed"
                except SlateConnectionError:
                    errors["base"] = "cannot_connect"
                except Exception:  # noqa: BLE001
                    _LOGGER.exception("Unexpected error connecting to Slate project")
                    errors["base"] = "unknown"
                else:
                    unique_id = _build_unique_id(server_url, client.room_id)
                    await self.async_set_unique_id(unique_id)
                    self._abort_if_unique_id_configured()

                    entry_title = custom_name or state.folder_name or "Slate"
                    data: dict[str, Any] = {
                        CONF_INVITE_CODE: client.sync_key,
                        CONF_SERVER_URL: server_url,
                        CONF_SCAN_INTERVAL: scan_interval,
                        CONF_FOLDER_ID: state.folder_id,
                    }
                    if custom_name:
                        data[CONF_CUSTOM_NAME] = custom_name

                    return self.async_create_entry(title=entry_title, data=data)

        defaults = user_input or {}
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_INVITE_CODE,
                    default=defaults.get(CONF_INVITE_CODE, ""),
                ): str,
                vol.Optional(
                    CONF_CUSTOM_NAME,
                    default=defaults.get(CONF_CUSTOM_NAME, ""),
                ): str,
                vol.Optional(
                    CONF_SERVER_URL,
                    default=defaults.get(CONF_SERVER_URL, DEFAULT_SERVER_URL),
                ): str,
                vol.Optional(
                    CONF_SCAN_INTERVAL,
                    default=defaults.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
                ): vol.All(
                    vol.Coerce(int),
                    vol.Range(min=MIN_SCAN_INTERVAL, max=MAX_SCAN_INTERVAL),
                ),
            }
        )

        return self.async_show_form(
            step_id="user",
            data_schema=schema,
            errors=errors,
        )


class SlateOptionsFlow(OptionsFlow):
    """Allow users to update custom name and polling interval after setup."""

    def __init__(self, config_entry: ConfigEntry | None = None) -> None:
        self._config_entry = config_entry

    @property
    def _entry(self) -> ConfigEntry:
        return self._config_entry if self._config_entry is not None else self.config_entry

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Manage Slate integration options."""
        if user_input is not None:
            cleaned_name = str(user_input.get(CONF_CUSTOM_NAME, "")).strip()
            scan_interval = int(user_input.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL))
            options: dict[str, Any] = {
                CONF_SCAN_INTERVAL: scan_interval,
                CONF_CUSTOM_NAME: cleaned_name,
            }
            return self.async_create_entry(title="", data=options)

        current_name = self._entry.options.get(
            CONF_CUSTOM_NAME,
            self._entry.data.get(CONF_CUSTOM_NAME, ""),
        )
        current_interval = self._entry.options.get(
            CONF_SCAN_INTERVAL,
            self._entry.data.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
        )

        schema = vol.Schema(
            {
                vol.Optional(CONF_CUSTOM_NAME, default=current_name): str,
                vol.Optional(CONF_SCAN_INTERVAL, default=current_interval): vol.All(
                    vol.Coerce(int),
                    vol.Range(min=MIN_SCAN_INTERVAL, max=MAX_SCAN_INTERVAL),
                ),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
