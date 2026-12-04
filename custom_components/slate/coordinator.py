"""DataUpdateCoordinator for Slate zero-knowledge project sync."""

from __future__ import annotations

from datetime import date, datetime, timedelta
import logging
from typing import TYPE_CHECKING

from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .client import (
    SlateClientError,
    SlateConnectionError,
    SlateDecryptionError,
    SlateNotFoundError,
    SlateSyncClient,
)
from .const import DOMAIN
from .mapping import SlateProjectState

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry

_LOGGER = logging.getLogger(__name__)


class SlateDataUpdateCoordinator(DataUpdateCoordinator[SlateProjectState]):
    """Coordinator that polls a Slate project and serializes safe write cycles."""

    config_entry: ConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        client: SlateSyncClient,
        scan_interval: int,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN}_{client.room_id[:8]}",
            update_interval=timedelta(seconds=scan_interval),
        )
        self.client = client

    async def _async_update_data(self) -> SlateProjectState:
        """Fetch and decrypt the latest Slate project snapshot."""
        try:
            return await self.client.async_fetch_state()
        except SlateNotFoundError as err:
            raise UpdateFailed(
                f"Slate project ({self.client.room_id[:8]}) was not found on the sync server"
            ) from err
        except SlateDecryptionError as err:
            raise UpdateFailed(f"Failed to decrypt Slate project: {err}") from err
        except (SlateConnectionError, SlateClientError) as err:
            raise UpdateFailed(f"Error communicating with Slate sync server: {err}") from err

    async def async_create_item(
        self,
        *,
        summary: str,
        completed: bool = False,
        description: str | None = None,
        due: date | datetime | None = None,
    ) -> None:
        """Create a new item in Slate using a safe fetch-merge-encrypt-push cycle."""
        new_state = await self.client.async_create_item(
            summary=summary,
            completed=completed,
            description=description,
            due=due,
        )
        self.async_set_updated_data(new_state)
        await self.async_request_refresh()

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
    ) -> None:
        """Update an existing item in Slate using a safe fetch-merge-encrypt-push cycle."""
        new_state = await self.client.async_update_item(
            uid=uid,
            summary=summary,
            completed=completed,
            description=description,
            update_description=update_description,
            due=due,
            update_due=update_due,
        )
        self.async_set_updated_data(new_state)
        await self.async_request_refresh()

    async def async_delete_items(self, uids: list[str]) -> None:
        """Delete one or more items from Slate using a safe fetch-merge-encrypt-push cycle."""
        new_state = await self.client.async_delete_items(uids)
        self.async_set_updated_data(new_state)
        await self.async_request_refresh()
