"""Create the made-up workspace and its two sign-ins. Runs inside the test gateway only.

Reads {"owner": {"email","password"}, "customer": {...}} on stdin. Safe to run twice: passwords are reset, rows reused.
Prints ids and roles, never a password.
"""

import asyncio
import json
import os
import sys
from datetime import UTC, datetime

WORKSPACE, AGENCY, CLIENT = "Philly Ecomm Test", "Test Agency", "philly-ecomm-test"


async def main():
    if os.environ.get("MOMOBOT_TEST_COPY") != "yes":
        raise SystemExit("REFUSED: this is not the test copy")
    people = json.load(sys.stdin)
    os.chdir("/app/backend")
    sys.path[:0] = ["/app/backend", "/app/backend/scripts"]
    from backfill_entitlements import _connect_without_migrating
    from sqlalchemy import func, select

    from app.gateway.auth.password import hash_password_async
    from deerflow.config.app_config import get_app_config
    from deerflow.persistence.clients.model import ClientAssignmentRow, ClientRow
    from deerflow.persistence.organizations.identity import private_organization_id, private_organization_slug
    from deerflow.persistence.organizations.model import OrganizationMemberRow, OrganizationRow
    from deerflow.persistence.user.model import UserRow

    factory, engine = await _connect_without_migrating(get_app_config())
    if factory is None:
        raise SystemExit("REFUSED: the test database is not ready")
    now = datetime.now(UTC)

    def user(uid, email, role, password_hash=None):
        return UserRow(id=uid, email=email, password_hash=password_hash, system_role=role, created_at=now, needs_setup=False, token_version=0)

    async with factory() as db, db.begin():
        ids = {}
        for who, role in (("owner", "admin"), ("customer", "client")):
            email, secret = people[who]["email"].lower(), await hash_password_async(people[who]["password"])
            row = await db.scalar(select(UserRow).where(func.lower(UserRow.email) == email))
            if row is None:
                from uuid import uuid4

                row = user(str(uuid4()), email, role, secret)
                db.add(row)
            row.password_hash, row.system_role, row.needs_setup = secret, role, False
            # Every account also owns a private workspace, as the app itself does when it creates one.
            private = private_organization_id(row.id)
            if await db.get(OrganizationRow, private) is None:
                await db.flush()
                db.add(OrganizationRow(id=private, slug=private_organization_slug(row.id), name="Private organization", status="active", created_at=now, updated_at=now))
                await db.flush()
                db.add(OrganizationMemberRow(organization_id=private, user_id=row.id, role="owner", status="active", created_at=now, updated_at=now))
            ids[who] = str(row.id)
        await db.flush()

        orgs = {}
        for name in (AGENCY, WORKSPACE):
            org = await db.scalar(select(OrganizationRow).where(OrganizationRow.name == name))
            if org is None:
                from uuid import uuid4

                storage = str(uuid4())
                db.add(user(storage, f"workspace-{storage}@deerflow.invalid", "user"))
                org = OrganizationRow(id=private_organization_id(storage), slug=private_organization_slug(storage), name=name, status="active", storage_user_id=storage, created_at=now, updated_at=now)
                db.add(org)
                await db.flush()
            orgs[name] = org

        client = await db.scalar(select(ClientRow).where(ClientRow.registry_id == CLIENT))
        if client is None:
            client = ClientRow(id=CLIENT, organization_id=orgs[AGENCY].id, display_name="Philly Ecomm Test (made up)", registry_id=CLIENT, status="active", created_at=now, updated_at=now)
            db.add(client)
            await db.flush()
        orgs[WORKSPACE].customer_client_id = client.id

        for org, who, role in ((AGENCY, "owner", "owner"), (WORKSPACE, "owner", "owner"), (WORKSPACE, "customer", "client")):
            key = {"organization_id": orgs[org].id, "user_id": ids[who]}
            if await db.get(OrganizationMemberRow, key) is None:
                db.add(OrganizationMemberRow(**key, role=role, status="active", created_at=now, updated_at=now))
        if await db.get(ClientAssignmentRow, {"client_id": client.id, "user_id": ids["customer"]}) is None:
            db.add(ClientAssignmentRow(client_id=client.id, user_id=ids["customer"], organization_id=orgs[WORKSPACE].id, role="client_contact", created_at=now, updated_at=now))
    async with factory() as db:
        people_rows = await db.scalar(select(func.count()).select_from(UserRow).where(UserRow.password_hash.is_not(None)))
    await engine.dispose()
    print(json.dumps({"workspace": WORKSPACE, "workspace_id": orgs[WORKSPACE].id, "sign_ins": people_rows, "roles": {"owner": "admin, workspace owner", "customer": "client"}}))


asyncio.run(main())
