"""OVH release tool and test copy (deploy/momentum/ovh).

The switch runs for real against a temporary /opt with stand-ins for docker, systemctl and the health checks, so a
broken build, a failed return and a database change are all exercised without a server. The rest pins what keeps the
test copy away from production.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

OVH = Path(__file__).resolve().parents[2] / "deploy" / "momentum" / "ovh"
OLD, NEW = "aaaaaaaa", "bbbbbbbb"
linux_only = pytest.mark.skipif(sys.platform != "linux", reason="the switch runs on the server and uses GNU mv, cp and flock")


def _load(path: Path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _exe(path: Path, body: str) -> None:
    path.write_text("#!/usr/bin/env bash\n" + body, encoding="utf-8")
    path.chmod(0o755)


CHECK = """
import json, pathlib, sys
box, action, rest = pathlib.Path({box!r}), sys.argv[1], sys.argv[2:]
flag = lambda name: (box / name).exists()
root = box / 'opt' / {{'test': 'momobot-test', 'live': 'momobot'}}.get(rest[0], '') if rest else box
now = lambda: (root / '.release').read_text()[:8]
if action == 'ready':
    sys.exit(0 if not flag('never-ready-' + now()) else 1)
if action == 'idle':
    sys.exit(1 if flag('chatting') else 0)
if action == 'snapshot':
    print(json.dumps({{'snapshot': 1}}))
if action == 'verify':
    print('verify', rest[1])
    sys.exit(1 if flag('bad-' + rest[1]) else 0)
if action == 'receipt':
    sys.exit(0 if flag('passed-' + rest[0]) else 1)
if action == 'write-receipt':
    (box / ('passed-' + rest[0])).write_text('')
"""


@pytest.fixture(params=["test", "live"])
def host(tmp_path: Path, request) -> SimpleNamespace:
    side = request.param
    kit, bin_dir, calls = tmp_path / "kit", tmp_path / "bin", tmp_path / "calls"
    root = tmp_path / "opt" / {"test": "momobot-test", "live": "momobot"}[side]
    for folder in (kit, bin_dir, root / "ops", root / "src"):
        folder.mkdir(parents=True)
    shutil.copy(OVH / "server/release.sh", kit / "release.sh")
    # `parts` stands for the app's running containers. Both start scripts can take them down.
    parts = tmp_path / "parts"
    parts.write_text("")
    _exe(kit / "live-stack.sh", f'# the new start script\n[ "$1" != down ] || [ ! -e {parts} ] || unlink {parts}\n')
    (kit / "check.py").write_text(CHECK.format(box=str(tmp_path)))
    name = {"test": "momobot-test", "live": "momobot-prod"}[side]
    volumes = root / "engine/volumes" if side == "test" else tmp_path / "volumes"
    db = volumes / f"{name}_gateway-data/_data/data/deerflow.db"
    db.parent.mkdir(parents=True)
    db.write_text("rows of the old build")
    (root / ".release").write_text(OLD * 5 + "\n")
    (root / f"src.{NEW}").mkdir()
    (root / f"src.{NEW}/.momo-commit").write_text(NEW * 5 + "\n")
    (root / "compose.pc.yaml").write_text("services:\n  gateway:\n    volumes:\n      - /opt/momobot/code/x.py:/app/x.py:ro\n")
    _exe(root / "ops/stack.sh", f'# the start script that was there before\n[ "$1" != down ] || [ ! -e {parts} ] || unlink {parts}\n')
    _exe(root / "ops/backup.sh", f"echo backup >>{calls}\n[ ! -e {tmp_path}/backup-fails ]\n")
    # The new build writes to the database as it starts, as a migration would. As on the real server, a start that fails
    # halfway leaves parts running, and stopping a failed service does not run its stop step.
    failed = tmp_path / "service-failed"
    _exe(
        bin_dir / "systemctl",
        f"""case "$1" in
  stop) echo stop >>{calls}; if [ ! -e {failed} ] && [ -e {parts} ]; then unlink {parts}; fi ;;
  reset-failed) [ ! -e {failed} ] || unlink {failed} ;;
  start)
    r=$(cut -c1-8 {root}/.release); echo "start $r" >>{calls}; : >{parts}
    [ "$r" = {OLD} ] || echo "changed by $r" >>{db}
    [ ! -e {tmp_path}/crashes-$r ] || : >{failed} ;;
  is-active) if [ -e {failed} ]; then echo failed; else echo activating; fi ;;
esac
exit 0
""",
    )
    _exe(
        bin_dir / "docker",
        f"""case "$*" in
  "ps -q"*) [ ! -e {parts} ] || echo a-running-part ;;
  "image inspect"*) exit 0 ;;
  *" ls "*{NEW}*|*{NEW}*" ls "*|*"{NEW}-amd64 /app"*) echo 0001_a.py; [ ! -e {tmp_path}/new-schema ] || echo 0002_b.py ;;
  *"/versions") echo 0001_a.py; [ ! -e {tmp_path}/old-has-more ] || echo 0003_c.py ;;
  *sha256sum*{NEW}*|*{NEW}*sha256sum*) [ ! -e {tmp_path}/overlay-changed ] || echo changed ;;
esac
exit 0
""",
    )
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "MOMO_OPT": str(tmp_path / "opt"),
        "MOMO_VOLUMES": str(tmp_path / "volumes"),
        "MOMO_READY_LIMIT": "1",
        "MOMO_IDLE_LIMIT": "0",
        "MOMO_SOAK": "0",
        "MOMO_MIN_FREE_MIB": "1",
        "MOMO_LIVE_OK": NEW,
        "MOMO_STACK_SHA": subprocess.run(["sha256sum", str(root / "ops/stack.sh")], capture_output=True, text=True).stdout.split()[0] if sys.platform == "linux" else "",
    }
    if side == "live":
        (tmp_path / f"passed-{NEW}").write_text("")

    def run(action: str = "switch", commit: str = NEW, **extra: str) -> subprocess.CompletedProcess[str]:
        words = ["bash", str(kit / "release.sh"), side, action, *([commit] if action == "switch" else [])]
        return subprocess.run(words, env={**env, **extra}, text=True, capture_output=True, check=False)

    def running() -> str:
        source = (root / "src/.momo-commit").read_text()[:8]
        assert source == (root / ".release").read_text()[:8], "source tree and release marker disagree"
        return source

    return SimpleNamespace(
        run=run,
        running=running,
        side=side,
        root=root,
        db=db,
        flag=lambda n: (tmp_path / n).write_text(""),
        calls=lambda: calls.read_text().splitlines() if calls.exists() else [],
    )


@linux_only
def test_release_backs_up_then_switches_and_remembers_the_way_back(host):
    result = host.run()
    assert result.returncode == 0, result.stdout + result.stderr
    assert host.calls() == ["backup", "stop", f"start {NEW}"]
    assert host.running() == NEW
    assert (host.root / ".before-release").read_text().strip() == OLD
    assert (host.root / f"src.{OLD}").is_dir(), "the old source tree is kept"
    assert not (host.root / "MAINTENANCE").exists()


@linux_only
@pytest.mark.parametrize("fault", [f"never-ready-{NEW}", f"bad-{NEW}"])
def test_a_broken_build_returns_to_the_old_one(host, fault):
    host.flag(fault)
    result = host.run()
    assert result.returncode == 3, result.stdout + result.stderr
    assert host.running() == OLD
    assert host.calls() == ["backup", "stop", f"start {NEW}", "stop", f"start {OLD}"]
    assert (host.root / f"src.{NEW}").is_dir()
    assert "the start script that was there before" in (host.root / "ops/stack.sh").read_text()
    assert not (host.root / "MAINTENANCE").exists()
    assert not (host.root / ".before-release").exists()


@linux_only
def test_a_build_that_dies_halfway_through_starting_still_returns(host):
    # Found by a real rehearsal on Dec 30, 2026: the leftovers of the failed start made the return give up.
    host.flag(f"crashes-{NEW}")
    host.flag(f"never-ready-{NEW}")
    result = host.run()
    assert result.returncode == 3, result.stdout + result.stderr
    assert "did not start" in result.stdout
    assert host.running() == OLD


@linux_only
@pytest.mark.parametrize("schema", ["same", "changed"])
def test_back_finishes_a_switch_that_broke_off(host, tmp_path, schema):
    if schema == "changed":
        host.flag("new-schema")
    host.flag(f"bad-{NEW}")
    host.flag(f"bad-{OLD}")
    assert host.run().returncode == 4
    assert "run back first" in host.run().stdout, "no new release on top of an unfinished one"
    assert "DID NOT FINISH" in host.run("state").stdout
    (tmp_path / f"bad-{OLD}").unlink()
    before = len(host.calls())
    result = host.run("back", MOMO_LIVE_OK=OLD)
    assert result.returncode == 0, result.stdout + result.stderr
    assert host.calls()[before:] == ["stop", f"start {OLD}"]
    assert host.running() == OLD
    assert ("changed by" in host.db.read_text()) == (schema == "same")
    assert "DID NOT FINISH" not in host.run("state").stdout
    assert not (host.root / "MAINTENANCE").exists()


@linux_only
def test_a_broken_build_that_changed_the_database_gets_the_old_database_back(host):
    host.flag("new-schema")
    host.flag(f"bad-{NEW}")
    result = host.run()
    assert result.returncode == 3, result.stdout + result.stderr
    assert host.db.read_text() == "rows of the old build"
    kept = list((host.root / "failed-release").rglob("deerflow.db"))
    assert len(kept) == 1 and f"changed by {NEW}" in kept[0].read_text(), "the failed database is kept, not deleted"


@linux_only
def test_without_a_database_change_nothing_written_meanwhile_is_lost(host):
    host.flag(f"bad-{NEW}")
    assert host.run().returncode == 3
    assert f"changed by {NEW}" in host.db.read_text()


@linux_only
def test_a_failed_return_is_reported_as_needing_a_person(host):
    host.flag(f"bad-{NEW}")
    host.flag(f"bad-{OLD}")
    result = host.run()
    assert result.returncode == 4
    assert "A person is needed" in result.stdout


@linux_only
@pytest.mark.parametrize("fault", ["backup-fails", "chatting"])
def test_refusals_leave_the_app_running(host, fault):
    host.flag(fault)
    result = host.run()
    assert result.returncode == 1
    assert "stop" not in host.calls()
    assert host.running() == OLD


@linux_only
def test_going_back_needs_neither_a_healthy_app_nor_a_backup(host):
    assert host.run().returncode == 0
    host.flag(f"never-ready-{NEW}")
    before = len(host.calls())
    result = host.run("back", MOMO_LIVE_OK=OLD)
    assert result.returncode == 0, result.stdout + result.stderr
    assert host.calls()[before:] == ["stop", f"start {OLD}"]
    assert host.running() == OLD


@linux_only
def test_going_back_across_a_database_change_is_left_to_a_person(host):
    host.flag("old-has-more")
    result = host.run()
    assert result.returncode == 1
    assert "a person decides" in result.stdout
    assert host.calls() == []


@linux_only
def test_a_plan_changes_nothing(host):
    result = host.run(MOMO_PLAN_ONLY="1")
    assert result.returncode == 0 and "was not touched" in result.stdout
    assert host.calls() == []
    assert host.running() == OLD


@linux_only
def test_live_needs_a_named_go_and_a_pass_on_the_test_copy(host, tmp_path):
    if host.side != "live":
        pytest.skip("live only")
    assert host.run(MOMO_LIVE_OK="").returncode == 1
    assert host.run(MOMO_LIVE_OK=OLD).returncode == 1
    (tmp_path / f"passed-{NEW}").unlink()
    assert "has not passed on the test copy" in host.run().stdout
    assert host.calls() == []


@linux_only
def test_live_refuses_when_its_own_code_file_would_hide_a_change(host):
    if host.side != "live":
        pytest.skip("live only")
    host.flag("overlay-changed")
    result = host.run()
    assert result.returncode == 1 and "merge that first" in result.stdout
    assert host.calls() == []


@linux_only
def test_a_later_failed_release_keeps_the_start_script_that_follows_the_release_marker(host):
    if host.side != "live":
        pytest.skip("live only")
    assert host.run().returncode == 0
    third = "cccccccc"
    (host.root / f"src.{third}").mkdir()
    (host.root / f"src.{third}/.momo-commit").write_text(third * 5 + "\n")
    host.flag(f"passed-{third}")
    host.flag(f"bad-{third}")
    assert host.run(commit=third, MOMO_LIVE_OK=third).returncode == 3
    assert host.running() == NEW
    assert "the new start script" in (host.root / "ops/stack.sh").read_text()


def test_live_start_script_runs_the_released_build_not_a_fixed_one():
    text = (OVH / "server/live-stack.sh").read_text()
    assert "build=$(cut -c1-8 .release)" in text
    assert "12f35b8e" not in text


# ---- What keeps the test copy away from production


def test_test_copy_publishes_nothing_and_names_no_production_path():
    text = (OVH / "test-copy/compose.yaml").read_text()
    # !override and !reset are compose tags, not standard YAML.
    services = yaml.safe_load(re.sub(r"!(override|reset) ?", "", text))["services"]
    assert not any(service.get("ports") for service in services.values())
    assert "!reset []" in text.split("nginx:pinned")[1].split("volumes:")[0]
    sources = [v.split(":")[0] for s in services.values() for v in s.get("volumes", [])]
    assert sources and all(source.startswith("${TEST_ROOT}/") for source in sources)
    assert "/opt/momobot/" not in text and "momobot-prod" not in text and "/var/run/docker.sock" not in text


def test_test_engine_is_an_ordinary_user_without_a_network_under_a_ceiling():
    unit = (OVH / "test-copy/momobot-test-engine.service").read_text()
    for line in ("User=momotest", "Slice=momobot-test.slice", "ROOTLESSKIT_NET=none", "ROOTLESSKIT_PORT_DRIVER=none"):
        assert line in unit
    blocked = next(line for line in unit.splitlines() if line.startswith("InaccessiblePaths="))
    for path in ("/opt/momobot", "/var/lib/docker", "/run/docker.sock"):
        assert f"-{path}" in blocked.replace("=", " ").split()
    ceiling = (OVH / "test-copy/momobot-test.slice").read_text()
    assert "MemoryMax=" in ceiling and "CPUQuota=" in ceiling and "MemorySwapMax=0" in ceiling


def test_every_way_out_is_in_practice_mode_and_no_key_is_named():
    text = (OVH / "test-copy/install.sh").read_text()
    loop = re.search(r'for n in ([A-Z_ ]+); do echo "\$\{n\}_DRY_RUN=true"', text)
    assert loop and set(loop[1].split()) == {"BUFFER", "GBP", "EMAIL", "CF_PAGES", "WP", "GOOGLE_ADS", "META_ADS"}
    assert "_API_KEY" not in text


def test_test_config_has_one_local_model_and_the_customer_limits():
    conf = _load(OVH / "test-copy/make_config.py").build(OVH.parents[2])
    assert [m["base_url"] for m in conf["models"]] == ["http://ai:8145/v1"]
    assert conf["auth"]["local"]["allow_registration"] is False
    client = conf["authorization"]["provider"]["config"]["roles"]["client"]
    assert {"approvals:read", "approvals:write", "clients:read"} <= set(client["routes"]["deny"])
    assert "channels" not in conf, "no Slack or other chat channel"


def test_practice_answers_are_labelled_and_a_dropped_ai_is_an_error(tmp_path, monkeypatch):
    ai = _load(OVH / "test-copy/practice_ai.py")
    ai.SOCKET = str(tmp_path / "missing.sock")
    server = ThreadingHTTPServer(("127.0.0.1", 0), ai.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/v1/chat/completions"

        def ask(stream):
            body = json.dumps({"stream": stream, "messages": [{"role": "user", "content": "hello"}]}).encode()
            return urllib.request.urlopen(urllib.request.Request(url, data=body), timeout=5).read().decode()

        assert json.loads(ask(False))["choices"][0]["message"]["content"].startswith("PRACTICE REPLY")
        assert "PRACTICE REPLY" in ask(True) and ask(True).rstrip().endswith("[DONE]")
        monkeypatch.setattr(ai, "attached", lambda: True)
        with pytest.raises(urllib.error.HTTPError) as error:
            ask(False)
        assert error.value.code == 502
    finally:
        server.shutdown()


def test_check_counts_every_workspace_that_could_act_without_approval(tmp_path, monkeypatch):
    monkeypatch.setenv("MOMO_VOLUMES", str(tmp_path))
    check = _load(OVH / "server/check.py")
    folder = tmp_path / "momobot-prod_gateway-data/_data/autonomy_policies"
    folder.mkdir(parents=True)
    assert check.autopilot_on("live") == 0
    (folder / "safe.json").write_text(json.dumps({"execution_mode": "approve_first", "full_approval_granted": False}))
    assert check.autopilot_on("live") == 0
    (folder / "on.json").write_text(json.dumps({"execution_mode": "full_approval_autopilot", "full_approval_granted": True}))
    (folder / "broken.json").write_text("{")
    assert check.autopilot_on("live") == 2


def test_check_sees_a_running_chat(tmp_path, monkeypatch):
    monkeypatch.setenv("MOMO_VOLUMES", str(tmp_path))
    check = _load(OVH / "server/check.py")
    data = tmp_path / "momobot-prod_gateway-data/_data/data"
    data.mkdir(parents=True)
    db = sqlite3.connect(data / "deerflow.db")
    db.execute("create table runs (status text, updated_at text)")
    db.execute("insert into runs values ('success', datetime('now')), ('running', datetime('now', '-2 hours'))")
    db.commit()
    assert check.busy("live") == 0
    db.execute("insert into runs values ('running', datetime('now'))")
    db.commit()
    assert check.busy("live") == 1


def test_live_release_from_the_operator_side_needs_main_and_a_clear_yes(monkeypatch):
    tool = _load(OVH / "momo_release.py")
    reached = []
    on_main = SimpleNamespace(returncode=0, stdout=NEW * 5, stderr="")
    off_main = SimpleNamespace(returncode=1, stdout="", stderr="")
    monkeypatch.setattr(tool, "send_kit", lambda: reached.append("kit"))
    monkeypatch.setattr(tool, "on_server", lambda *a: reached.append(a) or 0)
    monkeypatch.setattr(tool, "git", lambda *a: off_main if a[0] == "merge-base" else on_main)
    with pytest.raises(SystemExit, match="not on main"):
        tool.main(["live", NEW, "--yes-live"])
    monkeypatch.setattr(tool, "git", lambda *a: on_main)
    with pytest.raises(SystemExit, match="--yes-live"):
        tool.main(["live", NEW])
    with pytest.raises(SystemExit, match="--yes-live"):
        tool.main(["back", "live"])
    assert reached == []
    assert tool.main(["live", NEW, "--yes-live"]) == 0
    assert reached[-1] == ("live", "switch", NEW, [f"MOMO_LIVE_OK={NEW}"])
