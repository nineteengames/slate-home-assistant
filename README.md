# Slate for Home Assistant

Connect any **[Slate]([https://www.codecademy.com](https://gitlab.com/ntgstudios/ntg-notes-releases/-/releases))** to-do (Quick Capture) or Kanban project directly to **Home Assistant** as a native **To-Do List** entity—using only your existing Slate share/sync code (`NTG-XXXX-XXXX`).

- **Zero extra backend setup:** Talks directly to Slate's existing `/sync` routes with zero tokens, accounts, or new APIs.
- **Byte-for-byte Zero-Knowledge E2EE:** Replicates Slate's `v2:` **AES-256-GCM + PBKDF2-HMAC-SHA256 (600,000 iterations)** encryption (plus legacy `v1` decryption) locally inside Home Assistant.
- **Full Two-Way Sync:** Create, edit, check/uncheck, set descriptions & due dates, and delete items from Home Assistant dashboards, automations, or **Assist** voice commands. Changes sync back immediately and appear live in Slate on Windows, Web, and Android.
- **Non-Destructive:** Preserves all Slate fields, custom fields, priorities, checklists, tags, colors, and other columns untouched.
- **Multi-Project Support:** Add as many Slate lists as you want (e.g., Shopping List, Household Chores, Weekend Projects) as separate Home Assistant `todo.*` entities.

---

## Installation

### Option 1: Manual Installation
1. Copy the `custom_components/slate` folder into your Home Assistant configuration directory:
   ```text
   <config>/custom_components/slate/
   ```
2. Restart Home Assistant.
3. Go to **Settings → Devices & Services → + Add Integration** and search for **Slate**.

### Option 2: HACS (Custom Repository)
*(When publishing `home-assistant/` as a dedicated repository for HACS:)*
1. Open **HACS → Integrations → ⋮ → Custom repositories**.
2. Add your repository URL and select **Integration** as the category.
3. Click **Download** on **Slate**, then restart Home Assistant.
4. Go to **Settings → Devices & Services → + Add Integration → Slate**.

---

## Connecting a Slate Project

1. Open **Slate** (Windows, Web, or Android) and open the To-Do / Quick Capture (or Kanban) project you want to sync.
2. Click **Share** (`Teilen`) in the top bar and enable Cloud Sync if it isn't enabled yet.
3. Copy the **Share / Sync Code** (e.g. `NTG-4A9B-2E8F`).
4. In Home Assistant, open **Settings → Devices & Services → + Add Integration → Slate**.
5. Fill in:
   - **Slate Share / Sync Code** *(required)*: Paste `NTG-4A9B-2E8F` (also accepts bare 8-char codes or QR JSON).
   - **List Name** *(optional)*: Custom Home Assistant entity name (defaults to the decrypted project name from Slate).
   - **Sync Server URL** *(optional)*: Defaults to `https://notes-backend.ntgstudios.de` (change if you self-host Slate's backend).
   - **Sync Interval** *(optional)*: Polling interval in seconds (`15`–`3600`, default `45`).
6. Home Assistant immediately fetches and decrypts the project to verify the code before saving.

---

## Supported To-Do Features

| Feature | Supported | How it maps in Slate |
| :--- | :---: | :--- |
| Read items | Yes | Lists active cards (`Todo` / open columns) and completed cards (`Done` column) |
| Add item | Yes | Creates a native Slate card with 9-char base-36 ID & defaults in the `Todo` column |
| Complete / Uncomplete | Yes | Moves the card between `Todo` and `Done` columns cleanly |
| Rename / Description | Yes | Updates `card.name` and `card.note` non-destructively |
| Due date / datetime | Yes | Syncs `card.dueDate` (`YYYY-MM-DD` or `YYYY-MM-DDTHH:MM`) |
| Delete item(s) | Yes | Removes card(s) and re-indexes column `order` |
| Assist & Automations | Yes | Works with `todo.add_item`, `todo.update_item`, `todo.remove_item`, and voice commands |

---

## Running Tests

From the repository root (requires Python 3.11+, `cryptography`, and Node.js for the live TypeScript ↔ Python crypto round-trip test):

```bash
python -m unittest discover -s home-assistant/tests -v
```
