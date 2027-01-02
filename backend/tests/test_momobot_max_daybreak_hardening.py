"""Regression tests for MomoBot Max Neon 4 High & Daybreak Blue hardening (Dec 1, 2026)."""

from __future__ import annotations

import asyncio
import importlib
import json
import os
import sys
from types import SimpleNamespace

import pytest
from langchain_openai import ChatOpenAI

from deerflow.config.app_config import AppConfig
from deerflow.config.model_config import ModelConfig
from deerflow.config.sandbox_config import SandboxConfig
from deerflow.models import factory as factory_module
from deerflow.models.paid_admission import CEILING_MICRO, AdmissionDenied, AdmissionGate
from deerflow.tools.builtins.image_gen_tool import (
    DEFAULT_IMAGE_MODEL,
    _reserve_quota_file,
    _resolve_outputs_dir,
    _resolve_pinned_outputs_dir,
    _write_unique_png,
)


def _make_cfg(models: list[ModelConfig]) -> AppConfig:
    return AppConfig(models=models, sandbox=SandboxConfig(use="deerflow.sandbox.local:LocalSandboxProvider"))


def test_model_overrides_rejects_endpoint_and_credential_keys(monkeypatch):
    """Daybreak Pass 1 DB-001: model_overrides only permits explicit sampling parameters."""
    cfg = _make_cfg([ModelConfig(name="neon", display_name="Neon", use="langchain_openai:ChatOpenAI", model="google/gemini-4-neon")])
    monkeypatch.setattr(factory_module, "get_app_config", lambda: cfg)
    monkeypatch.setattr(factory_module, "build_tracing_callbacks", lambda: [])

    class _FakeOpenAI(ChatOpenAI):
        def __init__(self, **kwargs):
            self._captured = kwargs

    monkeypatch.setattr(factory_module, "resolve_class", lambda path, base: _FakeOpenAI)
    monkeypatch.setattr("deerflow.models.paid_admission.attach_admission", lambda *a, **kw: None)

    for bad_key, bad_val in [
        ("base_url", "https://attacker.example/v1"),
        ("openai_api_base", "https://attacker.example/v1"),
        ("api_key", "sk-override"),
        ("default_headers", {"X-Leak": "1"}),
        ("http_async_client", object()),
        ("callbacks", []),
        ("rate_limiter", object()),
    ]:
        with pytest.raises(ValueError, match="Unsupported model_overrides"):
            factory_module.create_chat_model(name="neon", model_overrides={bad_key: bad_val})

    # Allowed sampling overrides still work.
    inst = factory_module.create_chat_model(name="neon", model_overrides={"temperature": 0.3, "max_tokens": 16384})
    assert inst._captured["temperature"] == 0.3
    assert inst._captured["max_tokens"] == 16384


def test_loop_isolated_async_httpx_client_distinct_across_event_loops(monkeypatch):
    """Subagent isolated event loop must never share an httpx async pool with the main gateway loop."""
    cfg = _make_cfg([ModelConfig(name="neon", display_name="Neon", use="langchain_openai:ChatOpenAI", model="google/gemini-4-neon", base_url="https://openrouter.ai/api/v1")])
    monkeypatch.setattr(factory_module, "get_app_config", lambda: cfg)
    monkeypatch.setattr(factory_module, "build_tracing_callbacks", lambda: [])
    monkeypatch.setattr("deerflow.models.paid_admission.attach_admission", lambda *a, **kw: None)

    captured: list[dict] = []

    class _CapturingOpenAI(ChatOpenAI):
        def __init__(self, **kwargs):
            captured.append(dict(kwargs))

    monkeypatch.setattr(factory_module, "resolve_class", lambda path, base: _CapturingOpenAI)

    async def _build_two_on_same_loop():
        factory_module.create_chat_model(name="neon")
        factory_module.create_chat_model(name="neon")

    async def _build_one_on_other_loop():
        factory_module.create_chat_model(name="neon")

    asyncio.run(_build_two_on_same_loop())
    asyncio.run(_build_one_on_other_loop())

    assert len(captured) == 3
    c1 = captured[0].get("http_async_client")
    c2 = captured[1].get("http_async_client")
    c3 = captured[2].get("http_async_client")
    assert c1 is not None
    assert c1 is c2  # Reused within the same event loop
    assert c3 is not None
    assert c3 is not c1  # Isolated across separate event loops


def test_loop_isolated_async_httpx_client_ignores_null_overrides(monkeypatch):
    """Daybreak Pass 7 DB-001: explicit None/empty http_async_client or openai_proxy never disables loop isolation."""
    import langchain_openai.chat_models._client_utils as client_utils

    fake_client = object()
    monkeypatch.setattr(client_utils, "_build_async_httpx_client", lambda *a, **kw: fake_client)

    async def _exercise():
        s1 = {"http_async_client": None, "base_url": "https://openrouter.ai/api/v1"}
        factory_module._apply_loop_isolated_async_httpx_client(ChatOpenAI, s1, {})
        assert s1["http_async_client"] is fake_client

        s2 = {"openai_proxy": None, "base_url": "https://openrouter.ai/api/v1"}
        factory_module._apply_loop_isolated_async_httpx_client(ChatOpenAI, s2, {"http_async_client": None, "openai_proxy": ""})
        assert s2["http_async_client"] is fake_client

        # Non-null explicit client or truthy proxy is still respected.
        custom_client = object()
        s3 = {"http_async_client": custom_client}
        factory_module._apply_loop_isolated_async_httpx_client(ChatOpenAI, s3, {})
        assert s3["http_async_client"] is custom_client

        s4 = {"openai_proxy": "http://127.0.0.1:8888"}
        factory_module._apply_loop_isolated_async_httpx_client(ChatOpenAI, s4, {})
        assert "http_async_client" not in s4

    asyncio.run(_exercise())


def test_aclose_loop_async_httpx_clients_closes_and_evicts(monkeypatch):
    """Daybreak Pass 9 DB-003: loop teardown closes and evicts cached async httpx clients."""
    import langchain_openai.chat_models._client_utils as client_utils

    class _ClosableClient:
        def __init__(self):
            self.is_closed = False

        async def aclose(self):
            self.is_closed = True

    created: list[_ClosableClient] = []

    def _build(*args, **kwargs):
        c = _ClosableClient()
        created.append(c)
        return c

    monkeypatch.setattr(client_utils, "_build_async_httpx_client", _build)

    async def _exercise():
        loop = asyncio.get_running_loop()
        settings = {"base_url": "https://openrouter.ai/api/v1"}
        factory_module._apply_loop_isolated_async_httpx_client(ChatOpenAI, settings, {})
        assert len(created) == 1
        assert id(loop) in factory_module._LOOP_ASYNC_CLIENTS
        closed_count = await factory_module.aclose_loop_async_httpx_clients(loop)
        assert closed_count == 1
        assert created[0].is_closed is True
        assert id(loop) not in factory_module._LOOP_ASYNC_CLIENTS

    asyncio.run(_exercise())


def test_loop_isolated_async_httpx_client_works_with_non_weakref_loop(monkeypatch):
    """Non-weakref-able loop objects (like uvloop.Loop) must cache and close cleanly without TypeError."""
    import langchain_openai.chat_models._client_utils as client_utils

    class _NonWeakrefLoop:
        __slots__ = ("_closed",)

        def __init__(self):
            self._closed = False

        def is_closed(self) -> bool:
            return self._closed

    class _FakeClient:
        def __init__(self):
            self.is_closed = False

        async def aclose(self):
            self.is_closed = True

    fake_loop = _NonWeakrefLoop()
    fake_client = _FakeClient()
    monkeypatch.setattr(factory_module.asyncio, "get_running_loop", lambda: fake_loop)
    monkeypatch.setattr(client_utils, "_build_async_httpx_client", lambda *a, **kw: fake_client)

    settings = {"base_url": "https://openrouter.ai/api/v1"}
    factory_module._apply_loop_isolated_async_httpx_client(ChatOpenAI, settings, {})
    assert settings["http_async_client"] is fake_client
    assert id(fake_loop) in factory_module._LOOP_ASYNC_CLIENTS

    closed = asyncio.run(factory_module.aclose_loop_async_httpx_clients(fake_loop))  # type: ignore[arg-type]
    assert closed == 1
    assert fake_client.is_closed is True
    assert id(fake_loop) not in factory_module._LOOP_ASYNC_CLIENTS


@pytest.fixture
def _umask_022():
    """The outputs walk rejects group-writable ancestors; don't depend on the runner's umask."""
    old = os.umask(0o022)
    try:
        yield
    finally:
        os.umask(old)


@pytest.mark.usefixtures("_umask_022")
def test_image_gen_default_model_quota_fail_closed_and_symlink_defense(tmp_path, monkeypatch):
    """Verify gpt-image-2.6-sunburst default, Daybreak DB-002/DB-003 symlink/thread defense, and DB-004 fail-closed quota."""
    assert DEFAULT_IMAGE_MODEL == "gpt-image-2.6-sunburst"

    # DB-004: malformed day bucket or negative count fails closed without rewriting ledger.
    q1 = tmp_path / "q1.json"
    q1.write_text('{"2026-12-01": []}', encoding="utf-8")
    assert _reserve_quota_file(q1, "ws-a", "2026-12-01", 20) == (False, 20)
    assert json.loads(q1.read_text(encoding="utf-8")) == {"2026-12-01": []}

    q2 = tmp_path / "q2.json"
    q2.write_text('{"2026-12-01": {"ws-a": -1}}', encoding="utf-8")
    assert _reserve_quota_file(q2, "ws-a", "2026-12-01", 20) == (False, 20)
    assert json.loads(q2.read_text(encoding="utf-8")) == {"2026-12-01": {"ws-a": -1}}

    q3 = tmp_path / "q3.json"
    q3.write_text('{"2026-12-01": {"ws-a": true}}', encoding="utf-8")
    assert _reserve_quota_file(q3, "ws-a", "2026-12-01", 20) == (False, 20)

    # DB-003: even when thread_data.outputs_path is omitted, a symlink at the expected thread outputs dir is rejected.
    df_home = tmp_path / "df-home-sym"
    monkeypatch.setenv("DEER_FLOW_HOME", str(df_home))
    from deerflow.config.paths import get_paths

    real_target = tmp_path / "target"
    real_target.mkdir()
    expected_out = get_paths().sandbox_outputs_dir("thread-sym-1", user_id="u1")
    expected_out.parent.mkdir(parents=True, exist_ok=True)
    expected_out.symlink_to(real_target)
    rt_sym_expected = SimpleNamespace(context={"user_id": "u1", "thread_id": "thread-sym-1"}, state={})
    assert _resolve_outputs_dir(rt_sym_expected) is None
    with pytest.raises(OSError):
        _write_unique_png(expected_out, "test.png", b"\x89PNG\r\n\x1a\n")
    assert list(real_target.iterdir()) == []

    # DB-002: missing thread_id in runtime context is rejected fail-closed.
    other_dir = tmp_path / "other-thread-outputs"
    other_dir.mkdir()
    rt_no_thread = SimpleNamespace(
        context={"user_id": "u1"},
        state={"thread_data": {"outputs_path": str(other_dir)}},
    )
    assert _resolve_outputs_dir(rt_no_thread) is None

    # DB-002: mismatched thread_id vs outputs_path is rejected.
    rt_mismatch = SimpleNamespace(
        context={"user_id": "u1", "thread_id": "thread-real-123"},
        state={"thread_data": {"outputs_path": str(other_dir)}},
    )
    assert _resolve_outputs_dir(rt_mismatch) is None

    # Daybreak Pass 10 DB-002: missing thread_data.outputs_path fails closed before directory open or quota.
    rt_missing_state = SimpleNamespace(context={"user_id": "u1", "thread_id": "thread-missing-state"}, state={})
    assert _resolve_pinned_outputs_dir(rt_missing_state) is None

    # Daybreak Pass 8 DB-002 + Paths.ensure_thread_dirs compatibility:
    # A group/world-writable ANCESTOR below base_dir is rejected, while the leaf
    # outputs dir (which Paths.ensure_thread_dirs creates as 0o777 for AIO sandbox UIDs) is permitted when owner-owned.
    writable_anc_out = get_paths().sandbox_outputs_dir("thread-writable-anc", user_id="u1")
    writable_anc_out.mkdir(parents=True, exist_ok=True)
    os.chmod(writable_anc_out.parent, 0o777)
    rt_writable_anc = SimpleNamespace(
        context={"user_id": "u1", "thread_id": "thread-writable-anc"},
        state={"thread_data": {"outputs_path": str(writable_anc_out)}},
    )
    assert _resolve_pinned_outputs_dir(rt_writable_anc) is None

    sandbox_leaf_out = get_paths().sandbox_outputs_dir("thread-sandbox-leaf", user_id="u1")
    sandbox_leaf_out.mkdir(parents=True, exist_ok=True)
    os.chmod(sandbox_leaf_out, 0o777)
    rt_sandbox_leaf = SimpleNamespace(
        context={"user_id": "u1", "thread_id": "thread-sandbox-leaf"},
        state={"thread_data": {"outputs_path": str(sandbox_leaf_out)}},
    )
    resolved = _resolve_pinned_outputs_dir(rt_sandbox_leaf)
    assert resolved is not None
    os.close(resolved[1])


def test_paid_admission_rejects_insecure_dir_and_symlink_ledger(tmp_path):
    """Daybreak Pass 2 DB-003 & DB-004: reject 0777 dir and symlinked audit.jsonl; $100 ceiling intact."""
    assert CEILING_MICRO == 100_000_000

    bad_dir = tmp_path / "world-writable"
    bad_dir.mkdir()
    os.chmod(bad_dir, 0o777)
    with pytest.raises(AdmissionDenied) as exc_info:
        AdmissionGate(bad_dir)
    assert exc_info.value.reason == "state_dir_insecure"

    # Symlinked state dir is rejected.
    good_dir = tmp_path / "private-good"
    good_dir.mkdir(mode=0o700)
    os.chmod(good_dir, 0o700)
    sym_state = tmp_path / "sym-state"
    sym_state.symlink_to(good_dir)
    with pytest.raises(AdmissionDenied) as exc_info:
        AdmissionGate(sym_state)
    assert exc_info.value.reason == "state_dir_insecure"

    # DB-002 (Pass 6): valid 0700 dir beneath a symlinked ancestor or non-sticky 0777 ancestor is rejected.
    parent_real = tmp_path / "parent-real"
    parent_real.mkdir(mode=0o700)
    (parent_real / "admission").mkdir(mode=0o700)
    sym_parent = tmp_path / "parent-sym"
    sym_parent.symlink_to(parent_real)
    with pytest.raises(AdmissionDenied) as exc_info:
        AdmissionGate(sym_parent / "admission")
    assert exc_info.value.reason == "state_dir_insecure"

    ww_parent = tmp_path / "parent-ww"
    ww_parent.mkdir()
    os.chmod(ww_parent, 0o777)
    (ww_parent / "admission").mkdir(mode=0o700)
    os.chmod(ww_parent / "admission", 0o700)
    with pytest.raises(AdmissionDenied) as exc_info:
        AdmissionGate(ww_parent / "admission")
    assert exc_info.value.reason == "state_dir_insecure"

    # Daybreak Pass 8 DB-001: group-writable 0775 ancestor is also rejected fail-closed.
    gw_parent = tmp_path / "parent-gw-0775"
    gw_parent.mkdir()
    os.chmod(gw_parent, 0o775)
    (gw_parent / "admission").mkdir(mode=0o700)
    os.chmod(gw_parent / "admission", 0o700)
    with pytest.raises(AdmissionDenied) as exc_info:
        AdmissionGate(gw_parent / "admission")
    assert exc_info.value.reason == "state_dir_insecure"

    # Symlinked audit.jsonl inside a valid 0700 state dir fails closed without touching target.
    holds_file = good_dir / "holds.json"
    holds_file.write_text('{"holds":[]}', encoding="utf-8")
    os.chmod(holds_file, 0o600)
    outside_target = tmp_path / "outside.txt"
    outside_target.write_text("KEEP", encoding="utf-8")
    (good_dir / "audit.jsonl").symlink_to(outside_target)
    gate = AdmissionGate(good_dir)
    with pytest.raises(AdmissionDenied) as exc_info:
        gate.reserve("openrouter", 1_000, "k-sym")
    assert exc_info.value.reason in {"ledger_corrupt", "audit_write_failed"}
    assert outside_target.read_text(encoding="utf-8") == "KEEP"

    # Daybreak Pass 7 DB-002: reject publicly readable 0755 dir and 0644 admission files fail-closed.
    readable_dir = tmp_path / "readable-0755"
    readable_dir.mkdir(mode=0o755)
    os.chmod(readable_dir, 0o755)
    readable_audit = readable_dir / "audit.jsonl"
    readable_audit.write_text("", encoding="utf-8")
    os.chmod(readable_audit, 0o644)
    with pytest.raises(AdmissionDenied) as exc_info:
        AdmissionGate(readable_dir)
    assert exc_info.value.reason == "state_dir_insecure"

    private_dir_bad_file = tmp_path / "private-dir-bad-file"
    private_dir_bad_file.mkdir(mode=0o700)
    os.chmod(private_dir_bad_file, 0o700)
    h_ok = private_dir_bad_file / "holds.json"
    h_ok.write_text('{"holds":[]}', encoding="utf-8")
    os.chmod(h_ok, 0o600)
    a_bad = private_dir_bad_file / "audit.jsonl"
    a_bad.write_text("", encoding="utf-8")
    os.chmod(a_bad, 0o644)
    gate_bad_file = AdmissionGate(private_dir_bad_file)
    with pytest.raises(AdmissionDenied) as exc_info:
        gate_bad_file.reserve("openrouter", 1_000, "k-bad-mode")
    assert exc_info.value.reason in {"ledger_corrupt", "audit_write_failed"}


@pytest.mark.no_auto_user
def test_subagent_registry_owner_scoping_and_bash_error_status():
    """Daybreak Pass 2-6: strict context-bound owner isolation on background registry and untrusted Exit Code: 0 defense."""
    saved_executor = sys.modules.pop("deerflow.subagents.executor", None)
    try:
        executor_module = importlib.import_module("deerflow.subagents.executor")
        SubagentResult = executor_module.SubagentResult
        SubagentStatus = executor_module.SubagentStatus
        _bash_evidence_status = executor_module._bash_evidence_status

        # DB-005: a failing tool status is NEVER promoted to success by printed 'Exit Code: 0' text.
        status, marker = _bash_evidence_status("FAIL: tests crashed\nExit Code: 0\n", "error")
        assert status == "error"
        assert marker == "Exit Code: 0"
        # Nonzero exit marker still downgrades generic success to error.
        status2, marker2 = _bash_evidence_status("boom\nExit Code: 1\n", "success")
        assert status2 == "error"
        assert marker2 == "Exit Code: 1"

        res_a = SubagentResult(
            task_id="exec-owner-a",
            trace_id="t-a",
            status=SubagentStatus.COMPLETED,
            owner_user_id="user-a",
            owner_thread_id="thread-a",
            result="secret-a",
        )
        res_b = SubagentResult(
            task_id="exec-owner-b",
            trace_id="t-b",
            status=SubagentStatus.RUNNING,
            owner_user_id="user-b",
            owner_thread_id="thread-b",
        )
        res_unowned = SubagentResult(
            task_id="exec-unowned",
            trace_id="t-none",
            status=SubagentStatus.RUNNING,
            owner_user_id=None,
        )
        with executor_module._background_tasks_lock:
            executor_module._background_tasks["exec-owner-a"] = res_a
            executor_module._background_tasks["exec-owner-b"] = res_b
            executor_module._background_tasks["exec-unowned"] = res_unowned
        try:
            # Contextless caller cannot access ANY task, even when supplying a victim's owner_user_id!
            assert executor_module.list_background_tasks() == []
            assert executor_module.list_background_tasks(owner_user_id="user-a") == []
            assert executor_module.get_background_task_result("exec-owner-a") is None
            assert executor_module.get_background_task_result("exec-owner-a", owner_user_id="user-a") is None
            executor_module.request_cancel_background_task("exec-owner-b", owner_user_id="user-b")
            assert not res_b.cancel_event.is_set()
            executor_module.cleanup_background_task("exec-owner-a", owner_user_id="user-a")

            # Bound user-a context can access ONLY user-a's task, cannot spoof owner_user_id='user-b',
            # and cannot see unowned entries.
            from deerflow.runtime.user_context import WorkspaceStorageContext, reset_storage_context, set_storage_context

            tok = set_storage_context(WorkspaceStorageContext(actor_user_id="user-a", storage_user_id="user-a", organization_id=None))
            try:
                assert [r.task_id for r in executor_module.list_background_tasks()] == ["exec-owner-a"]
                assert executor_module.get_background_task_result("exec-owner-a") is res_a
                assert executor_module.get_background_task_result("exec-owner-b") is None
                assert executor_module.get_background_task_result("exec-owner-b", owner_user_id="user-b") is None
                assert executor_module.get_background_task_result("exec-unowned") is None

                executor_module.request_cancel_background_task("exec-owner-b")
                executor_module.request_cancel_background_task("exec-owner-b", owner_user_id="user-b")
                assert not res_b.cancel_event.is_set()

                executor_module.cleanup_background_task("exec-owner-a")
                assert executor_module.get_background_task_result("exec-owner-a") is None
            finally:
                reset_storage_context(tok)

            # Daybreak Pass 9 DB-001: same user in org B cannot read, list, or cancel org A's background task.
            res_org_a = SubagentResult(
                task_id="exec-org-a",
                trace_id="t-org-a",
                status=SubagentStatus.RUNNING,
                owner_user_id="user-multi",
                owner_organization_id="org-a",
                owner_thread_id="thread-org-a",
            )
            with executor_module._background_tasks_lock:
                executor_module._background_tasks["exec-org-a"] = res_org_a
            try:
                tok_b = set_storage_context(WorkspaceStorageContext(actor_user_id="user-multi", storage_user_id="user-multi", organization_id="org-b"))
                try:
                    assert executor_module.get_background_task_result("exec-org-a") is None
                    assert [r.task_id for r in executor_module.list_background_tasks()] == []
                    executor_module.request_cancel_background_task("exec-org-a")
                    assert not res_org_a.cancel_event.is_set()
                finally:
                    reset_storage_context(tok_b)

                tok_a = set_storage_context(WorkspaceStorageContext(actor_user_id="user-multi", storage_user_id="user-multi", organization_id="org-a"))
                try:
                    assert executor_module.get_background_task_result("exec-org-a") is res_org_a
                    assert [r.task_id for r in executor_module.list_background_tasks()] == ["exec-org-a"]
                    executor_module.request_cancel_background_task("exec-org-a")
                    assert res_org_a.cancel_event.is_set()
                finally:
                    reset_storage_context(tok_a)
            finally:
                with executor_module._background_tasks_lock:
                    executor_module._background_tasks.pop("exec-org-a", None)
        finally:
            with executor_module._background_tasks_lock:
                executor_module._background_tasks.pop("exec-owner-a", None)
                executor_module._background_tasks.pop("exec-owner-b", None)
                executor_module._background_tasks.pop("exec-unowned", None)
    finally:
        if saved_executor is not None:
            sys.modules["deerflow.subagents.executor"] = saved_executor


@pytest.mark.no_auto_user
def test_deferred_cleanup_batch_stop_auth_disabled_and_batch_org_projection(tmp_path, monkeypatch):
    """Regression for Pool B F1 (deferred cleanup & batch stop), F2 (auth-disabled default owner), F3 (SQL org projection), and F9 (bad thread_id)."""
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.pool import NullPool

    import deerflow.persistence.models  # noqa: F401
    from deerflow.persistence.base import Base
    from deerflow.persistence.subagent_batches.sql import SubagentBatchRepository
    from deerflow.runtime.user_context import WorkspaceStorageContext, reset_storage_context, set_storage_context

    saved_modules = {
        name: sys.modules.pop(name, None)
        for name in (
            "deerflow.subagents.executor",
            "deerflow.subagents.batch_service",
            "deerflow.tools.builtins.task_tool",
        )
    }
    try:
        executor_module = importlib.import_module("deerflow.subagents.executor")
        SubagentBatchService = importlib.import_module("deerflow.subagents.batch_service").SubagentBatchService
        task_tool_module = importlib.import_module("deerflow.tools.builtins.task_tool")

        # F1a: deferred cleanup running with NO ambient context cleans up using its captured storage_context.
        res_deferred = executor_module.SubagentResult(
            task_id="exec-deferred-clean",
            trace_id="t-def",
            status=executor_module.SubagentStatus.COMPLETED,
            owner_user_id="user-def",
            owner_organization_id="org-def",
            result="done",
        )
        with executor_module._background_tasks_lock:
            executor_module._background_tasks["exec-deferred-clean"] = res_deferred
        try:
            captured_ctx = WorkspaceStorageContext(actor_user_id="user-def", storage_user_id="user-def", organization_id="org-def")
            asyncio.run(
                task_tool_module._deferred_cleanup_subagent_task(
                    None,
                    "exec-deferred-clean",
                    "t-def",
                    1,
                    storage_context=captured_ctx,
                )
            )
            with executor_module._background_tasks_lock:
                assert "exec-deferred-clean" not in executor_module._background_tasks
        finally:
            with executor_module._background_tasks_lock:
                executor_module._background_tasks.pop("exec-deferred-clean", None)

        # F1b: SubagentBatchService.stop() cancels tracked executions even with no ambient request context.
        res_stop = executor_module.SubagentResult(
            task_id="exec-batch-stop",
            trace_id="t-stop",
            status=executor_module.SubagentStatus.RUNNING,
            owner_user_id="user-batch",
            owner_organization_id="org-batch",
        )
        with executor_module._background_tasks_lock:
            executor_module._background_tasks["exec-batch-stop"] = res_stop
        try:
            svc = SubagentBatchService(
                repository=SimpleNamespace(),
                config=SimpleNamespace(poll_interval_seconds=1.0),
                runtime_config=SimpleNamespace(max_running=1),
            )
            svc._execution_ids["item-1"] = "exec-batch-stop"
            svc._execution_contexts["exec-batch-stop"] = WorkspaceStorageContext(
                actor_user_id="user-batch",
                storage_user_id="user-batch",
                organization_id="org-batch",
            )
            asyncio.run(svc.stop())
            assert res_stop.cancel_event.is_set()
        finally:
            with executor_module._background_tasks_lock:
                executor_module._background_tasks.pop("exec-batch-stop", None)

        # F2: auth-disabled single-tenant mode allows DEFAULT_USER_ID owner to match DEFAULT_USER_ID,
        # while authenticated mode still rejects DEFAULT_USER_ID.
        res_default = executor_module.SubagentResult(
            task_id="exec-default-owner",
            trace_id="t-default",
            status=executor_module.SubagentStatus.RUNNING,
            owner_user_id=executor_module.DEFAULT_USER_ID,
            owner_organization_id=None,
        )
        with executor_module._background_tasks_lock:
            executor_module._background_tasks["exec-default-owner"] = res_default
        try:
            monkeypatch.delenv("DEER_FLOW_ENV", raising=False)
            monkeypatch.delenv("ENVIRONMENT", raising=False)
            monkeypatch.setenv("DEER_FLOW_AUTH_DISABLED", "")
            assert executor_module.get_background_task_result("exec-default-owner") is None
            # Non-canonical truthy values must stay fail-closed (matches gateway auth_disabled.py == "1").
            monkeypatch.setenv("DEER_FLOW_AUTH_DISABLED", "true")
            assert executor_module.get_background_task_result("exec-default-owner") is None
            monkeypatch.setenv("DEER_FLOW_AUTH_DISABLED", "yes")
            assert executor_module.get_background_task_result("exec-default-owner") is None
            # Production guard must keep DEFAULT_USER_ID fail-closed even when DEER_FLOW_AUTH_DISABLED=1.
            monkeypatch.setenv("DEER_FLOW_AUTH_DISABLED", "1")
            monkeypatch.setenv("DEER_FLOW_ENV", "production")
            assert executor_module.get_background_task_result("exec-default-owner") is None
            # Canonical non-production DEER_FLOW_AUTH_DISABLED=1 allows single-tenant DEFAULT_USER_ID.
            monkeypatch.delenv("DEER_FLOW_ENV", raising=False)
            assert executor_module.get_background_task_result("exec-default-owner") is res_default
        finally:
            monkeypatch.setenv("DEER_FLOW_AUTH_DISABLED", "")
            monkeypatch.delenv("DEER_FLOW_ENV", raising=False)
            monkeypatch.delenv("ENVIRONMENT", raising=False)
            with executor_module._background_tasks_lock:
                executor_module._background_tasks.pop("exec-default-owner", None)

        # F3: real SubagentBatchRepository.claim_items() must include organization_id in item["batch"].
        async def _exercise_real_repo():
            from datetime import UTC, datetime

            from deerflow.persistence.organizations.identity import private_organization_id
            from deerflow.persistence.thread_meta.model import ThreadMetaRow

            expected_org = private_organization_id("u-1")
            engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/batch-org.db", poolclass=NullPool)
            try:
                async with engine.begin() as conn:
                    await conn.run_sync(Base.metadata.create_all)
                sf = async_sessionmaker(engine, expire_on_commit=False)
                async with sf() as session:
                    session.add(
                        ThreadMetaRow(
                            thread_id="thread-1",
                            user_id="u-1",
                            organization_id=expected_org,
                            display_name="Test thread",
                            created_at=datetime.now(UTC),
                            updated_at=datetime.now(UTC),
                        )
                    )
                    await session.commit()
                repo = SubagentBatchRepository(sf)
                tok = set_storage_context(WorkspaceStorageContext(actor_user_id="u-1", storage_user_id="u-1", organization_id=expected_org))
                try:
                    await repo.create_batch(
                        batch_id="batch-org-test",
                        user_id="u-1",
                        thread_id="thread-1",
                        run_id=None,
                        tool_call_id=None,
                        submission_key="sub-key-1",
                        title="Org test",
                        subagent_type="general-purpose",
                        items=[{"key": "k1", "prompt": "do work"}],
                        max_live_items=4,
                        max_running_items=2,
                        max_attempts=1,
                        execution_spec={"subagent_config": {"name": "general-purpose", "description": "d", "system_prompt": "s"}},
                    )
                finally:
                    reset_storage_context(tok)

                claimed = await repo.claim_items(now=datetime.now(UTC), lease_owner="worker-1", lease_seconds=60, limit=1)
                assert len(claimed) == 1
                assert claimed[0]["batch"]["organization_id"] == expected_org
            finally:
                await engine.dispose()

        asyncio.run(_exercise_real_repo())

        # F9: unsafe thread_id in runtime context returns None cleanly instead of raising ValueError.
        rt_bad_tid = SimpleNamespace(
            context={"user_id": "u1", "thread_id": "../escape"},
            state={"thread_data": {"outputs_path": str(tmp_path)}},
        )
        assert _resolve_pinned_outputs_dir(rt_bad_tid) is None
    finally:
        for name, mod in saved_modules.items():
            if mod is not None:
                sys.modules[name] = mod
            else:
                sys.modules.pop(name, None)
