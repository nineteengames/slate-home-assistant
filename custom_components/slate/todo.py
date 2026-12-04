"""Native Home Assistant To-Do List entity platform for Slate."""

from __future__ import annotations

from homeassistant.components.todo import (
    TodoItem,
    TodoItemStatus,
    TodoListEntity,
    TodoListEntityFeature,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import SlateConfigEntry
from .client import SlateClientError
from .const import CONF_CUSTOM_NAME, CONF_FOLDER_ID, DOMAIN
from .coordinator import SlateDataUpdateCoordinator


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SlateConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up a Slate To-Do List entity from a config entry."""
    coordinator = entry.runtime_data
    async_add_entities([SlateTodoListEntity(coordinator, entry)])


class SlateTodoListEntity(CoordinatorEntity[SlateDataUpdateCoordinator], TodoListEntity):
    """Native Home Assistant To-Do List backed by a zero-knowledge Slate project."""

    _attr_has_entity_name = False
    _attr_supported_features = (
        TodoListEntityFeature.CREATE_TODO_ITEM
        | TodoListEntityFeature.UPDATE_TODO_ITEM
        | TodoListEntityFeature.DELETE_TODO_ITEM
        | TodoListEntityFeature.SET_DESCRIPTION_ON_ITEM
        | TodoListEntityFeature.SET_DUE_DATE_ON_ITEM
        | TodoListEntityFeature.SET_DUE_DATETIME_ON_ITEM
    )

    def __init__(
        self,
        coordinator: SlateDataUpdateCoordinator,
        entry: SlateConfigEntry,
    ) -> None:
        super().__init__(coordinator)
        self._entry = entry
        folder_id = (
            coordinator.data.folder_id
            if coordinator.data is not None
            else str(entry.data.get(CONF_FOLDER_ID) or "default")
        )
        self._attr_unique_id = f"{coordinator.client.room_id}_{folder_id}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, coordinator.client.room_id)},
            name=self._resolve_name(),
            manufacturer="NTG Studios",
            model="Slate Sync Project",
            entry_type=DeviceEntryType.SERVICE,
        )

    def _resolve_name(self) -> str:
        custom_name = str(
            self._entry.options.get(
                CONF_CUSTOM_NAME,
                self._entry.data.get(CONF_CUSTOM_NAME, ""),
            )
            or ""
        ).strip()
        if custom_name:
            return custom_name
        if self.coordinator.data and self.coordinator.data.folder_name:
            return self.coordinator.data.folder_name
        return self._entry.title or "Slate"

    @property
    def name(self) -> str:
        """Return the display name of the Slate to-do list."""
        return self._resolve_name()

    @property
    def todo_items(self) -> list[TodoItem] | None:
        """Return the current to-do items synced from Slate."""
        if self.coordinator.data is None:
            return None

        return [
            TodoItem(
                uid=record.uid,
                summary=record.summary,
                status=(
                    TodoItemStatus.COMPLETED
                    if record.completed
                    else TodoItemStatus.NEEDS_ACTION
                ),
                description=record.description,
                due=record.due,
            )
            for record in self.coordinator.data.items
        ]

    async def async_create_todo_item(self, item: TodoItem) -> None:
        """Add a new to-do item to Slate."""
        summary = (item.summary or "").strip()
        if not summary:
            raise HomeAssistantError("To-do item summary cannot be empty")
        try:
            await self.coordinator.async_create_item(
                summary=summary,
                completed=(item.status == TodoItemStatus.COMPLETED),
                description=item.description,
                due=item.due,
            )
        except SlateClientError as err:
            raise HomeAssistantError(f"Failed to create Slate item: {err}") from err

    async def async_update_todo_item(self, item: TodoItem) -> None:
        """Update an existing to-do item (summary, status, description, due date) in Slate."""
        if not item.uid:
            raise HomeAssistantError("Cannot update Slate item without uid")

        completed: bool | None = None
        if item.status is not None:
            completed = item.status == TodoItemStatus.COMPLETED

        try:
            await self.coordinator.async_update_item(
                uid=item.uid,
                summary=item.summary,
                completed=completed,
                description=item.description,
                update_description=True,
                due=item.due,
                update_due=True,
            )
        except KeyError as err:
            raise HomeAssistantError(f"Slate item '{item.uid}' no longer exists") from err
        except SlateClientError as err:
            raise HomeAssistantError(f"Failed to update Slate item: {err}") from err

    async def async_delete_todo_items(self, uids: list[str]) -> None:
        """Delete one or more to-do items from Slate."""
        if not uids:
            return
        try:
            await self.coordinator.async_delete_items(uids)
        except SlateClientError as err:
            raise HomeAssistantError(f"Failed to delete Slate items: {err}") from err
