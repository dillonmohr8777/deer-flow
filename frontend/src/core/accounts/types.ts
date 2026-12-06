import type { ReportingPeriod } from "@/core/reports/types";

export type { ReportingPeriod };

/** ``report_state`` of ``GET /api/client-reports/{client_id}/summary``. */
export type ClientReportState =
  | "verified"
  | "partial"
  | "pending"
  | "unavailable"
  | "not_set_up";

/** Missing numbers stay ``null``; they are never shown as 0. */
export type ClientReportTotals = {
  total_leads: number | null;
  forms: number | null;
  calls: number | null;
  appointments: number | null;
  appointment_label: string;
};

export type ClientReportSource = {
  name: string;
  status: string;
  last_synced_at: string | null;
};

/** ``ClientReportSummaryResponse`` (``backend/app/gateway/routers/client_reports.py``). */
export type ClientReportSummary = {
  client_id: string;
  client_name: string;
  period: ReportingPeriod;
  window_start: string | null;
  window_end: string | null;
  report_state: ClientReportState;
  totals: ClientReportTotals;
  sources: ClientReportSource[];
  last_updated_at: string | null;
  highlights: string[];
  generated_at: string;
};

/**
 * An endpoint that may not exist on this deployment yet (engagements,
 * weekly updates). A 404 means "not set up yet", never an error.
 */
export type Probe<T> = { state: "ready"; data: T } | { state: "not_set_up" };

export type PromiseStatus = "open" | "kept" | "at_risk" | "missed";

/** The fields of the engagement snapshot this dashboard reads. */
export type EngagementSnapshot = {
  client_id: string;
  promises?: {
    id: string;
    text: string;
    week: number;
    status: PromiseStatus;
  }[];
  week_plan?: {
    week: number;
    starts_on: string;
    items?: { deliverable_id: string; title: string }[];
  }[];
  next_call?: {
    kind: "monthly_report" | "check_in";
    at: string | null;
    link: string | null;
  } | null;
  dashboard_url?: string | null;
};

/** The fields of a weekly update preview this dashboard shows. Drafts only. */
export type WeeklyUpdatePreview = {
  client_id: string;
  week: number;
  subject: string;
  status_line: string;
  bullets: string[];
  next_call_line?: string | null;
  can_submit: boolean;
  hold_reasons?: string[];
};

/** ``FleetAgentBindingResponse`` (``backend/app/gateway/routers/clients.py``). */
export type ClientAgentBinding = {
  client_id: string;
  agent_name: string;
  display_name: string | null;
};

/** ``POST /api/client-portal/customer-workspaces/invitations`` response. */
export type PortalInvitation = {
  id: string;
  workspace_id: string;
  client_id: string;
  token: string;
  expires_at: string;
  email: string;
  workspace_name: string;
};

/** ``GET /api/client-portal/clients``: the client's own account. */
export type PortalClients = {
  workspace_id: string;
  clients: { id: string; name: string }[];
};

export type AssignableMember = {
  user_id: string;
  email: string;
  role: string;
};
