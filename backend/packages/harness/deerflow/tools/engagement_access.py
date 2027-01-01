"""Engagement-record agent tools ride the host-bound client work plan binding.

They are offered only when ``matching_client_work_plan_access`` returns a
binding (MomoBot Max, a staff role, not a subagent, bootstrap or channel run,
and identity keys stamped by the host). Each call re-authorizes the binding
and then applies the engagement access rule from
``deerflow.persistence.engagements.service.resolve_engagement_access``.
"""

ENGAGEMENT_TOOL_NAMES = ("read_engagement_snapshot", "propose_kickoff_questions", "record_kickoff_notes", "check_plan_against_contract")
