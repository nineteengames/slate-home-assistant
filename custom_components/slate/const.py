"""Constants for the Slate Home Assistant integration."""

from __future__ import annotations

DOMAIN = "slate"

# Configuration keys
CONF_INVITE_CODE = "invite_code"
CONF_CUSTOM_NAME = "custom_name"
CONF_SERVER_URL = "server_url"
CONF_SCAN_INTERVAL = "scan_interval"
CONF_FOLDER_ID = "folder_id"

# Defaults & safe bounds
DEFAULT_SERVER_URL = "https://notes-backend.ntgstudios.de"
DEFAULT_SCAN_INTERVAL = 45  # seconds
MIN_SCAN_INTERVAL = 15  # seconds
MAX_SCAN_INTERVAL = 3600  # seconds

# Cryptography constants (exact byte-for-byte parity with Slate src/utils/crypto.ts)
CRYPTO_V2_PREFIX = "v2:"
CRYPTO_V2_ITERATIONS = 600_000
CRYPTO_V2_SALT_LENGTH = 16
CRYPTO_V2_IV_LENGTH = 12
CRYPTO_KEY_LENGTH = 32  # AES-256-GCM

CRYPTO_LEGACY_SALT = b"ntg-notes-salt-12345"
CRYPTO_LEGACY_ITERATIONS = 100_000
CRYPTO_LEGACY_IV_LENGTH = 12

# HTTP timeouts
HTTP_TIMEOUT_SECONDS = 20

# Slate column name hints used to identify completion/todo columns in Kanban projects
DONE_COLUMN_NAMES = frozenset(
    {"done", "erledigt", "fertig", "completed", "complete", "abgeschlossen", "closed"}
)
TODO_COLUMN_NAMES = frozenset(
    {"todo", "to do", "to-do", "offen", "open", "backlog", "aufgaben", "tasks"}
)
