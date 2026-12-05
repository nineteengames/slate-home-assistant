"""Non-destructive mapping between Slate project payloads and Home Assistant to-do items.

This module has zero Home Assistant runtime imports so it can be unit-tested standalone
and imported cleanly inside Home Assistant.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Any

from .const import DONE_COLUMN_NAMES, TODO_COLUMN_NAMES
from .crypto import generate_slate_id


@dataclass(frozen=True, slots=True)
class SlateTodoRecord:
    """Normalized representation of a Slate card as a to-do item."""

    uid: str
    summary: str
    completed: bool
    description: str | None = None
    due: date | datetime | None = None


@dataclass(frozen=True, slots=True)
class SlateProjectState:
    """Parsed snapshot of a decrypted Slate sync document."""

    payload: dict[str, Any]
    updated_at: str
    folder_id: str
    folder_name: str
    folder_type: str
    items: list[SlateTodoRecord]


class SlateSchemaError(ValueError):
    """Raised when a decrypted payload does not contain a valid Slate project."""


def _is_done_column(col: dict[str, Any]) -> bool:
    col_id = str(col.get("id", ""))
    col_name = str(col.get("name", "")).strip().lower()
    return col_id.startswith("col_done_") or col_name in DONE_COLUMN_NAMES


def _is_todo_column(col: dict[str, Any]) -> bool:
    col_id = str(col.get("id", ""))
    col_name = str(col.get("name", "")).strip().lower()
    return col_id.startswith("col_todo_") or col_name in TODO_COLUMN_NAMES


def resolve_target_folder(
    payload: dict[str, Any], preferred_folder_id: str | None = None
) -> dict[str, Any]:
    """Select the target folder dict inside a single-project or shared-group payload."""
    if not isinstance(payload, dict):
        raise SlateSchemaError("Decrypted payload must be a JSON object")

    folders = payload.get("folders")
    if not isinstance(folders, list) or not folders:
        raise SlateSchemaError("Decrypted payload contains no folders")

    if preferred_folder_id:
        for folder in folders:
            if isinstance(folder, dict) and folder.get("id") == preferred_folder_id:
                return folder

    # If a shared group contains multiple projects, prefer a quick-capture (to-do) project
    if payload.get("kind") == "group":
        for folder in folders:
            if isinstance(folder, dict) and folder.get("type") == "quick-capture":
                return folder

    first = folders[0]
    if not isinstance(first, dict) or not first.get("id"):
        raise SlateSchemaError("Target Slate folder is missing an id")
    return first


def resolve_todo_and_done_columns(
    payload: dict[str, Any],
    folder: dict[str, Any],
    *,
    ensure_exists: bool = False,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None, list[dict[str, Any]]]:
    """Locate the active (todo) and completed (done) columns for a Slate folder.

    Matches `QuickCaptureView.tsx` exactly for `quick-capture` folders, and handles
    `kanban` or generic folders gracefully.
    """
    folder_id = str(folder["id"])
    folder_type = str(folder.get("type") or "kanban")
    columns_list = payload.setdefault("columns", [])
    if not isinstance(columns_list, list):
        columns_list = []
        payload["columns"] = columns_list

    folder_cols = sorted(
        [c for c in columns_list if isinstance(c, dict) and c.get("folderId") == folder_id],
        key=lambda c: c.get("order", 0),
    )

    todo_col: dict[str, Any] | None = None
    done_col: dict[str, Any] | None = None

    if folder_type == "quick-capture":
        # Exact mirror of QuickCaptureView.tsx lines 19-27
        todo_col = next((c for c in folder_cols if str(c.get("id", "")).startswith("col_todo_")), None)
        if todo_col is None and folder_cols:
            todo_col = folder_cols[0]

        done_col = next((c for c in folder_cols if str(c.get("id", "")).startswith("col_done_")), None)
        if done_col is None and len(folder_cols) > 1:
            done_col = next((c for c in folder_cols if c is not todo_col), folder_cols[1])
    else:
        # Kanban / general project: look for explicit done & todo columns
        done_col = next((c for c in folder_cols if _is_done_column(c)), None)
        if done_col is None and len(folder_cols) >= 2:
            done_col = folder_cols[-1]

        todo_col = next((c for c in folder_cols if c is not done_col and _is_todo_column(c)), None)
        if todo_col is None:
            todo_col = next((c for c in folder_cols if c is not done_col), None)
        if todo_col is None and folder_cols:
            todo_col = folder_cols[0]

    if ensure_exists:
        if todo_col is None:
            todo_col = {
                "id": f"col_todo_{folder_id}",
                "folderId": folder_id,
                "name": "Todo",
                "order": 0,
            }
            columns_list.append(todo_col)
            folder_cols.append(todo_col)

        if done_col is None:
            max_order = max((int(c.get("order", 0)) for c in folder_cols), default=0)
            done_col = {
                "id": f"col_done_{folder_id}",
                "folderId": folder_id,
                "name": "Done",
                "order": max_order + 1,
            }
            columns_list.append(done_col)
            folder_cols.append(done_col)

    return todo_col, done_col, folder_cols


def parse_slate_due_date(
    raw_due: Any, local_tz: timezone | Any | None = None
) -> date | datetime | None:
    """Parse Slate's `card.dueDate` string into a Python date or timezone-aware datetime."""
    if not raw_due or not isinstance(raw_due, str):
        return None
    text = raw_due.strip()
    if not text:
        return None

    # Date-only string: YYYY-MM-DD
    if len(text) == 10 and text[4] == "-" and text[7] == "-":
        try:
            return date.fromisoformat(text)
        except ValueError:
            return None

    # Datetime string (Slate uses YYYY-MM-DDTHH:MM or full ISO-8601)
    try:
        iso_text = text[:-1] + "+00:00" if text.endswith("Z") else text
        parsed = datetime.fromisoformat(iso_text)
        if parsed.tzinfo is None:
            tz = local_tz if local_tz is not None else datetime.now().astimezone().tzinfo
            parsed = parsed.replace(tzinfo=tz)
        return parsed
    except ValueError:
        return None


def format_slate_due_date(
    due: date | datetime | None, local_tz: timezone | Any | None = None
) -> str:
    """Format a Home Assistant date or datetime into Slate's native `card.dueDate` format."""
    if due is None:
        return ""
    if isinstance(due, datetime):
        target_tz = local_tz if local_tz is not None else datetime.now().astimezone().tzinfo
        local_dt = due.astimezone(target_tz) if due.tzinfo is not None and target_tz is not None else due
        return local_dt.strftime("%Y-%m-%dT%H:%M")
    if isinstance(due, date):
        return due.isoformat()
    if isinstance(due, str):
        return due.strip()
    return ""


def extract_project_state(
    payload: dict[str, Any],
    updated_at: str,
    *,
    preferred_folder_id: str | None = None,
    local_tz: Any | None = None,
) -> SlateProjectState:
    """Extract normalized to-do records from a decrypted Slate sync payload."""
    folder = resolve_target_folder(payload, preferred_folder_id=preferred_folder_id)
    folder_id = str(folder["id"])
    folder_name = str(folder.get("name") or "Slate")
    folder_type = str(folder.get("type") or "kanban")

    todo_col, done_col, folder_cols = resolve_todo_and_done_columns(
        payload, folder, ensure_exists=False
    )
    folder_col_ids = {str(c["id"]) for c in folder_cols if c.get("id")}
    done_col_id = str(done_col["id"]) if done_col and done_col.get("id") else None
    todo_col_id = str(todo_col["id"]) if todo_col and todo_col.get("id") else None

    cards = payload.get("cards")
    if not isinstance(cards, list):
        cards = []

    folder_cards = [
        c
        for c in cards
        if isinstance(c, dict) and c.get("id") and str(c.get("columnId", "")) in folder_col_ids
    ]

    # Sort active cards by column order then card order; completed cards descending by order (matching QuickCaptureView)
    col_order_map = {str(c["id"]): int(c.get("order", 0)) for c in folder_cols if c.get("id")}

    active_cards = [c for c in folder_cards if str(c.get("columnId", "")) != done_col_id]
    completed_cards = [c for c in folder_cards if str(c.get("columnId", "")) == done_col_id]

    active_cards.sort(
        key=lambda c: (
            0 if str(c.get("columnId", "")) == todo_col_id else 1,
            col_order_map.get(str(c.get("columnId", "")), 999),
            int(c.get("order", 0)),
        )
    )
    completed_cards.sort(key=lambda c: int(c.get("order", 0)), reverse=True)

    items: list[SlateTodoRecord] = []
    for card, is_completed in [(c, False) for c in active_cards] + [
        (c, True) for c in completed_cards
    ]:
        note = card.get("note")
        description = note if isinstance(note, str) and note != "" else None
        items.append(
            SlateTodoRecord(
                uid=str(card["id"]),
                summary=str(card.get("name", "")),
                completed=is_completed,
                description=description,
                due=parse_slate_due_date(card.get("dueDate"), local_tz=local_tz),
            )
        )

    return SlateProjectState(
        payload=payload,
        updated_at=updated_at,
        folder_id=folder_id,
        folder_name=folder_name,
        folder_type=folder_type,
        items=items,
    )


def _reindex_column_cards(cards: list[dict[str, Any]], column_id: str) -> None:
    """Normalize `order` sequentially (0..N-1) for cards in a single column without altering other fields."""
    col_cards = [c for c in cards if isinstance(c, dict) and c.get("columnId") == column_id]
    col_cards.sort(key=lambda c: int(c.get("order", 0)))
    for idx, card in enumerate(col_cards):
        card["order"] = idx


def _stamp_payload_timestamp(
    payload: dict[str, Any], folder: dict[str, Any], new_updated_at: str
) -> None:
    """Update `lastUpdatedAt` on the target folder (and group if shared group)."""
    folder["lastUpdatedAt"] = new_updated_at
    if payload.get("kind") == "group" and isinstance(payload.get("group"), dict):
        payload["group"]["lastUpdatedAt"] = new_updated_at


def apply_add_item(
    payload: dict[str, Any],
    *,
    summary: str,
    completed: bool = False,
    description: str | None = None,
    due: date | datetime | None = None,
    preferred_folder_id: str | None = None,
    timestamp_iso: str,
    local_tz: Any | None = None,
) -> tuple[dict[str, Any], str]:
    """Return a deep-copied payload with a new Slate card appended, preserving all other data."""
    updated = copy.deepcopy(payload)
    folder = resolve_target_folder(updated, preferred_folder_id=preferred_folder_id)
    todo_col, done_col, _ = resolve_todo_and_done_columns(updated, folder, ensure_exists=True)
    assert todo_col is not None and done_col is not None

    target_col_id = str(done_col["id"] if completed else todo_col["id"])
    cards = updated.setdefault("cards", [])
    if not isinstance(cards, list):
        cards = []
        updated["cards"] = cards

    existing_ids = {str(c.get("id")) for c in cards if isinstance(c, dict)}
    new_id = generate_slate_id()
    while new_id in existing_ids:
        new_id = generate_slate_id()

    col_cards = [c for c in cards if isinstance(c, dict) and c.get("columnId") == target_col_id]
    next_order = len(col_cards)

    # Exact card defaults matching Slate's store.tsx addCard()
    new_card: dict[str, Any] = {
        "id": new_id,
        "columnId": target_col_id,
        "name": summary,
        "note": description if description is not None else "",
        "dueDate": format_slate_due_date(due, local_tz=local_tz),
        "order": next_order,
        "tags": [],
        "color": "",
        "createdAt": timestamp_iso,
    }
    cards.append(new_card)
    _stamp_payload_timestamp(updated, folder, timestamp_iso)
    return updated, new_id


def apply_update_item(
    payload: dict[str, Any],
    *,
    uid: str,
    summary: str | None = None,
    completed: bool | None = None,
    description: str | None = None,
    update_description: bool = False,
    due: date | datetime | None = None,
    update_due: bool = False,
    preferred_folder_id: str | None = None,
    timestamp_iso: str,
    local_tz: Any | None = None,
) -> dict[str, Any]:
    """Return a deep-copied payload with one card updated non-destructively."""
    updated = copy.deepcopy(payload)
    folder = resolve_target_folder(updated, preferred_folder_id=preferred_folder_id)
    todo_col, done_col, _ = resolve_todo_and_done_columns(updated, folder, ensure_exists=True)
    assert todo_col is not None and done_col is not None

    cards = updated.get("cards")
    if not isinstance(cards, list):
        raise KeyError(f"Card {uid} not found")

    target_card = next(
        (c for c in cards if isinstance(c, dict) and str(c.get("id")) == str(uid)), None
    )
    if target_card is None:
        raise KeyError(f"Card {uid} not found")

    if summary is not None:
        target_card["name"] = summary

    if update_description:
        target_card["note"] = description if description is not None else ""

    if update_due:
        target_card["dueDate"] = format_slate_due_date(due, local_tz=local_tz)

    if completed is not None:
        old_col_id = str(target_card.get("columnId", ""))
        done_col_id = str(done_col["id"])
        todo_col_id = str(todo_col["id"])
        currently_completed = old_col_id == done_col_id

        if completed and not currently_completed:
            dest_cards = [c for c in cards if isinstance(c, dict) and c.get("columnId") == done_col_id]
            target_card["columnId"] = done_col_id
            target_card["order"] = len(dest_cards)
            _reindex_column_cards(cards, old_col_id)
        elif not completed and currently_completed:
            dest_cards = [c for c in cards if isinstance(c, dict) and c.get("columnId") == todo_col_id]
            target_card["columnId"] = todo_col_id
            target_card["order"] = len(dest_cards)
            _reindex_column_cards(cards, old_col_id)

    _stamp_payload_timestamp(updated, folder, timestamp_iso)
    return updated


def apply_delete_items(
    payload: dict[str, Any],
    *,
    uids: list[str],
    preferred_folder_id: str | None = None,
    timestamp_iso: str,
) -> dict[str, Any]:
    """Return a deep-copied payload with the specified card UIDs removed and orders re-indexed."""
    updated = copy.deepcopy(payload)
    folder = resolve_target_folder(updated, preferred_folder_id=preferred_folder_id)

    cards = updated.get("cards")
    if not isinstance(cards, list):
        _stamp_payload_timestamp(updated, folder, timestamp_iso)
        return updated

    uid_set = {str(u) for u in uids}
    affected_columns: set[str] = set()
    kept_cards: list[dict[str, Any]] = []

    for card in cards:
        if isinstance(card, dict) and str(card.get("id")) in uid_set:
            if card.get("columnId"):
                affected_columns.add(str(card["columnId"]))
            continue
        kept_cards.append(card)

    updated["cards"] = kept_cards
    for col_id in affected_columns:
        _reindex_column_cards(kept_cards, col_id)

    _stamp_payload_timestamp(updated, folder, timestamp_iso)
    return updated
