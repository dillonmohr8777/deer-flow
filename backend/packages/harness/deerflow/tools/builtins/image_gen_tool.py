"""Native workspace-budgeted image generation tool for MomoBot.

Generates PNG creative assets (for Google Business Profile posts, social media,
landing pages, or ad concepts) via OpenAI's Images API and writes the result
exclusively to the active thread's ``/mnt/user-data/outputs/`` directory so
``present_files`` and ``view_image`` can render it inline.

Daily workspace quotas are enforced atomically in shared durable storage
(SQL ``workspace_image_quota_daily`` table when database persistence is active,
or an ``fcntl``-locked shared JSON file fallback) so restarts and multiple
workers cannot exceed the configured daily limit.
"""

from __future__ import annotations

import asyncio
import base64
import fcntl
import json
import os
import re
import uuid
import weakref
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
from langchain.tools import tool
from sqlalchemy import DateTime, Integer, String, select, update
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from deerflow.config.paths import VIRTUAL_PATH_PREFIX, get_paths
from deerflow.runtime.user_context import DEFAULT_USER_ID, resolve_organization_id, resolve_runtime_user_id
from deerflow.tools.types import Runtime

_ENV_PRIMARY_IMAGE_CRED = "OPENAI_IMAGE_API_KEY"
_ENV_FALLBACK_IMAGE_CRED = "OPENAI_API_KEY"
MOMO_IMAGE_MODEL_ENV = "MOMO_IMAGE_MODEL"
MOMO_IMAGE_API_URL_ENV = "MOMO_IMAGE_API_URL"
MOMO_IMAGE_DAILY_LIMIT_ENV = "MOMO_IMAGE_DAILY_LIMIT"
MOMO_IMAGE_QUOTA_PATH_ENV = "MOMO_IMAGE_QUOTA_PATH"

DEFAULT_IMAGE_MODEL = "gpt-image-1"
DEFAULT_IMAGE_API_URL = "https://api.openai.com/v1/images/generations"
DEFAULT_DAILY_LIMIT = 20

_ALLOWED_SIZES = frozenset({"1024x1024", "1536x1024", "1024x1536"})
_ALLOWED_QUALITIES = frozenset({"low", "medium", "high", "auto"})
_SAFE_FILENAME_RE = re.compile(r"[^a-zA-Z0-9._-]+")
_BEARER_RE = re.compile(r"(Bearer\s+[\w.~+/=-]{6,}|sk-[\w-]{10,})", re.IGNORECASE)
_MAX_FILENAME_LEN = 96
_PNG_EXT = ".png"
_MAX_STEM_LEN = _MAX_FILENAME_LEN - len(_PNG_EXT)

_INITIALIZED_QUOTA_BINDS: weakref.WeakSet[Any] = weakref.WeakSet()
_QUOTA_INIT_LOCK = asyncio.Lock()


class ImageQuotaBase(DeclarativeBase):
    """Isolated declarative metadata for durable daily workspace image quotas."""


class WorkspaceImageQuotaRow(ImageQuotaBase):
    """Atomic per-workspace daily image generation usage counter."""

    __tablename__ = "workspace_image_quota_daily"

    workspace_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    usage_date: Mapped[str] = mapped_column(String(16), primary_key=True)
    used_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


def _scrub(text: str, key: str = "") -> str:
    cleaned = text or ""
    if key.strip():
        cleaned = cleaned.replace(key.strip(), "[REDACTED]")
    return _BEARER_RE.sub("[REDACTED]", cleaned)


def _sanitize_filename(raw_name: str) -> str:
    """Sanitize and truncate filename stem FIRST so the '.png' extension is never lost."""
    base = Path(raw_name or "generated-image.png").name
    cleaned = _SAFE_FILENAME_RE.sub("-", base).strip(".-")
    if cleaned.lower().endswith(_PNG_EXT):
        stem = cleaned[: -len(_PNG_EXT)]
    else:
        stem = Path(cleaned).stem if "." in cleaned else cleaned
    stem = stem.strip(".-")[:_MAX_STEM_LEN].strip(".-")
    if not stem:
        stem = "generated-image"
    return f"{stem}{_PNG_EXT}"


def _resolve_image_cred(env: Mapping[str, str]) -> str:
    primary = (env.get(_ENV_PRIMARY_IMAGE_CRED) or "").strip()
    if primary:
        return primary
    return (env.get(_ENV_FALLBACK_IMAGE_CRED) or "").strip()


def _daily_limit(env: Mapping[str, str]) -> int:
    raw = (env.get(MOMO_IMAGE_DAILY_LIMIT_ENV) or "").strip()
    if not raw:
        return DEFAULT_DAILY_LIMIT
    try:
        return max(1, min(200, int(raw)))
    except ValueError:
        return DEFAULT_DAILY_LIMIT


async def _ensure_quota_table(session_factory: Any) -> None:
    bind = session_factory.kw.get("bind")
    if bind is not None and bind in _INITIALIZED_QUOTA_BINDS:
        return
    async with _QUOTA_INIT_LOCK:
        if bind is not None and bind in _INITIALIZED_QUOTA_BINDS:
            return
        if bind is not None:
            async with bind.begin() as conn:
                await conn.run_sync(ImageQuotaBase.metadata.create_all)
            _INITIALIZED_QUOTA_BINDS.add(bind)
            return
        async with session_factory() as session:
            conn = await session.connection()
            await conn.run_sync(ImageQuotaBase.metadata.create_all)
            await session.commit()


def _reserve_quota_file(quota_file: Path, scope_key: str, day: str, limit: int) -> tuple[bool, int]:
    quota_file.parent.mkdir(parents=True, exist_ok=True)
    lock_file = quota_file.with_suffix(".lock")
    with open(lock_file, "a+") as lf:
        fcntl.flock(lf, fcntl.LOCK_EX)
        try:
            data: dict[str, dict[str, int]] = {}
            if quota_file.exists():
                try:
                    loaded = json.loads(quota_file.read_text(encoding="utf-8"))
                except Exception:
                    # Fail closed when an existing quota ledger is unreadable or corrupted
                    # so damaged state can never reset daily cost limits.
                    return False, limit
                if not isinstance(loaded, dict):
                    return False, limit
                data = loaded
            # Evict stale days
            day_bucket = data.get(day)
            if not isinstance(day_bucket, dict):
                day_bucket = {}
            used = int(day_bucket.get(scope_key, 0) or 0)
            if used >= limit:
                return False, used
            day_bucket[scope_key] = used + 1
            new_state = {day: day_bucket}
            tmp = quota_file.with_suffix(".tmp")
            tmp.write_text(json.dumps(new_state), encoding="utf-8")
            os.replace(tmp, quota_file)
            return True, used + 1
        finally:
            fcntl.flock(lf, fcntl.LOCK_UN)


def _refund_quota_file(quota_file: Path, scope_key: str, day: str) -> None:
    if not quota_file.exists():
        return
    lock_file = quota_file.with_suffix(".lock")
    with open(lock_file, "a+") as lf:
        fcntl.flock(lf, fcntl.LOCK_EX)
        try:
            try:
                loaded = json.loads(quota_file.read_text(encoding="utf-8"))
            except Exception:
                return
            if not isinstance(loaded, dict):
                return
            day_bucket = loaded.get(day)
            if not isinstance(day_bucket, dict):
                return
            used = int(day_bucket.get(scope_key, 0) or 0)
            if used > 0:
                day_bucket[scope_key] = used - 1
                tmp = quota_file.with_suffix(".tmp")
                tmp.write_text(json.dumps({day: day_bucket}), encoding="utf-8")
                os.replace(tmp, quota_file)
        finally:
            fcntl.flock(lf, fcntl.LOCK_UN)


def _fallback_quota_path(env: Mapping[str, str]) -> Path:
    explicit = (env.get(MOMO_IMAGE_QUOTA_PATH_ENV) or "").strip()
    if explicit:
        return Path(explicit).resolve()
    return (get_paths().base_dir / "image-quota-daily.json").resolve()


async def _reserve_quota_durable(scope_key: str, limit: int, env: Mapping[str, str]) -> tuple[bool, int, str]:
    day = datetime.now(UTC).strftime("%Y-%m-%d")
    now = datetime.now(UTC)
    from deerflow.persistence.engine import get_session_factory

    factory = get_session_factory()
    if factory is None:
        ok, used = await asyncio.to_thread(_reserve_quota_file, _fallback_quota_path(env), scope_key, day, limit)
        return ok, used, day

    await _ensure_quota_table(factory)
    for attempt in range(6):
        try:
            async with factory() as session, session.begin():
                # Atomic conditional UPDATE executes safely under both SQLite write locks
                # and PostgreSQL row locks without relying on SELECT ... FOR UPDATE.
                upd = await session.execute(
                    update(WorkspaceImageQuotaRow)
                    .where(
                        WorkspaceImageQuotaRow.workspace_id == scope_key,
                        WorkspaceImageQuotaRow.usage_date == day,
                        WorkspaceImageQuotaRow.used_count < limit,
                    )
                    .values(
                        used_count=WorkspaceImageQuotaRow.used_count + 1,
                        updated_at=now,
                    )
                )
                if upd.rowcount and upd.rowcount > 0:
                    new_used = await session.scalar(
                        select(WorkspaceImageQuotaRow.used_count).where(
                            WorkspaceImageQuotaRow.workspace_id == scope_key,
                            WorkspaceImageQuotaRow.usage_date == day,
                        )
                    )
                    return True, int(new_used or 1), day

                existing = await session.scalar(
                    select(WorkspaceImageQuotaRow.used_count).where(
                        WorkspaceImageQuotaRow.workspace_id == scope_key,
                        WorkspaceImageQuotaRow.usage_date == day,
                    )
                )
                if existing is not None:
                    return False, int(existing), day

                session.add(
                    WorkspaceImageQuotaRow(
                        workspace_id=scope_key,
                        usage_date=day,
                        used_count=1,
                        updated_at=now,
                    )
                )
                return True, 1, day
        except IntegrityError:
            # Concurrent first insert for this (workspace_id, day); retry via atomic UPDATE.
            continue
        except OperationalError:
            # Transient SQLite write-lock contention under concurrent reservations.
            if attempt == 5:
                raise
            await asyncio.sleep(0.02 * (attempt + 1))
            continue
    return False, limit, day


async def _refund_quota_durable(scope_key: str, day: str, env: Mapping[str, str]) -> None:
    now = datetime.now(UTC)
    from deerflow.persistence.engine import get_session_factory

    factory = get_session_factory()
    if factory is None:
        await asyncio.to_thread(_refund_quota_file, _fallback_quota_path(env), scope_key, day)
        return
    await _ensure_quota_table(factory)
    async with factory() as session, session.begin():
        await session.execute(
            update(WorkspaceImageQuotaRow)
            .where(
                WorkspaceImageQuotaRow.workspace_id == scope_key,
                WorkspaceImageQuotaRow.usage_date == day,
                WorkspaceImageQuotaRow.used_count > 0,
            )
            .values(
                used_count=WorkspaceImageQuotaRow.used_count - 1,
                updated_at=now,
            )
        )


def _write_unique_png(out_dir: Path, safe_name: str, png_bytes: bytes) -> tuple[str, Path]:
    """Create a PNG exclusively without ever overwriting an existing output file."""
    stem = Path(safe_name).stem[:80] or "generated-image"
    candidates = [safe_name, *(f"{stem}-{idx}.png" for idx in range(2, 50))]
    for cand in candidates:
        dest = (out_dir / cand).resolve()
        dest.relative_to(out_dir)
        try:
            fd = os.open(dest, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        except FileExistsError:
            continue
        with os.fdopen(fd, "wb") as handle:
            handle.write(png_bytes)
        return cand, dest

    fallback_name = f"{stem}-{uuid.uuid4().hex[:8]}.png"
    dest = (out_dir / fallback_name).resolve()
    dest.relative_to(out_dir)
    fd = os.open(dest, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
    with os.fdopen(fd, "wb") as handle:
        handle.write(png_bytes)
    return fallback_name, dest


def _resolve_outputs_dir(runtime: Runtime) -> Path | None:
    state = getattr(runtime, "state", None)
    if not isinstance(state, dict):
        return None
    thread_data = state.get("thread_data") or {}
    if not isinstance(thread_data, dict):
        return None
    outputs_path = thread_data.get("outputs_path")
    if not isinstance(outputs_path, str) or not outputs_path.strip():
        return None
    out_dir = Path(outputs_path).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    return out_dir


class _PreGenerationError(RuntimeError):
    """Failure known to have occurred before OpenAI billed/generated an image (safe to refund quota)."""


async def _generate_png_bytes(
    *,
    prompt: str,
    size: str,
    quality: str,
    env: Mapping[str, str],
    transport: httpx.AsyncBaseTransport | None = None,
) -> bytes:
    cred = _resolve_image_cred(env)
    if not cred:
        raise _PreGenerationError("Image generation is not configured (set OPENAI_IMAGE_API_KEY or OPENAI_API_KEY)")
    endpoint = (env.get(MOMO_IMAGE_API_URL_ENV) or DEFAULT_IMAGE_API_URL).strip()
    parsed = urlparse(endpoint)
    if parsed.scheme not in {"https", "http"} or not parsed.netloc:
        raise _PreGenerationError("MOMO_IMAGE_API_URL must be a valid HTTP(S) URL")
    if parsed.scheme == "http" and (parsed.hostname or "").lower() not in {"127.0.0.1", "localhost", "::1"}:
        raise _PreGenerationError("MOMO_IMAGE_API_URL must use https for non-loopback hosts")
    model = (env.get(MOMO_IMAGE_MODEL_ENV) or DEFAULT_IMAGE_MODEL).strip() or DEFAULT_IMAGE_MODEL

    body: dict[str, Any] = {
        "model": model,
        "prompt": prompt,
        "size": size,
        "quality": quality,
        "output_format": "png",
    }
    kw: dict[str, Any] = {"timeout": 90.0, "follow_redirects": False}
    if transport is not None:
        kw["transport"] = transport
    try:
        async with httpx.AsyncClient(**kw) as client:
            resp = await client.post(
                endpoint,
                headers={"Authorization": f"Bearer {cred}", "Content-Type": "application/json"},
                json=body,
            )
    except httpx.TimeoutException as exc:
        raise RuntimeError("Image generation request timed out (outcome unknown; quota reservation retained)") from exc
    except httpx.HTTPError as exc:
        raise RuntimeError(f"Image generation network error ({type(exc).__name__}; outcome unknown; quota reservation retained)") from exc

    if resp.status_code != 200:
        msg = f"HTTP {resp.status_code}"
        try:
            err_body = resp.json()
            if isinstance(err_body, dict) and isinstance(err_body.get("error"), dict):
                msg = str(err_body["error"].get("message") or msg)
        except Exception:
            pass
        if 400 <= resp.status_code < 500:
            raise _PreGenerationError(_scrub(f"Image generation rejected: {msg}", cred))
        raise RuntimeError(_scrub(f"Image generation failed: {msg}", cred))

    try:
        data = resp.json()
        items = data.get("data") if isinstance(data, dict) else None
        first = items[0] if isinstance(items, list) and items else None
        b64 = first.get("b64_json") if isinstance(first, dict) else None
    except Exception as exc:
        raise RuntimeError("Image generation returned invalid JSON") from exc

    if not isinstance(b64, str) or not b64.strip():
        raise RuntimeError("Image generation response did not include b64_json PNG data")
    try:
        return base64.b64decode(b64, validate=True)
    except Exception as exc:
        raise RuntimeError("Image generation returned invalid base64 PNG data") from exc


@tool(parse_docstring=True)
async def generate_image(
    runtime: Runtime,
    prompt: str,
    filename: str = "creative.png",
    size: str = "1024x1024",
    quality: str = "medium",
) -> str:
    """Generate a custom PNG image for social posts, GBP posts, ads, or web pages.

    Saves the image exclusively into ``/mnt/user-data/outputs/<filename>`` (allocating
    a unique suffix on collision so existing files are never overwritten). After calling
    this tool, call ``present_files`` with the returned ``virtual_path`` so the user
    can preview and download the image in chat.

    Args:
        prompt: Detailed visual description of the image to create (avoid embedding phone numbers or clutter).
        filename: Output PNG filename saved under /mnt/user-data/outputs/ (e.g. 'gbp-spring-post.png').
        size: Image dimensions: '1024x1024' (square), '1536x1024' (landscape), or '1024x1536' (vertical).
        quality: Render quality: 'low', 'medium' (default), 'high', or 'auto'.
    """
    user_id = resolve_runtime_user_id(runtime)
    if not user_id or user_id == DEFAULT_USER_ID:
        return json.dumps({"ok": False, "error": "Authentication is required to generate images."})
    cleaned_prompt = (prompt or "").strip()
    if len(cleaned_prompt) < 8:
        return json.dumps({"ok": False, "error": "Image prompt must be at least 8 characters."})
    if len(cleaned_prompt) > 2000:
        return json.dumps({"ok": False, "error": "Image prompt must be 2,000 characters or fewer."})

    norm_size = (size or "1024x1024").strip()
    if norm_size not in _ALLOWED_SIZES:
        return json.dumps({"ok": False, "error": f"size must be one of {sorted(_ALLOWED_SIZES)}"})
    norm_quality = (quality or "medium").strip().lower()
    if norm_quality not in _ALLOWED_QUALITIES:
        return json.dumps({"ok": False, "error": f"quality must be one of {sorted(_ALLOWED_QUALITIES)}"})

    out_dir = _resolve_outputs_dir(runtime)
    if out_dir is None:
        return json.dumps({"ok": False, "error": "Thread outputs directory is not available in this run."})

    ws_id = resolve_organization_id() or user_id
    limit = _daily_limit(os.environ)
    allowed, used, quota_day = await _reserve_quota_durable(ws_id, limit, os.environ)
    if not allowed:
        return json.dumps({"ok": False, "error": f"Workspace daily image generation limit reached ({limit}/day)."})

    try:
        png_bytes = await _generate_png_bytes(
            prompt=cleaned_prompt,
            size=norm_size,
            quality=norm_quality,
            env=os.environ,
        )
    except _PreGenerationError as exc:
        # Known pre-generation failure (missing config, invalid URL, or 4xx rejection): safe to refund.
        await _refund_quota_durable(ws_id, quota_day, os.environ)
        return json.dumps({"ok": False, "error": _scrub(str(exc), _resolve_image_cred(os.environ))})
    except Exception as exc:
        # Timeout / network / 5xx / malformed response: provider outcome is unknown so retain quota reservation.
        return json.dumps({"ok": False, "error": _scrub(str(exc), _resolve_image_cred(os.environ))})

    safe_name = _sanitize_filename(filename)
    try:
        final_name, _dest = _write_unique_png(out_dir, safe_name, png_bytes)
    except (ValueError, OSError):
        # Image was already generated/billed by the provider; do not refund quota on local write failure.
        return json.dumps({"ok": False, "error": "Invalid output filename."})

    virtual_path = f"{VIRTUAL_PATH_PREFIX}/outputs/{final_name}"
    return json.dumps(
        {
            "ok": True,
            "virtual_path": virtual_path,
            "filename": final_name,
            "bytes": len(png_bytes),
            "size": norm_size,
            "quality": norm_quality,
            "daily_used": used,
            "daily_limit": limit,
            "note": f"Saved PNG to {virtual_path}. Call present_files(['{virtual_path}']) to display it.",
        }
    )
