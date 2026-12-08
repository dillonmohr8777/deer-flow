"""Tests for read-only A2A discovery card (/.well-known/agent.json)."""

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.gateway.auth_middleware import _is_public
from app.gateway.routers import a2a
from deerflow.config.a2a_config import A2AConfig, A2ASkillConfig, reset_a2a_config
from deerflow.config.app_config import AppConfig, reset_app_config, set_app_config


def _make_client() -> TestClient:
    app = FastAPI()
    app.include_router(a2a.router)
    return TestClient(app)


def test_a2a_disabled_returns_404():
    reset_app_config()
    reset_a2a_config()
    set_app_config(AppConfig(a2a=A2AConfig(enabled=False)))
    try:
        resp = _make_client().get("/.well-known/agent.json")
        assert resp.status_code == 404
    finally:
        reset_app_config()
        reset_a2a_config()


def test_a2a_enabled_returns_valid_public_card():
    reset_app_config()
    reset_a2a_config()
    cfg = A2AConfig(
        enabled=True,
        name="Test Agent",
        description="Read-only governed agent.",
        url="https://agent.example.com",
        version="2.0.0",
        skills=[A2ASkillConfig(id="research", name="Research", description="Run governed research", tags=["research"])],
    )
    set_app_config(AppConfig(a2a=cfg))
    try:
        resp = _make_client().get("/.well-known/agent.json")
        assert resp.status_code == 200
        body = resp.json()
        assert body["name"] == "Test Agent"
        assert body["url"] == "https://agent.example.com"
        assert body["protocolVersion"] == "0.2.0"
        assert body["capabilities"]["streaming"] is True
        assert body["capabilities"]["stateTransitionHistory"] is True
        assert body["authentication"]["schemes"] == ["Bearer"]
        assert body["skills"][0]["id"] == "research"
    finally:
        reset_app_config()
        reset_a2a_config()


def test_a2a_public_path_is_exact_only():
    assert _is_public("/.well-known/agent.json") is True
    assert _is_public("/.well-known/other") is False
