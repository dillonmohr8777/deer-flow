#!/usr/bin/env python3
"""Operator script: mint one shared MomoBot workspace and pre-seed it.

Why this exists: ``POST /api/workspaces`` only accepts a global admin's
browser session, so a workspace for a new trial could not be created from a
terminal, and ``POST /api/v1/auth/invitations`` tokens expire after 48 hours.
When the owner already has an account (Google or password), an invitation is
not needed at all: this script adds them as an active owner directly, the
same membership row ``/accept`` would write, so there is no link to expire.

What it writes, mirroring ``create_workspace`` in
``app/gateway/routers/workspaces.py`` row for row:

* a storage principal ``users`` row (no password, no OAuth, never a session)
* the ``organizations`` row (``storage_user_id`` set = shared workspace)
* ``organization_members``: ``--operator-email`` (global admin) as owner,
  exactly like the API, plus ``--owner-email`` as owner
* optional ``organization_branding`` brand name
* optional seed: workspace ``USER.md``, one project with instructions,
  shelf documents (through the same ``stage_document_bytes`` /
  ``add_staged_document`` helpers the upload route uses), and custom agents
  (``config.yaml`` + ``SOUL.md`` under the workspace storage principal)
* ``audit_events`` rows for every step

Safety:

* refuses unless the database is already bootstrapped at alembic head
  (never creates or migrates schema)
* SQLite: takes an online backup next to the database before any write
* idempotent: an existing active workspace with the same name that already
  has the owner as a member is reused, and only missing seed pieces are added
* ``--dry-run`` reads and reports without writing anything
* never prints tokens or secrets; the JSON receipt carries ids only

Usage (inside the gateway container, from /app/backend)::

    .venv/bin/python scripts/mint_workspace.py \
        --name "Philly Ecomm" --owner-email owner@example.com \
        --operator-email admin@example.com --tier trial \
        --seed-dir /tmp/seed --project-name "Growth plan" [--dry-run]

Seed dir layout (all optional)::

    USER.md                      workspace profile injected into agents
    project-instructions.md      instructions for the seeded project
    docs/*.md|*.txt|*.pdf        shelf documents for that project
    agents/<name>/config.yaml    custom agent config
    agents/<name>/SOUL.md        custom agent persona
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import re
import sqlite3
import sys
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

logger = logging.getLogger("mint_workspace")

_AGENT_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")


def _backup_sqlite(sqlite_path: str) -> str:
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    dest = f"{sqlite_path}.bak-{stamp}-mint-workspace"
    src = sqlite3.connect(sqlite_path, timeout=30)
    try:
        dst = sqlite3.connect(dest)
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()
    return dest


async def _active_user_by_email(session, email: str):
    from sqlalchemy import func, select

    from deerflow.persistence.user.model import UserRow

    row = await session.scalar(select(UserRow).where(func.lower(UserRow.email) == email.lower()).order_by(UserRow.created_at, UserRow.id).limit(1))
    if row is None or getattr(row, "disabled_at", None) is not None:
        return None
    return row


async def _existing_workspace(session, name: str, owner_id: str):
    from sqlalchemy import select

    from deerflow.persistence.organizations.model import OrganizationMemberRow, OrganizationRow

    stmt = (
        select(OrganizationRow, OrganizationMemberRow.status)
        .join(OrganizationMemberRow, OrganizationMemberRow.organization_id == OrganizationRow.id)
        .where(
            OrganizationRow.name == name,
            OrganizationRow.status == "active",
            OrganizationRow.storage_user_id.is_not(None),
            OrganizationMemberRow.user_id == owner_id,
        )
        .limit(1)
    )
    row = (await session.execute(stmt)).first()
    if row is None:
        return None, None
    return row[0], row[1]


async def run(args) -> dict:
    from sqlalchemy import select

    from deerflow.config.app_config import get_app_config
    from deerflow.config.paths import get_paths
    from deerflow.persistence.organizations.identity import private_organization_id, private_organization_slug
    from deerflow.persistence.organizations.model import OrganizationMemberRow, OrganizationRow
    from deerflow.persistence.user.model import UserRow

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from backfill_entitlements import _connect_without_migrating  # same bootstrap guard

    config = get_app_config()
    session_factory, engine = await _connect_without_migrating(config)
    if session_factory is None:
        raise SystemExit(2)

    receipt: dict = {"dry_run": args.dry_run, "name": args.name, "tier": args.tier, "steps": []}
    seed_dir = Path(args.seed_dir) if args.seed_dir else None
    try:
        async with session_factory() as session:
            owner = await _active_user_by_email(session, args.owner_email)
            operator = await _active_user_by_email(session, args.operator_email)
            if owner is None:
                raise SystemExit(f"No active account for owner email; ask them to sign in once first (or use invitations). email={args.owner_email}")
            if operator is None or operator.system_role != "admin":
                raise SystemExit("Operator must be an active global admin account")
            existing, existing_member_status = await _existing_workspace(session, args.name, str(owner.id))
            if existing is not None and existing_member_status != "active" and not args.restore_revoked:
                raise SystemExit(
                    "Existing workspace matches name but owner membership is inactive; "
                    "pass --restore-revoked to explicitly restore access."
                )

        receipt["owner_user_id"] = str(owner.id)
        receipt["operator_user_id"] = str(operator.id)

        if existing is not None:
            organization_id, storage_user_id = existing.id, existing.storage_user_id
            receipt["steps"].append("workspace: reused existing")
        else:
            storage_user_id = str(uuid4())
            organization_id = private_organization_id(storage_user_id)
            receipt["steps"].append("workspace: create")
        receipt["organization_id"] = organization_id
        receipt["storage_user_id"] = storage_user_id

        if args.dry_run:
            receipt["steps"].append("dry-run: no writes")
            return receipt

        if getattr(config.database, "backend", None) == "sqlite":
            receipt["backup"] = _backup_sqlite(config.database.sqlite_path)

        now = datetime.now(UTC)
        if existing is None:
            async with session_factory() as session:
                async with session.begin():
                    session.add(
                        UserRow(
                            id=storage_user_id,
                            email=f"workspace-{storage_user_id}@deerflow.invalid",
                            password_hash=None,
                            system_role="user",
                            created_at=now,
                            oauth_provider=None,
                            oauth_id=None,
                            needs_setup=False,
                            token_version=0,
                        )
                    )
                    session.add(OrganizationRow(id=organization_id, slug=private_organization_slug(storage_user_id), name=args.name, status="active", storage_user_id=storage_user_id, created_at=now, updated_at=now))

        # Memberships: operator owner (as the API does), owner owner.
        async with session_factory() as session:
            async with session.begin():
                for user_id in dict.fromkeys([str(operator.id), str(owner.id)]):
                    member = await session.scalar(
                        select(OrganizationMemberRow).where(OrganizationMemberRow.organization_id == organization_id, OrganizationMemberRow.user_id == user_id)
                    )
                    if member is None:
                        session.add(OrganizationMemberRow(organization_id=organization_id, user_id=user_id, role="owner", status="active", created_at=now, updated_at=now))
                        receipt["steps"].append(f"member added: {user_id} owner")
                    elif member.status != "active":
                        if not args.restore_revoked:
                            raise SystemExit(
                                f"Refusing to reactivate inactive membership for user {user_id}; "
                                "pass --restore-revoked to explicitly restore access."
                            )
                        member.status, member.role, member.updated_at = "active", "owner", now
                        receipt["steps"].append(f"member restored: {user_id} owner")
                    elif member.role != "owner":
                        member.role, member.updated_at = "owner", now
                        receipt["steps"].append(f"member updated: {user_id} owner")

        if args.brand_name:
            from deerflow.persistence.organizations.branding import DEFAULT_TREATMENT, OrganizationBrandingRow

            async with session_factory() as session:
                async with session.begin():
                    row = await session.get(OrganizationBrandingRow, organization_id)
                    if row is None:
                        session.add(
                            OrganizationBrandingRow(
                                organization_id=organization_id, brand_name=args.brand_name, logo_data_uri=None, treatment=DEFAULT_TREATMENT, version=1, updated_by=str(operator.id), created_at=now, updated_at=now
                            )
                        )
                        receipt["steps"].append("branding: set")

        paths = get_paths()
        if seed_dir is not None:
            user_md = seed_dir / "USER.md"
            if user_md.is_file():
                target = paths.user_md_file_for(storage_user_id)
                target.parent.mkdir(parents=True, exist_ok=True)
                if not target.exists() or args.overwrite_seed:
                    target.write_text(user_md.read_text(encoding="utf-8"), encoding="utf-8")
                    receipt["steps"].append("USER.md: written")

            agents_root = seed_dir / "agents"
            if agents_root.is_dir():
                for agent_src in sorted(p for p in agents_root.iterdir() if p.is_dir()):
                    if not _AGENT_NAME_RE.match(agent_src.name):
                        raise SystemExit(f"bad agent name: {agent_src.name}")
                    dest = paths.user_agent_dir(storage_user_id, agent_src.name)
                    dest.mkdir(parents=True, exist_ok=True)
                    for fname in ("config.yaml", "SOUL.md"):
                        src_file = agent_src / fname
                        if src_file.is_file() and (not (dest / fname).exists() or args.overwrite_seed):
                            (dest / fname).write_text(src_file.read_text(encoding="utf-8"), encoding="utf-8")
                            (dest / fname).chmod(0o600)
                    receipt["steps"].append(f"agent: {agent_src.name}")

            instructions_file = seed_dir / "project-instructions.md"
            if args.project_name:
                from deerflow.persistence.projects.model import ProjectRow
                from deerflow.persistence.projects.sql import ProjectDocumentRepository, ProjectRepository
                from deerflow.projects.documents import add_staged_document, stage_document_bytes

                async with session_factory() as session:
                    project = await session.scalar(select(ProjectRow).where(ProjectRow.organization_id == organization_id, ProjectRow.name == args.project_name, ProjectRow.status == "active").limit(1))
                if project is None:
                    instructions_text = instructions_file.read_text(encoding="utf-8") if instructions_file.is_file() else ""
                    created = await ProjectRepository(session_factory).create(name=args.project_name, instructions=instructions_text, user_id=storage_user_id)
                    project_id = created["id"]
                    if created.get("organization_id") != organization_id:
                        raise SystemExit("project landed in the wrong organization; stopping")
                    receipt["steps"].append("project: created")
                else:
                    project_id = project.id
                    receipt["steps"].append("project: reused")
                receipt["project_id"] = project_id

                docs_dir = seed_dir / "docs"
                doc_repo = ProjectDocumentRepository(session_factory)
                if docs_dir.is_dir():
                    for doc in sorted(p for p in docs_dir.iterdir() if p.is_file()):
                        staged = await stage_document_bytes(paths, user_id=storage_user_id, project_id=project_id, chunks=[doc.read_bytes()], max_bytes=10 * 1024 * 1024)
                        result = await add_staged_document(doc_repo, paths, user_id=storage_user_id, project_id=project_id, name=doc.name, staged=staged, source_kind="upload")
                        if result is None:
                            raise SystemExit(f"document {doc.name}: project missing")
                        receipt["steps"].append(f"document: {doc.name} {'added' if result[1] else 'already there'}")

        from deerflow.persistence.audit_events.sql import AuditEventRepository

        await AuditEventRepository(session_factory).record(
            action="workspace.minted",
            outcome="success",
            actor_user_id=str(operator.id),
            organization_id=organization_id,
            target_type="organization",
            target_id=organization_id,
            details={"name": args.name, "owner_user_id": str(owner.id), "tier": args.tier, "source": "scripts/mint_workspace.py", "steps": receipt["steps"]},
        )
        receipt["minted_at"] = now.isoformat()
        return receipt
    finally:
        if engine is not None:
            await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--name", required=True)
    parser.add_argument("--owner-email", required=True)
    parser.add_argument("--operator-email", required=True, help="active global admin; becomes owner as the API does")
    parser.add_argument("--tier", default="trial", help="recorded in the audit event and receipt")
    parser.add_argument("--brand-name")
    parser.add_argument("--seed-dir")
    parser.add_argument("--project-name")
    parser.add_argument("--overwrite-seed", action="store_true")
    parser.add_argument("--restore-revoked", action="store_true", help="explicitly allow reactivating an inactive membership")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    print(json.dumps(asyncio.run(run(args)), indent=1, default=str))


if __name__ == "__main__":
    main()
