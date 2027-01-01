"use client";

import { useQueryClient } from "@tanstack/react-query";
import {
  Briefcase,
  DollarSign,
  FileText,
  Layers,
  Linkedin,
  Plug,
  RefreshCw,
  ShieldCheck,
  TrendingUp,
  Webhook,
  X,
} from "lucide-react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import {
  useCallback,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
} from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { SidebarTrigger } from "@/components/ui/sidebar";
import { useIsClient, useIsRoleUnresolved } from "@/core/auth/AuthProvider";
import { toolsQueryKeys, useToolsOverview } from "@/core/tools/hooks";
import {
  isToolTab,
  TOOL_TABS,
  UPWORK_MIN_HOURLY_RATE_USD,
  type ToolTab,
} from "@/core/tools/types";
import { cn } from "@/lib/utils";

import { GhlToolPanel } from "./ghl-tool-panel";
import { LinkedInToolPanel } from "./linkedin-tool-panel";
import { PlaybooksToolPanel } from "./playbooks-tool-panel";
import { RfpToolPanel } from "./rfp-tool-panel";
import { UpworkToolPanel } from "./upwork-tool-panel";

function formatCurrency(value: number | undefined | null): string {
  const num = typeof value === "number" && Number.isFinite(value) ? value : 0;
  return new Intl.NumberFormat("en-US", {
    style: "currency",
    currency: "USD",
    maximumFractionDigits: 0,
  }).format(num);
}

function tabIcon(tab: ToolTab) {
  switch (tab) {
    case "linkedin":
      return <Linkedin className="size-4 shrink-0" aria-hidden="true" />;
    case "ghl":
      return <Webhook className="size-4 shrink-0" aria-hidden="true" />;
    case "rfp":
      return <FileText className="size-4 shrink-0" aria-hidden="true" />;
    case "upwork":
      return <Briefcase className="size-4 shrink-0" aria-hidden="true" />;
    case "playbooks":
      return <Layers className="size-4 shrink-0" aria-hidden="true" />;
  }
}

export function ToolsHub() {
  const searchParams = useSearchParams();
  const pathname = usePathname();
  const router = useRouter();
  const queryClient = useQueryClient();
  const tabBaseId = useId();
  const tabRefs = useRef<Record<ToolTab, HTMLButtonElement | null>>({
    linkedin: null,
    ghl: null,
    rfp: null,
    upwork: null,
    playbooks: null,
  });

  const isClient = useIsClient();
  const isRoleUnresolved = useIsRoleUnresolved();
  const canAccessPlaybooks = !isClient && !isRoleUnresolved;
  const visibleTabs = useMemo(
    () =>
      canAccessPlaybooks
        ? TOOL_TABS
        : TOOL_TABS.filter((tab) => tab.id !== "playbooks"),
    [canAccessPlaybooks],
  );

  const urlTabParam = searchParams.get("tab");
  const resolveAllowedTab = useCallback(
    (raw: string | null): ToolTab => {
      if (!isToolTab(raw)) return "linkedin";
      if (raw === "playbooks" && !canAccessPlaybooks) return "linkedin";
      return raw;
    },
    [canAccessPlaybooks],
  );
  const [activeTab, setActiveTab] = useState<ToolTab>(() =>
    resolveAllowedTab(urlTabParam),
  );
  const [notice, setNotice] = useState<string | null>(null);
  const noticeTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    if (isToolTab(urlTabParam)) {
      setActiveTab(resolveAllowedTab(urlTabParam));
    }
  }, [urlTabParam, resolveAllowedTab]);

  const effectiveTab: ToolTab =
    activeTab === "playbooks" && !canAccessPlaybooks ? "linkedin" : activeTab;

  useEffect(() => {
    return () => {
      if (noticeTimerRef.current) {
        clearTimeout(noticeTimerRef.current);
      }
    };
  }, []);

  const overviewQuery = useToolsOverview();
  const overview = overviewQuery.data;

  const handleNotify = useCallback((message: string) => {
    setNotice(message);
    if (noticeTimerRef.current) {
      clearTimeout(noticeTimerRef.current);
    }
    noticeTimerRef.current = setTimeout(() => {
      setNotice(null);
    }, 6500);
  }, []);

  const handleOpenTab = useCallback(
    (nextTab: ToolTab) => {
      const allowedTab =
        nextTab === "playbooks" && !canAccessPlaybooks ? "linkedin" : nextTab;
      setActiveTab(allowedTab);
      const params = new URLSearchParams(searchParams.toString());
      params.set("tab", allowedTab);
      const nextUrl = `${pathname || "/workspace/tools"}?${params.toString()}`;
      router.replace(nextUrl, { scroll: false });
      tabRefs.current[allowedTab]?.scrollIntoView?.({
        block: "nearest",
        inline: "nearest",
      });
    },
    [canAccessPlaybooks, pathname, router, searchParams],
  );

  const handleTabKeyDown = (
    event: KeyboardEvent<HTMLButtonElement>,
    index: number,
  ) => {
    const count = visibleTabs.length;
    let targetIndex: number | null = null;
    if (event.key === "ArrowRight") {
      targetIndex = (index + 1) % count;
    } else if (event.key === "ArrowLeft") {
      targetIndex = (index - 1 + count) % count;
    } else if (event.key === "Home") {
      targetIndex = 0;
    } else if (event.key === "End") {
      targetIndex = count - 1;
    }
    if (targetIndex === null) return;
    event.preventDefault();
    const targetTab = visibleTabs[targetIndex];
    if (targetTab) {
      tabRefs.current[targetTab.id]?.focus();
    }
  };

  const handleRefreshAll = () => {
    void queryClient.invalidateQueries({ queryKey: toolsQueryKeys.all });
    handleNotify("Refreshed MomoBot Tools overview and tool panels.");
  };

  const linkedinConnected = Boolean(overview?.linkedin?.connected);
  const ghlConnected = Boolean(overview?.ghl?.connected);
  const computedConnectedCount =
    overview?.connected_apis_count ??
    (linkedinConnected ? 1 : 0) + (ghlConnected ? 1 : 0);
  const totalApisCount = overview?.total_apis_count ?? 2;

  const weConnectSavings =
    overview?.linkedin?.we_connect_monthly_savings_usd ??
    overview?.linkedin?.monthly_savings_usd ??
    overview?.we_connect_monthly_savings_usd ??
    (overview?.linkedin?.seats_replaced ?? 1) * 79;

  const seatsReplaced = overview?.linkedin?.seats_replaced ?? 1;

  const rfpPipelineValue =
    overview?.rfp_pipeline_value_usd ??
    overview?.rfp?.pipeline_value_usd ??
    overview?.rfp?.total_value_usd ??
    0;

  const rfpMonthlyMrr =
    overview?.rfp?.projected_monthly_mrr_usd ??
    overview?.rfp?.pipeline_monthly_mrr_usd ??
    overview?.rfp?.monthly_mrr_usd ??
    0;

  const projectedUpworkMrr =
    overview?.projected_upwork_mrr_usd ??
    overview?.upwork?.projected_monthly_mrr_usd ??
    0;

  const upworkFloor = Math.max(
    UPWORK_MIN_HOURLY_RATE_USD,
    overview?.upwork_min_hourly_rate_usd ??
      overview?.upwork?.min_hourly_rate_usd ??
      UPWORK_MIN_HOURLY_RATE_USD,
  );

  const qualifiedUpworkGigs = overview?.upwork?.qualified_gigs ?? 0;
  const skippedBelowFloor =
    overview?.upwork?.below_floor_filtered ??
    overview?.upwork?.skipped_below_floor ??
    0;

  return (
    <main className="momentum-page flex h-full min-h-0 w-full min-w-0 flex-col overflow-x-hidden bg-background text-foreground motion-reduce:[&_*]:animate-none motion-reduce:[&_*]:transition-none">
      <header className="border-border bg-card/70 shrink-0 border-b px-4 py-4 backdrop-blur-sm md:px-6">
        <div className="mx-auto flex w-full max-w-7xl flex-wrap items-center justify-between gap-4">
          <div className="flex min-w-0 items-center gap-3">
            <SidebarTrigger className="min-h-11 min-w-11 md:hidden" />
            <div className="min-w-0 space-y-1">
              <div className="flex flex-wrap items-center gap-3">
                <img
                  src="/tools/brand/momentum-ai-logo-horizontal.svg"
                  alt="Momentum AI"
                  className="h-7 w-auto dark:hidden"
                />
                <img
                  src="/tools/brand/momentum-ai-logo-horizontal-dark.svg"
                  alt="Momentum AI"
                  className="hidden h-7 w-auto dark:block"
                />
                <Badge
                  variant="secondary"
                  className="border-border border text-xs font-medium"
                >
                  Tools Hub
                </Badge>
              </div>
              <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
                <h1 className="text-foreground text-xl font-semibold tracking-tight md:text-2xl">
                  MomoBot Tools
                </h1>
                <p className="text-muted-foreground text-sm">
                  {canAccessPlaybooks
                    ? "LinkedIn Dev API and outreach, GoHighLevel API v2, RFP builder, Upwork MRR engine, and Playbook Studio."
                    : "LinkedIn Dev API and outreach, GoHighLevel API v2, RFP builder, and Upwork MRR engine."}
                </p>
              </div>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <Badge
              variant="outline"
              className="border-border bg-background/80 hidden gap-1.5 px-2.5 py-1 text-xs sm:inline-flex"
            >
              <ShieldCheck
                className="size-3.5 text-emerald-600 dark:text-emerald-400"
                aria-hidden="true"
              />
              Encrypted Vault
            </Badge>
            <Button
              type="button"
              variant="outline"
              size="sm"
              className="min-h-10 gap-1.5"
              onClick={handleRefreshAll}
            >
              <RefreshCw className="size-4" aria-hidden="true" />
              <span>Refresh</span>
            </Button>
          </div>
        </div>
      </header>

      <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain">
        <div className="mx-auto flex w-full max-w-7xl flex-col gap-5 px-4 py-5 md:px-6">
          {notice && (
            <div
              role="status"
              aria-live="polite"
              className="border-border bg-card text-foreground flex items-center justify-between gap-3 rounded-lg border px-4 py-3 text-sm shadow-xs"
            >
              <span className="min-w-0 break-words">{notice}</span>
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className="h-8 w-8 shrink-0 p-0"
                aria-label="Dismiss notification"
                onClick={() => setNotice(null)}
              >
                <X className="size-4" aria-hidden="true" />
              </Button>
            </div>
          )}

          {overviewQuery.error && (
            <div
              role="alert"
              className="border-destructive/40 bg-destructive/10 text-foreground rounded-lg border px-4 py-3 text-sm"
            >
              Could not load live tools overview:{" "}
              {overviewQuery.error instanceof Error
                ? overviewQuery.error.message
                : "Unknown error"}
            </div>
          )}

          {/* Live Overview KPI Strip */}
          <section aria-label="Tools overview metrics">
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
              <div className="border-border bg-card rounded-xl border p-4 shadow-xs">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-muted-foreground text-xs font-medium tracking-wide uppercase">
                    We-Connect Monthly Savings
                  </span>
                  <DollarSign
                    className="size-4 text-emerald-600 dark:text-emerald-400"
                    aria-hidden="true"
                  />
                </div>
                <p className="text-foreground mt-2 text-2xl font-semibold tabular-nums">
                  {formatCurrency(weConnectSavings)}
                  <span className="text-muted-foreground text-sm font-normal">
                    /mo
                  </span>
                </p>
                <p className="text-muted-foreground mt-1 text-xs">
                  {seatsReplaced} {seatsReplaced === 1 ? "seat" : "seats"}{" "}
                  replaced ($79/seat/mo)
                </p>
              </div>

              <div className="border-border bg-card rounded-xl border p-4 shadow-xs">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-muted-foreground text-xs font-medium tracking-wide uppercase">
                    Connected APIs
                  </span>
                  <Plug
                    className="size-4 text-sky-600 dark:text-sky-400"
                    aria-hidden="true"
                  />
                </div>
                <p className="text-foreground mt-2 text-2xl font-semibold tabular-nums">
                  {computedConnectedCount}
                  <span className="text-muted-foreground text-sm font-normal">
                    {" "}
                    / {totalApisCount}
                  </span>
                </p>
                <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
                  <Badge
                    variant={linkedinConnected ? "default" : "outline"}
                    className="text-[11px]"
                  >
                    LinkedIn: {linkedinConnected ? "Live" : "Setup"}
                  </Badge>
                  <Badge
                    variant={ghlConnected ? "default" : "outline"}
                    className="text-[11px]"
                  >
                    GHL: {ghlConnected ? "Live" : "Setup"}
                  </Badge>
                </div>
              </div>

              <div className="border-border bg-card rounded-xl border p-4 shadow-xs">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-muted-foreground text-xs font-medium tracking-wide uppercase">
                    RFP Pipeline Value
                  </span>
                  <FileText
                    className="size-4 text-amber-600 dark:text-amber-400"
                    aria-hidden="true"
                  />
                </div>
                <p className="text-foreground mt-2 text-2xl font-semibold tabular-nums">
                  {formatCurrency(rfpPipelineValue)}
                </p>
                <p className="text-muted-foreground mt-1 text-xs">
                  {overview?.rfp?.total_rfps ?? 0} RFPs ·{" "}
                  {formatCurrency(rfpMonthlyMrr)}/mo MRR
                </p>
              </div>

              <div className="border-border bg-card rounded-xl border p-4 shadow-xs">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-muted-foreground text-xs font-medium tracking-wide uppercase">
                    Projected Upwork MRR
                  </span>
                  <TrendingUp
                    className="size-4 text-violet-600 dark:text-violet-400"
                    aria-hidden="true"
                  />
                </div>
                <div className="mt-2 flex flex-wrap items-baseline justify-between gap-2">
                  <p className="text-foreground text-2xl font-semibold tabular-nums">
                    {formatCurrency(projectedUpworkMrr)}
                    <span className="text-muted-foreground text-sm font-normal">
                      /mo
                    </span>
                  </p>
                  <Badge
                    variant="secondary"
                    className="border-emerald-600/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300 border text-[11px]"
                  >
                    ${upworkFloor}/hr floor
                  </Badge>
                </div>
                <p className="text-muted-foreground mt-1 text-xs">
                  {qualifiedUpworkGigs} qualified · {skippedBelowFloor} filtered
                  below ${upworkFloor}/hr
                </p>
              </div>
            </div>
          </section>

          {/* Single-row scrollable accessible tablist */}
          <div className="space-y-4">
            <div className="border-border border-b">
              <div
                role="tablist"
                aria-label="MomoBot Tools"
                className="flex flex-nowrap items-center gap-1 overflow-x-auto pb-px"
              >
                {visibleTabs.map((tab, index) => {
                  const selected = effectiveTab === tab.id;
                  const tabId = `${tabBaseId}-tab-${tab.id}`;
                  return (
                    <button
                      key={tab.id}
                      ref={(el) => {
                        tabRefs.current[tab.id] = el;
                      }}
                      id={tabId}
                      type="button"
                      role="tab"
                      aria-selected={selected}
                      aria-controls={`${tabBaseId}-panel`}
                      tabIndex={selected ? 0 : -1}
                      onClick={() => handleOpenTab(tab.id)}
                      onKeyDown={(e) => handleTabKeyDown(e, index)}
                      className={cn(
                        "focus-visible:ring-ring relative inline-flex min-h-11 shrink-0 items-center gap-2 rounded-t-md px-4 py-2.5 text-sm font-medium whitespace-nowrap transition-colors focus-visible:ring-2 focus-visible:outline-none",
                        selected
                          ? "text-foreground after:border-primary after:absolute after:inset-x-0 after:bottom-0 after:border-b-[3px] after:content-['']"
                          : "text-muted-foreground hover:text-foreground hover:bg-muted/50",
                      )}
                    >
                      {tabIcon(tab.id)}
                      <span>{tab.label}</span>
                    </button>
                  );
                })}
              </div>
            </div>

            <div
              id={`${tabBaseId}-panel`}
              role="tabpanel"
              tabIndex={0}
              aria-labelledby={`${tabBaseId}-tab-${effectiveTab}`}
              className="min-w-0"
            >
              {effectiveTab === "linkedin" && (
                <LinkedInToolPanel
                  onNotify={handleNotify}
                  onOpenTab={handleOpenTab}
                />
              )}
              {effectiveTab === "ghl" && (
                <GhlToolPanel
                  onNotify={handleNotify}
                  onOpenTab={handleOpenTab}
                />
              )}
              {effectiveTab === "rfp" && (
                <RfpToolPanel
                  onNotify={handleNotify}
                  onOpenTab={handleOpenTab}
                />
              )}
              {effectiveTab === "upwork" && (
                <UpworkToolPanel
                  onNotify={handleNotify}
                  onOpenTab={handleOpenTab}
                />
              )}
              {effectiveTab === "playbooks" && canAccessPlaybooks && (
                <PlaybooksToolPanel
                  onNotify={handleNotify}
                  onOpenTab={handleOpenTab}
                />
              )}
            </div>
          </div>
        </div>
      </div>
    </main>
  );
}
