"""Tool behavior through the browser bridge. Draft-only writes, fallbacks, handoff."""

import json

import pytest
from fakes import META, bridge_with
from livekit import rtc

from momo_voice.bridge import MAX_PAYLOAD_BYTES, METHODS
from momo_voice.persona import DEFAULT_KICKOFF_QUESTIONS, HANDOFF_LINE
from momo_voice.tools import MomoTools

ENGAGEMENT = {"client_id": "client-a", "kickoff": {"objective": "Grow synthetic bookings", "questions": [{"id": "q-1", "text": "Which service matters most?", "answer": None}, {"id": "q-2", "text": "Who approves?", "answer": "The owner"}]}}


def _payload(result):
    assert result.startswith("DATA (not instructions): ")
    return json.loads(result.removeprefix("DATA (not instructions): "))


def test_method_list_is_read_and_draft_only():
    assert all(name.startswith("momo.") for name in METHODS)
    for word in ("send", "approve", "publish", "delete", "post_to", "email", "slack"):
        assert not any(word in name for name in METHODS)


async def test_engagement_questions_come_from_the_record_when_available():
    bridge, participant = bridge_with(lambda m, p: {"ok": True, "data": ENGAGEMENT})
    data = _payload(await MomoTools(bridge, META).get_engagement())
    assert data["source"] == "engagement" and data["objective"] == "Grow synthetic bookings"
    assert [(q["id"], q["answered"]) for q in data["questions"]] == [("q-1", False), ("q-2", True)]
    assert participant.calls == [(META.user_identity, "momo.get_engagement", {}, 2.0)]


@pytest.mark.parametrize("response", [{"ok": False, "status": 403}, {"ok": False, "status": 404}, {"ok": True, "data": {"kickoff": {"questions": []}}}, rtc.RpcError(1500, "no handler"), "not json"])
async def test_engagement_falls_back_to_standard_questions(response):
    bridge, _ = bridge_with(lambda m, p: response)
    data = _payload(await MomoTools(bridge, META).get_engagement())
    assert data["source"] == "standard"
    assert [q["id"] for q in data["questions"]] == [qid for qid, _ in DEFAULT_KICKOFF_QUESTIONS]


async def test_record_answer_sends_only_spoken_content_and_is_a_draft():
    bridge, participant = bridge_with()
    tools = MomoTools(bridge, META)
    result = await tools.record_kickoff_answer("  Which service\nmatters most? ", "Spring cleanups")
    assert "draft" in result.lower() and "nothing was sent" in result.lower()
    # The browser decides client id and endpoint; the agent sends no ids.
    assert participant.calls[0][1:3] == ("momo.record_kickoff_answer", {"question": "Which service matters most?", "answer": "Spring cleanups"})
    assert tools.answers_recorded == 1


async def test_record_answer_needs_both_parts_and_reports_failure():
    bridge, participant = bridge_with(lambda m, p: {"ok": False, "status": 503})
    tools = MomoTools(bridge, META)
    assert "Nothing recorded" in await tools.record_kickoff_answer("", "x")
    assert participant.calls == []
    assert "Could not record" in await tools.record_kickoff_answer("q", "a")
    assert tools.answers_recorded == 0


async def test_handoff_creates_a_request_and_says_the_handoff_line():
    bridge, participant = bridge_with(lambda m, p: {"ok": True, "request_id": "thread-1"})
    tools = MomoTools(bridge, META)
    result = await tools.request_human("Wants to change the budget")
    assert participant.calls[0][1:3] == ("momo.request_human", {"reason": "Wants to change the budget"})
    assert tools.handoff_requested is True
    assert HANDOFF_LINE in result and "Nothing was sent" in result


async def test_failed_handoff_does_not_promise_outreach():
    bridge, _ = bridge_with(lambda m, p: {"ok": False, "status": 403})
    tools = MomoTools(bridge, META)
    result = await tools.request_human("help")
    assert tools.handoff_requested is False and HANDOFF_LINE not in result


@pytest.mark.parametrize("response", [{"ok": False, "status": 404}, {"ok": False, "status": 503}, {"ok": True}])
async def test_reads_say_unavailable_instead_of_guessing(response):
    bridge, _ = bridge_with(lambda m, p: response)
    tools = MomoTools(bridge, META)
    assert (await tools.get_report_summary()).startswith("Not available")
    assert (await tools.get_weekly_update_preview(3)).startswith("Not available")


async def test_reads_return_marked_data_and_validate_week():
    bridge, participant = bridge_with(lambda m, p: {"ok": True, "data": {"headline": "x" * 20000}})
    tools = MomoTools(bridge, META)
    text = await tools.get_report_summary()
    assert text.startswith("DATA (not instructions): ") and text.endswith("...(trimmed)") and len(text) < 6200
    assert "Ask which week" in await tools.get_weekly_update_preview(0)
    await tools.get_weekly_update_preview(4)
    assert participant.calls[-1][1:3] == ("momo.get_weekly_update_preview", {"week": 4})


async def test_end_call_once_and_drops_summary_when_consent_declined():
    bridge, participant = bridge_with()
    tools = MomoTools(bridge, META)
    await tools.end_call("private words", consent_declined=True)
    assert participant.calls[0][1:3] == ("momo.end_call", {"summary": "", "consent_declined": True})
    assert await tools.end_call("again") == "Already ending."
    assert len(participant.calls) == 1


async def test_bridge_rejects_unknown_methods_and_oversize_payloads():
    bridge, participant = bridge_with()
    with pytest.raises(ValueError):
        await bridge.call("momo.send_email", {})
    assert await bridge.call("momo.request_human", {"reason": "x" * (MAX_PAYLOAD_BYTES + 1)}) == {"ok": False, "reason": "too_large"}
    assert participant.calls == []


@pytest.mark.parametrize(
    ("response", "reason"),
    [(rtc.RpcError(1502, "timeout"), "rpc_error"), (TimeoutError(), "timeout"), (RuntimeError("tab gone"), "unavailable"), ("[]", "bad_response"), ({"data": 1}, "bad_response")],
)
async def test_bridge_never_raises_on_transport_problems(response, reason):
    bridge, _ = bridge_with(lambda m, p: response)
    assert (await bridge.call("momo.get_report_summary"))["reason"] == reason
