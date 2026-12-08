"""AI Academy: staff-only curriculum and each person's own progress."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from org_isolation_fixtures import ORG_S, STORAGE_S, USER_A, USER_B, USER_C, auth_headers, org_world  # noqa: F401

from app.gateway.academy_content import ACADEMY_VIDEO_STEMS, TRACKS, lesson_ids
from app.gateway.auth_middleware import AuthMiddleware
from app.gateway.deps import get_config
from app.gateway.routers import academy
from deerflow.persistence.academy import AcademyProgressRepository
from deerflow.persistence.clients.model import ClientAssignmentRow
from deerflow.persistence.organizations.identity import private_organization_slug
from deerflow.persistence.organizations.model import OrganizationMemberRow
from deerflow.persistence.user.model import UserRow

USER_CLIENT = "user-client"
MOMENTUM_SLUG = private_organization_slug(STORAGE_S)


def _build_app(session_factory, *, enabled: bool = True) -> FastAPI:
    app = FastAPI()
    app.add_middleware(AuthMiddleware)
    app.state.academy_progress_repo = AcademyProgressRepository(session_factory)
    app.include_router(academy.router)
    app.dependency_overrides[get_config] = lambda: SimpleNamespace(momentum_internal=SimpleNamespace(enabled=enabled, organization_slugs=[MOMENTUM_SLUG]))
    return app


def _client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


def _lesson_flags(payload: dict) -> dict[str, bool]:
    return {lesson["id"]: lesson["completed"] for track in payload["tracks"] for lesson in track["lessons"]}


@pytest.mark.asyncio
async def test_staff_read_curriculum_and_track_their_own_progress(org_world):  # noqa: F811
    app = _build_app(org_world)
    owner, admin = auth_headers(USER_A, ORG_S), auth_headers(USER_C, ORG_S)
    first = TRACKS[0]["lessons"][0]["id"]

    async with _client(app) as client:
        fresh = await client.get("/api/academy", headers=owner)
        assert fresh.status_code == 200, fresh.text
        body = fresh.json()
        assert body["lesson_count"] == len(lesson_ids())
        assert body["completed_count"] == 0
        assert not any(_lesson_flags(body).values())

        assert (await client.put(f"/api/academy/lessons/{first}/progress", json={"completed": True}, headers=owner)).status_code == 204
        # Marking twice is harmless.
        assert (await client.put(f"/api/academy/lessons/{first}/progress", json={"completed": True}, headers=owner)).status_code == 204
        mine = (await client.get("/api/academy", headers=owner)).json()
        assert mine["completed_count"] == 1
        assert _lesson_flags(mine)[first] is True

        # Progress is per person: the admin in the same workspace starts clean.
        theirs = (await client.get("/api/academy", headers=admin)).json()
        assert theirs["completed_count"] == 0

        assert (await client.put(f"/api/academy/lessons/{first}/progress", json={"completed": False}, headers=owner)).status_code == 204
        assert (await client.get("/api/academy", headers=owner)).json()["completed_count"] == 0

        assert (await client.put("/api/academy/lessons/not-a-lesson/progress", json={"completed": True}, headers=owner)).status_code == 404


@pytest.mark.asyncio
async def test_clients_and_unconfigured_instances_get_404(org_world):  # noqa: F811
    now = datetime.now(UTC)
    async with org_world() as session, session.begin():
        session.add(UserRow(id=USER_CLIENT, email="client@example.com", password_hash=None, system_role="user", needs_setup=False, token_version=0, created_at=now))
        session.add(OrganizationMemberRow(organization_id=ORG_S, user_id=USER_CLIENT, role="client", status="active", created_at=now, updated_at=now))
    first = TRACKS[0]["lessons"][0]["id"]

    async with _client(_build_app(org_world)) as client:
        headers = auth_headers(USER_CLIENT, ORG_S)
        assert (await client.get("/api/academy", headers=headers)).status_code == 404
        assert (await client.put(f"/api/academy/lessons/{first}/progress", json={"completed": True}, headers=headers)).status_code == 404
        assert (await client.get("/api/academy/media/00-platform-tour.mp4", headers=headers)).status_code == 404

    # The owner of a different (client) workspace on the same instance.
    async with _client(_build_app(org_world)) as client:
        headers = auth_headers(USER_B)
        assert (await client.get("/api/academy", headers=headers)).status_code == 404

    async with _client(_build_app(org_world, enabled=False)) as client:
        headers = auth_headers(USER_A, ORG_S)
        assert (await client.get("/api/academy", headers=headers)).status_code == 404
        assert (await client.put(f"/api/academy/lessons/{first}/progress", json={"completed": True}, headers=headers)).status_code == 404


def test_curriculum_is_well_formed():
    ids = [lesson["id"] for track in TRACKS for lesson in track["lessons"]]
    assert len(ids) == len(set(ids)), "lesson ids must be unique; progress rows key on them"
    assert all(len(lesson_id) <= 64 for lesson_id in ids), "academy_progress.lesson_id is String(64)"

    # Existing reference IDs remain valid so old completion rows are preserved.
    momobot = next(track for track in TRACKS if track["id"] == "momobot")
    assert len(momobot["lessons"]) == 6
    assert momobot["lessons"][0]["id"] == "momobot-01-meet-momo"
    assert all(lesson["video_slot"] is None for lesson in momobot["lessons"])
    existing_stems = {
        "00-platform-tour",
        "staff-quick-start-20261104",
        "01-ai-at-work",
        "02-momo-handoff",
        "03-terminal-work-stack",
        "04-account-client-success",
        "05-sales-outbound",
        "06-360-operations",
        "07-editing-design",
        "08-web-development",
        "09-seo-local-ai",
        "10-paid-media",
        "11-content-social",
        "12-leadership-ops",
        "13-crm-automation-admin",
        "14-week-by-week",
        "15-month-by-month",
    }
    new_stems = [
        "16-video-stack",
        "17-momo-ads",
        "18-footage-to-cut",
        "19-lessons-in-my-voice",
        "20-video-qa-release",
    ]
    assert ACADEMY_VIDEO_STEMS == existing_stems.union(new_stems)
    video_production = next(track for track in TRACKS if track["id"] == "work-video-production")
    assert [(lesson["id"], lesson["video_slot"]) for lesson in video_production["lessons"]] == [
        (f"work-{stem}", stem) for stem in new_stems
    ]
    roles = next(track for track in TRACKS if track["id"] == "work-roles")
    assert len(roles["lessons"]) == 10
    assert TRACKS[0]["id"] == "work-foundations"

    for track in TRACKS:
        for lesson in track["lessons"]:
            assert lesson["steps"], lesson["id"]
            assert lesson["try_it"], lesson["id"]
            text = " ".join([lesson["title"], lesson["summary"], lesson["try_it"], *lesson["steps"]])
            # House style: no em dashes in product copy.
            assert "—" not in text, lesson["id"]


@pytest.mark.asyncio
async def test_a_real_client_member_cannot_open_the_academy(org_world):  # noqa: F811
    """The product's client: role ``member`` plus a ``client_contact`` assignment."""
    now = datetime.now(UTC)
    async with org_world() as session, session.begin():
        session.add(UserRow(id="acme-contact", email="contact@acme.example", password_hash=None, system_role="user", needs_setup=False, token_version=0, created_at=now))
        session.add(OrganizationMemberRow(organization_id=ORG_S, user_id="acme-contact", role="member", status="active", created_at=now, updated_at=now))
        session.add(ClientAssignmentRow(client_id="acme", user_id="acme-contact", organization_id=ORG_S, role="client_contact", created_at=now, updated_at=now))
    first = TRACKS[0]["lessons"][0]["id"]
    async with _client(_build_app(org_world)) as client:
        headers = auth_headers("acme-contact", ORG_S)
        assert (await client.get("/api/academy", headers=headers)).status_code == 404
        assert (await client.put(f"/api/academy/lessons/{first}/progress", json={"completed": True}, headers=headers)).status_code == 404
        assert (await client.get("/api/academy/media/00-platform-tour.mp4", headers=headers)).status_code == 404


@pytest.mark.asyncio
async def test_private_media_requires_staff_and_a_complete_bundle(org_world, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(academy, "get_paths", lambda: SimpleNamespace(base_dir=tmp_path))
    media = tmp_path / "academy-media"
    media.mkdir()
    stem = "00-platform-tour"
    video = b"accepted-video-byte-range"
    (media / f"{stem}.mp4").write_bytes(video)

    app = _build_app(org_world)
    owner = auth_headers(USER_A, ORG_S)
    async with _client(app) as client:
        payload = (await client.get("/api/academy", headers=owner)).json()
        assert payload["tracks"][0]["lessons"][0]["video_url"] is None
        assert (await client.get(f"/api/academy/media/{stem}.mp4", headers=owner)).status_code == 404

        for extension in ("jpg", "vtt", "txt"):
            (media / f"{stem}.{extension}").write_text("accepted")
        payload = (await client.get("/api/academy", headers=owner)).json()
        lesson = payload["tracks"][0]["lessons"][0]
        assert lesson["video_url"] == f"/api/academy/media/{stem}.mp4"
        assert lesson["video_captions_url"].endswith(".vtt")
        assert lesson["video_transcript_url"].endswith(".txt")

        response = await client.get(lesson["video_url"], headers={**owner, "Range": "bytes=0-7"})
        assert response.status_code == 206, response.text
        assert response.content == video[:8]
        assert response.headers["cache-control"] == "private, no-store"
        assert response.headers["content-range"] == f"bytes 0-7/{len(video)}"

        # Another customer's workspace gets neither the private video nor text.
        for extension in ("mp4", "jpg", "vtt", "txt"):
            url = f"/api/academy/media/{stem}.{extension}"
            assert (await client.get(url, headers=auth_headers(USER_B))).status_code == 404
        assert (await client.get("/api/academy/media/not-a-course.mp4", headers=owner)).status_code == 404

        # An allowlisted name still cannot resolve out of the private media root.
        outside = tmp_path / "private.txt"
        outside.write_text("never exposed")
        target = media / f"{stem}.txt"
        target.unlink()
        target.symlink_to(outside)
        assert (await client.get(f"/api/academy/media/{stem}.txt", headers=owner)).status_code == 404
        hidden = (await client.get("/api/academy", headers=owner)).json()
        assert hidden["tracks"][0]["lessons"][0]["video_url"] is None
