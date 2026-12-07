import { fetch as fetchWithAuth } from "@/core/api/fetcher";
import type { Client } from "@/core/clients/types";
import { getBackendBaseURL } from "@/core/config";

import type {
  AssignableMember,
  ClientAgentBinding,
  ClientReportSummary,
  EngagementSnapshot,
  PortalClients,
  PortalInvitation,
  Probe,
  ReportingPeriod,
  WeeklyUpdatePreview,
} from "./types";

export const ACCOUNTS_QUERY_KEY = ["accounts"] as const;

async function readError(response: Response, fallback: string) {
  try {
    const body = (await response.json()) as { detail?: unknown };
    if (typeof body.detail === "string" && body.detail) return body.detail;
  } catch {
    // Fall through to the caller-provided message.
  }
  return fallback;
}

function url(path: string) {
  return `${getBackendBaseURL()}${path}`;
}

async function getJson<T>(
  path: string,
  fallback: string,
  signal?: AbortSignal,
): Promise<T> {
  const response = await fetchWithAuth(url(path), { method: "GET", signal });
  if (!response.ok) throw new Error(await readError(response, fallback));
  return (await response.json()) as T;
}

async function postJson<T>(
  path: string,
  body: unknown,
  fallback: string,
): Promise<T> {
  const response = await fetchWithAuth(url(path), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!response.ok) throw new Error(await readError(response, fallback));
  return (await response.json()) as T;
}

/** A 404 from an optional endpoint means the feature is not set up yet. */
export async function probe<T>(
  path: string,
  fallback: string,
  signal?: AbortSignal,
): Promise<Probe<T>> {
  const response = await fetchWithAuth(url(path), { method: "GET", signal });
  if (response.status === 404) return { state: "not_set_up" };
  if (!response.ok) throw new Error(await readError(response, fallback));
  return { state: "ready", data: (await response.json()) as T };
}

const id = (value: string) => encodeURIComponent(value);

/**
 * ``GET /api/clients?status=active``: active org clients for workspace
 * owners/admins, and only assigned active clients for plain account managers.
 */
export async function listMyClients(signal?: AbortSignal): Promise<Client[]> {
  const body = await getJson<{ clients: Client[] }>(
    "/api/clients?status=active",
    "Could not load your clients.",
    signal,
  );
  return body.clients;
}

export function getClientReportSummary(
  clientId: string,
  period: ReportingPeriod,
  signal?: AbortSignal,
) {
  const params = new URLSearchParams({ period });
  return getJson<ClientReportSummary>(
    `/api/client-reports/${id(clientId)}/summary?${params.toString()}`,
    "Could not load the report summary.",
    signal,
  );
}

export function getEngagement(clientId: string, signal?: AbortSignal) {
  return probe<EngagementSnapshot>(
    `/api/engagements/${id(clientId)}`,
    "Could not load the engagement.",
    signal,
  );
}

export function getWeeklyUpdatePreview(
  clientId: string,
  week: number,
  signal?: AbortSignal,
) {
  const params = new URLSearchParams({ week: String(week) });
  return probe<WeeklyUpdatePreview>(
    `/api/weekly-updates/${id(clientId)}/preview?${params.toString()}`,
    "Could not load the weekly update preview.",
    signal,
  );
}

/** The client's bound agents; none (or no access) means the default agent. */
export async function listClientAgents(
  clientId: string,
  signal?: AbortSignal,
): Promise<ClientAgentBinding[]> {
  const result = await probe<{ agents: ClientAgentBinding[] }>(
    `/api/clients/${id(clientId)}/agents`,
    "Could not load the client's agents.",
    signal,
  );
  return result.state === "ready" ? result.data.agents : [];
}

/** Team members to assign; ``null`` when this deployment has no team roster. */
export async function listAssignableMembers(): Promise<
  AssignableMember[] | null
> {
  const response = await fetchWithAuth(url("/api/team/members"), {
    method: "GET",
  });
  if (response.status === 404 || response.status === 403) return null;
  if (!response.ok) {
    throw new Error(await readError(response, "Could not load the team."));
  }
  const body = (await response.json()) as { members?: AssignableMember[] };
  return body.members ?? [];
}

export function createClient(input: { display_name: string; notes?: string }) {
  return postJson<Client>(
    "/api/clients",
    { display_name: input.display_name, notes: input.notes ?? "" },
    "Could not create the client.",
  );
}

export function assignAccountManager(clientId: string, userId: string) {
  return postJson<{ user_id: string; role: string }>(
    `/api/clients/${id(clientId)}/assignments`,
    { user_id: userId, role: "account_manager" },
    "Could not assign the account manager.",
  );
}

/** Creates the private portal invitation. It never emails anyone. */
export function createPortalInvitation(input: {
  client_id: string;
  email: string;
  name: string;
}) {
  return postJson<PortalInvitation>(
    "/api/client-portal/customer-workspaces/invitations",
    input,
    "Could not create the portal invitation.",
  );
}

export function listPortalClients(signal?: AbortSignal) {
  return getJson<PortalClients>(
    "/api/client-portal/clients",
    "Could not load your account.",
    signal,
  );
}
