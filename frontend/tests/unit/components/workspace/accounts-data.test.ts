import { describe, expect, it } from "@rstest/core";

import {
  canAdvance,
  chatPathForClient,
  currentPlanWeek,
  EMPTY_WIZARD,
  engagementStatus,
  firstOpenStep,
  formatAge,
  formatCount,
  isStepComplete,
  isStepReachable,
  nextCallLabel,
  nextStep,
  reportFreshness,
  reportStateMeta,
  sortClients,
  validateClientName,
  validateWorkspaceName,
  validateEmail,
  WIZARD_STEPS,
} from "@/components/workspace/accounts/accounts-data";
import type {
  ClientReportSummary,
  EngagementSnapshot,
  Probe,
} from "@/core/accounts/types";
import type { Client } from "@/core/clients/types";

const NOW = new Date("2026-12-05T12:00:00Z");

function summary(
  overrides: Partial<ClientReportSummary> = {},
): ClientReportSummary {
  return {
    client_id: "client-a",
    client_name: "Synthetic Alpha",
    period: "last_30d",
    window_start: null,
    window_end: null,
    report_state: "verified",
    totals: {
      total_leads: 3,
      forms: 1,
      calls: 2,
      appointments: 0,
      appointment_label: "Appointments",
    },
    sources: [],
    last_updated_at: "2026-12-05T09:00:00Z",
    highlights: [],
    generated_at: "2026-12-05T12:00:00Z",
    ...overrides,
  };
}

function engagement(
  data: Partial<EngagementSnapshot>,
): Probe<EngagementSnapshot> {
  return { state: "ready", data: { client_id: "client-a", ...data } };
}

function client(id: string, name: string, status: Client["status"]): Client {
  return {
    id,
    display_name: name,
    aliases: [],
    status,
    email_domains: [],
    slack_channel_ids: [],
    registry_id: null,
    notes: "",
    created_at: "2026-12-01T00:00:00Z",
    updated_at: "2026-12-01T00:00:00Z",
    assignments: [],
    project_count: 0,
  };
}

describe("my clients list", () => {
  it("labels report freshness and never calls missing data fresh", () => {
    expect(reportFreshness(summary(), NOW)).toEqual({
      label: "Updated 3 hours ago",
      tone: "ok",
    });
    expect(
      reportFreshness(
        summary({ last_updated_at: "2026-12-01T12:00:00Z" }),
        NOW,
      ),
    ).toEqual({ label: "Updated 4 days ago", tone: "attention" });
    expect(
      reportFreshness(
        summary({ last_updated_at: "2026-11-20T12:00:00Z" }),
        NOW,
      ),
    ).toEqual({ label: "Stale, 15 days ago", tone: "danger" });
    expect(
      reportFreshness(
        summary({ report_state: "not_set_up", last_updated_at: null }),
        NOW,
      ),
    ).toEqual({ label: "Not set up yet", tone: "idle" });
    expect(
      reportFreshness(
        summary({ report_state: "pending", last_updated_at: null }),
        NOW,
      ),
    ).toEqual({ label: "Waiting for first sync", tone: "attention" });
    expect(
      reportFreshness(
        summary({ report_state: "unavailable", last_updated_at: null }),
        NOW,
      ),
    ).toEqual({ label: "Unavailable", tone: "danger" });
    expect(reportFreshness(undefined, NOW).tone).toBe("unknown");
  });

  it("formats ages and treats a future stamp as just now", () => {
    expect(formatAge("2026-12-05T11:30:00Z", NOW)).toBe("Just now");
    expect(formatAge("2026-12-05T13:00:00Z", NOW)).toBe("Just now");
    expect(formatAge("2026-12-05T11:00:00Z", NOW)).toBe("1 hour ago");
    expect(formatAge("2026-12-04T11:00:00Z", NOW)).toBe("1 day ago");
    expect(formatAge(null, NOW)).toBe("Never");
    expect(formatAge("not a date", NOW)).toBe("Never");
  });

  it("shows engagement status, with a 404 as not set up yet", () => {
    expect(engagementStatus({ state: "not_set_up" })).toEqual({
      label: "Not set up yet",
      tone: "idle",
    });
    expect(engagementStatus(engagement({ promises: [] })).label).toBe(
      "No promises yet",
    );
    const promise = (status: "open" | "kept" | "at_risk" | "missed") => ({
      id: status,
      text: "Synthetic promise",
      week: 1,
      status,
    });
    expect(
      engagementStatus(
        engagement({ promises: [promise("kept"), promise("open")] }),
      ),
    ).toEqual({ label: "On track", tone: "ok" });
    expect(
      engagementStatus(engagement({ promises: [promise("at_risk")] })),
    ).toEqual({ label: "1 promise at risk", tone: "attention" });
    expect(
      engagementStatus(
        engagement({
          promises: [promise("at_risk"), promise("missed"), promise("missed")],
        }),
      ),
    ).toEqual({ label: "2 promises missed", tone: "danger" });
    expect(engagementStatus(undefined).tone).toBe("unknown");
  });

  it("labels the next call and hides past or missing calls", () => {
    const call = (at: string | null) =>
      engagement({ next_call: { kind: "check_in", at, link: null } });
    expect(nextCallLabel(call("2026-12-09T15:00:00Z"), NOW, "UTC")).toBe(
      "Check-in, Wed, Dec 9",
    );
    expect(
      nextCallLabel(
        engagement({
          next_call: {
            kind: "monthly_report",
            at: "2026-12-31T15:00:00Z",
            link: null,
          },
        }),
        NOW,
        "UTC",
      ),
    ).toBe("Monthly report, Thu, Dec 31");
    expect(nextCallLabel(call("2026-12-01T15:00:00Z"), NOW, "UTC")).toBe(
      "Not scheduled",
    );
    expect(nextCallLabel(call(null), NOW, "UTC")).toBe("Not scheduled");
    expect(nextCallLabel(engagement({}), NOW, "UTC")).toBe("Not scheduled");
    expect(nextCallLabel({ state: "not_set_up" }, NOW)).toBe("Not set up yet");
  });

  it("picks the plan week that started most recently", () => {
    const snapshot: EngagementSnapshot = {
      client_id: "client-a",
      week_plan: [
        { week: 1, starts_on: "2026-11-23" },
        { week: 3, starts_on: "2026-12-07" },
        { week: 2, starts_on: "2026-11-30" },
        { week: 9, starts_on: "garbage" },
      ],
    };
    expect(currentPlanWeek(snapshot, "2026-12-05")).toBe(2);
    expect(currentPlanWeek(snapshot, "2026-12-07")).toBe(3);
    expect(currentPlanWeek(snapshot, "2026-11-01")).toBeNull();
    expect(currentPlanWeek(undefined, "2026-12-05")).toBeNull();
  });

  it("opens chat with the client's bound agent, else MomoBot Max", () => {
    expect(chatPathForClient([])).toBe(
      "/workspace/agents/momobot-max/chats/new",
    );
    expect(chatPathForClient(undefined)).toBe(
      "/workspace/agents/momobot-max/chats/new",
    );
    expect(
      chatPathForClient([
        {
          client_id: "client-a",
          agent_name: "synthetic-alpha-max",
          display_name: null,
        },
      ]),
    ).toBe("/workspace/agents/synthetic-alpha-max/chats/new");
  });

  it("sorts active clients first, then by name, without mutating", () => {
    const input = [
      client("c", "Synthetic Gamma", "inactive"),
      client("b", "synthetic beta", "active"),
      client("a", "Synthetic Alpha", "active"),
      client("d", "Synthetic Delta", "prospect"),
    ];
    expect(sortClients(input).map((c) => c.id)).toEqual(["a", "b", "d", "c"]);
    expect(input[0]!.id).toBe("c");
  });

  it("never turns a missing count into zero", () => {
    expect(formatCount(0)).toBe("0");
    expect(formatCount(1240)).toBe("1,240");
    expect(formatCount(null)).toBe("Not available");
    expect(formatCount(undefined)).toBe("Not available");
    expect(formatCount(2.5)).toBe("Not available");
    expect(reportStateMeta("not_set_up")).toEqual({
      label: "Not set up yet",
      tone: "idle",
    });
    expect(reportStateMeta("bogus").tone).toBe("unknown");
  });
});

describe("new client wizard steps", () => {
  it("runs create, assign, connect, invite in order", () => {
    expect([...WIZARD_STEPS]).toEqual([
      "create",
      "assign",
      "connect",
      "invite",
    ]);
    expect(nextStep("create")).toBe("assign");
    expect(nextStep("connect")).toBe("invite");
    expect(nextStep("invite")).toBeNull();
  });

  it("only advances after the step's server call succeeded", () => {
    expect(canAdvance("create", EMPTY_WIZARD)).toBe(false);
    const created = { ...EMPTY_WIZARD, clientId: "client-new" };
    expect(canAdvance("create", created)).toBe(true);
    expect(canAdvance("assign", created)).toBe(false);
    const assigned = { ...created, assignedUserId: "synthetic-am" };
    expect(canAdvance("assign", assigned)).toBe(true);
    expect(canAdvance("connect", assigned)).toBe(false);
    const connected = { ...assigned, connectAcknowledged: true };
    expect(canAdvance("connect", connected)).toBe(true);
    // The last step never advances; it is complete once the link exists.
    const invited = { ...connected, invitationId: "inv-1" };
    expect(canAdvance("invite", invited)).toBe(false);
    expect(isStepComplete("invite", invited)).toBe(true);
  });

  it("locks later steps until the client exists and finds the first open step", () => {
    expect(isStepReachable("create", EMPTY_WIZARD)).toBe(true);
    for (const step of ["assign", "connect", "invite"] as const) {
      expect(isStepReachable(step, EMPTY_WIZARD)).toBe(false);
      expect(
        isStepComplete(step, {
          ...EMPTY_WIZARD,
          assignedUserId: "x",
          connectAcknowledged: true,
          invitationId: "y",
        }),
      ).toBe(false);
    }
    expect(isStepReachable("invite", { ...EMPTY_WIZARD, clientId: "c" })).toBe(
      true,
    );
    expect(firstOpenStep(EMPTY_WIZARD)).toBe("create");
    expect(firstOpenStep({ ...EMPTY_WIZARD, clientId: "c" })).toBe("assign");
    expect(
      firstOpenStep({
        clientId: "c",
        assignedUserId: "u",
        connectAcknowledged: true,
        invitationId: "i",
      }),
    ).toBeNull();
  });

  it("validates the client name, contact name and email", () => {
    expect(validateClientName("")).toBe("Enter the client's name.");
    expect(validateClientName("   ")).toBe("Enter the client's name.");
    expect(validateClientName("Synthetic Alpha")).toBeNull();
    expect(validateClientName("x".repeat(256))).not.toBeNull();
    expect(validateWorkspaceName("Synthetic Alpha workspace")).toBeNull();
    expect(validateWorkspaceName("")).not.toBeNull();
    expect(validateEmail("")).toBe("Enter the contact's email.");
    expect(validateEmail("owner@example.test")).toBeNull();
    expect(validateEmail("  owner@example.test  ")).toBeNull();
    expect(validateEmail("not-an-email")).toBe("Enter a valid email address.");
    expect(validateEmail("a@b")).toBe("Enter a valid email address.");
  });
});
