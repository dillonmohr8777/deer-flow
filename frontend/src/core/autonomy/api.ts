import { fetch } from "@/core/api/fetcher";
import { getBackendBaseURL } from "@/core/config";

export type MomobotTier = "base" | "pro" | "max";
export type ExecutionMode = "approve_first" | "full_approval_autopilot";
export type ViewMode = "agency" | "client";

export type SpendLedger = {
  daily_date: string;
  daily_usd: number;
  monthly_key: string;
  monthly_usd: number;
};

export type WorkspaceAutonomyPolicy = {
  organization_id: string;
  tier: MomobotTier;
  view_mode: ViewMode;
  execution_mode: ExecutionMode;
  full_approval_granted: boolean;
  full_approval_granted_by: string | null;
  full_approval_granted_at: string | null;
  kill_switch_active: boolean;
  kill_switch_reason: string | null;
  kill_switch_updated_by: string | null;
  kill_switch_updated_at: string | null;
  daily_ad_spend_cap_usd: number;
  monthly_ad_spend_cap_usd: number;
  max_budget_delta_pct: number;
  allowed_auto_action_types: string[];
  enabled_channels: Record<string, boolean>;
  spend_ledger: SpendLedger;
  updated_at: string;
};

export type AutonomyPolicyResponse = {
  policy: WorkspaceAutonomyPolicy;
  capabilities: string[];
  can_manage: boolean;
};

export type ProfileConnectItem = {
  id: string;
  label: string;
  category: string;
  channel_key: string;
  tier_required: MomobotTier;
  connected: boolean;
  connectable: boolean;
  connect_url: string;
  auth_kind: string;
  owner_action: string;
  skip_reason?: string;
};

export type ProfileConnectPlan = {
  organization_id: string;
  tier: MomobotTier;
  execution_mode: ExecutionMode;
  full_approval_granted: boolean;
  kill_switch_active: boolean;
  capabilities: string[];
  total_in_scope: number;
  connected_count: number;
  pending_connect_count: number;
  profiles: ProfileConnectItem[];
  action_queue: ProfileConnectItem[];
  skipped: ProfileConnectItem[];
  generated_at: string;
};

export async function getAutonomyPolicy(): Promise<AutonomyPolicyResponse> {
  const res = await fetch(`${getBackendBaseURL()}/api/autonomy/policy`);
  if (!res.ok) {
    throw new Error(`Failed to load autonomy policy (${res.status})`);
  }
  return (await res.json()) as AutonomyPolicyResponse;
}

export async function updateAutonomyPolicy(
  patch: Partial<{
    tier: MomobotTier;
    view_mode: ViewMode;
    execution_mode: ExecutionMode;
    full_approval_granted: boolean;
    daily_ad_spend_cap_usd: number;
    monthly_ad_spend_cap_usd: number;
    max_budget_delta_pct: number;
    allowed_auto_action_types: string[];
    enabled_channels: Record<string, boolean>;
  }>,
): Promise<AutonomyPolicyResponse> {
  const res = await fetch(`${getBackendBaseURL()}/api/autonomy/policy`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(patch),
  });
  if (!res.ok) {
    const err = await res.text();
    throw new Error(err || `Failed to save autonomy policy (${res.status})`);
  }
  return (await res.json()) as AutonomyPolicyResponse;
}

export async function toggleKillSwitch(
  active: boolean,
  reason: string,
): Promise<AutonomyPolicyResponse> {
  const res = await fetch(`${getBackendBaseURL()}/api/autonomy/kill-switch`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ active, reason }),
  });
  if (!res.ok) {
    const err = await res.text();
    throw new Error(err || `Failed to update kill switch (${res.status})`);
  }
  return (await res.json()) as AutonomyPolicyResponse;
}

export async function connectAllProfiles(
  includeDisabled = false,
): Promise<ProfileConnectPlan> {
  const res = await fetch(`${getBackendBaseURL()}/api/autonomy/connect-all`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ include_disabled_channels: includeDisabled }),
  });
  if (!res.ok) {
    throw new Error(`Failed to build connect plan (${res.status})`);
  }
  return (await res.json()) as ProfileConnectPlan;
}

export async function escalateToManager(payload: {
  topic: string;
  reason: string;
  thread_id?: string | null;
  approval_id?: string | null;
}): Promise<{ ok: boolean; escalation_id: string; status: string; title: string }> {
  const res = await fetch(`${getBackendBaseURL()}/api/autonomy/escalate`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    throw new Error(`Failed to escalate to manager (${res.status})`);
  }
  return (await res.json()) as {
    ok: boolean;
    escalation_id: string;
    status: string;
    title: string;
  };
}
