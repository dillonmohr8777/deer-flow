"""MomoBot Tools Hub REST router (/api/tools/*).

Exposes all endpoints for LinkedIn Developer + Outreach, GoHighLevel API v2,
RFP & Proposal Builder, and Upwork MRR Engine. Accessible to every signed-in
user (staff, admin, and client) with strict server-derived per-owner isolation
and Cache-Control: private, no-store on every response.
"""

from __future__ import annotations

import logging
import re
from typing import Any, NoReturn
from urllib.parse import urlencode

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request, Response
from fastapi.responses import RedirectResponse
from starlette.concurrency import run_in_threadpool

from app.gateway.auth_disabled import AUTH_SOURCE_AUTH_DISABLED, AUTH_SOURCE_SESSION
from app.gateway.authz import get_auth_context
from app.gateway.deps import get_current_user_from_request
from app.gateway.tools_hub.linkedin_engine import LinkedInEngine
from app.gateway.tools_hub.store import ToolsError, compute_owner_scope, get_tools_store

logger = logging.getLogger(__name__)

_SAFE_HOST_RE = re.compile(r"^[A-Za-z0-9.-]{1,253}(?::[0-9]{1,5})?$")
_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


def _set_private_no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "private, no-store"


router = APIRouter(
    prefix="/api/tools",
    tags=["tools"],
    dependencies=[Depends(_set_private_no_store)],
)


def _raise_http(exc: ToolsError) -> NoReturn:
    raise HTTPException(
        status_code=exc.status_code,
        detail={"code": exc.code, "message": exc.message},
    ) from None


def _derive_base_url(request: Request) -> str:
    forwarded_proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
    scheme = forwarded_proto if forwarded_proto in {"http", "https"} else (request.url.scheme or "http").lower()
    forwarded_host = (request.headers.get("x-forwarded-host") or "").split(",")[0].strip()
    header_host = (request.headers.get("host") or "").split(",")[0].strip()
    host = forwarded_host or header_host or (request.url.netloc or "")
    if scheme in {"http", "https"} and host and _SAFE_HOST_RE.match(host):
        return f"{scheme}://{host}"
    return str(request.base_url).rstrip("/")


async def _resolve_owner_scope(request: Request, *, require_browser_session: bool = False) -> str:
    """Resolve per-owner isolation scope strictly from verified server auth state (U2)."""
    auth = get_auth_context(request)
    if auth is not None and auth.user is not None:
        actor_user_id = str(auth.actor_user_id or auth.user.id)
        organization_id = auth.organization_id
        storage_user_id = str(auth.storage_user_id or actor_user_id)
    else:
        user = await get_current_user_from_request(request)
        actor_user_id = str(getattr(request.state, "actor_user_id", None) or user.id)
        organization_id = getattr(request.state, "organization_id", None)
        storage_user_id = str(getattr(request.state, "storage_user_id", None) or actor_user_id)

    if require_browser_session:
        auth_source = getattr(request.state, "auth_source", None)
        if auth_source is not None and auth_source not in {AUTH_SOURCE_SESSION, AUTH_SOURCE_AUTH_DISABLED}:
            raise HTTPException(
                status_code=403,
                detail={"code": "browser_session_required", "message": "An authenticated browser session is required"},
            )

    return compute_owner_scope(actor_user_id, organization_id, storage_user_id)


_PLAYBOOKS_STAFF_ROLES = frozenset({"admin", "exec", "user"})


def _get_principal_role(request: Request) -> str | None:
    auth = get_auth_context(request)
    user = auth.user if (auth is not None and auth.user is not None) else getattr(request.state, "user", None)
    if user is None:
        return None
    raw = getattr(user, "system_role", None)
    raw = getattr(raw, "value", raw)
    return str(raw).strip().lower() if isinstance(raw, str) and raw.strip() else None


def _is_staff_role(request: Request) -> bool:
    """Default-deny allowlist: only explicit internal staff roles may access Playbook Studio."""
    role = _get_principal_role(request)
    return role in _PLAYBOOKS_STAFF_ROLES


async def _require_staff_owner_scope(request: Request) -> str:
    """Resolve owner scope and default-deny non-staff/unresolved roles on internal Playbook Studio routes."""
    owner_scope = await _resolve_owner_scope(request)
    if not _is_staff_role(request):
        raise HTTPException(
            status_code=403,
            detail={"code": "staff_only", "message": "Playbook Studio is restricted to internal staff workspaces"},
        )
    return owner_scope


def _get_http_client(request: Request, specific_attr: str) -> Any:
    state = getattr(request.app, "state", None)
    if state is None:
        return None
    client = getattr(state, specific_attr, None)
    if client is not None:
        return client
    return getattr(state, "tools_http_client", None)


def get_linkedin_engine(request: Request) -> LinkedInEngine:
    return LinkedInEngine(
        store=get_tools_store(),
        http_client=_get_http_client(request, "tools_linkedin_http_client"),
    )


def get_ghl_engine(request: Request) -> Any:
    try:
        from app.gateway.tools_hub.ghl_engine import GhlEngine
    except ImportError as exc:
        raise ToolsError("ghl_engine_unavailable", "GHL engine module is not installed yet", 503) from exc
    return GhlEngine(
        store=get_tools_store(),
        http_client=_get_http_client(request, "tools_ghl_http_client"),
    )


def get_rfp_engine() -> Any:
    try:
        from app.gateway.tools_hub.rfp_engine import RfpEngine
    except ImportError as exc:
        raise ToolsError("rfp_engine_unavailable", "RFP engine module is not installed yet", 503) from exc
    return RfpEngine(store=get_tools_store())


def get_upwork_engine() -> Any:
    try:
        from app.gateway.tools_hub.upwork_engine import UpworkEngine
    except ImportError as exc:
        raise ToolsError("upwork_engine_unavailable", "Upwork engine module is not installed yet", 503) from exc
    return UpworkEngine(store=get_tools_store())


def get_playbooks_engine() -> Any:
    try:
        from app.gateway.tools_hub.playbooks_engine import PlaybooksEngine
    except ImportError as exc:
        raise ToolsError("playbooks_engine_unavailable", "Playbooks engine module is not installed yet", 503) from exc
    return PlaybooksEngine(store=get_tools_store())


def _safe_filename(filename: str, fallback: str) -> str:
    cleaned = _SAFE_FILENAME_RE.sub("-", (filename or "").strip()).strip("-.")
    return cleaned or fallback


# ---------------------------------------------------------------------------
# Overview
# ---------------------------------------------------------------------------


@router.get("/overview")
async def get_tools_overview(request: Request) -> dict[str, Any]:
    owner_scope = await _resolve_owner_scope(request)
    linkedin_metrics = get_linkedin_engine(request).get_metrics(owner_scope)

    try:
        ghl_metrics = get_ghl_engine(request).get_metrics(owner_scope)
    except ToolsError:
        ghl_metrics = {"connected": False, "configured": False}

    try:
        rfp_metrics = dict(get_rfp_engine().get_metrics(owner_scope))
        rfp_metrics.setdefault("pipeline_monthly_mrr_usd", rfp_metrics.get("projected_monthly_mrr_usd", 0.0))
        rfp_metrics.setdefault("monthly_mrr_usd", rfp_metrics.get("projected_monthly_mrr_usd", 0.0))
    except ToolsError:
        rfp_metrics = {"total_rfps": 0, "pipeline_value_usd": 0.0, "pipeline_monthly_mrr_usd": 0.0}

    try:
        upwork_metrics = dict(get_upwork_engine().get_metrics(owner_scope))
        upwork_metrics.setdefault("skipped_below_floor", upwork_metrics.get("below_floor_filtered", 0))
    except ToolsError:
        upwork_metrics = {
            "min_hourly_rate_usd": 50.0,
            "total_gigs": 0,
            "qualified_gigs": 0,
            "skipped_below_floor": 0,
            "projected_monthly_mrr_usd": 0.0,
            "won_monthly_mrr_usd": 0.0,
            "connects_spent": 0,
        }

    playbooks_metrics: dict[str, Any] | None = None
    if _is_staff_role(request):
        try:
            playbooks_metrics = dict(await run_in_threadpool(get_playbooks_engine().get_metrics, owner_scope))
        except Exception as exc:
            logger.warning("Playbook Studio overview metrics failed: %s", exc)
            playbooks_metrics = {
                "status": "unavailable",
                "total_runs": 0,
                "whale_briefs_count": 0,
                "grill_sessions_count": 0,
                "quotes_count": 0,
                "showrunner_preflights_count": 0,
                "showrunner_pass_rate_pct": None,
                "sandbox_isolation_locked": None,
                "ops_accounts_count": 0,
                "ops_red_count": 0,
                "ops_yellow_count": 0,
                "ship_gate_runs_count": 0,
                "ship_gate_catches_count": 0,
            }

    connected_apis = (1 if linkedin_metrics.get("connected") else 0) + (1 if ghl_metrics.get("connected") else 0)
    rfp_pipeline = float(rfp_metrics.get("pipeline_value_usd", rfp_metrics.get("total_value_usd", 0.0)) or 0.0)
    projected_mrr = float(upwork_metrics.get("projected_monthly_mrr_usd", 0.0) or 0.0)
    min_rate = float(upwork_metrics.get("min_hourly_rate_usd", 50.0) or 50.0)

    payload: dict[str, Any] = {
        "linkedin": linkedin_metrics,
        "ghl": ghl_metrics,
        "rfp": rfp_metrics,
        "upwork": upwork_metrics,
        "connected_apis_count": connected_apis,
        "total_apis_count": 2,
        "we_connect_monthly_savings_usd": linkedin_metrics.get(
            "monthly_savings_usd",
            linkedin_metrics.get("we_connect_monthly_savings_usd", 79),
        ),
        "rfp_pipeline_value_usd": rfp_pipeline,
        "projected_upwork_mrr_usd": projected_mrr,
        "upwork_min_hourly_rate_usd": min_rate,
    }
    if playbooks_metrics is not None:
        payload["playbooks"] = playbooks_metrics
    return payload


# ---------------------------------------------------------------------------
# LinkedIn Developer API v2 + Outreach Sequences
# ---------------------------------------------------------------------------


@router.get("/linkedin/status")
async def linkedin_status(request: Request) -> dict[str, Any]:
    owner_scope = await _resolve_owner_scope(request)
    try:
        return get_linkedin_engine(request).get_status(owner_scope, _derive_base_url(request))
    except ToolsError as exc:
        _raise_http(exc)


@router.put("/linkedin/config")
async def linkedin_update_config(
    request: Request,
    payload: dict[str, Any] = Body(...),
) -> dict[str, Any]:
    owner_scope = await _resolve_owner_scope(request)
    try:
        return get_linkedin_engine(request).update_config(owner_scope, payload, _derive_base_url(request))
    except ToolsError as exc:
        _raise_http(exc)


@router.post("/linkedin/oauth/start")
async def linkedin_oauth_start(request: Request) -> dict[str, Any]:
    owner_scope = await _resolve_owner_scope(request, require_browser_session=True)
    try:
        return get_linkedin_engine(request).start_oauth(owner_scope, _derive_base_url(request))
    except ToolsError as exc:
        _raise_http(exc)


@router.get("/linkedin/callback")
async def linkedin_oauth_callback(
    request: Request,
    code: str = Query(default=""),
    state: str = Query(default=""),
    error: str = Query(default=""),
    error_description: str = Query(default=""),
    response_mode: str = Query(default=""),
) -> Any:
    owner_scope = await _resolve_owner_scope(request, require_browser_session=True)
    accept = (request.headers.get("accept") or "").lower()
    wants_redirect = response_mode != "json" and "text/html" in accept and "application/json" not in accept

    if error:
        if wants_redirect:
            qs = urlencode({"tab": "linkedin", "oauth_error": error[:100]})
            return RedirectResponse(
                url=f"/workspace/tools?{qs}",
                status_code=302,
                headers={"Cache-Control": "private, no-store"},
            )
        raise HTTPException(
            status_code=400,
            detail={
                "code": "linkedin_oauth_denied",
                "message": (error_description or error)[:300],
            },
        )

    try:
        result = await get_linkedin_engine(request).handle_callback(owner_scope, code=code, state=state)
    except ToolsError as exc:
        if wants_redirect:
            qs = urlencode({"tab": "linkedin", "oauth_error": exc.code})
            return RedirectResponse(
                url=f"/workspace/tools?{qs}",
                status_code=302,
                headers={"Cache-Control": "private, no-store"},
            )
        _raise_http(exc)

    if wants_redirect:
        return RedirectResponse(
            url="/workspace/tools?tab=linkedin&oauth=connected",
            status_code=302,
            headers={"Cache-Control": "private, no-store"},
        )
    return result


@router.post("/linkedin/verify")
async def linkedin_verify(request: Request) -> dict[str, Any]:
    owner_scope = await _resolve_owner_scope(request)
    try:
        return await get_linkedin_engine(request).verify_connection(owner_scope, _derive_base_url(request))
    except ToolsError as exc:
        _raise_http(exc)


@router.delete("/linkedin/disconnect")
async def linkedin_disconnect(request: Request) -> dict[str, Any]:
    owner_scope = await _resolve_owner_scope(request)
    try:
        engine = get_linkedin_engine(request)
        res = engine.disconnect(owner_scope)
        return {**res, "status": engine.get_status(owner_scope, _derive_base_url(request))}
    except ToolsError as exc:
        _raise_http(exc)


@router.post("/linkedin/posts")
async def linkedin_publish_post(
    request: Request,
    payload: dict[str, Any] = Body(...),
) -> dict[str, Any]:
    owner_scope = await _resolve_owner_scope(request)
    try:
        return await get_linkedin_engine(request).publish_post(
            owner_scope,
            commentary=str(payload.get("commentary") or ""),
            visibility=str(payload.get("visibility") or "PUBLIC"),
            dry_run=bool(payload.get("dry_run", False)),
        )
    except ToolsError as exc:
        _raise_http(exc)


@router.post("/linkedin/render-preview")
async def linkedin_render_preview(
    request: Request,
    payload: dict[str, Any] = Body(...),
) -> dict[str, Any]:
    await _resolve_owner_scope(request)
    try:
        return get_linkedin_engine(request).render_preview(
            action_type=str(payload.get("action_type") or ""),
            template=str(payload.get("template") or ""),
            sample_prospect=payload.get("sample_prospect") or {},
        )
    except ToolsError as exc:
        _raise_http(exc)


@router.get("/linkedin/campaigns")
async def linkedin_list_campaigns(request: Request) -> dict[str, Any]:
    owner_scope = await _resolve_owner_scope(request)
    try:
        return {"campaigns": get_linkedin_engine(request).list_campaigns(owner_scope)}
    except ToolsError as exc:
        _raise_http(exc)


@router.post("/linkedin/campaigns")
async def linkedin_create_campaign(
    request: Request,
    payload: dict[str, Any] = Body(...),
) -> dict[str, Any]:
    owner_scope = await _resolve_owner_scope(request)
    try:
        return get_linkedin_engine(request).create_campaign(owner_scope, payload)
    except ToolsError as exc:
        _raise_http(exc)


@router.patch("/linkedin/campaigns/{campaign_id}")
async def linkedin_update_campaign(
    campaign_id: str,
    request: Request,
    payload: dict[str, Any] = Body(...),
) -> dict[str, Any]:
    owner_scope = await _resolve_owner_scope(request)
    try:
        return get_linkedin_engine(request).update_campaign(owner_scope, campaign_id, payload)
    except ToolsError as exc:
        _raise_http(exc)


@router.delete("/linkedin/campaigns/{campaign_id}")
async def linkedin_delete_campaign(campaign_id: str, request: Request) -> dict[str, Any]:
    owner_scope = await _resolve_owner_scope(request)
    try:
        return get_linkedin_engine(request).delete_campaign(owner_scope, campaign_id)
    except ToolsError as exc:
        _raise_http(exc)


@router.get("/linkedin/campaigns/{campaign_id}/prospects")
async def linkedin_list_prospects(campaign_id: str, request: Request) -> dict[str, Any]:
    owner_scope = await _resolve_owner_scope(request)
    try:
        return {"prospects": get_linkedin_engine(request).list_prospects(owner_scope, campaign_id)}
    except ToolsError as exc:
        _raise_http(exc)


@router.post("/linkedin/campaigns/{campaign_id}/prospects/import")
async def linkedin_import_prospects(
    campaign_id: str,
    request: Request,
    payload: dict[str, Any] = Body(...),
) -> dict[str, Any]:
    owner_scope = await _resolve_owner_scope(request)
    try:
        return get_linkedin_engine(request).import_prospects(
            owner_scope,
            campaign_id,
            prospects=payload.get("prospects"),
            csv_text=payload.get("csv_text"),
        )
    except ToolsError as exc:
        _raise_http(exc)


@router.post("/linkedin/campaigns/{campaign_id}/stage")
async def linkedin_stage_campaign(
    campaign_id: str,
    request: Request,
    payload: dict[str, Any] | None = Body(default=None),
) -> dict[str, Any]:
    owner_scope = await _resolve_owner_scope(request)
    body = payload or {}
    try:
        return get_linkedin_engine(request).stage_campaign(
            owner_scope,
            campaign_id,
            step_order=body.get("step_order"),
        )
    except ToolsError as exc:
        _raise_http(exc)


@router.get("/linkedin/intents")
async def linkedin_list_intents(
    request: Request,
    campaign_id: str | None = Query(default=None),
    status: str | None = Query(default=None),
) -> dict[str, Any]:
    owner_scope = await _resolve_owner_scope(request)
    try:
        return {
            "intents": get_linkedin_engine(request).list_intents(
                owner_scope,
                campaign_id=campaign_id,
                status=status,
            )
        }
    except ToolsError as exc:
        _raise_http(exc)


@router.post("/linkedin/intents/{intent_id}/outcome")
async def linkedin_record_outcome(
    intent_id: str,
    request: Request,
    payload: dict[str, Any] = Body(...),
) -> dict[str, Any]:
    owner_scope = await _resolve_owner_scope(request)
    try:
        return get_linkedin_engine(request).record_outcome(
            owner_scope,
            intent_id,
            outcome=str(payload.get("outcome") or ""),
            evidence=str(payload.get("evidence") or ""),
        )
    except ToolsError as exc:
        _raise_http(exc)


# ---------------------------------------------------------------------------
# GoHighLevel API v2
# ---------------------------------------------------------------------------


@router.get("/ghl/status")
async def ghl_status(request: Request) -> dict[str, Any]:
    owner_scope = await _resolve_owner_scope(request)
    try:
        return get_ghl_engine(request).get_status(owner_scope)
    except ToolsError as exc:
        _raise_http(exc)


@router.put("/ghl/config")
async def ghl_update_config(
    request: Request,
    payload: dict[str, Any] = Body(...),
) -> dict[str, Any]:
    owner_scope = await _resolve_owner_scope(request)
    try:
        return get_ghl_engine(request).update_config(owner_scope, payload)
    except ToolsError as exc:
        _raise_http(exc)


@router.post("/ghl/test")
async def ghl_test_connection(request: Request) -> dict[str, Any]:
    owner_scope = await _resolve_owner_scope(request)
    try:
        return await get_ghl_engine(request).test_connection(owner_scope)
    except ToolsError as exc:
        _raise_http(exc)


@router.delete("/ghl/disconnect")
async def ghl_disconnect(request: Request) -> dict[str, Any]:
    owner_scope = await _resolve_owner_scope(request)
    try:
        return get_ghl_engine(request).disconnect(owner_scope)
    except ToolsError as exc:
        _raise_http(exc)


@router.get("/ghl/contacts")
async def ghl_list_contacts(
    request: Request,
    query: str = Query(default=""),
    limit: int = Query(default=25, ge=1, le=100),
) -> dict[str, Any]:
    owner_scope = await _resolve_owner_scope(request)
    try:
        return await get_ghl_engine(request).list_contacts(owner_scope, query=query, limit=limit)
    except ToolsError as exc:
        _raise_http(exc)


@router.post("/ghl/contacts/upsert")
async def ghl_upsert_contact(
    request: Request,
    payload: dict[str, Any] = Body(...),
) -> dict[str, Any]:
    owner_scope = await _resolve_owner_scope(request)
    try:
        return await get_ghl_engine(request).upsert_contact(owner_scope, payload)
    except ToolsError as exc:
        _raise_http(exc)


@router.get("/ghl/pipelines")
async def ghl_list_pipelines(request: Request) -> dict[str, Any]:
    owner_scope = await _resolve_owner_scope(request)
    try:
        return await get_ghl_engine(request).list_pipelines(owner_scope)
    except ToolsError as exc:
        _raise_http(exc)


@router.post("/ghl/opportunities")
async def ghl_create_opportunity(
    request: Request,
    payload: dict[str, Any] = Body(...),
) -> dict[str, Any]:
    owner_scope = await _resolve_owner_scope(request)
    try:
        return await get_ghl_engine(request).create_opportunity(owner_scope, payload)
    except ToolsError as exc:
        _raise_http(exc)


@router.get("/ghl/workflows")
async def ghl_list_workflows(request: Request) -> dict[str, Any]:
    owner_scope = await _resolve_owner_scope(request)
    try:
        return await get_ghl_engine(request).list_workflows(owner_scope)
    except ToolsError as exc:
        _raise_http(exc)


@router.post("/ghl/workflows/trigger")
async def ghl_trigger_workflow(
    request: Request,
    payload: dict[str, Any] = Body(...),
) -> dict[str, Any]:
    owner_scope = await _resolve_owner_scope(request)
    try:
        return await get_ghl_engine(request).trigger_workflow(
            owner_scope,
            contact_id=str(payload.get("contact_id") or ""),
            workflow_id=str(payload.get("workflow_id") or ""),
            dry_run=bool(payload.get("dry_run", False)),
        )
    except ToolsError as exc:
        _raise_http(exc)


@router.get("/ghl/conversations")
async def ghl_list_conversations(
    request: Request,
    query: str = Query(default=""),
    limit: int = Query(default=20, ge=1, le=100),
) -> dict[str, Any]:
    owner_scope = await _resolve_owner_scope(request)
    try:
        return await get_ghl_engine(request).list_conversations(owner_scope, query=query, limit=limit)
    except ToolsError as exc:
        _raise_http(exc)


@router.get("/ghl/custom-fields")
async def ghl_list_custom_fields(request: Request) -> dict[str, Any]:
    owner_scope = await _resolve_owner_scope(request)
    try:
        return await get_ghl_engine(request).list_custom_fields(owner_scope)
    except ToolsError as exc:
        _raise_http(exc)


@router.post("/ghl/sync/pull-to-linkedin")
async def ghl_pull_to_linkedin(
    request: Request,
    payload: dict[str, Any] = Body(...),
) -> dict[str, Any]:
    owner_scope = await _resolve_owner_scope(request)
    try:
        result = await get_ghl_engine(request).pull_contacts_to_linkedin(
            owner_scope,
            linkedin=get_linkedin_engine(request),
            campaign_id=str(payload.get("campaign_id") or ""),
            query=str(payload.get("query") or ""),
            tag=str(payload.get("tag") or ""),
            limit=payload.get("limit", 25),
        )
        imp = result.get("import_result") if isinstance(result.get("import_result"), dict) else {}
        return {
            **result,
            "imported": int(imp.get("imported", 0)),
            "matched_contacts": int(result.get("pulled_contacts", 0)),
            "duplicates_skipped": int(imp.get("duplicates_skipped", imp.get("skipped_duplicates", 0))),
        }
    except ToolsError as exc:
        _raise_http(exc)


@router.post("/ghl/sync/push-linkedin-prospect")
async def ghl_push_linkedin_prospect(
    request: Request,
    payload: dict[str, Any] = Body(...),
) -> dict[str, Any]:
    owner_scope = await _resolve_owner_scope(request)
    try:
        result = await get_ghl_engine(request).push_linkedin_prospect(
            owner_scope,
            linkedin=get_linkedin_engine(request),
            prospect_id=str(payload.get("prospect_id") or ""),
            tags=payload.get("tags"),
            pipeline_id=payload.get("pipeline_id"),
            stage_id=payload.get("stage_id"),
            monetary_value=payload.get("monetary_value", 0.0),
            workflow_id=payload.get("workflow_id"),
        )
        return {"ok": True, **result}
    except ToolsError as exc:
        _raise_http(exc)


# ---------------------------------------------------------------------------
# RFP & Proposal Builder
# ---------------------------------------------------------------------------


@router.get("/rfps")
async def rfp_list(request: Request) -> dict[str, Any]:
    owner_scope = await _resolve_owner_scope(request)
    try:
        return {"rfps": get_rfp_engine().list_rfps(owner_scope)}
    except ToolsError as exc:
        _raise_http(exc)


@router.post("/rfps")
async def rfp_create(
    request: Request,
    payload: dict[str, Any] = Body(...),
) -> dict[str, Any]:
    owner_scope = await _resolve_owner_scope(request)
    try:
        return get_rfp_engine().create_rfp(owner_scope, payload)
    except ToolsError as exc:
        _raise_http(exc)


@router.get("/rfps/{rfp_id}")
async def rfp_get(rfp_id: str, request: Request) -> dict[str, Any]:
    owner_scope = await _resolve_owner_scope(request)
    try:
        return get_rfp_engine().get_rfp(owner_scope, rfp_id)
    except ToolsError as exc:
        _raise_http(exc)


@router.patch("/rfps/{rfp_id}")
async def rfp_update(
    rfp_id: str,
    request: Request,
    payload: dict[str, Any] = Body(...),
) -> dict[str, Any]:
    owner_scope = await _resolve_owner_scope(request)
    try:
        return get_rfp_engine().update_rfp(owner_scope, rfp_id, payload)
    except ToolsError as exc:
        _raise_http(exc)


@router.delete("/rfps/{rfp_id}")
async def rfp_delete(rfp_id: str, request: Request) -> dict[str, Any]:
    owner_scope = await _resolve_owner_scope(request)
    try:
        return get_rfp_engine().delete_rfp(owner_scope, rfp_id)
    except ToolsError as exc:
        _raise_http(exc)


@router.post("/rfps/{rfp_id}/analyze")
async def rfp_analyze(
    rfp_id: str,
    request: Request,
    payload: dict[str, Any] | None = Body(default=None),
) -> dict[str, Any]:
    owner_scope = await _resolve_owner_scope(request)
    body = payload or {}
    try:
        return get_rfp_engine().analyze_rfp(
            owner_scope,
            rfp_id,
            raw_rfp_text=body.get("raw_rfp_text"),
        )
    except ToolsError as exc:
        _raise_http(exc)


@router.post("/rfps/{rfp_id}/draft-section")
async def rfp_draft_section(
    rfp_id: str,
    request: Request,
    payload: dict[str, Any] = Body(...),
) -> dict[str, Any]:
    owner_scope = await _resolve_owner_scope(request)
    try:
        return get_rfp_engine().draft_section(
            owner_scope,
            rfp_id,
            section_key=str(payload.get("section_key") or ""),
            instructions=str(payload.get("instructions") or ""),
        )
    except ToolsError as exc:
        _raise_http(exc)


@router.get("/rfps/{rfp_id}/export")
async def rfp_export(
    rfp_id: str,
    request: Request,
    fmt: str = Query(default="html", alias="format"),
) -> Response:
    owner_scope = await _resolve_owner_scope(request)
    try:
        content, media_type, filename = get_rfp_engine().export_rfp(owner_scope, rfp_id, fmt=fmt)
    except ToolsError as exc:
        _raise_http(exc)
    safe_name = _safe_filename(filename, f"rfp-{rfp_id}.html")
    headers = {
        "Content-Disposition": f'inline; filename="{safe_name}"',
        "Cache-Control": "private, no-store",
    }
    if fmt.strip().lower() == "html" or media_type.lower().startswith("text/html"):
        headers["Content-Security-Policy"] = "sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src 'self' data:"
        headers["X-Content-Type-Options"] = "nosniff"
    return Response(
        content=content,
        media_type=media_type,
        headers=headers,
    )


@router.post("/rfps/{rfp_id}/push-ghl")
async def rfp_push_ghl(
    rfp_id: str,
    request: Request,
    payload: dict[str, Any] | None = Body(default=None),
) -> dict[str, Any]:
    owner_scope = await _resolve_owner_scope(request)
    body = payload or {}
    try:
        result = await get_rfp_engine().push_rfp_to_ghl(
            owner_scope,
            rfp_id,
            ghl=get_ghl_engine(request),
            pipeline_id=body.get("pipeline_id"),
            stage_id=body.get("stage_id"),
            contact_email=body.get("contact_email"),
        )
        return {"ok": True, **result}
    except ToolsError as exc:
        _raise_http(exc)


# ---------------------------------------------------------------------------
# Upwork MRR Engine + Momentum AI AMA Profile
# ---------------------------------------------------------------------------


@router.get("/upwork/profile")
async def upwork_get_profile(request: Request) -> dict[str, Any]:
    owner_scope = await _resolve_owner_scope(request)
    try:
        return get_upwork_engine().get_profile(owner_scope)
    except ToolsError as exc:
        _raise_http(exc)


@router.put("/upwork/profile")
async def upwork_update_profile(
    request: Request,
    payload: dict[str, Any] = Body(...),
) -> dict[str, Any]:
    owner_scope = await _resolve_owner_scope(request)
    try:
        return get_upwork_engine().update_profile(owner_scope, payload)
    except ToolsError as exc:
        _raise_http(exc)


@router.get("/upwork/gigs")
async def upwork_list_gigs(
    request: Request,
    stage: str | None = Query(default=None),
    qualified_only: bool = Query(default=False),
) -> dict[str, Any]:
    owner_scope = await _resolve_owner_scope(request)
    try:
        result = get_upwork_engine().list_gigs(
            owner_scope,
            stage=stage,
            qualified_only=qualified_only,
        )
        metrics = result.get("metrics")
        if isinstance(metrics, dict):
            metrics.setdefault("skipped_below_floor", metrics.get("below_floor_filtered", 0))
        return result
    except ToolsError as exc:
        _raise_http(exc)


@router.post("/upwork/gigs/import")
async def upwork_import_gigs(
    request: Request,
    payload: dict[str, Any] = Body(...),
) -> dict[str, Any]:
    owner_scope = await _resolve_owner_scope(request)
    try:
        return get_upwork_engine().import_gigs(
            owner_scope,
            gigs=payload.get("gigs"),
            raw_text=payload.get("raw_text"),
            csv_text=payload.get("csv_text"),
        )
    except ToolsError as exc:
        _raise_http(exc)


@router.patch("/upwork/gigs/{gig_id}")
async def upwork_update_gig(
    gig_id: str,
    request: Request,
    payload: dict[str, Any] = Body(...),
) -> dict[str, Any]:
    owner_scope = await _resolve_owner_scope(request)
    try:
        return get_upwork_engine().update_gig(owner_scope, gig_id, payload)
    except ToolsError as exc:
        _raise_http(exc)


@router.delete("/upwork/gigs/{gig_id}")
async def upwork_delete_gig(gig_id: str, request: Request) -> dict[str, Any]:
    owner_scope = await _resolve_owner_scope(request)
    try:
        return get_upwork_engine().delete_gig(owner_scope, gig_id)
    except ToolsError as exc:
        _raise_http(exc)


@router.post("/upwork/gigs/{gig_id}/proposal")
async def upwork_generate_proposal(
    gig_id: str,
    request: Request,
    payload: dict[str, Any] | None = Body(default=None),
) -> dict[str, Any]:
    owner_scope = await _resolve_owner_scope(request)
    body = payload or {}
    try:
        return get_upwork_engine().generate_proposal(
            owner_scope,
            gig_id,
            retainer_hook=bool(body.get("retainer_hook", True)),
            tone=str(body.get("tone") or "direct"),
            custom_angle=str(body.get("custom_angle") or ""),
        )
    except ToolsError as exc:
        _raise_http(exc)


@router.post("/upwork/gigs/{gig_id}/promote-rfp")
async def upwork_promote_to_rfp(gig_id: str, request: Request) -> dict[str, Any]:
    owner_scope = await _resolve_owner_scope(request)
    try:
        return get_upwork_engine().promote_to_rfp(owner_scope, gig_id, get_rfp_engine())
    except ToolsError as exc:
        _raise_http(exc)


@router.post("/upwork/gigs/{gig_id}/push-ghl")
async def upwork_push_to_ghl(
    gig_id: str,
    request: Request,
    payload: dict[str, Any] | None = Body(default=None),
) -> dict[str, Any]:
    owner_scope = await _resolve_owner_scope(request)
    body = payload or {}
    try:
        result = await get_upwork_engine().push_gig_to_ghl(
            owner_scope,
            gig_id,
            ghl=get_ghl_engine(request),
            pipeline_id=body.get("pipeline_id"),
            stage_id=body.get("stage_id"),
        )
        return {"ok": True, **result}
    except ToolsError as exc:
        _raise_http(exc)


# ---------------------------------------------------------------------------
# Playbook Studio (Staff-Only: Whale Brief, Max Showrunner, Ops Desk)
# ---------------------------------------------------------------------------


@router.get("/playbooks/state")
async def playbooks_get_state(request: Request) -> dict[str, Any]:
    owner_scope = await _require_staff_owner_scope(request)
    try:
        return await run_in_threadpool(get_playbooks_engine().get_state, owner_scope)
    except ToolsError as exc:
        _raise_http(exc)


@router.post("/playbooks/whale-brief")
async def playbooks_create_whale_brief(
    request: Request,
    payload: dict[str, Any] = Body(...),
) -> dict[str, Any]:
    owner_scope = await _require_staff_owner_scope(request)
    try:
        return await run_in_threadpool(get_playbooks_engine().create_whale_brief, owner_scope, payload)
    except ToolsError as exc:
        _raise_http(exc)


@router.delete("/playbooks/whale-brief/{brief_id}")
async def playbooks_delete_whale_brief(brief_id: str, request: Request) -> dict[str, Any]:
    owner_scope = await _require_staff_owner_scope(request)
    try:
        return await run_in_threadpool(get_playbooks_engine().delete_whale_brief, owner_scope, brief_id)
    except ToolsError as exc:
        _raise_http(exc)


@router.post("/playbooks/grill-me")
async def playbooks_evaluate_grill_me(
    request: Request,
    payload: dict[str, Any] = Body(...),
) -> dict[str, Any]:
    owner_scope = await _require_staff_owner_scope(request)
    try:
        return await run_in_threadpool(get_playbooks_engine().evaluate_grill_me, owner_scope, payload)
    except ToolsError as exc:
        _raise_http(exc)


@router.post("/playbooks/fast-quote")
async def playbooks_create_fast_quote(
    request: Request,
    payload: dict[str, Any] = Body(...),
) -> dict[str, Any]:
    owner_scope = await _require_staff_owner_scope(request)
    try:
        return await run_in_threadpool(get_playbooks_engine().create_fast_quote, owner_scope, payload)
    except ToolsError as exc:
        _raise_http(exc)


@router.post("/playbooks/showrunner/preflight")
async def playbooks_showrunner_preflight(
    request: Request,
    payload: dict[str, Any] | None = Body(default=None),
) -> dict[str, Any]:
    owner_scope = await _require_staff_owner_scope(request)
    try:
        return await run_in_threadpool(get_playbooks_engine().run_showrunner_preflight, owner_scope, payload)
    except ToolsError as exc:
        _raise_http(exc)


@router.put("/playbooks/showrunner/sandbox-lock")
async def playbooks_showrunner_sandbox_lock(
    request: Request,
    payload: dict[str, Any] = Body(...),
) -> dict[str, Any]:
    owner_scope = await _require_staff_owner_scope(request)
    if "locked" not in payload or not isinstance(payload["locked"], bool):
        raise HTTPException(
            status_code=422,
            detail={"code": "validation_error", "message": "locked must be a boolean true or false"},
        )
    try:
        return await run_in_threadpool(get_playbooks_engine().set_sandbox_isolation, owner_scope, payload["locked"])
    except ToolsError as exc:
        _raise_http(exc)


@router.post("/playbooks/teardown-sow")
async def playbooks_create_teardown_sow(
    request: Request,
    payload: dict[str, Any] = Body(...),
) -> dict[str, Any]:
    owner_scope = await _require_staff_owner_scope(request)
    try:
        return await run_in_threadpool(get_playbooks_engine().create_teardown_sow, owner_scope, payload)
    except ToolsError as exc:
        _raise_http(exc)


@router.post("/playbooks/ops/accounts")
async def playbooks_upsert_ops_account(
    request: Request,
    payload: dict[str, Any] = Body(...),
) -> dict[str, Any]:
    owner_scope = await _require_staff_owner_scope(request)
    try:
        return await run_in_threadpool(get_playbooks_engine().upsert_ops_account, owner_scope, payload)
    except ToolsError as exc:
        _raise_http(exc)


@router.delete("/playbooks/ops/accounts/{account_id}")
async def playbooks_delete_ops_account(account_id: str, request: Request) -> dict[str, Any]:
    owner_scope = await _require_staff_owner_scope(request)
    try:
        return await run_in_threadpool(get_playbooks_engine().delete_ops_account, owner_scope, account_id)
    except ToolsError as exc:
        _raise_http(exc)


@router.post("/playbooks/ops/ship-gate")
async def playbooks_run_ship_gate(
    request: Request,
    payload: dict[str, Any] = Body(...),
) -> dict[str, Any]:
    owner_scope = await _require_staff_owner_scope(request)
    try:
        return await run_in_threadpool(get_playbooks_engine().run_ship_gate, owner_scope, payload)
    except ToolsError as exc:
        _raise_http(exc)


@router.post("/playbooks/ops/ship-gate/{run_id}/signoff")
async def playbooks_record_ship_gate_signoff(
    run_id: str,
    request: Request,
    payload: dict[str, Any] = Body(...),
) -> dict[str, Any]:
    owner_scope = await _require_staff_owner_scope(request)
    try:
        return await run_in_threadpool(
            get_playbooks_engine().record_ship_gate_signoff,
            owner_scope,
            run_id,
            payload.get("checked_row_ids"),
        )
    except ToolsError as exc:
        _raise_http(exc)


@router.post("/playbooks/ops/partner-pulse")
async def playbooks_generate_partner_pulse(
    request: Request,
    payload: dict[str, Any] | None = Body(default=None),
) -> dict[str, Any]:
    owner_scope = await _require_staff_owner_scope(request)
    try:
        return await run_in_threadpool(get_playbooks_engine().generate_partner_pulse, owner_scope, payload)
    except ToolsError as exc:
        _raise_http(exc)
