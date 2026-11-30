"""Native workspace-budgeted image generation tool for MomoBot.

Generates PNG creative assets (for Google Business Profile posts, social media,
landing pages, or ad concepts) via OpenAI's Images API and writes the result
directly to the active thread's ``/mnt/user-data/outputs/`` directory so
``present_files`` and ``view_image`` can render it inline.
"""

from __future__ import annotations

import base64
import json
import os
import re
import threading
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
from langchain.tools import tool

from deerflow.config.paths import VIRTUAL_PATH_PREFIX
from deerflow.runtime.user_context import DEFAULT_USER_ID, resolve_organization_id, resolve_runtime_user_id
from deerflow.tools.types import Runtime

_ENV_PRIMARY_IMAGE_CRED = "OPENAI_IMAGE_API_KEY"
_ENV_FALLBACK_IMAGE_CRED = "OPENAI_API_KEY"
MOMO_IMAGE_MODEL_ENV = "MOMO_IMAGE_MODEL"
MOMO_IMAGE_API_URL_ENV = "MOMO_IMAGE_API_URL"
MOMO_IMAGE_DAILY_LIMIT_ENV = "MOMO_IMAGE_DAILY_LIMIT"

DEFAULT_IMAGE_MODEL = "gpt-image-1"
DEFAULT_IMAGE_API_URL = "https://api.openai.com/v1/images/generations"
DEFAULT_DAILY_LIMIT = 20

_ALLOWED_SIZES = frozenset({"1024x1024", "1536x1024", "1024x1536"})
_ALLOWED_QUALITIES = frozenset({"low", "medium", "high", "auto"})
_SAFE_FILENAME_RE = re.compile(r"[^a-zA-Z0-9._-]+")
_BEARER_RE = re.compile(r"(Bearer\s+[\w.~+/=-]{6,}|sk-[\w-]{10,})", re.IGNORECASE)

_QUOTA_LOCK = threading.Lock()
_DAILY_COUNTS: dict[tuple[str, str], int] = {}


def _scrub(text: str, key: str = "") -> str:
    cleaned = text or ""
    if key.strip():
        cleaned = cleaned.replace(key.strip(), "[REDACTED]")
    return _BEARER_RE.sub("[REDACTED]", cleaned)


def _sanitize_filename(raw_name: str) -> str:
    base = Path(raw_name or "generated-image.png").name
    cleaned = _SAFE_FILENAME_RE.sub("-", base).strip(".-")
    if not cleaned:
        cleaned = "generated-image"
    if not cleaned.lower().endswith(".png"):
        cleaned = f"{Path(cleaned).stem}.png"
    return cleaned[:96]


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


def _reserve_quota(scope_key: str, limit: int) -> tuple[bool, int]:
    day = datetime.now(UTC).strftime("%Y-%m-%d")
    bucket = (scope_key, day)
    with _QUOTA_LOCK:
        # Evict prior days to keep memory bounded
        stale = [k for k in _DAILY_COUNTS if k[1] != day]
        for k in stale:
            _DAILY_COUNTS.pop(k, None)
        used = _DAILY_COUNTS.get(bucket, 0)
        if used >= limit:
            return False, used
        _DAILY_COUNTS[bucket] = used + 1
        return True, used + 1


def _refund_quota(scope_key: str) -> None:
    day = datetime.now(UTC).strftime("%Y-%m-%d")
    bucket = (scope_key, day)
    with _QUOTA_LOCK:
        used = _DAILY_COUNTS.get(bucket, 0)
        if used > 0:
            _DAILY_COUNTS[bucket] = used - 1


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
        raise RuntimeError("Image generation is not configured (set OPENAI_IMAGE_API_KEY or OPENAI_API_KEY)")
    endpoint = (env.get(MOMO_IMAGE_API_URL_ENV) or DEFAULT_IMAGE_API_URL).strip()
    parsed = urlparse(endpoint)
    if parsed.scheme not in {"https", "http"} or not parsed.netloc:
        raise RuntimeError("MOMO_IMAGE_API_URL must be a valid HTTP(S) URL")
    if parsed.scheme == "http" and (parsed.hostname or "").lower() not in {"127.0.0.1", "localhost", "::1"}:
        raise RuntimeError("MOMO_IMAGE_API_URL must use https for non-loopback hosts")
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
        raise RuntimeError("Image generation request timed out") from exc
    except httpx.HTTPError as exc:
        raise RuntimeError(f"Image generation network error ({type(exc).__name__})") from exc

    if resp.status_code != 200:
        msg = f"HTTP {resp.status_code}"
        try:
            err_body = resp.json()
            if isinstance(err_body, dict) and isinstance(err_body.get("error"), dict):
                msg = str(err_body["error"].get("message") or msg)
        except Exception:
            pass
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

    Saves the image directly into ``/mnt/user-data/outputs/<filename>``. After calling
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
    allowed, used = _reserve_quota(ws_id, limit)
    if not allowed:
        return json.dumps({"ok": False, "error": f"Workspace daily image generation limit reached ({limit}/day)."})

    try:
        png_bytes = await _generate_png_bytes(
            prompt=cleaned_prompt,
            size=norm_size,
            quality=norm_quality,
            env=os.environ,
        )
    except Exception as exc:
        _refund_quota(ws_id)
        return json.dumps({"ok": False, "error": _scrub(str(exc), _resolve_image_cred(os.environ))})

    safe_name = _sanitize_filename(filename)
    try:
        final_name, _dest = _write_unique_png(out_dir, safe_name, png_bytes)
    except (ValueError, OSError):
        _refund_quota(ws_id)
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
