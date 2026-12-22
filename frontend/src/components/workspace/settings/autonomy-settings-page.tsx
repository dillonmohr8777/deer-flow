"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertOctagonIcon,
  CheckCircle2Icon,
  ExternalLinkIcon,
  PlugZapIcon,
  ShieldCheckIcon,
} from "lucide-react";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  connectAllProfiles,
  getAutonomyPolicy,
  toggleKillSwitch,
  updateAutonomyPolicy,
  type ExecutionMode,
  type MomobotTier,
  type ProfileConnectPlan,
  type ViewMode,
} from "@/core/autonomy/api";
import { cn } from "@/lib/utils";

import { SettingsSection } from "./settings-section";

const CHANNEL_LABELS: Record<string, string> = {
  seo: "SEO (Google Search)",
  aeo: "AEO (AI Answers)",
  gbp: "Google Business Profile",
  meta_profiles: "Meta Profiles (FB + IG)",
  google_ads: "Google Ads",
  meta_ads: "Meta Ads",
  linkedin: "LinkedIn",
  tiktok: "TikTok",
  youtube: "YouTube",
  reddit: "Reddit",
};

const TIERS: ReadonlyArray<{
  id: MomobotTier;
  name: string;
  price: string;
  summary: string;
}> = [
  {
    id: "base",
    name: "MomoBot Base",
    price: "Standard",
    summary: "Chat, Maya voice setup, and Approvals inbox.",
  },
  {
    id: "pro",
    name: "MomoBot Pro",
    price: "$1,000/mo",
    summary: "SEO, AEO (4 AI engines), GBP weekly ops, and Facebook + Instagram profiles.",
  },
  {
    id: "max",
    name: "MomoBot Max",
    price: "$2,000/mo",
    summary:
      "Everything in Pro plus Google Ads, Meta Ads, AI Skills Libraries, custom agents, TikTok/YouTube/Reddit/LinkedIn, and Full-Approval Autopilot.",
  },
];

export function AutonomySettingsPage() {
  const queryClient = useQueryClient();
  const [connectPlan, setConnectPlan] = useState<ProfileConnectPlan | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const policyQuery = useQuery({
    queryKey: ["autonomy-policy"],
    queryFn: getAutonomyPolicy,
  });

  const saveMutation = useMutation({
    mutationFn: updateAutonomyPolicy,
    onSuccess: (next) => {
      setErrorMsg(null);
      queryClient.setQueryData(["autonomy-policy"], next);
    },
    onError: (err: Error) => setErrorMsg(err.message),
  });

  const killMutation = useMutation({
    mutationFn: ({ active, reason }: { active: boolean; reason: string }) =>
      toggleKillSwitch(active, reason),
    onSuccess: (next) => {
      setErrorMsg(null);
      queryClient.setQueryData(["autonomy-policy"], next);
    },
    onError: (err: Error) => setErrorMsg(err.message),
  });

  const connectMutation = useMutation({
    mutationFn: () => connectAllProfiles(false),
    onSuccess: (plan) => {
      setErrorMsg(null);
      setConnectPlan(plan);
    },
    onError: (err: Error) => setErrorMsg(err.message),
  });

  if (policyQuery.isLoading) {
    return (
      <p className="text-muted-foreground py-6 text-sm">
        Loading workspace autonomy controls...
      </p>
    );
  }

  if (policyQuery.isError || !policyQuery.data) {
    return (
      <p className="text-destructive py-6 text-sm">
        Unable to load workspace autonomy policy. Make sure you have staff access.
      </p>
    );
  }

  const { policy, can_manage: canManage } = policyQuery.data;
  const busy = saveMutation.isPending || killMutation.isPending;

  return (
    <div className="space-y-6" data-testid="autonomy-settings-page">
      <SettingsSection
        title="Autonomy, Pro/Max Tiers & Kill Switch"
        description="Control whether MomoBot holds every action for approval or runs under Full-Approval Autopilot with hard spend caps and an instant emergency stop."
      >
        {errorMsg && (
          <div
            role="alert"
            className="bg-destructive/10 text-destructive mb-3 rounded-lg px-3 py-2 text-xs"
          >
            {errorMsg}
          </div>
        )}

        {/* Emergency Kill Switch Banner */}
        <div
          className={cn(
            "mb-4 flex flex-wrap items-center justify-between gap-3 rounded-xl border p-4",
            policy.kill_switch_active
              ? "border-destructive bg-destructive/10"
              : "border-border bg-muted/30",
          )}
        >
          <div className="space-y-0.5">
            <div className="flex items-center gap-2 font-semibold">
              <AlertOctagonIcon
                className={cn(
                  "size-4",
                  policy.kill_switch_active
                    ? "text-destructive"
                    : "text-muted-foreground",
                )}
              />
              <span>
                Emergency Kill Switch:{" "}
                {policy.kill_switch_active ? "ACTIVE (All outbound halted)" : "Off"}
              </span>
            </div>
            <p className="text-muted-foreground text-xs">
              Halts every live publishing, GBP, social, and ads adapter immediately and pauses scheduled jobs.
            </p>
          </div>
          <Button
            type="button"
            variant={policy.kill_switch_active ? "outline" : "destructive"}
            size="sm"
            disabled={!canManage || busy}
            data-testid="autonomy-kill-switch-btn"
            onClick={() =>
              killMutation.mutate({
                active: !policy.kill_switch_active,
                reason: policy.kill_switch_active
                  ? "Cleared by workspace owner"
                  : "Manual emergency halt from Autonomy Settings",
              })
            }
          >
            {policy.kill_switch_active ? "Resume Operations" : "Activate Kill Switch"}
          </Button>
        </div>

        {/* Tier Selector */}
        <div className="space-y-2">
          <div className="text-sm font-semibold">Workspace Tier</div>
          <div className="grid gap-3 sm:grid-cols-3">
            {TIERS.map((item) => {
              const selected = policy.tier === item.id;
              return (
                <button
                  key={item.id}
                  type="button"
                  disabled={!canManage || busy}
                  data-testid={`autonomy-tier-${item.id}`}
                  onClick={() => saveMutation.mutate({ tier: item.id })}
                  className={cn(
                    "flex flex-col gap-1.5 rounded-lg border p-3.5 text-left transition-colors disabled:opacity-60",
                    selected
                      ? "border-primary bg-primary/5"
                      : "hover:bg-muted/50",
                  )}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-sm font-semibold">{item.name}</span>
                    <span className="text-primary text-xs font-semibold">
                      {item.price}
                    </span>
                  </div>
                  <p className="text-muted-foreground text-xs">{item.summary}</p>
                </button>
              );
            })}
          </div>
        </div>

        {/* View Mode + Execution Mode */}
        <div className="mt-4 grid gap-4 sm:grid-cols-2">
          <div className="rounded-lg border p-3.5">
            <div className="text-sm font-semibold">Interface View</div>
            <p className="text-muted-foreground mt-0.5 text-xs">
              Client View strips the workspace down to one clean ChatGPT-style bar, starter cards, and Approvals.
            </p>
            <div className="mt-3 flex gap-2">
              {(
                [
                  ["agency", "Agency View"],
                  ["client", "Client View (Simple)"],
                ] as Array<[ViewMode, string]>
              ).map(([mode, label]) => (
                <Button
                  key={mode}
                  type="button"
                  size="sm"
                  variant={policy.view_mode === mode ? "default" : "outline"}
                  disabled={!canManage || busy}
                  onClick={() => saveMutation.mutate({ view_mode: mode })}
                >
                  {label}
                </Button>
              ))}
            </div>
          </div>

          <div className="rounded-lg border p-3.5">
            <div className="flex items-center gap-1.5 text-sm font-semibold">
              <ShieldCheckIcon className="size-4 text-emerald-600" />
              Execution Mode
            </div>
            <p className="text-muted-foreground mt-0.5 text-xs">
              Approve First holds every action for a click. Full-Approval Autopilot executes allowlisted actions within hard caps.
            </p>
            <div className="mt-3 flex flex-wrap gap-2">
              {(
                [
                  ["approve_first", "Approve First"],
                  ["full_approval_autopilot", "Full-Approval Autopilot"],
                ] as Array<[ExecutionMode, string]>
              ).map(([mode, label]) => (
                <Button
                  key={mode}
                  type="button"
                  size="sm"
                  variant={policy.execution_mode === mode ? "default" : "outline"}
                  disabled={!canManage || busy}
                  data-testid={`autonomy-mode-${mode}`}
                  onClick={() => {
                    if (
                      mode === "full_approval_autopilot" &&
                      policy.execution_mode !== "full_approval_autopilot" &&
                      typeof window !== "undefined" &&
                      !window.confirm(
                        "Enable Full-Approval Autopilot? Allowlisted actions that cleanly pass fact-check will execute automatically within your workspace spend caps until halted by the Kill Switch.",
                      )
                    ) {
                      return;
                    }
                    saveMutation.mutate({
                      execution_mode: mode,
                      full_approval_granted: mode === "full_approval_autopilot",
                    });
                  }}
                >
                  {label}
                </Button>
              ))}
            </div>
          </div>
        </div>

        {/* Hard Ad Spend Caps */}
        <div className="mt-4 grid gap-3 rounded-lg border p-3.5 sm:grid-cols-3">
          <label className="space-y-1 text-xs font-medium">
            <span>Daily Ad Spend Cap (USD)</span>
            <Input
              type="number"
              min={0}
              max={5000}
              defaultValue={policy.daily_ad_spend_cap_usd}
              disabled={!canManage || busy}
              onBlur={(e) => {
                const val = Number(e.target.value);
                if (!Number.isNaN(val) && val !== policy.daily_ad_spend_cap_usd) {
                  saveMutation.mutate({ daily_ad_spend_cap_usd: val });
                }
              }}
            />
          </label>
          <label className="space-y-1 text-xs font-medium">
            <span>Monthly Ad Spend Cap (USD)</span>
            <Input
              type="number"
              min={0}
              max={50000}
              defaultValue={policy.monthly_ad_spend_cap_usd}
              disabled={!canManage || busy}
              onBlur={(e) => {
                const val = Number(e.target.value);
                if (!Number.isNaN(val) && val !== policy.monthly_ad_spend_cap_usd) {
                  saveMutation.mutate({ monthly_ad_spend_cap_usd: val });
                }
              }}
            />
          </label>
          <label className="space-y-1 text-xs font-medium">
            <span>Max Budget Move (%)</span>
            <Input
              type="number"
              min={0}
              max={50}
              defaultValue={policy.max_budget_delta_pct}
              disabled={!canManage || busy}
              onBlur={(e) => {
                const val = Number(e.target.value);
                if (!Number.isNaN(val) && val !== policy.max_budget_delta_pct) {
                  saveMutation.mutate({ max_budget_delta_pct: val });
                }
              }}
            />
          </label>
        </div>

        {/* Channel Scope Toggles */}
        <div className="mt-4 space-y-2">
          <div className="text-sm font-semibold">
            Enabled Channel Scope (synced with 17hats intake)
          </div>
          <div className="flex flex-wrap gap-2">
            {Object.entries(CHANNEL_LABELS).map(([key, label]) => {
              const enabled = Boolean(policy.enabled_channels[key]);
              return (
                <button
                  key={key}
                  type="button"
                  disabled={!canManage || busy}
                  onClick={() =>
                    saveMutation.mutate({
                      enabled_channels: { [key]: !enabled },
                    })
                  }
                  className={cn(
                    "rounded-full border px-3 py-1 text-xs font-medium transition-colors",
                    enabled
                      ? "border-primary bg-primary/10 text-primary"
                      : "border-border text-muted-foreground hover:bg-muted",
                  )}
                >
                  {enabled ? "ON · " : "OFF · "}
                  {label}
                </button>
              );
            })}
          </div>
        </div>

        {/* One-Prompt Connect All Profiles */}
        <div className="mt-5 rounded-xl border p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <div className="flex items-center gap-1.5 text-sm font-semibold">
                <PlugZapIcon className="size-4 text-[#155E86]" />
                One-Prompt Profile Connection Queue
              </div>
              <p className="text-muted-foreground text-xs">
                Inspect all in-scope Google, GBP, Meta, LinkedIn, TikTok, YouTube, Reddit, and Ads profiles in one click.
              </p>
            </div>
            <Button
              type="button"
              size="sm"
              disabled={connectMutation.isPending}
              data-testid="autonomy-connect-all-btn"
              onClick={() => connectMutation.mutate()}
            >
              {connectMutation.isPending
                ? "Checking profiles..."
                : "Check & Connect All Profiles"}
            </Button>
          </div>
          {connectPlan && (
            <div className="mt-3 space-y-2 text-xs">
              <div className="text-muted-foreground">
                Connected: <strong>{connectPlan.connected_count}</strong> /{" "}
                <strong>{connectPlan.total_in_scope}</strong> in-scope profiles (
                {connectPlan.pending_connect_count} ready to connect)
              </div>
              <div className="grid gap-2 sm:grid-cols-2">
                {connectPlan.profiles.map((p) => (
                  <div
                    key={p.id}
                    className="flex items-center justify-between gap-2 rounded-lg border px-2.5 py-2"
                  >
                    <div>
                      <div className="font-medium">{p.label}</div>
                      <div className="text-muted-foreground text-[11px]">
                        {p.connected ? "Connected" : p.owner_action}
                      </div>
                    </div>
                    {p.connected ? (
                      <CheckCircle2Icon className="size-4 shrink-0 text-emerald-600" />
                    ) : (
                      <a
                        href={p.connect_url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="text-primary inline-flex shrink-0 items-center gap-1 text-[11px] font-semibold hover:underline"
                      >
                        Connect <ExternalLinkIcon className="size-3" />
                      </a>
                    )}
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      </SettingsSection>
    </div>
  );
}
