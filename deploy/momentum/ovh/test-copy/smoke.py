"""Signed-in checks as the made-up owner and customer. Runs inside the test gateway, through its own nginx.

It makes its own short sign-ins from the test copy's secret, so no password is needed. One small chat is created as the
customer and then removed. Exit 1 on any failure.
"""

import json
import os
import sqlite3
import sys
import urllib.error
import urllib.request
from datetime import timedelta

if os.environ.get("MOMOBOT_TEST_COPY") != "yes":
    raise SystemExit("REFUSED: this is not the test copy")
sys.path.insert(0, "/app/backend")
os.chdir("/app/backend")
from app.gateway.auth.jwt import create_access_token  # noqa: E402
from app.gateway.auth.session_cookie import ACCESS_TOKEN_COOKIE_NAME  # noqa: E402
from app.gateway.routers.workspaces import WORKSPACE_COOKIE_NAME  # noqa: E402

BASE = "http://nginx:2026"
db = sqlite3.connect("file:.deer-flow/data/deerflow.db?mode=ro", uri=True)
workspace = db.execute("select id from organizations where name='Philly Ecomm Test'").fetchone()
people = dict(db.execute("select system_role, id||' '||coalesce(token_version,0) from users where password_hash is not null").fetchall())
if not workspace or set(people) != {"admin", "client"}:
    print("SKIP  the made-up people are not set up yet")
    raise SystemExit(0 if os.environ.get("SMOKE_ALLOW_EMPTY") else 1)
results = []


def call(role, method, path, body=None, timeout=200):
    uid, version = people[role].split()
    token = create_access_token(uid, expires_delta=timedelta(minutes=10), token_version=int(version))
    cookies = f"{ACCESS_TOKEN_COOKIE_NAME}={token}; csrf_token=smoke; {WORKSPACE_COOKIE_NAME}={workspace[0]}"
    request = urllib.request.Request(BASE + path, method=method, data=None if body is None else json.dumps(body).encode(), headers={"Cookie": cookies, "X-CSRF-Token": "smoke", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as reply:
            raw = reply.read()
            return reply.status, json.loads(raw) if raw[:1] in (b"{", b"[") else None
    except urllib.error.HTTPError as error:
        return error.code, None


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def page(role, path):
    """Status of a screen for a signed-in person. A redirect means the screens do not accept the sign-in."""
    uid, version = people[role].split()
    token = create_access_token(uid, expires_delta=timedelta(minutes=10), token_version=int(version))
    request = urllib.request.Request(BASE + path, headers={"Cookie": f"{ACCESS_TOKEN_COOKIE_NAME}={token}; {WORKSPACE_COOKIE_NAME}={workspace[0]}"})
    try:
        return urllib.request.build_opener(NoRedirect).open(request, timeout=60).status
    except urllib.error.HTTPError as error:
        return error.code


def check(name, good, detail=""):
    results.append(bool(good))
    print(f"{'PASS' if good else 'FAIL'}  {name}{'  ' + str(detail) if detail != '' else ''}")


for role in ("admin", "client"):
    label = "owner" if role == "admin" else "customer"
    status, me = call(role, "GET", "/api/v1/auth/me")
    check(f"{label} is signed in", status == 200 and me["system_role"] == role, status)
    status, seen = call(role, "GET", "/api/workspaces")
    names = [w["name"] for w in (seen or {}).get("workspaces", [])]
    check(f"{label}'s chat page opens", page(role, "/workspace/chats/new") == 200)
    check(f"{label} sees the test workspace", "Philly Ecomm Test" in names and (role == "admin" or len(names) == 1), names)

check("owner can open Approvals", call("admin", "GET", "/api/approvals")[0] == 200)
check("customer cannot open Approvals", call("client", "GET", "/api/approvals")[0] == 403)
check("customer cannot list clients", call("client", "GET", "/api/clients")[0] == 403)
status, _ = call("client", "PUT", "/api/autonomy/policy", {"execution_mode": "full_approval_autopilot", "full_approval_granted": True})
check("customer cannot turn off approvals", status == 403, status)

status, thread = call("client", "POST", "/api/threads", {})
answer = ""
if status == 200:
    body = {"assistant_id": "lead_agent", "input": {"messages": [{"role": "user", "content": "Release check. Reply with one short sentence."}]}}
    status, state = call("client", "POST", f"/api/threads/{thread['thread_id']}/runs/wait", body)
    messages = (state or {}).get("messages") or (state or {}).get("values", {}).get("messages") or []
    said = [m.get("content") for m in messages if m.get("type") == "ai"]
    answer = said[-1] if said and isinstance(said[-1], str) else " ".join(p.get("text", "") for p in said[-1] if isinstance(p, dict)) if said else ""
    call("client", "DELETE", f"/api/threads/{thread['thread_id']}")
check("customer chat gets an answer", answer.strip(), f"{status}, {'practice' if 'PRACTICE REPLY' in answer else 'real'} answer, {len(answer)} characters")
raise SystemExit(0 if all(results) else 1)
