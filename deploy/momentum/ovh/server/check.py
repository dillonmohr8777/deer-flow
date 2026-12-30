"""Health, smoke and safety checks for one side (test or live). Standard library only, runs as root on the server.

check.py ready SIDE                      exit 0 when the app says it is ready
check.py idle SIDE                       exit 0 when nobody is in the middle of a chat
check.py snapshot SIDE                   print what must still be true after a release
check.py verify SIDE COMMIT BEFORE SOAK  every check, one line each; exit 1 on any failure
check.py write-receipt COMMIT | receipt COMMIT   what passed on the test copy, tied to the exact images
Prints names, counts and times only. Never a value of a setting, a person or a chat.
"""

import hashlib
import http.client
import json
import os
import re
import socket
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

OPT = Path(os.environ.get("MOMO_OPT", "/opt"))
VOLUMES = {"test": OPT / "momobot-test/engine/volumes", "live": Path(os.environ.get("MOMO_VOLUMES", "/var/lib/docker/volumes"))}
ENGINE = f"unix://{OPT}/momobot-test/engine-run/docker.sock"  # the test copy's own container engine
KIT = Path(__file__).resolve().parent
SIDES = {"test": ("momobot-test", "momobot-test"), "live": ("momobot", "momobot-prod")}
SERVICES = {"test": ("gateway", "frontend", "nginx", "redis", "ai"), "live": ("gateway", "frontend", "nginx", "redis")}
COUNTED = ("users", "organizations", "organization_members")
SLOWEST_MS = 400
PUBLIC = "momobot.needmomentum.com"


class Unix(http.client.HTTPConnection):
    def __init__(self, path, timeout):
        super().__init__("127.0.0.1:2036", timeout=timeout)
        self.path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.path)


def root(side):
    return OPT / SIDES[side][0]


def volume(side):
    return VOLUMES[side] / f"{SIDES[side][1]}_gateway-data/_data"


def get(side, path, timeout=15):
    if side == "test":
        conn = Unix(str(root(side) / "sock/web/web.sock"), timeout)
    else:
        conn = http.client.HTTPConnection("127.0.0.1", 2026, timeout=timeout)
    try:
        start = time.monotonic()
        conn.request("GET", path)
        reply = conn.getresponse()
        body = reply.read(3_000_000)
        return reply.status, body, (time.monotonic() - start) * 1000
    except (OSError, http.client.HTTPException):
        return 0, b"", 0.0
    finally:
        conn.close()


def docker(side, *args):
    where = ["-H", ENGINE] if side == "test" else []
    env = {k: v for k, v in os.environ.items() if k != "DOCKER_HOST"}
    return subprocess.run(["docker", *where, *args], capture_output=True, text=True, env=env)


def ready(side):
    status, body, _ = get(side, "/health/ready", 6)
    return status == 200 and b'"ready"' in body


def query(side, sql):
    db = sqlite3.connect(f"file:{volume(side)}/data/deerflow.db?mode=ro", uri=True, timeout=10)
    try:
        return db.execute(sql).fetchall()
    finally:
        db.close()


def busy(side):
    return query(side, "select count(*) from runs where status in ('running','pending') and updated_at > datetime('now','-30 minutes')")[0][0]


def login_ms(side):
    times = sorted(ms for status, _, ms in (get(side, "/login") for _ in range(9)) if status == 200)
    return round(times[len(times) // 2]) if len(times) == 9 else None


def autopilot_on(side):
    """Workspaces that may act without approval. An unreadable policy counts, so it is never missed."""
    on = 0
    for path in (volume(side) / "autonomy_policies").glob("*.json"):
        try:
            policy = json.loads(path.read_text())
            on += policy.get("execution_mode") != "approve_first" or bool(policy.get("full_approval_granted"))
        except (OSError, ValueError, AttributeError):
            on += 1
    return on


def container_env(side):
    return json.loads(docker(side, "inspect", SIDES[side][1] + "-gateway", "--format", "{{json .Config.Env}}").stdout or "[]")


def practice_switches(side):
    """Fingerprint of every practice-mode switch the running app sees."""
    switches = sorted(e for e in container_env(side) if re.match(r"[A-Z_]+_DRY_RUN=", e))
    return hashlib.sha256("\n".join(switches).encode()).hexdigest()[:16]


def snapshot(side):
    return {
        "counts": {t: query(side, f"select count(*) from {t}")[0][0] for t in COUNTED},
        "schema": query(side, "select version_num from alembic_version")[0][0],
        "practice": practice_switches(side),
        "autopilot": autopilot_on(side),
        "login_ms": login_ms(side),
    }


def images(side, commit):
    return {n: docker(side, "image", "inspect", f"momo-{n}:{commit[:8]}-amd64", "--format", "{{.Id}}").stdout.strip() for n in ("gateway", "frontend")}


def containers(side):
    out = {}
    for service in SERVICES[side]:
        text = docker(side, "inspect", f"{SIDES[side][1]}-{service}", "--format", "{{.State.Status}} {{.RestartCount}} {{.State.StartedAt}} {{.Image}}").stdout.split()
        out[service] = tuple(text) if len(text) == 4 else ("missing", "0", "", "")
    return out


PROBE = """
import socket
for host, port in (("1.1.1.1", 443), ("172.30.26.1", 8145), ("172.30.26.10", 2026), ("172.17.0.1", 22), ("172.30.27.1", 22), ("127.0.0.1", 2026), ("api.buffer.com", 443)):
    try:
        socket.create_connection((host, port), 3).close()
        print("open", host)
    except OSError:
        pass
print("probed")
"""


def isolation():
    """The test copy cannot reach production, the server, the internet or a real account."""
    problems = []
    unit = subprocess.run(["systemctl", "show", "momobot-test-engine.service", "-p", "User", "-p", "ControlGroup"], capture_output=True, text=True).stdout
    if "User=momotest" not in unit or "momobot-test.slice/" not in unit:
        problems.append("the engine is not capped or not its own user")
    if subprocess.run(["id", "-nG", "momotest"], capture_output=True, text=True).stdout.split() != ["momotest"]:
        problems.append("the engine's user is in extra groups")
    if "name=rootless" not in docker("test", "info", "--format", "{{.SecurityOptions}}").stdout:
        problems.append("the engine is not running as an ordinary user")
    for service in SERVICES["test"]:
        info = json.loads(docker("test", "inspect", f"momobot-test-{service}").stdout)[0]
        if info["HostConfig"]["PortBindings"] or info["HostConfig"]["Privileged"]:
            problems.append(f"{service} publishes a port or is privileged")
        if set(info["NetworkSettings"]["Networks"]) != {"momobot-test_deer-flow"}:
            problems.append(f"{service} is on another network")
        if any(not m.get("Source", "").startswith(f"{OPT}/momobot-test/") for m in info["Mounts"]):
            problems.append(f"{service} can see a path outside the test copy")
    out = docker("test", "exec", "momobot-test-gateway", "/app/backend/.venv/bin/python", "-c", PROBE).stdout.splitlines()
    problems += [line for line in out if line.startswith("open")]
    if "probed" not in out:
        problems.append("the way-out probe did not run")
    live_env = OPT / "momobot/.env"
    live = {line.split("=", 1)[1].strip().strip("'\"") for line in live_env.read_text().splitlines() if "=" in line} if live_env.exists() else set()
    for entry in container_env("test"):
        name, _, value = entry.partition("=")
        if len(value) >= 12 and value in live:
            problems.append(f"{name} has a production value")
    return problems


def verify(side, commit, before, soak):
    before = json.loads(Path(before).read_text())
    results = []

    def add(name, good, detail=""):
        results.append(bool(good))
        print(f"  {'PASS' if good else 'FAIL'}  {name}{'  ' + str(detail) if detail != '' else ''}", flush=True)

    want, first = images(side, commit), containers(side)
    add("the right build is running", all(want.values()) and all(first[n][3] == want[n] for n in want), commit[:8])
    add("every part is up", all(state[0] == "running" for state in first.values()), " ".join(first))
    for path in ("/health", "/health/ready"):
        add(path, get(side, path)[0] == 200)
    status, body, _ = get(side, "/login")
    add("sign-in page", status == 200 and b"<html" in body.lower())
    script = re.search(rb'/_next/static/[^"\\]+\.js', body)
    add("page scripts load", script and get(side, script.group().decode())[0] == 200)
    closed = ("/api/v1/auth/me", "/api/approvals", "/api/threads/x/state")
    add("private pages refuse a stranger", all(get(side, p)[0] in (401, 403) for p in closed))
    now = snapshot(side)
    add("people and workspaces are all there", all(now["counts"][t] >= before["counts"][t] for t in COUNTED), now["counts"])
    files = docker(side, "exec", SIDES[side][1] + "-gateway", "ls", "/app/backend/packages/harness/deerflow/persistence/migrations/versions").stdout.split()
    newest = max((f for f in files if re.match(r"\d{4}_.*\.py$", f)), default="")
    add("database format matches the build", newest and now["schema"][:4] == newest[:4], now["schema"])
    add("practice-mode switches unchanged", now["practice"] == before["practice"])
    add("no workspace can act without approval", now["autopilot"] == 0, f"{now['autopilot']} on")
    limit = max(SLOWEST_MS, 4 * (before["login_ms"] or 0))
    add("page speed", now["login_ms"] is not None and now["login_ms"] <= limit, f"{before['login_ms']} ms before, {now['login_ms']} ms now")
    if side == "test":
        problems = isolation()
        add("cut off from production and the internet", not problems, "; ".join(problems))
        smoke = docker("test", "exec", "momobot-test-gateway", "/app/backend/.venv/bin/python", "/opt/momobot-test/smoke.py")
        print("\n".join("  " + line for line in smoke.stdout.splitlines()))
        add("signed-in tests as owner and customer", smoke.returncode == 0, (smoke.stderr.strip().splitlines() or [""])[-1][:200] if smoke.returncode else "")
    else:
        try:
            conn = http.client.HTTPSConnection(PUBLIC, timeout=20)
            conn.request("GET", "/health/ready")
            add("public address answers", conn.getresponse().status == 200)
        except (OSError, http.client.HTTPException) as exc:
            add("public address answers", False, type(exc).__name__)
    time.sleep(float(soak))
    add(f"still up after {soak}s, nothing restarted", ready(side) and containers(side) == first)
    print(f"  {sum(results)} of {len(results)} checks passed", flush=True)
    return all(results)


def receipt_path(commit):
    return KIT / "receipts" / f"{commit[:8]}.json"


def main(argv):
    action, rest = argv[1], argv[2:]
    if action == "ready":
        return 0 if ready(rest[0]) else 1
    if action == "idle":
        count = busy(rest[0])
        if count:
            print(f"{count} chat(s) running, waiting")
        return 1 if count else 0
    if action == "snapshot":
        print(json.dumps(snapshot(rest[0])))
        return 0
    if action == "verify":
        return 0 if verify(*rest) else 1
    if action == "write-receipt":
        receipt_path(rest[0]).parent.mkdir(exist_ok=True)
        receipt_path(rest[0]).write_text(json.dumps({"images": images("test", rest[0]), "passed_at": time.time()}))
        return 0
    if action == "receipt":
        try:
            seen = json.loads(receipt_path(rest[0]).read_text())
        except (OSError, ValueError):
            return 1
        fresh = time.time() - seen["passed_at"] < 14 * 86400
        return 0 if fresh and all(seen["images"].values()) and seen["images"] == images("live", rest[0]) else 1
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
