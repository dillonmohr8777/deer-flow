#!/usr/bin/env python3
"""Release MomoBot to the OVH server. Runs on the operator's computer; nothing is built here or on the server.

  momo_release.py test COMMIT              build it, send it, run it on the test copy with every check
  momo_release.py live COMMIT --yes-live   release a merged commit that passed on the test copy
  momo_release.py live COMMIT --plan       place it beside the running app, make every check, stop there
  momo_release.py back test|live           return to the build that ran before
  momo_release.py state                    what runs where
  momo_release.py door [--ai PORT]         open the test copy at http://127.0.0.1:2036 until you press Ctrl-C
  momo_release.py setup COMMIT             create the test copy the first time
  momo_release.py people                   create or refresh the two made-up sign-ins

Settings: MOMO_SERVER (ssh name, default momocloud), MOMO_BUILDER_HOST (default dell-worker).
Sign-ins live in this Mac's Keychain as momobot.test.owner and momobot.test.customer. They are never printed.
"""

import argparse
import gzip
import io
import json
import os
import re
import secrets
import signal
import subprocess
import sys
import tarfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
SERVER = os.environ.get("MOMO_SERVER", "momocloud")
BUILDER = os.environ.get("MOMO_BUILDER_HOST", "dell-worker")
BASE = "/opt/momobot-release"
SSH = ["ssh", "-T", "-o", "BatchMode=yes"]
PEOPLE = {"owner": ("momobot.test.owner", "owner@philly-ecomm-test.example.com"), "customer": ("momobot.test.customer", "customer@philly-ecomm-test.example.com")}
AI_KEY = ("momobot.test.ai-key", "test-copy")


def run(cmd, **kw):
    return subprocess.run(cmd, text=True, capture_output=True, **kw)


def need(result, what):
    if result.returncode:
        raise SystemExit(f"STOP: {what}\n{(result.stdout + result.stderr).strip()[-1500:]}")
    return result.stdout.strip()


def git(*args):
    return run(["git", "-C", str(REPO), *args])


def full(commit):
    if not re.fullmatch(r"[0-9a-f]{8,40}", commit):
        raise SystemExit("Give the commit, 8 or more characters")
    return need(git("rev-parse", "--verify", commit + "^{commit}"), "that commit is not in this checkout, fetch it first")


def server(script, data=None):
    return run([*SSH, SERVER, "sudo -n bash -c " + quote(script)], input=data)


def quote(text):
    return "'" + text.replace("'", "'\\''") + "'"


def keychain(service, account, make=False):
    found = run(["security", "find-generic-password", "-s", service, "-a", account, "-w"])
    if found.returncode == 0:
        return found.stdout.strip()
    if not make:
        raise SystemExit(f"{service} is not in the Keychain")
    value = secrets.token_urlsafe(30)
    # Through stdin, so the value never shows in a process list.
    need(run(["security", "-i"], input=f'add-generic-password -U -s "{service}" -a "{account}" -w "{value}"\n'), "the Keychain refused the new entry")
    if run(["security", "find-generic-password", "-s", service, "-a", account, "-w"]).stdout.strip() != value:
        raise SystemExit("the Keychain did not keep the new entry")
    return value


def build(sha):
    """Build on the build machine from `git archive`, so only committed files can ship."""
    print(f"building {sha[:8]} on {BUILDER}", flush=True)
    script = (HERE / "server/build.sh").read_text()
    need(run([*SSH, BUILDER, "umask 077; mkdir -p ~/momo-release && cat > ~/momo-release/build.sh"], input=script), "the build machine did not answer")
    archive = subprocess.Popen(["git", "-C", str(REPO), "archive", sha], stdout=subprocess.PIPE)
    result = subprocess.run([*SSH, BUILDER, f"bash ~/momo-release/build.sh {sha}"], stdin=archive.stdout, capture_output=True, text=True)
    archive.stdout.close()
    archive.wait()
    return json.loads(need(result, "the build failed").splitlines()[-1])


def send_kit():
    """The server side of this tool, in its own folder. No production file is touched."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as tar:
        for path in sorted([*(HERE / "server").iterdir(), *(HERE / "test-copy").iterdir()]):
            if path.is_file():
                info = tar.gettarinfo(path, path.name)
                info.uid = info.gid = 0
                info.uname = info.gname = "root"
                with path.open("rb") as handle:
                    tar.addfile(info, handle)
    result = subprocess.run([*SSH, SERVER, f"sudo -n bash -c 'umask 077; mkdir -p {BASE}/kit {BASE}/builds {BASE}/logs && tar -xf - -C {BASE}/kit'"], input=buffer.getvalue(), capture_output=True)
    if result.returncode:
        raise SystemExit("STOP: could not place the tool on the server: " + result.stderr.decode()[-500:])


def send(sha, built=None):
    """Put the source tree and, for a new build, its two image files on the server. Loading them is part of the switch."""
    short = sha[:8]
    send_kit()
    folder = f"{BASE}/builds/{short}"
    # The source tree carries the compose and nginx files. It is stamped with its commit.
    buffer = io.BytesIO(subprocess.run(["git", "-C", str(REPO), "archive", sha], capture_output=True, check=True).stdout)
    with tarfile.open(fileobj=buffer, mode="a") as tar:
        info = tarfile.TarInfo(".momo-commit")
        info.size, info.mode, info.mtime = len(sha) + 1, 0o644, int(time.time())
        tar.addfile(info, io.BytesIO((sha + "\n").encode()))
    subprocess.run([*SSH, SERVER, f"sudo -n bash -c 'umask 077; mkdir -p {folder} && gzip -dc > {folder}/source.tar'"], input=gzip.compress(buffer.getvalue(), 6), check=True)
    if built is None:
        return
    print("sending the images", flush=True)
    copies = {}
    for name in ("gateway", "frontend"):
        file = f"{name}.tar.zst"
        size = need(run([*SSH, BUILDER, f"stat -c %s ~/momo-release/{sha}/{file}"]), "the build is not on the build machine")
        if server(f"stat -c %s {folder}/{file}").stdout.strip() == size:
            continue
        source = subprocess.Popen([*SSH, BUILDER, f"cat ~/momo-release/{sha}/{file}"], stdout=subprocess.PIPE)
        copies[name] = subprocess.Popen([*SSH, SERVER, f"sudo -n bash -c 'umask 077; cat > {folder}/{file}.part && [[ $(stat -c %s {folder}/{file}.part) == {size} ]] && mv {folder}/{file}.part {folder}/{file}'"], stdin=source.stdout)
        source.stdout.close()
    for name, copy in copies.items():
        if copy.wait():
            raise SystemExit(f"STOP: the {name} image did not arrive whole")
    need(server(f"cat > {folder}/images.json", json.dumps(built) + "\n"), "could not record the build")
    print(f"{short} is on the server", flush=True)


def on_server(side, action, short="", env=()):
    """Run the switch as its own service, so a dropped connection cannot stop it halfway."""
    unit = f"momo-release-{side}-{time.strftime('%Y%m%d-%H%M%S', time.gmtime())}"
    log = f"{BASE}/logs/{unit}.log"
    settings = " ".join(f"--setenv={e}" for e in env)
    start = f"umask 077; touch {log}; systemd-run --quiet --unit={unit} {settings} bash -c '{BASE}/kit/release.sh {side} {action} {short} >{log} 2>&1; echo $? >{log}.exit'"
    need(server(start), "the server did not start the release")
    follow = f"tail -n +1 -f {log} & t=$!; until [[ -s {log}.exit ]]; do sleep 1; done; sleep 1; kill $t; exit $(cat {log}.exit)"
    while True:
        code = subprocess.run([*SSH, SERVER, "sudo -n bash -c " + quote(follow)], stderr=subprocess.DEVNULL).returncode
        if code != 255:  # 255 is ssh itself: look again, the release is still going
            return code
        print("connection dropped, the release continues on the server. Reconnecting", flush=True)
        time.sleep(5)


def live(commit, plan, yes):
    sha = full(commit)
    need(git("fetch", "-q", "origin", "main"), "could not read main")
    if git("merge-base", "--is-ancestor", sha, "origin/main").returncode:
        raise SystemExit(f"REFUSED: {sha[:8]} is not on main. Main only takes reviewed changes, so merge it first")
    if not plan and not yes:
        raise SystemExit("REFUSED: add --yes-live once the owner has said go for this exact commit")
    send_kit()
    env = [f"MOMO_LIVE_OK={sha[:8]}"] + (["MOMO_PLAN_ONLY=1"] if plan else [])
    return on_server("live", "switch", sha[:8], env)


def people():
    logins = {who: {"email": email, "password": keychain(service, email, make=True)} for who, (service, email) in PEOPLE.items()}
    out = need(server("docker -H unix:///opt/momobot-test/engine-run/docker.sock exec -i momobot-test-gateway /app/backend/.venv/bin/python /opt/momobot-test/seed.py", json.dumps(logins)), "the test copy refused the sign-ins")
    print(out.splitlines()[-1])
    print("Keychain entries: " + ", ".join(service for service, _ in PEOPLE.values()))


def install(short):
    """Put this checkout's test-copy files in place. Safe while it runs; they take effect at its next start."""
    return need(server(f"{BASE}/kit/install.sh {short}", keychain(*AI_KEY, make=True) + "\n"), "the test copy did not install").splitlines()[-1]


def setup(commit):
    """First install, from the images the live app already runs, so the test copy starts as a twin of live."""
    sha = full(commit)
    short = sha[:8]
    send(sha)
    unpack = f"cd /opt && install -d -m 711 momobot-test && cd momobot-test && if [[ ! -e .release && ! -d src.{short} ]]; then mkdir -m 755 src.{short} && tar --no-same-owner -xf {BASE}/builds/{short}/source.tar -C src.{short}; fi"
    need(server(unpack), "could not place the source")
    print(install(short), flush=True)
    print(need(server(f"{BASE}/kit/copy-images.sh {short}"), "the images did not copy"), flush=True)
    wait = f"systemctl start momobot-test.service && for i in $(seq 1 80); do python3 -I {BASE}/kit/check.py ready test && echo ready && exit 0; sleep 3; done; exit 1"
    print(need(server(wait), "the test copy did not start"))


def door(ai_port):
    """One ssh connection. The way in is a unix socket, so nothing on the server listens on a port."""
    sockets = "/opt/momobot-test/sock"
    cmd = ["ssh", "-N", "-o", "ExitOnForwardFailure=yes", "-o", "ControlPath=none", "-L", f"127.0.0.1:2036:{sockets}/web/web.sock"]
    if ai_port:
        need(server(f"if [[ -S {sockets}/ai/ai.sock ]]; then unlink {sockets}/ai/ai.sock; fi"), "could not clear the old AI door")
        cmd += ["-R", f"{sockets}/ai/ai.sock:127.0.0.1:{ai_port}"]
    # An agent runs this in the background, where Ctrl-C is ignored. A plain kill must close the connection too.
    for stop in (signal.SIGTERM, signal.SIGINT):
        signal.signal(stop, signal.default_int_handler)
    connection = subprocess.Popen([*cmd, SERVER])
    try:
        if ai_port:
            # ssh makes the socket private to its own login. The test copy runs as another ordinary user, so let it in.
            need(server(f"for i in $(seq 1 40); do [[ -S {sockets}/ai/ai.sock ]] && chmod 666 {sockets}/ai/ai.sock && exit 0; sleep 0.25; done; exit 1"), "the AI door did not open")
        print("Test copy: http://127.0.0.1:2036  AI: " + ("connected" if ai_port else "practice replies only") + ". Ctrl-C closes the door.", flush=True)
        return connection.wait()
    except KeyboardInterrupt:
        return 0
    finally:
        connection.terminate()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="action", required=True)
    for name in ("test", "setup", "live"):
        sub.add_parser(name).add_argument("commit")
    sub.choices["live"].add_argument("--yes-live", action="store_true")
    sub.choices["live"].add_argument("--plan", action="store_true")
    sub.add_parser("back").add_argument("side", choices=("test", "live"))
    sub.choices["back"].add_argument("--yes-live", action="store_true")
    sub.add_parser("state")
    sub.add_parser("people")
    sub.add_parser("door").add_argument("--ai", type=int, default=0)
    args = parser.parse_args(argv)
    if args.action == "test":
        sha = full(args.commit)
        send(sha, build(sha))
        install(sha[:8])
        return on_server("test", "switch", sha[:8])
    if args.action == "live":
        return live(args.commit, args.plan, args.yes_live)
    if args.action == "back":
        if args.side == "test":
            return on_server("test", "back")
        if not args.yes_live:
            raise SystemExit("REFUSED: add --yes-live. This restarts the live app")
        before = need(server("cat /opt/momobot/.unfinished 2>/dev/null || cat /opt/momobot/.before-release"), "there is no earlier live build to return to")
        return on_server("live", "back", "", [f"MOMO_LIVE_OK={before[:8]}"])
    if args.action == "state":
        print(need(server(f"for s in live test; do [[ -e {BASE}/kit/release.sh ]] && {BASE}/kit/release.sh $s state; done; true"), "the server did not answer"))
        return 0
    if args.action == "door":
        return door(args.ai)
    return {"setup": lambda: setup(args.commit), "people": people}[args.action]()


if __name__ == "__main__":
    sys.exit(main())
