import { useQueries, useQuery } from "@tanstack/react-query";

import { useAuth } from "@/core/auth/AuthProvider";
import { useWorkspaceSelection } from "@/core/workspaces/hooks";

import { isStaticWebsiteOnly } from "../static-mode";

import {
  ACCOUNTS_QUERY_KEY,
  getClientReportSummary,
  getEngagement,
  getWeeklyUpdatePreview,
  listAssignableMembers,
  listClientAgents,
  listMyClients,
  listPortalClients,
} from "./api";
import type { ReportingPeriod } from "./types";

/** Every key carries the user and workspace, so a switch never shows stale rows. */
function useAccountsScope() {
  const { user } = useAuth();
  const { data } = useWorkspaceSelection();
  const userId = user?.id ?? null;
  const workspaceId = data?.active_workspace_id ?? null;
  return {
    userId,
    workspaceId,
    key: [...ACCOUNTS_QUERY_KEY, userId, workspaceId] as const,
    enabled: Boolean(userId) && !isStaticWebsiteOnly(),
  };
}

export function useMyClients() {
  const scope = useAccountsScope();
  return useQuery({
    queryKey: [...scope.key, "mine"],
    queryFn: ({ signal }) => listMyClients(signal),
    enabled: scope.enabled,
  });
}

export function useClientReportSummaries(
  clientIds: readonly string[],
  period: ReportingPeriod = "last_30d",
) {
  const scope = useAccountsScope();
  return useQueries({
    queries: clientIds.map((clientId) => ({
      queryKey: [...scope.key, "report", clientId, period],
      queryFn: ({ signal }: { signal: AbortSignal }) =>
        getClientReportSummary(clientId, period, signal),
      enabled: scope.enabled,
      retry: false,
      staleTime: 60_000,
      refetchOnWindowFocus: false,
    })),
  });
}

export function useClientEngagements(clientIds: readonly string[]) {
  const scope = useAccountsScope();
  return useQueries({
    queries: clientIds.map((clientId) => ({
      queryKey: [...scope.key, "engagement", clientId],
      queryFn: ({ signal }: { signal: AbortSignal }) =>
        getEngagement(clientId, signal),
      enabled: scope.enabled,
      retry: false,
      staleTime: 60_000,
      refetchOnWindowFocus: false,
    })),
  });
}

export function useWeeklyUpdatePreview(
  clientId: string | null,
  week: number | null,
  { enabled = true }: { enabled?: boolean } = {},
) {
  const scope = useAccountsScope();
  return useQuery({
    queryKey: [...scope.key, "weekly-preview", clientId, week],
    queryFn: ({ signal }) => getWeeklyUpdatePreview(clientId!, week!, signal),
    enabled: scope.enabled && enabled && Boolean(clientId) && week !== null,
    retry: false,
  });
}

export function useClientAgents(clientId: string | null) {
  const scope = useAccountsScope();
  return useQuery({
    queryKey: [...scope.key, "agents", clientId],
    queryFn: ({ signal }) => listClientAgents(clientId!, signal),
    enabled: scope.enabled && Boolean(clientId),
    retry: false,
  });
}

export function useAssignableMembers({ enabled = true } = {}) {
  const scope = useAccountsScope();
  return useQuery({
    queryKey: [...scope.key, "members"],
    queryFn: listAssignableMembers,
    enabled: scope.enabled && enabled,
    retry: false,
  });
}

/** The client role's own account, then its report summary. */
export function useOwnClientReport(period: ReportingPeriod) {
  const scope = useAccountsScope();
  const account = useQuery({
    queryKey: [...scope.key, "own-account"],
    queryFn: ({ signal }) => listPortalClients(signal),
    enabled: scope.enabled,
    retry: false,
  });
  const clientId = account.data?.clients[0]?.id ?? null;
  const report = useQuery({
    queryKey: [...scope.key, "own-report", clientId, period],
    queryFn: ({ signal }) => getClientReportSummary(clientId!, period, signal),
    enabled: scope.enabled && Boolean(clientId),
    retry: false,
  });
  return { account, report, clientId };
}
