"""The Slate custom integration for Home Assistant."""

from __future__ import annotations

from typing import TypeAlias

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util import dt as dt_util

from .client import SlateSyncClient
from .const import (
    CONF_FOLDER_ID,
    CONF_INVITE_CODE,
    CONF_SCAN_INTERVAL,
    CONF_SERVER_URL,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_SERVER_URL,
)
from .coordinator import SlateDataUpdateCoordinator

PLATFORMS: list[Platform] = [Platform.TODO]

SlateConfigEntry: TypeAlias = "ConfigEntry[SlateDataUpdateCoordinator]"


async def async_setup_entry(hass: HomeAssistant, entry: SlateConfigEntry) -> bool:
    """Set up a Slate to-do project from a config entry."""
    session = async_get_clientsession(hass)
    invite_code: str = entry.data[CONF_INVITE_CODE]
    server_url: str = entry.data.get(CONF_SERVER_URL, DEFAULT_SERVER_URL)
    preferred_folder_id: str | None = entry.data.get(CONF_FOLDER_ID)
    scan_interval: int = int(
        entry.options.get(
            CONF_SCAN_INTERVAL,
            entry.data.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
        )
    )

    client = SlateSyncClient(
        session=session,
        invite_code=invite_code,
        server_url=server_url,
        preferred_folder_id=preferred_folder_id,
        local_tz=dt_util.get_default_time_zone(),
    )

    coordinator = SlateDataUpdateCoordinator(
        hass=hass,
        entry=entry,
        client=client,
        scan_interval=scan_interval,
    )
    await coordinator.async_config_entry_first_refresh()

    entry.runtime_data = coordinator
    entry.async_on_unload(entry.add_update_listener(async_reload_entry))

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: SlateConfigEntry) -> bool:
    """Unload a Slate config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_reload_entry(hass: HomeAssistant, entry: SlateConfigEntry) -> None:
    """Reload a Slate config entry when options are updated."""
    await hass.config_entries.async_reload(entry.entry_id)
