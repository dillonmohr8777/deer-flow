import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { afterEach, beforeEach, describe, expect, it, rs } from "@rstest/core";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";

import { ApprovalsBody } from "@/components/workspace/approvals/approvals";
import {
  TYPE_LABEL,
  approvalStatusLabel,
  approvalTone,
  canCheckBuffer,
  fieldsFor,
  isDryRunReceipt,
  isReadyToSend,
  socialPostLink,
  statusTone,
  targetLabel,
} from "@/components/workspace/approvals/approvals-data";
import type { Approval } from "@/core/approvals";

// The backend tests check that the server gives these answers for these receipts.
const RECEIPTS = (
  JSON.parse(
    readFileSync(
      resolve(__dirname, "../../../../../contracts/buffer_delivery_cases.json"),
      "utf-8",
    ),
  ) as {
    cases: {
      name: string;
      receipt: Record<string, unknown> | null;
      delivery: string;
      label: string;
    }[];
  }
).cases;

const mocks = rs.hoisted(() => ({
  rows: [] as Approval[],
  statusArg: undefined as string | undefined,
  edit: rs.fn(),
  approve: rs.fn(),
  reject: rs.fn(),
  check: rs.fn(),
}));

const idle = { isPending: false, isError: false, error: null };

rs.mock("@/core/approvals", () => ({
  useApprovals: (status?: string) => {
    mocks.statusArg = status;
    return {
      data: mocks.rows,
      isLoading: false,
      isError: false,
      error: null,
      refetch: rs.fn(),
    };
  },
  useEditApproval: () => ({ ...idle, mutate: mocks.edit }),
  useApproveApproval: () => ({ ...idle, mutate: mocks.approve }),
  useRejectApproval: () => ({ ...idle, mutate: mocks.reject }),
  useCheckBufferPost: () => ({ ...idle, mutate: mocks.check }),
}));

function approval(patch: Partial<Approval> = {}): Approval {
  return {
    id: "a1",
    action_type: "slack_message",
    title: "Tell the team",
    target: "C123",
    payload: { text: "hello" },
    original_payload: { text: "hello" },
    status: "pending",
    thread_id: "thread-9",
    run_id: "run-12345678",
    agent_name: "momo",
    decided_by: null,
    decided_at: null,
    executed_at: null,
    execution_result: null,
    error: null,
    created_at: "2026-10-05T10:00:00Z",
    updated_at: "2026-10-05T10:00:00Z",
    ...patch,
  };
}

describe("ApprovalsBody", () => {
  beforeEach(() => {
    mocks.rows = [approval({ version: "v1" })];
    mocks.edit.mockClear();
    mocks.approve.mockClear();
    mocks.reject.mockClear();
  });
  afterEach(() => {
    cleanup();
    rs.restoreAllMocks();
  });

  it("opens mobile detail and restores the proposal on Back", () => {
    const media = window.matchMedia("(max-width: 63.999rem)");
    rs.spyOn(window, "matchMedia").mockReturnValue({ ...media, matches: true });
    render(<ApprovalsBody />);
    const row = screen.getByRole("button", { name: /Tell the team/ });
    fireEvent.click(row);
    expect(document.activeElement).toBe(
      screen.getByRole("region", { name: "Approval detail" }),
    );
    fireEvent.click(
      screen.getByRole("button", { name: "Back to proposed actions" }),
    );
    expect(document.activeElement).toBe(row);
    expect(
      row.closest("[data-mobile-view]")?.getAttribute("data-mobile-view"),
    ).toBe("list");
  });

  it("keeps editor focus when the selected approval refreshes", () => {
    const media = window.matchMedia("(max-width: 63.999rem)");
    rs.spyOn(window, "matchMedia").mockReturnValue({ ...media, matches: true });
    const { rerender } = render(<ApprovalsBody />);
    fireEvent.click(screen.getByRole("button", { name: /Tell the team/ }));
    const message = screen.getByLabelText("Message");
    message.focus();
    mocks.rows = [approval({ updated_at: "2026-10-05T11:00:00Z" })];
    rerender(<ApprovalsBody />);
    expect(document.activeElement).toBe(message);
  });

  it("defaults to the pending filter and lists proposals", () => {
    render(<ApprovalsBody />);
    expect(mocks.statusArg).toBe("pending");
    expect(screen.getByText("Tell the team")).toBeTruthy();
  });

  it("filters by status", () => {
    render(<ApprovalsBody />);
    fireEvent.click(screen.getByRole("button", { name: "All" }));
    expect(mocks.statusArg).toBeUndefined();
    fireEvent.click(screen.getByRole("button", { name: "Failed" }));
    expect(mocks.statusArg).toBe("failed");
  });

  it("shows an empty state", () => {
    mocks.rows = [];
    render(<ApprovalsBody />);
    expect(screen.getByText(/Nothing is waiting on you/)).toBeTruthy();
  });

  it("links to the source conversation", () => {
    render(<ApprovalsBody />);
    fireEvent.click(screen.getByText("Tell the team"));
    const link = screen.getByRole("link", {
      name: /conversation that proposed/,
    });
    expect(link.getAttribute("href")).toBe("/workspace/chats/thread-9");
  });

  it("approves only an unedited item and never before a click", () => {
    render(<ApprovalsBody />);
    expect(mocks.approve).not.toHaveBeenCalled();
    fireEvent.click(screen.getByText("Tell the team"));
    fireEvent.click(screen.getByRole("button", { name: "Approve and send" }));
    expect(mocks.approve).toHaveBeenCalledWith({ id: "a1", version: "v1" });
  });

  it("requires saving edits before approving, and saves the edited payload", () => {
    render(<ApprovalsBody />);
    fireEvent.click(screen.getByText("Tell the team"));
    fireEvent.change(screen.getByLabelText("Message"), {
      target: { value: "better words" },
    });
    const approveButton = screen.getByRole<HTMLButtonElement>("button", {
      name: "Approve and send",
    });
    expect(approveButton.disabled).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Save edits" }));
    expect(mocks.edit).toHaveBeenCalledWith({
      id: "a1",
      edit: { target: "C123", payload: { text: "better words" } },
    });
  });

  it("shows fact-check flags next to claims, with the source when supported", () => {
    mocks.rows = [
      approval({
        fact_check: {
          gate: "flag",
          counts: { supported: 1, unsupported: 1 },
          claims: [
            {
              id: 1,
              text: "The new ad hit a 55% CTR.",
              raw: "55%",
              kind: "pct",
              verdict: "unsupported",
              reason: "no evidence in this run",
              evidence: null,
              conflicting: null,
            },
            {
              id: 2,
              text: "Google Ads showed 537 queries.",
              raw: "537",
              kind: "plain",
              verdict: "supported",
              reason: "",
              evidence: "google_ads_search_terms",
              conflicting: null,
            },
          ],
        },
      }),
    ];
    render(<ApprovalsBody />);
    fireEvent.click(screen.getByText("Tell the team"));
    expect(screen.getByText("Unsourced")).toBeTruthy();
    expect(screen.getByText(/The new ad hit a 55% CTR/)).toBeTruthy();
    expect(screen.getByText("Sourced")).toBeTruthy();
    expect(screen.getByText(/Source: google_ads_search_terms/)).toBeTruthy();
  });

  it("shows no fact-check section without claims", () => {
    render(<ApprovalsBody />);
    fireEvent.click(screen.getByText("Tell the team"));
    expect(screen.queryByLabelText("Fact check")).toBeNull();
  });

  it("rejects", () => {
    render(<ApprovalsBody />);
    fireEvent.click(screen.getByText("Tell the team"));
    fireEvent.click(screen.getByRole("button", { name: "Reject" }));
    expect(mocks.reject).toHaveBeenCalledWith({ id: "a1" });
  });

  it("edits ad changes as JSON and blocks invalid JSON", () => {
    mocks.rows = [
      approval({ action_type: "ad_change", payload: { change: "pause" } }),
    ];
    render(<ApprovalsBody />);
    fireEvent.click(screen.getByText("Tell the team"));
    fireEvent.change(screen.getByLabelText("Details (JSON)"), {
      target: { value: "{nope" },
    });
    expect(screen.getByText("Payload is not valid JSON.")).toBeTruthy();
    expect(
      screen.getByRole<HTMLButtonElement>("button", { name: "Save edits" })
        .disabled,
    ).toBe(true);
  });

  it("is read-only after a decision and explains a stubbed send", () => {
    mocks.rows = [
      approval({
        action_type: "email",
        target: "c@example.com",
        payload: { subject: "Hi", body: "Report" },
        status: "approved",
        decided_at: "2026-10-05T11:00:00Z",
        execution_result: {
          state: "ready_to_send",
          note: "Send this manually.",
        },
      }),
    ];
    render(<ApprovalsBody />);
    fireEvent.click(screen.getByText("Tell the team"));
    expect(
      screen.queryByRole("button", { name: "Approve and send" }),
    ).toBeNull();
    expect(screen.getByText("Send this manually.")).toBeTruthy();
    expect(screen.getByLabelText<HTMLInputElement>("Subject").disabled).toBe(
      true,
    );
  });

  it("shows a social post's exact text, where it appears, and approve-to-publish", () => {
    mocks.rows = [
      approval({
        action_type: "social_post",
        title: "Social post: Fresh sourdough",
        target: "momobot_page",
        payload: { text: "Fresh sourdough is out of the oven." },
        destination_url:
          "/api/public/social/maple-street-bakery-1a2b3c4d5e6f7a8b",
      }),
    ];
    render(<ApprovalsBody />);
    fireEvent.click(screen.getByText("Social post: Fresh sourdough"));
    expect(screen.getByLabelText<HTMLTextAreaElement>("Post").value).toBe(
      "Fresh sourdough is out of the oven.",
    );
    expect(screen.getByText(/Your MomoBot page only/)).toBeTruthy();
    expect(
      screen
        .getByRole("link", { name: "Open your MomoBot page" })
        .getAttribute("href"),
    ).toBe("/api/public/social/maple-street-bakery-1a2b3c4d5e6f7a8b");
    fireEvent.click(
      screen.getByRole("button", { name: "Approve and publish" }),
    );
    expect(mocks.approve).toHaveBeenCalledWith({ id: "a1" });
  });

  it("never renders a social post link planted in the payload", () => {
    mocks.rows = [
      approval({
        action_type: "social_post",
        title: "Social post: Planted",
        target: "momobot_page",
        payload: { text: "Hello.", page_url: "https://evil.example/p" },
      }),
    ];
    render(<ApprovalsBody />);
    fireEvent.click(screen.getByText("Social post: Planted"));
    expect(screen.getByText(/Your MomoBot page only/)).toBeTruthy();
    expect(
      screen.queryByRole("link", { name: "Open your MomoBot page" }),
    ).toBeNull();
  });

  it("links a published social post to its live page", () => {
    mocks.rows = [
      approval({
        action_type: "social_post",
        title: "Social post: Rye",
        target: "momobot_page",
        payload: { text: "Rye loaves today." },
        status: "executed",
        decided_at: "2026-10-05T11:00:00Z",
        execution_result: { delivery: "momobot_page" },
        destination_url:
          "/api/public/social/maple-street-bakery-1a2b3c4d5e6f7a8b",
      }),
    ];
    render(<ApprovalsBody />);
    fireEvent.click(screen.getByText("Social post: Rye"));
    expect(
      screen
        .getByRole("link", { name: "See it live on your MomoBot page" })
        .getAttribute("href"),
    ).toBe("/api/public/social/maple-street-bakery-1a2b3c4d5e6f7a8b");
    expect(screen.getAllByText("Published").length).toBeGreaterThan(0);
  });
});

describe("Buffer posts after approval", () => {
  const buffer = (patch: Partial<Approval>) =>
    approval({
      action_type: "buffer_post",
      target: "ch_1",
      payload: { service: "linkedin", text: "hello" },
      decided_at: "2026-12-30T11:00:00Z",
      ...patch,
    });
  afterEach(cleanup);

  it.each([
    ["scheduled", "Queued in Buffer"],
    ["draft_saved", "Draft in Buffer"],
    ["sending", "Sending from Buffer"],
    ["needs_approval", "Waiting in Buffer"],
    ["dry_run", "Dry run verified"],
    ["failed", "Failed"],
    ["unknown", "Status unknown"],
    ["constructor", "Status unknown"],
    [undefined, "Status unknown"], // an older server gives no answer
    ["published", "Published"],
  ])("words the server's answer %s as %s", (delivery, label) => {
    const row = buffer({ status: "executed", delivery });
    expect(approvalStatusLabel(row)).toBe(label);
    // Green means confirmed, and only a published post is.
    expect(approvalTone(row) === "ok").toBe(label === "Published");
  });

  it.each(RECEIPTS.map((receipt) => [receipt.name, receipt] as const))(
    "shows the server's answer, not the stored state: %s",
    (_name, { receipt, delivery, label }) => {
      mocks.rows = [
        buffer({ status: "executed", execution_result: receipt, delivery }),
      ];
      render(<ApprovalsBody />);
      fireEvent.click(screen.getByText("Tell the team"));
      const badges = screen.getAllByText(label);
      expect(badges).toHaveLength(2); // the list row and the open post
      for (const badge of badges) {
        expect(badge.getAttribute("data-tone")).toBe(
          label === "Published" ? "ok" : "unknown",
        );
      }
      // Anything unproven can still be checked, as long as there is a post to ask about.
      expect(
        screen.queryByRole("button", { name: "Check Buffer" }) !== null,
      ).toBe(label !== "Published" && typeof receipt?.post_id === "string");
    },
  );

  it("shows Status unknown when Buffer never confirmed the attempt", () => {
    const lost = buffer({
      status: "approved",
      execution_result: { state: "outcome_unknown" },
      delivery: "unknown",
    });
    expect(approvalStatusLabel(lost)).toBe("Status unknown");
    expect(approvalTone(lost)).toBe("unknown");
    expect(approvalStatusLabel(buffer({ status: "approved" }))).toBe(
      "Approved",
    );
  });

  it("dates the approval, not the publishing", () => {
    mocks.rows = [
      buffer({
        status: "executed",
        execution_result: { state: "published", post_id: "p1" },
        delivery: "published",
      }),
    ];
    render(<ApprovalsBody />);
    fireEvent.click(screen.getByText("Tell the team"));
    expect(screen.getByText(/^Approved .*2026/)).toBeTruthy();
    expect(screen.queryByText(/^Published .*2026/)).toBeNull();
  });

  it("does not file queued or unconfirmed posts under a tab called Sent", () => {
    render(<ApprovalsBody />);
    expect(screen.queryByRole("button", { name: "Sent" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Handled" }));
    expect(mocks.statusArg).toBe("executed");
  });

  it("offers a read-back until Buffer says it was published", () => {
    mocks.check.mockClear();
    mocks.rows = [
      buffer({
        status: "executed",
        execution_result: { state: "scheduled", post_id: "p1" },
        delivery: "scheduled",
      }),
    ];
    render(<ApprovalsBody />);
    fireEvent.click(screen.getByText("Tell the team"));
    fireEvent.click(screen.getByRole("button", { name: "Check Buffer" }));
    expect(mocks.check).toHaveBeenCalledWith({ id: "a1" });
    expect(
      canCheckBuffer(
        buffer({
          status: "executed",
          execution_result: { state: "published", post_id: "p1" },
          delivery: "published",
        }),
      ),
    ).toBe(false);
    expect(canCheckBuffer(buffer({ status: "pending" }))).toBe(false);
  });
});

describe("approvals-data", () => {
  it("maps tone and detects stubbed sends", () => {
    expect(statusTone("pending")).toBe("attention");
    expect(statusTone("failed")).toBe("danger");
    expect(
      isReadyToSend(
        approval({
          status: "approved",
          execution_result: { state: "ready_to_send" },
        }),
      ),
    ).toBe(true);
    expect(isReadyToSend(approval({ status: "executed" }))).toBe(false);
    expect(fieldsFor("ad_change")).toBeNull();
    expect(fieldsFor("email")?.map((f) => f.key)).toEqual(["subject", "body"]);
    expect(fieldsFor("social_post")?.map((f) => f.key)).toEqual([
      "text",
      "link",
    ]);
    expect(fieldsFor("buffer_post")?.map((f) => f.key)).toEqual([
      "service",
      "text",
      "mode",
      "due_at",
      "scheduling_type",
    ]);
    expect(fieldsFor("gbp_post")?.map((f) => f.key)).toEqual([
      "summary",
      "topic_type",
      "language_code",
      "cta_action",
      "cta_url",
      "media_url",
      "event_title",
      "event_start_date",
      "event_end_date",
      "offer_coupon_code",
      "offer_redeem_url",
      "offer_terms",
    ]);
    expect(fieldsFor("gbp_review_reply")?.map((f) => f.key)).toEqual([
      "comment",
    ]);
    expect(TYPE_LABEL.buffer_post).toBe("Buffer social post");
    expect(TYPE_LABEL.gbp_post).toBe("Google Business Profile post");
    expect(TYPE_LABEL.gbp_review_reply).toBe("GBP review reply");
    expect(targetLabel("buffer_post")).toBe("Buffer channel id");
    expect(targetLabel("gbp_post")).toBe("GBP location resource");
    expect(targetLabel("gbp_review_reply")).toBe("GBP review resource");
    expect(
      isDryRunReceipt(
        approval({
          action_type: "gbp_post",
          status: "approved",
          execution_result: { state: "dry_run" },
        }),
      ),
    ).toBe(true);
    expect(
      approvalStatusLabel(
        approval({
          action_type: "gbp_post",
          status: "executed",
          execution_result: { state: "published", google_state: "LIVE" },
        }),
      ),
    ).toBe("Published");
    expect(
      approvalStatusLabel(
        approval({
          action_type: "gbp_post",
          status: "approved",
          execution_result: { state: "processing", google_state: "PROCESSING" },
        }),
      ),
    ).toBe("Processing on Google");
    expect(
      approvalStatusLabel(
        approval({
          action_type: "gbp_post",
          status: "failed",
          execution_result: { state: "rejected", google_state: "REJECTED" },
        }),
      ),
    ).toBe("Rejected by Google");
  });

  it("initializes and normalizes alias-based GBP payloads without keeping conflicting aliases", () => {
    cleanup();
    mocks.edit.mockClear();
    mocks.rows = [
      approval({
        id: "gbp-alias-1",
        action_type: "gbp_post",
        title: "GBP alias draft",
        target: "accounts/100001/locations/200001",
        payload: { text: "Original alias copy", topicType: "STANDARD" },
      }),
    ];
    render(<ApprovalsBody />);
    fireEvent.click(screen.getByText("GBP alias draft"));
    const summaryInput = screen.getByLabelText<HTMLTextAreaElement>(
      "GBP post text (no phone numbers, emails, or URLs)",
    );
    expect(summaryInput.value).toBe("Original alias copy");
    // Untouched alias-based payload should not require saving before approval.
    expect(
      screen.getByRole<HTMLButtonElement>("button", { name: "Save edits" })
        .disabled,
    ).toBe(true);

    fireEvent.change(summaryInput, {
      target: { value: "Edited canonical copy" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save edits" }));
    expect(mocks.edit).toHaveBeenCalledWith({
      id: "gbp-alias-1",
      edit: {
        target: "accounts/100001/locations/200001",
        payload: { summary: "Edited canonical copy", topicType: "STANDARD" },
      },
    });
  });

  it("opens full editable JSON automatically when a Buffer post includes assets or metadata", () => {
    cleanup();
    mocks.edit.mockClear();
    mocks.rows = [
      approval({
        id: "buf-assets-1",
        action_type: "buffer_post",
        title: "LinkedIn post with image asset",
        target: "ch-1",
        payload: {
          service: "linkedin",
          text: "Spring case study",
          mode: "addToQueue",
          assets: { images: [{ url: "https://example.com/photo.jpg" }] },
        },
      }),
    ];
    render(<ApprovalsBody />);
    fireEvent.click(screen.getByText("LinkedIn post with image asset"));
    const jsonBox =
      screen.getByLabelText<HTMLTextAreaElement>("Details (JSON)");
    expect(jsonBox.value).toContain("https://example.com/photo.jpg");
    expect(jsonBox.value).toContain('"assets"');

    // Removing assets in JSON and switching to form must preserve the removal and stay dirty.
    fireEvent.change(jsonBox, {
      target: {
        value: JSON.stringify({
          service: "linkedin",
          text: "Spring case study",
          mode: "addToQueue",
        }),
      },
    });
    fireEvent.click(
      screen.getByRole("button", { name: "Switch to form fields" }),
    );
    const saveBtn = screen.getByRole<HTMLButtonElement>("button", {
      name: "Save edits",
    });
    expect(saveBtn.disabled).toBe(false);
    fireEvent.click(saveBtn);
    expect(mocks.edit).toHaveBeenCalledWith({
      id: "buf-assets-1",
      edit: {
        target: "ch-1",
        payload: {
          service: "linkedin",
          text: "Spring case study",
          mode: "addToQueue",
        },
      },
    });
  });

  it("only renders safe social post links and labels failures", () => {
    const post = (patch: Partial<Approval>) =>
      approval({
        action_type: "social_post",
        target: "momobot_page",
        ...patch,
      });
    expect(
      socialPostLink(post({ destination_url: "javascript:1" })),
    ).toBeNull();
    expect(
      socialPostLink(post({ destination_url: "//evil.test/p" })),
    ).toBeNull();
    // A link planted in the payload or execution result is never rendered.
    expect(
      socialPostLink(
        post({
          payload: { text: "x", page_url: "https://evil.example/p" },
          execution_result: { live_url: "https://evil.example/p" },
        }),
      ),
    ).toBeNull();
    expect(
      socialPostLink(
        post({
          payload: { text: "x", page_url: "https://evil.example/p" },
          destination_url:
            "/api/public/social/maple-street-bakery-1a2b3c4d5e6f7a8b",
        }),
      ),
    ).toBe("/api/public/social/maple-street-bakery-1a2b3c4d5e6f7a8b");
    expect(socialPostLink(approval())).toBeNull();
    expect(approvalStatusLabel(post({ status: "failed" }))).toBe("Failed");
    expect(approvalStatusLabel(post({ status: "executed" }))).toBe("Published");
  });
});
