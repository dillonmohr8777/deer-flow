/*
 * Pure logic for the account manager dashboard and the client report view.
 * No React, no fetch: everything here is unit tested in
 * tests/unit/components/workspace/accounts-data.test.ts.
 */

import type { StatusTone } from "@/components/workspace/page-body";
import type {
  ClientAgentBinding,
  ClientReportSummary,
  EngagementSnapshot,
  Probe,
} from "@/core/accounts/types";
import { CLIENT_AGENT_NAME } from "@/core/auth/roles";
import type { Client } from "@/core/clients/types";

export type Meta = { label: string; tone: StatusTone };

const HOUR = 60 * 60 * 1000;
const DAY = 24 * HOUR;

function parseTime(value: string | null | undefined): number | null {
  if (!value) return null;
  const time = Date.parse(value);
  return Number.isNaN(time) ? null : time;
}

/** "Updated 3 hours ago" style age. Future stamps (clock skew) read as just now. */
export function formatAge(iso: string | null | undefined, now: Date): string {
  const time = parseTime(iso);
  if (time === null) return "Never";
  const age = Math.max(0, now.getTime() - time);
  if (age < HOUR) return "Just now";
  if (age < DAY) {
    const hours = Math.floor(age / HOUR);
    return `${hours} ${hours === 1 ? "hour" : "hours"} ago`;
  }
  const days = Math.floor(age / DAY);
  return `${days} ${days === 1 ? "day" : "days"} ago`;
}

/**
 * How fresh a client's report is. Missing data is never "fresh": no
 * customer workspace is "Not set up yet", no sync yet is "Waiting".
 */
export function reportFreshness(
  summary: ClientReportSummary | undefined,
  now: Date,
): Meta {
  if (!summary) return { label: "Unknown", tone: "unknown" };
  if (summary.report_state === "not_set_up") {
    return { label: "Not set up yet", tone: "idle" };
  }
  const time = parseTime(summary.last_updated_at);
  if (time === null) {
    return summary.report_state === "unavailable"
      ? { label: "Unavailable", tone: "danger" }
      : { label: "Waiting for first sync", tone: "attention" };
  }
  const age = now.getTime() - time;
  const label = `Updated ${formatAge(summary.last_updated_at, now).toLowerCase()}`;
  if (age <= 2 * DAY) return { label, tone: "ok" };
  if (age <= 7 * DAY) return { label, tone: "attention" };
  return {
    label: `Stale, ${formatAge(summary.last_updated_at, now)}`,
    tone: "danger",
  };
}

/** Engagement health from promise status; 404 reads as not set up yet. */
export function engagementStatus(
  probe: Probe<EngagementSnapshot> | undefined,
): Meta {
  if (!probe) return { label: "Unknown", tone: "unknown" };
  if (probe.state === "not_set_up") {
    return { label: "Not set up yet", tone: "idle" };
  }
  const promises = probe.data.promises ?? [];
  if (promises.length === 0) return { label: "No promises yet", tone: "idle" };
  const missed = promises.filter((p) => p.status === "missed").length;
  if (missed > 0) {
    return {
      label: `${missed} ${missed === 1 ? "promise" : "promises"} missed`,
      tone: "danger",
    };
  }
  const atRisk = promises.filter((p) => p.status === "at_risk").length;
  if (atRisk > 0) {
    return {
      label: `${atRisk} ${atRisk === 1 ? "promise" : "promises"} at risk`,
      tone: "attention",
    };
  }
  return { label: "On track", tone: "ok" };
}

const CALL_KIND: Record<string, string> = {
  monthly_report: "Monthly report",
  check_in: "Check-in",
};

/** "Check-in, Wed, Dec 9". Past or missing calls read as not scheduled. */
export function nextCallLabel(
  probe: Probe<EngagementSnapshot> | undefined,
  now: Date,
  timeZone?: string,
): string {
  if (!probe) return "Unknown";
  if (probe.state === "not_set_up") return "Not set up yet";
  const call = probe.data.next_call;
  const time = parseTime(call?.at);
  if (!call || time === null || time < now.getTime()) return "Not scheduled";
  const date = new Intl.DateTimeFormat("en-US", {
    weekday: "short",
    month: "short",
    day: "numeric",
    timeZone,
  }).format(new Date(time));
  return `${CALL_KIND[call.kind] ?? "Call"}, ${date}`;
}

/** The plan week that has started most recently (``starts_on`` is a date). */
export function currentPlanWeek(
  snapshot: EngagementSnapshot | undefined,
  today: string,
): number | null {
  let best: { week: number; starts_on: string } | null = null;
  for (const entry of snapshot?.week_plan ?? []) {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(entry.starts_on)) continue;
    if (entry.starts_on > today) continue;
    if (!best || entry.starts_on > best.starts_on) best = entry;
  }
  return best ? best.week : null;
}

/** ``YYYY-MM-DD`` for *now* in the viewer's own calendar. */
export function localIsoDate(now: Date): string {
  const pad = (value: number) => String(value).padStart(2, "0");
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}

/** Chat with the client's own bound agent; MomoBot Max when none is bound. */
export function chatPathForClient(
  agents: readonly ClientAgentBinding[] | undefined,
): string {
  const own = agents?.find((agent) => agent.agent_name.trim());
  const name = own?.agent_name.trim() ?? CLIENT_AGENT_NAME;
  return `/workspace/agents/${encodeURIComponent(name)}/chats/new`;
}

const STATUS_ORDER: Record<string, number> = {
  active: 0,
  prospect: 1,
  inactive: 2,
};

/** Active clients first, then alphabetical. Never mutates the input. */
export function sortClients(clients: readonly Client[]): Client[] {
  return [...clients].sort(
    (a, b) =>
      (STATUS_ORDER[a.status] ?? 3) - (STATUS_ORDER[b.status] ?? 3) ||
      a.display_name.localeCompare(b.display_name, "en", {
        sensitivity: "base",
      }),
  );
}

/** Lead counts: a missing number is "Not available", never 0. */
export function formatCount(value: number | null | undefined): string {
  if (typeof value !== "number" || !Number.isInteger(value)) {
    return "Not available";
  }
  return value.toLocaleString("en-US");
}

const REPORT_STATE: Record<string, Meta> = {
  verified: { label: "Verified", tone: "ok" },
  partial: { label: "Partial", tone: "attention" },
  pending: { label: "Waiting for data", tone: "attention" },
  unavailable: { label: "Unavailable", tone: "danger" },
  not_set_up: { label: "Not set up yet", tone: "idle" },
};

export function reportStateMeta(state: string | undefined): Meta {
  return REPORT_STATE[state ?? ""] ?? { label: "Unknown", tone: "unknown" };
}

/* ---------------------------------------------------------------------------
 * New client wizard: create, assign, connect, invite.
 * ------------------------------------------------------------------------- */

export const WIZARD_STEPS = ["create", "assign", "connect", "invite"] as const;
export type WizardStep = (typeof WIZARD_STEPS)[number];

export const WIZARD_STEP_LABEL: Record<WizardStep, string> = {
  create: "Create the client",
  assign: "Assign an account manager",
  connect: "Connect accounts",
  invite: "Invite the client",
};

export type WizardState = {
  clientId: string | null;
  assignedUserId: string | null;
  /** The account manager chose to connect accounts later. */
  connectAcknowledged: boolean;
  invitationId: string | null;
};

export const EMPTY_WIZARD: WizardState = {
  clientId: null,
  assignedUserId: null,
  connectAcknowledged: false,
  invitationId: null,
};

export function validateClientName(name: string): string | null {
  const trimmed = name.trim();
  if (!trimmed) return "Enter the client's name.";
  if (trimmed.length > 255) return "Keep the name under 256 characters.";
  return null;
}

export function validateWorkspaceName(name: string): string | null {
  const trimmed = name.trim();
  if (!trimmed) return "Enter the workspace name.";
  if (trimmed.length > 256) return "Keep the name under 257 characters.";
  return null;
}

export function validateEmail(email: string): string | null {
  const trimmed = email.trim();
  if (!trimmed) return "Enter the contact's email.";
  if (trimmed.length > 320 || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(trimmed)) {
    return "Enter a valid email address.";
  }
  return null;
}

/** A step is complete once its server call succeeded (connect: acknowledged). */
export function isStepComplete(step: WizardStep, state: WizardState): boolean {
  switch (step) {
    case "create":
      return state.clientId !== null;
    case "assign":
      return state.clientId !== null && state.assignedUserId !== null;
    case "connect":
      return state.clientId !== null && state.connectAcknowledged;
    case "invite":
      return state.clientId !== null && state.invitationId !== null;
  }
}

export function canAdvance(step: WizardStep, state: WizardState): boolean {
  return isStepComplete(step, state) && nextStep(step) !== null;
}

export function nextStep(step: WizardStep): WizardStep | null {
  const index = WIZARD_STEPS.indexOf(step);
  return WIZARD_STEPS[index + 1] ?? null;
}

/** The first step that still needs doing; ``null`` when the wizard is finished. */
export function firstOpenStep(state: WizardState): WizardStep | null {
  return WIZARD_STEPS.find((step) => !isStepComplete(step, state)) ?? null;
}

/** Steps after "create" are reachable only once the client exists. */
export function isStepReachable(step: WizardStep, state: WizardState): boolean {
  return step === "create" || state.clientId !== null;
}
