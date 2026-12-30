"""``propose_action``: the only way an agent asks to send something outbound.

The tool never sends. It files a pending row in the owner's approvals inbox;
a human edits and approves it there, and only then does an executor run.
"""

from __future__ import annotations

import json
from typing import Any

from langchain.tools import tool

from deerflow.runtime.user_context import DEFAULT_USER_ID, resolve_organization_id, resolve_runtime_user_id
from deerflow.tools.types import Runtime


@tool(parse_docstring=True)
async def propose_action(
    runtime: Runtime,
    action_type: str,
    title: str,
    target: str,
    payload: dict[str, Any],
) -> str:
    """Propose an outbound action for human approval. Use this instead of sending anything yourself.

    Nothing is sent or changed until the owner approves it in the Approvals inbox.
    After calling this, tell the user it is waiting for approval; never claim it was sent.

    Args:
        action_type: One of:
            - slack_message (target = Slack channel id, payload.text)
            - email (target = recipient address, payload.subject and payload.body)
            - ad_change (target = account/campaign, payload = the exact change)
            - buffer_post (target = Buffer channel_id from buffer_list_channels,
              payload = {service, text, mode, due_at?, assets?, save_to_draft?, scheduling_type?, metadata?, dry_run?})
            - gbp_post (target = GBP location 'accounts/<id>/locations/<id>' from gbp_list_locations,
              payload = {summary, topic_type?: STANDARD|EVENT|OFFER, language_code?,
              cta_action?: BOOK|ORDER|SHOP|LEARN_MORE|SIGN_UP|CALL, cta_url?, media_url?,
              event_title?, event_start_date?, event_end_date?, offer_coupon_code?,
              offer_redeem_url?, offer_terms?, dry_run?};
              never put phone numbers, emails, or URLs in summary text)
            - gbp_review_reply (target = GBP review 'accounts/<id>/locations/<id>/reviews/<id>' from gbp_list_reviews, payload = {comment, dry_run?})
            - gbp_photo (target = GBP location, payload = {media_url, category?, description?, dry_run?})
            - gbp_qa_answer (target = GBP question resource, payload = {answer, dry_run?})
            - gbp_hours_update (target = GBP location, payload = {regular_hours?, special_hours?, note?, dry_run?})
            - meta_ad_change (target = Meta Ad Account ID 'act_<id>', payload = {operation, status: 'PAUSED', daily_budget_usd?, audience_name?, campaign_name?})
            - site_preview_deploy (target = Cloudflare Pages project slug, payload = {html, page_path?, branch?: 'momo-preview', dry_run?})
            - wordpress_draft (target = https://client-site.example, payload = {title, content, excerpt?, slug?, status?: 'draft'|'pending', dry_run?})
            - other, or an extension type such as deploy_report.
        title: One-line summary the reviewer sees in the inbox.
        target: Where it goes: Slack channel id, email address, ad account/campaign, Buffer channel id, GBP location/review resource, Cloudflare Pages slug, or WordPress site URL.
        payload: The exact content to send or apply. The reviewer may edit it before approving.
    """
    user_id = resolve_runtime_user_id(runtime)
    if not user_id or user_id == DEFAULT_USER_ID:
        return "propose_action requires an authenticated owner."
    # Ensure first-party publishing validators are registered.
    import deerflow.integrations.gbp  # noqa: F401
    import deerflow.integrations.marketing_validators  # noqa: F401
    from deerflow.approvals import InvalidPayloadError
    from deerflow.integrations.buffer import buffer_delivery
    from deerflow.persistence.approvals import PendingActionRepository
    from deerflow.persistence.engine import get_session_factory

    session_factory = get_session_factory()
    if session_factory is None:
        return "The approvals inbox is unavailable (no database configured)."
    from deerflow.factcheck import check_for_filing
    from deerflow.tools.builtins.verify_claims_tool import _run_evidence

    # Claim-check the exact text the human will approve, against this run's tool outputs.
    refusal, fact_check, gate = check_for_filing(title, payload, _run_evidence(runtime))
    if refusal:
        return f"Not filed: the draft contradicts evidence from this run: {refusal}. Fix or remove those claims and call propose_action again."
    context = runtime.context if isinstance(runtime.context, dict) else {}
    thread_id, run_id, agent = (context.get(k) for k in ("thread_id", "run_id", "agent_name"))
    organization_id = resolve_organization_id()
    repo = PendingActionRepository(session_factory)
    try:
        row = await repo.create(
            action_type=action_type,
            target=target,
            payload=payload,
            title=title,
            thread_id=thread_id if isinstance(thread_id, str) else None,
            run_id=run_id if isinstance(run_id, str) else None,
            agent_name=agent if isinstance(agent, str) else None,
            fact_check=fact_check,
            user_id=user_id,
            organization_id=organization_id,
        )
    except InvalidPayloadError as exc:
        return f"Not filed: {exc}. Fix the proposal and call propose_action again."
    from deerflow.approvals.autonomy import maybe_auto_execute_proposal

    settled, auto_ran = await maybe_auto_execute_proposal(
        repo,
        row,
        organization_id=organization_id,
        fact_check_gate=gate,
    )
    if auto_ran:
        result = settled.get("execution_result")
        if action_type == "buffer_post":
            result = {**(result or {}), "state": buffer_delivery(settled)}
        return json.dumps(
            {
                "status": settled.get("status", "executed"),
                "id": settled["id"],
                "autopilot": True,
                "decided_by": settled.get("decided_by"),
                "fact_check_gate": gate,
                "execution_result": result,
                "error": settled.get("error"),
                **({"note": "Report execution_result.state, not status. The post is public only when state is 'published'; 'unknown' means Buffer has not confirmed anything."} if action_type == "buffer_post" else {}),
            }
        )
    return json.dumps({"status": "pending_approval", "id": row["id"], "fact_check_gate": gate, "note": "Waiting for the owner to approve in the Approvals inbox. Nothing has been sent."})
