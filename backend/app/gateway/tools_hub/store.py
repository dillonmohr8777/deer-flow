"""SQLite WAL storage and Fernet-encrypted secret vault for MomoBot Tools Hub."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows fallback
    fcntl = None  # type: ignore[assignment]

from cryptography.fernet import Fernet, InvalidToken

_KEY_DOMAIN_PREFIX = b"momobot-tools-hub-fernet-v1:"
_KEY_FILENAME = ".tools_hub.key"
_KEY_LOCK_FILENAME = ".tools_hub.key.lock"

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS tools_secrets (
    owner_scope TEXT NOT NULL,
    namespace TEXT NOT NULL,
    key TEXT NOT NULL,
    ciphertext TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (owner_scope, namespace, key)
);

CREATE TABLE IF NOT EXISTS tools_kv (
    owner_scope TEXT NOT NULL,
    namespace TEXT NOT NULL,
    key TEXT NOT NULL,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (owner_scope, namespace, key)
);

CREATE TABLE IF NOT EXISTS tools_audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_scope TEXT NOT NULL,
    tool TEXT NOT NULL,
    action TEXT NOT NULL,
    detail_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_tools_audit_owner_created
    ON tools_audit (owner_scope, created_at DESC);

CREATE TABLE IF NOT EXISTS linkedin_oauth_states (
    state TEXT PRIMARY KEY,
    owner_scope TEXT NOT NULL,
    code_verifier TEXT NOT NULL,
    redirect_uri TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    used INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_linkedin_oauth_states_owner
    ON linkedin_oauth_states (owner_scope);

CREATE TABLE IF NOT EXISTS linkedin_campaigns (
    id TEXT PRIMARY KEY,
    owner_scope TEXT NOT NULL,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'draft',
    daily_cap INTEGER NOT NULL DEFAULT 20,
    revision INTEGER NOT NULL DEFAULT 1,
    steps_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_linkedin_campaigns_owner
    ON linkedin_campaigns (owner_scope, updated_at DESC);

CREATE TABLE IF NOT EXISTS linkedin_prospects (
    id TEXT PRIMARY KEY,
    owner_scope TEXT NOT NULL,
    campaign_id TEXT NOT NULL,
    first_name TEXT NOT NULL DEFAULT '',
    last_name TEXT NOT NULL DEFAULT '',
    full_name TEXT NOT NULL DEFAULT '',
    email TEXT NOT NULL DEFAULT '',
    company TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    city TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL DEFAULT '',
    linkedin_url TEXT NOT NULL DEFAULT '',
    linkedin_url_norm TEXT NOT NULL DEFAULT '',
    email_norm TEXT NOT NULL DEFAULT '',
    ghl_contact_id TEXT NOT NULL DEFAULT '',
    tags_json TEXT NOT NULL DEFAULT '[]',
    notes TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'new',
    suppressed INTEGER NOT NULL DEFAULT 0,
    suppression_reason TEXT NOT NULL DEFAULT '',
    suppressed_at TEXT NOT NULL DEFAULT '',
    current_step_order INTEGER NOT NULL DEFAULT 0,
    last_contacted_at TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (campaign_id) REFERENCES linkedin_campaigns(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_linkedin_prospects_campaign
    ON linkedin_prospects (owner_scope, campaign_id);

CREATE INDEX IF NOT EXISTS idx_linkedin_prospects_owner
    ON linkedin_prospects (owner_scope);

CREATE TABLE IF NOT EXISTS linkedin_intents (
    id TEXT PRIMARY KEY,
    owner_scope TEXT NOT NULL,
    campaign_id TEXT NOT NULL,
    prospect_id TEXT NOT NULL,
    campaign_revision INTEGER NOT NULL,
    step_order INTEGER NOT NULL,
    action_type TEXT NOT NULL,
    rendered_text TEXT NOT NULL DEFAULT '',
    char_count INTEGER NOT NULL DEFAULT 0,
    review_hash TEXT NOT NULL,
    status TEXT NOT NULL,
    hold_reason TEXT NOT NULL DEFAULT '',
    evidence TEXT NOT NULL DEFAULT '',
    ghl_workflow_id TEXT NOT NULL DEFAULT '',
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (campaign_id) REFERENCES linkedin_campaigns(id) ON DELETE CASCADE,
    FOREIGN KEY (prospect_id) REFERENCES linkedin_prospects(id) ON DELETE CASCADE
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_linkedin_intents_one_active
    ON linkedin_intents (campaign_id, prospect_id, step_order)
    WHERE active = 1;

CREATE INDEX IF NOT EXISTS idx_linkedin_intents_owner_campaign
    ON linkedin_intents (owner_scope, campaign_id, status);

CREATE TABLE IF NOT EXISTS rfp_documents (
    id TEXT PRIMARY KEY,
    owner_scope TEXT NOT NULL,
    title TEXT NOT NULL,
    client_name TEXT NOT NULL DEFAULT '',
    client_company TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'draft',
    go_no_go_score INTEGER NOT NULL DEFAULT 0,
    total_value_usd REAL NOT NULL DEFAULT 0.0,
    monthly_mrr_usd REAL NOT NULL DEFAULT 0.0,
    payload_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_rfp_documents_owner
    ON rfp_documents (owner_scope, updated_at DESC);

CREATE TABLE IF NOT EXISTS upwork_gigs (
    id TEXT PRIMARY KEY,
    owner_scope TEXT NOT NULL,
    external_id TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL,
    stage TEXT NOT NULL DEFAULT 'discovered',
    mrr_score INTEGER NOT NULL DEFAULT 0,
    below_rate_floor INTEGER NOT NULL DEFAULT 0,
    estimated_monthly_mrr_usd REAL NOT NULL DEFAULT 0.0,
    connects_spent INTEGER NOT NULL DEFAULT 0,
    payload_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_upwork_gigs_owner
    ON upwork_gigs (owner_scope, mrr_score DESC, updated_at DESC);
"""


def utc_now_iso() -> str:
    """Return an ISO-8601 UTC timestamp with Z suffix."""
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def compute_owner_scope(
    actor_user_id: str,
    organization_id: str | None,
    storage_user_id: str | None,
) -> str:
    """Derive a deterministic per-owner isolation scope hash (Contract U2)."""
    canonical = json.dumps(
        [actor_user_id, organization_id, storage_user_id],
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class ToolsError(Exception):
    """Domain error mapped cleanly to HTTP responses by the Tools Hub router."""

    def __init__(self, code: str, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


def _default_db_path() -> Path:
    env_path = (os.getenv("TOOLS_HUB_DB_PATH") or "").strip()
    if env_path:
        return Path(env_path).expanduser().resolve()
    env_home = (os.getenv("DEER_FLOW_HOME") or "").strip()
    if env_home:
        return Path(env_home).expanduser().resolve() / "tools_hub.sqlite3"
    try:
        from deerflow.config.paths import get_paths

        return Path(get_paths().base_dir).expanduser().resolve() / "tools_hub.sqlite3"
    except Exception:
        return (Path.cwd() / ".deer-flow" / "tools_hub.sqlite3").resolve()


def _read_key_file_safe(key_file: Path) -> str:
    try:
        return key_file.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError) as exc:
        raise ToolsError(
            "vault_key_unreadable",
            "Local Tools Hub vault key file exists but is unreadable",
            status_code=500,
        ) from exc


def _fsync_dir_best_effort(directory: Path) -> None:
    try:
        dir_fd = os.open(str(directory), os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(dir_fd)
    except OSError:
        pass
    finally:
        os.close(dir_fd)


def _load_or_create_local_key(key_dir: Path) -> str:
    key_dir.mkdir(parents=True, exist_ok=True)
    key_file = key_dir / _KEY_FILENAME

    # Fast path when key file already exists and is non-empty.
    if key_file.exists():
        content = _read_key_file_safe(key_file)
        if content:
            return content

    # Serialize create and 0-byte crash recovery under an exclusive file lock so
    # concurrent multi-worker boots never fork or clobber the vault key.
    lock_file = key_dir / _KEY_LOCK_FILENAME
    lock_fd = os.open(str(lock_file), os.O_CREAT | os.O_RDWR, 0o600)
    try:
        if fcntl is not None:
            fcntl.flock(lock_fd, fcntl.LOCK_EX)

        # Re-read under lock: if another worker finished first, adopt its key.
        if key_file.exists():
            content = _read_key_file_safe(key_file)
            if content:
                return content

        generated = secrets.token_urlsafe(48)
        tmp_file = key_dir / f"{_KEY_FILENAME}.tmp.{os.getpid()}.{secrets.token_hex(6)}"
        fd = os.open(str(tmp_file), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            try:
                os.write(fd, (generated + "\n").encode("utf-8"))
                os.fsync(fd)
            finally:
                os.close(fd)
            os.replace(str(tmp_file), str(key_file))
            try:
                os.chmod(key_file, 0o600)
            except OSError:
                pass
            _fsync_dir_best_effort(key_dir)
            return generated
        finally:
            try:
                tmp_file.unlink(missing_ok=True)
            except OSError:
                pass
    finally:
        if fcntl is not None:
            try:
                fcntl.flock(lock_fd, fcntl.LOCK_UN)
            except OSError:
                pass
        os.close(lock_fd)


def _derive_fernet(db_path: Path, explicit_key: str | None = None) -> Fernet:
    raw = (explicit_key or "").strip()
    if not raw:
        raw = (os.getenv("TOOLS_HUB_CIPHER_KEY") or "").strip()
    if not raw:
        raw = (os.getenv("AUTH_JWT_SECRET") or "").strip()
    if not raw:
        raw = _load_or_create_local_key(db_path.parent)
    digest = hashlib.sha256(_KEY_DOMAIN_PREFIX + raw.encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


class ToolsHubStore:
    """SQLite WAL backing store + Fernet encrypted secret vault for Tools Hub."""

    def __init__(self, db_path: str | Path | None = None, cipher_key: str | None = None) -> None:
        self.db_path = Path(db_path).expanduser().resolve() if db_path is not None else _default_db_path()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._fernet = _derive_fernet(self.db_path, explicit_key=cipher_key)
        self._init_schema()

    def _init_schema(self) -> None:
        with self.connect() as conn:
            conn.executescript(_SCHEMA_SQL)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            conn = sqlite3.connect(str(self.db_path), timeout=30.0, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("PRAGMA busy_timeout=5000")
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def encrypt_secret(self, plaintext: str) -> str:
        return self._fernet.encrypt(plaintext.encode("utf-8")).decode("ascii")

    def decrypt_secret(self, ciphertext: str) -> str:
        try:
            return self._fernet.decrypt(ciphertext.encode("ascii")).decode("utf-8")
        except InvalidToken as exc:
            raise ToolsError(
                "secret_decrypt_failed",
                "Stored credential could not be decrypted with the active vault key",
                status_code=500,
            ) from exc

    def mask_secret(self, plaintext: str | None) -> str | None:
        if not plaintext:
            return None
        trimmed = plaintext.strip()
        if not trimmed:
            return None
        if len(trimmed) <= 4:
            return "••••"
        return f"••••{trimmed[-4:]}"

    def get_secret(self, owner_scope: str, namespace: str, key: str) -> str | None:
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT ciphertext FROM tools_secrets
                WHERE owner_scope = ? AND namespace = ? AND key = ?
                """,
                (owner_scope, namespace, key),
            ).fetchone()
        if row is None:
            return None
        return self.decrypt_secret(str(row["ciphertext"]))

    def set_secret(self, owner_scope: str, namespace: str, key: str, value: str | None) -> None:
        with self.connect() as conn:
            if value is None or value == "":
                conn.execute(
                    """
                    DELETE FROM tools_secrets
                    WHERE owner_scope = ? AND namespace = ? AND key = ?
                    """,
                    (owner_scope, namespace, key),
                )
                return
            ciphertext = self.encrypt_secret(value)
            conn.execute(
                """
                INSERT INTO tools_secrets (owner_scope, namespace, key, ciphertext, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(owner_scope, namespace, key) DO UPDATE SET
                    ciphertext = excluded.ciphertext,
                    updated_at = excluded.updated_at
                """,
                (owner_scope, namespace, key, ciphertext, utc_now_iso()),
            )

    def delete_secrets(self, owner_scope: str, namespace: str) -> None:
        with self.connect() as conn:
            conn.execute(
                "DELETE FROM tools_secrets WHERE owner_scope = ? AND namespace = ?",
                (owner_scope, namespace),
            )

    def get_kv(self, owner_scope: str, namespace: str, key: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT value_json FROM tools_kv
                WHERE owner_scope = ? AND namespace = ? AND key = ?
                """,
                (owner_scope, namespace, key),
            ).fetchone()
        if row is None:
            return None
        parsed = json.loads(str(row["value_json"]))
        return parsed if isinstance(parsed, dict) else {"value": parsed}

    def set_kv(self, owner_scope: str, namespace: str, key: str, value: dict[str, Any]) -> None:
        encoded = json.dumps(value, separators=(",", ":"), sort_keys=True)
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO tools_kv (owner_scope, namespace, key, value_json, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(owner_scope, namespace, key) DO UPDATE SET
                    value_json = excluded.value_json,
                    updated_at = excluded.updated_at
                """,
                (owner_scope, namespace, key, encoded, utc_now_iso()),
            )

    def mutate_kv(
        self,
        owner_scope: str,
        namespace: str,
        key: str,
        mutator: Any,
    ) -> Any:
        """Atomically read-modify-write a KV document under BEGIN IMMEDIATE."""
        with self._lock:
            conn = sqlite3.connect(
                str(self.db_path),
                timeout=30.0,
                check_same_thread=False,
                isolation_level=None,
            )
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("PRAGMA busy_timeout=5000")
            try:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute(
                    """
                    SELECT value_json FROM tools_kv
                    WHERE owner_scope = ? AND namespace = ? AND key = ?
                    """,
                    (owner_scope, namespace, key),
                ).fetchone()
                current: dict[str, Any] = {}
                if row is not None:
                    parsed = json.loads(str(row["value_json"]))
                    current = parsed if isinstance(parsed, dict) else {"value": parsed}
                updated, result = mutator(current)
                encoded = json.dumps(updated, separators=(",", ":"), sort_keys=True, allow_nan=False)
                conn.execute(
                    """
                    INSERT INTO tools_kv (owner_scope, namespace, key, value_json, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(owner_scope, namespace, key) DO UPDATE SET
                        value_json = excluded.value_json,
                        updated_at = excluded.updated_at
                    """,
                    (owner_scope, namespace, key, encoded, utc_now_iso()),
                )
                conn.execute("COMMIT")
                return result
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
            finally:
                conn.close()

    def delete_kv(self, owner_scope: str, namespace: str, key: str | None = None) -> None:
        with self.connect() as conn:
            if key is None:
                conn.execute(
                    "DELETE FROM tools_kv WHERE owner_scope = ? AND namespace = ?",
                    (owner_scope, namespace),
                )
            else:
                conn.execute(
                    "DELETE FROM tools_kv WHERE owner_scope = ? AND namespace = ? AND key = ?",
                    (owner_scope, namespace, key),
                )

    def audit(
        self,
        owner_scope: str,
        tool: str,
        action: str,
        detail: dict[str, Any] | None = None,
    ) -> None:
        encoded = json.dumps(detail or {}, separators=(",", ":"), sort_keys=True)
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO tools_audit (owner_scope, tool, action, detail_json, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (owner_scope, tool, action, encoded, utc_now_iso()),
            )


_STORE_LOCK = threading.Lock()
_STORE_SINGLETON: ToolsHubStore | None = None
_STORE_SINGLETON_KEY: tuple[Path, str] | None = None


def get_tools_store() -> ToolsHubStore:
    """Return the process-wide ToolsHubStore singleton, respecting TOOLS_HUB_DB_PATH."""
    global _STORE_SINGLETON, _STORE_SINGLETON_KEY
    resolved_path = _default_db_path()
    cipher_env = (os.getenv("TOOLS_HUB_CIPHER_KEY") or os.getenv("AUTH_JWT_SECRET") or "").strip()
    cache_key = (resolved_path, cipher_env)
    with _STORE_LOCK:
        if _STORE_SINGLETON is None or _STORE_SINGLETON_KEY != cache_key:
            _STORE_SINGLETON = ToolsHubStore(db_path=resolved_path)
            _STORE_SINGLETON_KEY = cache_key
        return _STORE_SINGLETON


def reset_tools_store_for_tests() -> None:
    """Clear the cached ToolsHubStore singleton between test cases."""
    global _STORE_SINGLETON, _STORE_SINGLETON_KEY
    with _STORE_LOCK:
        _STORE_SINGLETON = None
        _STORE_SINGLETON_KEY = None
