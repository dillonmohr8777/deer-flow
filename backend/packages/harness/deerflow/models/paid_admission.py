"""Fail-closed paid-route admission gate (one $100/month Momo/Jevbox ceiling).

Reuses the mechanics of the "Shared admission candidate v3" (append-only fsynced
journal, reserve-before-call, settle-from-actual, unknown outcome keeps the full
hold) but swaps its qualification verifier for a plain holds file + kill switch.

State dir (``MOMO_ADMISSION_DIR``, default ``~/.momo/admission``):
  audit.jsonl   append-only ledger AND audit log (state is derived from it)
  holds.json    {"holds":[{"id":..,"resolved":bool}]}; missing/corrupt/any
                unresolved hold => every paid route is denied
  KILL          existing file (or MOMO_ADMISSION_KILL=1) => all paid routes denied
  registry.json optional {"subcaps":{route: micro_usd}}; can only name known routes

Everything is integer micro-USD. Unknown route = deny. ``MOMO_ADMISSION_GATE=off``
disables the LangChain wiring (default is ON).
"""

from __future__ import annotations

import fcntl
import json
import logging
import math
import os
import stat
import threading
import time
import uuid
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlparse

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.language_models import BaseChatModel

logger = logging.getLogger(__name__)

CEILING_MICRO = 100_000_000  # one monthly ceiling ($100, Dillon Oct 23 2026, invoiced to Momentum); subcaps below are NOT additive to it
# Default per-route subcaps (micro-USD). Their sum exceeds the ceiling on purpose:
# each route is capped alone AND the total of all routes is capped at CEILING_MICRO.
DEFAULT_SUBCAPS = {
    "jevbox_llm": 10_000_000,  # Jevbox / Momo LLM
    "openrouter": 10_000_000,
    "brain_forge": 5_000_000,  # Brain Forge GLM / HAI
    "agent_reach": 5_000_000,  # paid reads only
    "reddit": 2_000_000,  # Reddit providers
    "x": 0,  # frozen
    # Found by the Codex gap review. Subcap 0 = registered but denied until an owner raises it in registry.json.
    "cloud_spark_80h": 0,  # launchd com.dillon.cloud-spark-80h paid-key runner
    "glm_team_proxy": 0,  # launchd com.dillon.glm-team local proxy to paid HAI/Sol/Spark (loopback does NOT mean free)
    "dot_ultrafast": 0,  # Dot "Ultrafast" API route
}
FROZEN = frozenset({"x"})
LOCAL = frozenset({"local"})  # $0 routes: allowed, audited, never reserved
KNOWN_ROUTES = frozenset(DEFAULT_SUBCAPS) | LOCAL
DEFAULT_MAX_OUTPUT_TOKENS = 8192

_DIR_OPEN_FLAGS = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
_NOFOLLOW_FLAG = getattr(os, "O_NOFOLLOW", 0)


class AdmissionDenied(RuntimeError):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def _open_pinned_state_dir(path: Path) -> int:
    """Walk every ancestor from '/' and validate the admission state directory with O_DIRECTORY | O_NOFOLLOW (Daybreak DB-002/DB-003).

    Rejects symlinked ancestors or leaf directories, non-sticky world-writable ancestors,
    and leaf directories that are group/world-writable or not owned by the effective UID.
    """
    if not path.is_absolute():
        path = Path(os.path.abspath(path))
    parts = [p for p in path.parts if p not in {"", "/", "."}]
    if not parts or any(p == ".." for p in parts):
        raise AdmissionDenied("state_dir_insecure")

    euid = os.geteuid()
    try:
        cur_fd = os.open("/", _DIR_OPEN_FLAGS)
    except OSError:
        raise AdmissionDenied("state_dir_insecure") from None
    try:
        for idx, part in enumerate(parts):
            try:
                next_fd = os.open(part, _DIR_OPEN_FLAGS, dir_fd=cur_fd)
            except OSError:
                raise AdmissionDenied("state_dir_insecure") from None
            os.close(cur_fd)
            cur_fd = next_fd
            st = os.fstat(cur_fd)
            if not stat.S_ISDIR(st.st_mode):
                raise AdmissionDenied("state_dir_insecure")
            is_leaf = idx == len(parts) - 1
            if is_leaf:
                if (st.st_mode & 0o077) != 0 or st.st_uid != euid:
                    raise AdmissionDenied("state_dir_insecure")
            else:
                # Ancestors must be owned by the service UID or root, and never group/world-writable
                # (except root-owned sticky shared directories such as /tmp or /var/tmp).
                if st.st_uid not in (0, euid):
                    raise AdmissionDenied("state_dir_insecure")
                is_trusted_sticky = st.st_uid == 0 and (st.st_mode & stat.S_ISVTX) != 0
                if (st.st_mode & 0o022) != 0 and not is_trusted_sticky:
                    raise AdmissionDenied("state_dir_insecure")
        return cur_fd
    except Exception:
        os.close(cur_fd)
        raise


def _read_regular_text(dir_fd: int, filename: str) -> str | None:
    """Read a regular non-symlink file relative to ``dir_fd``; returns None if missing, raises OSError if symlink/special."""
    try:
        fd = os.open(filename, os.O_RDONLY | _NOFOLLOW_FLAG, dir_fd=dir_fd)
    except FileNotFoundError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or (st.st_mode & 0o077) != 0:
            raise OSError(f"Refusing non-regular or group/world-accessible admission file: {filename}")
        with os.fdopen(fd, "r", encoding="utf-8") as handle:
            fd = -1
            return handle.read()
    finally:
        if fd >= 0:
            os.close(fd)


def _holds_unresolved(dir_fd: int) -> str | None:
    try:
        raw = _read_regular_text(dir_fd, "holds.json")
        if raw is None:
            return "holds_unreadable"
        holds = json.loads(raw)["holds"]
        if not isinstance(holds, list) or not all(isinstance(h, dict) for h in holds):
            return "holds_unreadable"
    except (OSError, ValueError, KeyError, TypeError):
        return "holds_unreadable"
    return "unresolved_hold" if any(h.get("resolved") is not True for h in holds) else None


class AdmissionGate:
    def __init__(self, state_dir: str | Path | None = None, *, clock=time.time):
        self.dir = Path(state_dir or os.environ.get("MOMO_ADMISSION_DIR") or Path.home() / ".momo" / "admission")
        if not self.dir.exists():
            self.dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        # Validate immediately at initialization so an insecure existing directory is rejected fail-closed.
        dir_fd = _open_pinned_state_dir(self.dir)
        try:
            lock_fd = os.open("audit.lock", os.O_CREAT | os.O_RDWR | _NOFOLLOW_FLAG, 0o600, dir_fd=dir_fd)
            os.close(lock_fd)
        except OSError:
            raise AdmissionDenied("state_dir_insecure") from None
        finally:
            os.close(dir_fd)
        self.audit, self.holds, self.kill_file = self.dir / "audit.jsonl", self.dir / "holds.json", self.dir / "KILL"
        self.clock = clock
        self._tlock = threading.RLock()

    # --- storage -----------------------------------------------------------
    @contextmanager
    def _tx(self):
        # ponytail: whole-file replay under one flock; fine at this call volume, snapshot if audit.jsonl > ~50 MB
        with self._tlock:
            dir_fd = _open_pinned_state_dir(self.dir)
            lock_fd = -1
            try:
                for attempt in range(2):
                    try:
                        lock_fd = os.open("audit.lock", os.O_CREAT | os.O_RDWR | _NOFOLLOW_FLAG, 0o600, dir_fd=dir_fd)
                        break
                    except FileNotFoundError:
                        # Retry transient APFS/Darwin ENOENT under concurrent first-time O_CREAT|O_NOFOLLOW.
                        if attempt == 1:
                            raise AdmissionDenied("state_dir_insecure") from None
                    except OSError:
                        raise AdmissionDenied("state_dir_insecure") from None
                st_lock = os.fstat(lock_fd)
                if not stat.S_ISREG(st_lock.st_mode) or (st_lock.st_mode & 0o077) != 0:
                    raise AdmissionDenied("state_dir_insecure")
                fcntl.flock(lock_fd, fcntl.LOCK_EX)
                yield dir_fd
            finally:
                if lock_fd >= 0:
                    os.close(lock_fd)  # closing releases the flock
                os.close(dir_fd)

    def _period(self) -> str:
        t = time.gmtime(self.clock())
        return f"{t.tm_year:04d}-{t.tm_mon:02d}"

    def _append(self, dir_fd: int, row: dict, *, sync: bool = True) -> None:
        row = {"ts": self.clock(), "period": self._period(), **row}
        data = (json.dumps(row, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n").encode()
        fd = -1
        try:
            fd = os.open("audit.jsonl", os.O_CREAT | os.O_WRONLY | os.O_APPEND | _NOFOLLOW_FLAG, 0o600, dir_fd=dir_fd)
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode) or (st.st_mode & 0o077) != 0:
                raise AdmissionDenied("audit_write_failed")
            if os.write(fd, data) != len(data):
                raise AdmissionDenied("audit_write_failed")
            if sync:
                os.fsync(fd)
        except OSError:
            raise AdmissionDenied("audit_write_failed") from None
        finally:
            if fd >= 0:
                os.close(fd)

    def _state(self, dir_fd: int) -> dict:
        """Replay the log. Held = reserved/unknown (any month); settled counts for the current month only."""
        rids: dict[str, dict] = {}
        keys: set[str] = set()
        try:
            raw = _read_regular_text(dir_fd, "audit.jsonl")
            lines = raw.splitlines() if raw is not None else []
            for line in lines:
                row = json.loads(line)
                ev = row.get("ev")
                if ev == "reserve":
                    if row["rid"] in rids:
                        raise ValueError
                    rids[row["rid"]] = {"route": row["route"], "amount": row["amount"], "state": "reserved", "actual": 0, "period": None}
                    keys.add(row["key"])
                elif ev in ("settle", "unknown"):
                    r = rids[row["rid"]]
                    if r["state"] != "reserved":
                        raise ValueError
                    r["state"] = "settled" if ev == "settle" else "unknown"
                    if ev == "settle":
                        r["actual"], r["period"] = row["actual"], row["period"]
                elif ev not in ("deny", "local"):
                    raise ValueError
        except (OSError, ValueError, KeyError, TypeError):
            raise AdmissionDenied("ledger_corrupt") from None
        now, used = self._period(), {}
        for r in rids.values():
            if r["state"] in ("reserved", "unknown"):
                used[r["route"]] = used.get(r["route"], 0) + r["amount"]
            elif r["period"] == now:
                used[r["route"]] = used.get(r["route"], 0) + r["actual"]
        return {"rids": rids, "keys": keys, "used": used, "total": sum(used.values())}

    def _subcaps(self, dir_fd: int) -> dict[str, int]:
        caps = dict(DEFAULT_SUBCAPS)
        try:
            raw = _read_regular_text(dir_fd, "registry.json")
            if raw is not None:
                for route, cap in json.loads(raw)["subcaps"].items():
                    if route in caps and route not in FROZEN and type(cap) is int and 0 <= cap <= CEILING_MICRO:
                        caps[route] = cap
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            raise AdmissionDenied("registry_unreadable") from None
        return caps

    def _kill_present(self, dir_fd: int) -> bool:
        try:
            os.stat("KILL", dir_fd=dir_fd, follow_symlinks=False)
            return True
        except FileNotFoundError:
            return False
        except OSError:
            return True  # fail closed on unreadable/hostile KILL entry

    # --- public API --------------------------------------------------------
    def reserve(self, route: str, amount_micro: int, key: str) -> str | None:
        """Admit or raise AdmissionDenied. Returns a reservation id (None for $0 local routes)."""
        with self._tx() as dir_fd:
            try:
                return self._admit(dir_fd, route, amount_micro, key)
            except AdmissionDenied as exc:
                self._audit_deny(dir_fd, route, exc.reason)
                raise

    def _audit_deny(self, dir_fd: int, route, reason: str) -> None:
        try:
            self._append(dir_fd, {"ev": "deny", "route": str(route)[:64], "reason": reason})
        except AdmissionDenied:
            pass  # still denied; the audit failure is itself a denial

    def deny(self, route, reason: str):
        """Audit and raise a denial decided outside the gate (e.g. no usable pricing)."""
        with self._tx() as dir_fd:
            self._audit_deny(dir_fd, route, reason)
        raise AdmissionDenied(reason)

    def _admit(self, dir_fd: int, route, amount, key) -> str | None:
        if route not in KNOWN_ROUTES:
            raise AdmissionDenied("unknown_route")
        if route in LOCAL:
            self._append(dir_fd, {"ev": "local", "route": route}, sync=False)
            return None
        if os.environ.get("MOMO_ADMISSION_KILL") == "1" or self._kill_present(dir_fd):
            raise AdmissionDenied("kill_switch")
        if route in FROZEN:
            raise AdmissionDenied("route_frozen")
        if reason := _holds_unresolved(dir_fd):
            raise AdmissionDenied(reason)
        if type(amount) is not int or amount <= 0 or not isinstance(key, str) or not key or len(key) > 256:
            raise AdmissionDenied("request_invalid")
        state = self._state(dir_fd)
        if key in state["keys"]:
            raise AdmissionDenied("duplicate_key")
        if state["used"].get(route, 0) + amount > self._subcaps(dir_fd)[route]:
            raise AdmissionDenied("route_subcap")
        if state["total"] + amount > CEILING_MICRO:
            raise AdmissionDenied("monthly_ceiling")
        rid = uuid.uuid4().hex
        self._append(dir_fd, {"ev": "reserve", "rid": rid, "route": route, "amount": amount, "key": key})
        return rid

    def settle(self, rid: str, actual_micro: int) -> bool:
        """Record actual spend. Idempotent: True if newly settled, False if already settled. Allowed under kill/holds."""
        if type(actual_micro) is not int or actual_micro < 0:
            raise AdmissionDenied("actual_invalid")
        with self._tx() as dir_fd:
            r = self._state(dir_fd)["rids"].get(rid)
            if r is None:
                raise AdmissionDenied("unknown_reservation")
            if r["state"] == "settled":
                return False
            if r["state"] != "reserved":
                raise AdmissionDenied("settle_state_conflict")
            # An actual above the reservation is recorded as-is (real money); it can only tighten later admissions.
            self._append(dir_fd, {"ev": "settle", "rid": rid, "route": r["route"], "actual": actual_micro, "reserved": r["amount"]})
            return True

    def mark_unknown(self, rid: str) -> None:
        """Outcome unknown (error/no usage): keep the full reservation held, never retried automatically."""
        with self._tx() as dir_fd:
            r = self._state(dir_fd)["rids"].get(rid)
            if r and r["state"] == "reserved":
                self._append(dir_fd, {"ev": "unknown", "rid": rid, "route": r["route"]})

    def status(self) -> dict:
        with self._tx() as dir_fd:
            s = self._state(dir_fd)
        return {"ceiling_micro": CEILING_MICRO, "used_micro": s["total"], "by_route": s["used"]}


# --- model-call wiring ------------------------------------------------------
def cost_micro(pricing: dict | None, input_tokens: int, output_tokens: int, cache_read: int = 0) -> int | None:
    """USD-per-million price == micro-USD per token. None when pricing is unusable (caller denies)."""
    try:
        pin, pout = Decimal(str(pricing["input_per_million"])), Decimal(str(pricing["output_per_million"]))
        pcache = Decimal(str(pricing.get("input_cache_hit_per_million", pin)))
        if pricing.get("currency", "USD") != "USD" or min(pin, pout, pcache) < 0:
            return None
    except (TypeError, KeyError, ValueError, ArithmeticError):
        return None
    cache_read = min(cache_read, input_tokens)
    return math.ceil((input_tokens - cache_read) * pin + cache_read * pcache + output_tokens * pout)


def resolve_route(explicit: str | None, base_url: str | None) -> str | None:
    """Explicit `admission_route` wins; otherwise only openrouter.ai is inferable. None => deny.

    Loopback is deliberately NOT inferred as `local`: the glm-team proxy listens on loopback and is paid.
    A $0 model must say `admission_route: local` in config.
    """
    if explicit:
        return explicit
    host = (urlparse(base_url or "").hostname or "").lower()
    return "openrouter" if host == "openrouter.ai" or host.endswith(".openrouter.ai") else None


class AdmissionHandler(BaseCallbackHandler):
    """Reserve on model start (raising blocks the call), settle from actual usage on end."""

    raise_error = True
    run_inline = True

    def __init__(self, gate: AdmissionGate, route: str | None, pricing: dict | None, max_output_tokens: int | None):
        self.gate, self.route, self.pricing = gate, route, pricing
        self.max_out = max_output_tokens or DEFAULT_MAX_OUTPUT_TOKENS
        self._open: dict[object, str | None] = {}
        self._lock = threading.Lock()

    def _begin(self, run_id, chars: int) -> None:
        amount = 1  # unknown/local routes: gate.reserve denies or ignores the amount
        if self.route in KNOWN_ROUTES - LOCAL:
            amount = cost_micro(self.pricing, chars // 2 + 1, self.max_out)  # conservative: 2 chars/token
            if amount is None:
                self.gate.deny(self.route, "pricing_unavailable")
        rid = self.gate.reserve(self.route, max(amount, 1), str(run_id))
        with self._lock:
            self._open[run_id] = rid

    def on_chat_model_start(self, serialized, messages, *, run_id, **kwargs):
        self._begin(run_id, sum(len(str(getattr(m, "content", m))) for batch in messages for m in batch))

    def on_llm_start(self, serialized, prompts, *, run_id, **kwargs):
        self._begin(run_id, sum(len(p) for p in prompts))

    def on_llm_end(self, response, *, run_id, **kwargs):
        with self._lock:
            rid = self._open.pop(run_id, None)
        if rid is None:
            return
        try:
            usage = None
            for gen in response.generations:
                for g in gen:
                    usage = getattr(getattr(g, "message", None), "usage_metadata", None) or usage
            usage = usage or (response.llm_output or {}).get("token_usage")
            if not usage:
                return self.gate.mark_unknown(rid)
            tin = usage.get("input_tokens", usage.get("prompt_tokens"))
            tout = usage.get("output_tokens", usage.get("completion_tokens"))
            cache = (usage.get("input_token_details") or {}).get("cache_read", 0)
            actual = cost_micro(self.pricing, tin, tout, cache) if type(tin) is int and type(tout) is int else None
            if actual is None:
                return self.gate.mark_unknown(rid)
            self.gate.settle(rid, actual)
        except AdmissionDenied:
            logger.exception("admission settle failed; reservation stays held")

    def on_llm_error(self, error, *, run_id, **kwargs):
        with self._lock:
            rid = self._open.pop(run_id, None)
        if rid is not None:
            self.gate.mark_unknown(rid)


_gate: AdmissionGate | None = None
_gate_lock = threading.Lock()


def get_gate() -> AdmissionGate:
    global _gate
    with _gate_lock:
        if _gate is None:
            _gate = AdmissionGate()
        return _gate


def attach_admission(model_instance, model_config, settings: dict) -> None:
    """Called once from create_chat_model. Default ON; MOMO_ADMISSION_GATE=off disables."""
    if os.environ.get("MOMO_ADMISSION_GATE", "on").strip().lower() in {"off", "0", "false", "no"}:
        return
    if not isinstance(model_instance, BaseChatModel):
        return  # factory only builds BaseChatModel subclasses; this skips bare test doubles
    base = settings.get("base_url") or settings.get("openai_api_base") or settings.get("api_base")
    route = resolve_route(getattr(model_config, "admission_route", None), base)
    pricing = (model_config.model_extra or {}).get("pricing")
    handler = AdmissionHandler(get_gate(), route, pricing, settings.get("max_tokens"))
    model_instance.callbacks = [*(model_instance.callbacks or []), handler]
