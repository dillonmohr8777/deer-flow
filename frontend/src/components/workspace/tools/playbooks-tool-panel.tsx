"use client";

import {
  AlertTriangle,
  CheckCircle2,
  ClipboardCheck,
  Copy,
  Download,
  FileText,
  Layers,
  Lock,
  Play,
  ShieldAlert,
  ShieldCheck,
  Trash2,
  Unlock,
} from "lucide-react";
import { useSearchParams } from "next/navigation";
import {
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type FormEvent,
  type KeyboardEvent,
} from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { writeTextToClipboard } from "@/core/clipboard";
import {
  useCreateFastQuote,
  useCreateTeardownSow,
  useCreateWhaleBrief,
  useDeleteOpsAccount,
  useDeleteWhaleBrief,
  useEvaluateGrillMe,
  useGeneratePartnerPulse,
  usePlaybooksState,
  useRecordShipGateSignoff,
  useRunShipGate,
  useRunShowrunnerPreflight,
  useSetSandboxIsolation,
  useUpsertOpsAccount,
} from "@/core/tools/hooks";
import type {
  FastQuoteRecord,
  GrillSessionRecord,
  PartnerPulseRecord,
  PlaybookRoleTab,
  ShipGateReport,
  ShowrunnerPreflightReport,
  TeardownSowRecord,
  ToolPanelProps,
  WhaleBriefRecord,
} from "@/core/tools/types";
import { cn } from "@/lib/utils";

const ROLE_TABS: readonly {
  id: PlaybookRoleTab;
  label: string;
  subtitle: string;
}[] = [
  {
    id: "sales",
    label: "Sales: Whale Brief & Quotes",
    subtitle: "Whale Brief, Deal Grill Me, and Locked-Tier Fast Quote",
  },
  {
    id: "showrunner",
    label: "Showrunner: Max Sandbox",
    subtitle: "30-Min Preflight, 3 Golden Demos + Cached Replay, Teardown-to-SOW",
  },
  {
    id: "ops",
    label: "Ops Desk: Pulse & Ship Gate",
    subtitle: "Account Pulse, Blunt Ship Gate QA, Partner Pulse 1-Pager, SOP Grill",
  },
];

function isRoleTab(val: string | null): val is PlaybookRoleTab {
  return val === "sales" || val === "showrunner" || val === "ops";
}

function sanitizeDownloadFilename(filename: string): string {
  const cleaned = filename
    .replace(/[^A-Za-z0-9._-]+/g, "-")
    .replace(/^-+|-+$/g, "");
  return cleaned || "playbook-artifact.html";
}

function downloadHtmlArtifact(filename: string, htmlContent: string) {
  // Always use application/octet-stream so browsers never render user-entered HTML same-origin.
  const blob = new Blob([htmlContent], { type: "application/octet-stream" });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = sanitizeDownloadFilename(filename);
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

type StrictNumberResult =
  | { ok: true; value: number | null }
  | { ok: false; error: string };

const STRICT_DECIMAL_RE = /^-?\d+(?:\.\d+)?$/;

function parseStrictNumber(
  raw: string,
  opts: {
    label: string;
    required?: boolean;
    integer?: boolean;
    min: number;
    max: number;
  },
): StrictNumberResult {
  const trimmed = raw.trim();
  if (!trimmed) {
    if (opts.required) {
      return { ok: false, error: `${opts.label} is required.` };
    }
    return { ok: true, value: null };
  }
  if (!STRICT_DECIMAL_RE.test(trimmed)) {
    return {
      ok: false,
      error: `${opts.label} must be a plain decimal number.`,
    };
  }
  const num = Number(trimmed);
  if (!Number.isFinite(num)) {
    return {
      ok: false,
      error: `${opts.label} must be a finite number.`,
    };
  }
  if (opts.integer && !Number.isInteger(num)) {
    return {
      ok: false,
      error: `${opts.label} must be a whole number.`,
    };
  }
  if (num < opts.min || num > opts.max) {
    return {
      ok: false,
      error: `${opts.label} must be between ${opts.min.toLocaleString()} and ${opts.max.toLocaleString()}.`,
    };
  }
  return { ok: true, value: num };
}

function formatLocalIsoDate(): string {
  const now = new Date();
  const y = now.getFullYear();
  const m = String(now.getMonth() + 1).padStart(2, "0");
  const d = String(now.getDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

function statusBadgeVariant(
  status: string,
): "default" | "secondary" | "destructive" | "outline" {
  switch (status) {
    case "PASS":
    case "GREEN":
    case "READY":
    case "ON_SHEET_READY":
    case "GREEN_READY_TO_PRESENT":
      return "default";
    case "FAIL":
    case "RED":
    case "BLOCKED":
    case "HOLD":
    case "RED_FIX_BEFORE_SHOW":
    case "NEEDS_LEADERSHIP_APPROVAL":
      return "destructive";
    case "WARN":
    case "YELLOW":
    case "FIX_GAPS":
    case "FIX_REQUIRED":
      return "secondary";
    default:
      return "outline";
  }
}

export function PlaybooksToolPanel({ onNotify, onOpenTab }: ToolPanelProps) {
  const searchParams = useSearchParams();
  const roleParam = searchParams.get("role");
  const [roleTab, setRoleTab] = useState<PlaybookRoleTab>(
    isRoleTab(roleParam) ? roleParam : "sales",
  );
  const tabBaseId = useId();
  const roleRefs = useRef<Record<PlaybookRoleTab, HTMLButtonElement | null>>({
    sales: null,
    showrunner: null,
    ops: null,
  });

  useEffect(() => {
    if (isRoleTab(roleParam)) {
      setRoleTab(roleParam);
    }
  }, [roleParam]);

  const stateQuery = usePlaybooksState();
  const state = stateQuery.data;

  // Mutations
  const createWhaleBrief = useCreateWhaleBrief();
  const deleteWhaleBrief = useDeleteWhaleBrief();
  const evaluateGrillMe = useEvaluateGrillMe();
  const createFastQuote = useCreateFastQuote();
  const runPreflight = useRunShowrunnerPreflight();
  const setSandboxLock = useSetSandboxIsolation();
  const createTeardown = useCreateTeardownSow();
  const upsertAccount = useUpsertOpsAccount();
  const deleteAccount = useDeleteOpsAccount();
  const runShipGate = useRunShipGate();
  const recordShipGateSignoff = useRecordShipGateSignoff();
  const generatePartnerPulse = useGeneratePartnerPulse();

  // Suite A: Sales form states
  const [wbTarget, setWbTarget] = useState("");
  const [wbUrl, setWbUrl] = useState("");
  const [wbTrack, setWbTrack] = useState("doj_wcag_2027");
  const [wbContact, setWbContact] = useState("");
  const [wbRole, setWbRole] = useState("");
  const [wbNotes, setWbNotes] = useState("");
  const [activeBrief, setActiveBrief] = useState<WhaleBriefRecord | null>(null);

  const [dealSubject, setDealSubject] = useState("");
  const [dealAnswers, setDealAnswers] = useState<Record<string, string>>({});
  const [dealNotes, setDealNotes] = useState("");
  const [activeDealGrill, setActiveDealGrill] =
    useState<GrillSessionRecord | null>(null);

  const [fqProspect, setFqProspect] = useState("");
  const [fqTier, setFqTier] = useState("growth_ai_ops");
  const [fqSeats, setFqSeats] = useState("1");
  const [fqTerm, setFqTerm] = useState("6");
  const [fqMonthly, setFqMonthly] = useState("2000");
  const [fqSetup, setFqSetup] = useState("3000");
  const [fqTrigger, setFqTrigger] = useState("");
  const [fqCustomScope, setFqCustomScope] = useState("");
  const [fqError, setFqError] = useState<string | null>(null);
  const [activeQuote, setActiveQuote] = useState<FastQuoteRecord | null>(null);

  // Suite B: Showrunner form states
  const [srSessionName, setSrSessionName] = useState(
    "Weekly Momo Sandbox Workshop",
  );
  const [activePreflight, setActivePreflight] =
    useState<ShowrunnerPreflightReport | null>(null);
  const [openReplayId, setOpenReplayId] = useState<string | null>(null);

  const [tdProspect, setTdProspect] = useState("");
  const [tdUrl, setTdUrl] = useState("");
  const [tdWorkflow, setTdWorkflow] = useState("");
  const [tdFee, setTdFee] = useState("3500");
  const [tdError, setTdError] = useState<string | null>(null);
  const [activeTeardown, setActiveTeardown] =
    useState<TeardownSowRecord | null>(null);

  // Suite C: Ops Desk form states
  const [accName, setAccName] = useState("");
  const [accOwner, setAccOwner] = useState("");
  const [accMrr, setAccMrr] = useState("");
  const [accSlackHours, setAccSlackHours] = useState("");
  const [accOverdue, setAccOverdue] = useState("");
  const [accRevisions, setAccRevisions] = useState("");
  const [accRenewalDays, setAccRenewalDays] = useState("");
  const [accOnboarding, setAccOnboarding] = useState("unknown");
  const [accKpiSent, setAccKpiSent] = useState("unknown");
  const [accRequiredCc, setAccRequiredCc] = useState("");
  const [accError, setAccError] = useState<string | null>(null);

  const [sgClient, setSgClient] = useState("");
  const [sgTitle, setSgTitle] = useState("");
  const [sgCc, setSgCc] = useState("");
  const [sgDraft, setSgDraft] = useState("");
  const [activeShipGate, setActiveShipGate] = useState<ShipGateReport | null>(
    null,
  );
  const [humanTicks, setHumanTicks] = useState<Record<string, boolean>>({});

  const [ppWeek, setPpWeek] = useState("");
  const [ppCapacity, setPpCapacity] = useState("");
  const [ppDecisions, setPpDecisions] = useState("");
  const [activePartnerPulse, setActivePartnerPulse] =
    useState<PartnerPulseRecord | null>(null);

  const [sopSubject, setSopSubject] = useState("");
  const [sopAnswers, setSopAnswers] = useState<Record<string, string>>({});
  const [activeSopGrill, setActiveSopGrill] =
    useState<GrillSessionRecord | null>(null);

  useEffect(() => {
    setPpWeek((prev) => prev || formatLocalIsoDate());
  }, []);

  useEffect(() => {
    const tracks = state?.tracks;
    if (tracks?.length && !tracks.some((t) => t.id === wbTrack)) {
      setWbTrack(tracks[0]!.id);
    }
  }, [state?.tracks, wbTrack]);

  useEffect(() => {
    const tiers = state?.quote_tiers;
    if (tiers?.length && !tiers.some((t) => t.id === fqTier)) {
      const first = tiers[0]!;
      setFqTier(first.id);
      setFqMonthly(String(first.default_monthly_usd));
      setFqSetup(String(first.default_setup_usd));
      setFqSeats(String(first.min_seats));
    }
  }, [state?.quote_tiers, fqTier]);

  const displayedBrief = activeBrief ?? state?.whale_briefs?.[0] ?? null;
  const displayedPreflight =
    activePreflight ?? state?.showrunner?.last_preflight ?? null;
  const displayedQuote = activeQuote ?? state?.quotes?.[0] ?? null;
  const displayedTeardown = activeTeardown ?? state?.teardowns?.[0] ?? null;
  const displayedShipGate = useMemo(() => {
    if (activeShipGate) {
      const refreshed = state?.ship_gate_runs?.find(
        (r) => r.id === activeShipGate.id,
      );
      return refreshed ?? activeShipGate;
    }
    return state?.ship_gate_runs?.[0] ?? null;
  }, [activeShipGate, state?.ship_gate_runs]);
  const displayedPartnerPulse =
    activePartnerPulse ?? state?.partner_pulses?.[0] ?? null;

  // Never fail open while state is loading, refetching, or errored.
  const sandboxLocked: boolean | null =
    stateQuery.error || !state?.showrunner
      ? null
      : state.showrunner.sandbox_isolation_locked;
  const sandboxBusy =
    sandboxLocked === null ||
    stateQuery.isLoading ||
    stateQuery.isFetching ||
    Boolean(stateQuery.error) ||
    setSandboxLock.isPending ||
    runPreflight.isPending;

  useEffect(() => {
    if (!displayedShipGate) return;
    const savedRows = displayedShipGate.signed_off_rows ?? [];
    setHumanTicks((prev) => {
      const next: Record<string, boolean> = {};
      for (const row of displayedShipGate.rows) {
        if (!row.requires_human_tick) continue;
        const key = `${displayedShipGate.id}:${row.id}`;
        next[key] =
          savedRows.includes(row.id) || Boolean(prev[key]);
      }
      return next;
    });
  }, [displayedShipGate]);

  const shipGateHasFail = Boolean(
    displayedShipGate &&
      (displayedShipGate.verdict === "BLOCKED" ||
        displayedShipGate.rows.some((row) => row.status === "FAIL")),
  );

  const requiredTickRows = useMemo(
    () =>
      displayedShipGate
        ? displayedShipGate.rows.filter((row) => row.requires_human_tick)
        : [],
    [displayedShipGate],
  );

  const checkedRowIds = useMemo(() => {
    if (!displayedShipGate) return [];
    return requiredTickRows
      .filter((row) => Boolean(humanTicks[`${displayedShipGate.id}:${row.id}`]))
      .map((row) => row.id);
  }, [displayedShipGate, requiredTickRows, humanTicks]);

  const pendingHumanTicks = requiredTickRows.length - checkedRowIds.length;

  const shipGateServerCleared = Boolean(
    displayedShipGate &&
      !shipGateHasFail &&
      (displayedShipGate.verdict === "PASS" ||
        Boolean(displayedShipGate.signed_off_at)),
  );

  const handleRoleKeyDown = (
    event: KeyboardEvent<HTMLButtonElement>,
    index: number,
  ) => {
    const count = ROLE_TABS.length;
    let nextIdx: number | null = null;
    if (event.key === "ArrowRight") nextIdx = (index + 1) % count;
    else if (event.key === "ArrowLeft") nextIdx = (index - 1 + count) % count;
    else if (event.key === "Home") nextIdx = 0;
    else if (event.key === "End") nextIdx = count - 1;
    if (nextIdx === null) return;
    event.preventDefault();
    const target = ROLE_TABS[nextIdx];
    if (target) {
      setRoleTab(target.id);
      roleRefs.current[target.id]?.focus();
    }
  };

  const handleCopy = async (text: string, label: string) => {
    const ok = await writeTextToClipboard(text);
    onNotify?.(ok ? `Copied ${label} to clipboard.` : `Could not copy ${label}.`);
  };

  const handleTierChange = (nextTierId: string) => {
    setFqTier(nextTierId);
    const tier = state?.quote_tiers?.find((t) => t.id === nextTierId);
    if (tier) {
      setFqMonthly(String(tier.default_monthly_usd));
      setFqSetup(String(tier.default_setup_usd));
      setFqSeats(String(tier.min_seats));
    }
  };

  const handleWhaleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    try {
      const created = await createWhaleBrief.mutateAsync({
        target_name: wbTarget,
        website_url: wbUrl,
        track_id: wbTrack,
        contact_name: wbContact,
        contact_role: wbRole,
        observed_notes: wbNotes,
      });
      setActiveBrief(created);
      setWbTarget("");
      setWbUrl("");
      setWbContact("");
      setWbRole("");
      setWbNotes("");
      onNotify?.(`Whale Brief generated for ${created.target_name}.`);
    } catch (err) {
      onNotify?.(
        err instanceof Error ? err.message : "Could not generate Whale Brief.",
      );
    }
  };

  const handleDealGrillSubmit = async (e: FormEvent) => {
    e.preventDefault();
    try {
      const res = await evaluateGrillMe.mutateAsync({
        mode: "deal",
        subject: dealSubject,
        answers: dealAnswers,
        custom_notes: dealNotes,
      });
      setActiveDealGrill(res);
      onNotify?.(
        `Deal Grill Me scored ${res.score}/100 (${res.verdict}) for ${res.subject}.`,
      );
    } catch (err) {
      onNotify?.(
        err instanceof Error ? err.message : "Could not evaluate Deal Grill Me.",
      );
    }
  };

  const handleFastQuoteSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setFqError(null);
    const seatsRes = parseStrictNumber(fqSeats, {
      label: "Seats",
      required: true,
      integer: true,
      min: 1,
      max: 500,
    });
    if (!seatsRes.ok) {
      setFqError(seatsRes.error);
      return;
    }
    const termRes = parseStrictNumber(fqTerm, {
      label: "Months",
      required: true,
      integer: true,
      min: 1,
      max: 36,
    });
    if (!termRes.ok) {
      setFqError(termRes.error);
      return;
    }
    const monthlyRes = parseStrictNumber(fqMonthly, {
      label: "Monthly ($)",
      required: true,
      min: 0,
      max: 10_000_000,
    });
    if (!monthlyRes.ok) {
      setFqError(monthlyRes.error);
      return;
    }
    const setupRes = parseStrictNumber(fqSetup, {
      label: "Setup ($)",
      required: true,
      min: 0,
      max: 10_000_000,
    });
    if (!setupRes.ok) {
      setFqError(setupRes.error);
      return;
    }
    try {
      const res = await createFastQuote.mutateAsync({
        prospect_name: fqProspect,
        tier_id: fqTier,
        seats: seatsRes.value!,
        term_months: termRes.value!,
        monthly_usd: monthlyRes.value!,
        setup_usd: setupRes.value!,
        core_trigger: fqTrigger,
        custom_scope: fqCustomScope,
      });
      setActiveQuote(res);
      onNotify?.(
        res.approval_status === "NEEDS_LEADERSHIP_APPROVAL"
          ? `Quote drafted for ${res.prospect_name} with off-sheet escalation flagged.`
          : `On-sheet Fast Quote ready for ${res.prospect_name}.`,
      );
    } catch (err) {
      const msg =
        err instanceof Error ? err.message : "Could not generate Fast Quote.";
      setFqError(msg);
      onNotify?.(msg);
    }
  };

  const handleRunPreflight = async () => {
    if (sandboxBusy) return;
    try {
      const res = await runPreflight.mutateAsync({
        session_name: srSessionName,
      });
      setActivePreflight(res);
      onNotify?.(
        res.verdict === "GREEN_READY_TO_PRESENT"
          ? "Showrunner preflight GREEN: automated checks passed; complete manual screen-share check before sharing."
          : "Showrunner preflight RED: lock Sandbox Isolation before screen-sharing.",
      );
    } catch (err) {
      onNotify?.(
        err instanceof Error ? err.message : "Showrunner preflight failed.",
      );
    }
  };

  const handleToggleSandboxLock = async () => {
    if (sandboxLocked === null || sandboxBusy) return;
    try {
      const next = !sandboxLocked;
      await setSandboxLock.mutateAsync(next);
      onNotify?.(
        next
          ? "Sandbox Isolation Lock enabled (public & synthetic data only)."
          : "Warning: Sandbox Isolation Lock turned off.",
      );
    } catch (err) {
      onNotify?.(
        err instanceof Error ? err.message : "Could not update Sandbox Lock.",
      );
    }
  };

  const handleTeardownSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setTdError(null);
    const feeRes = parseStrictNumber(tdFee, {
      label: "2-Week Sprint Fee ($)",
      required: true,
      min: 0,
      max: 10_000_000,
    });
    if (!feeRes.ok) {
      setTdError(feeRes.error);
      return;
    }
    try {
      const res = await createTeardown.mutateAsync({
        prospect_name: tdProspect,
        website_url: tdUrl,
        workflow_summary: tdWorkflow,
        sprint_fee_usd: feeRes.value!,
      });
      setActiveTeardown(res);
      onNotify?.(
        res.requires_engineering_signoff
          ? `Teardown SOW created for ${res.prospect_name} (${res.scope_flags.length} scope-creep flags).`
          : `Bounded 2-week Teardown SOW created for ${res.prospect_name}.`,
      );
    } catch (err) {
      const msg =
        err instanceof Error ? err.message : "Could not build Teardown SOW.";
      setTdError(msg);
      onNotify?.(msg);
    }
  };

  const handleAccountSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setAccError(null);
    const mrrRes = parseStrictNumber(accMrr, {
      label: "Retainer ($/mo)",
      min: 0,
      max: 10_000_000,
    });
    if (!mrrRes.ok) {
      setAccError(mrrRes.error);
      return;
    }
    const slackRes = parseStrictNumber(accSlackHours, {
      label: "Slack Latency (hrs)",
      min: 0,
      max: 8760,
    });
    if (!slackRes.ok) {
      setAccError(slackRes.error);
      return;
    }
    const overdueRes = parseStrictNumber(accOverdue, {
      label: "Overdue Tasks",
      integer: true,
      min: 0,
      max: 10_000,
    });
    if (!overdueRes.ok) {
      setAccError(overdueRes.error);
      return;
    }
    const revRes = parseStrictNumber(accRevisions, {
      label: "Revision Loops",
      integer: true,
      min: 0,
      max: 10_000,
    });
    if (!revRes.ok) {
      setAccError(revRes.error);
      return;
    }
    const renewalRes = parseStrictNumber(accRenewalDays, {
      label: "Renewal Days",
      integer: true,
      min: 0,
      max: 3650,
    });
    if (!renewalRes.ok) {
      setAccError(renewalRes.error);
      return;
    }
    try {
      const toOptBool = (val: string) =>
        val === "yes" ? true : val === "no" ? false : null;
      const saved = await upsertAccount.mutateAsync({
        name: accName,
        owner: accOwner,
        monthly_retainer_usd: mrrRes.value,
        slack_response_hours: slackRes.value,
        overdue_tasks: overdueRes.value,
        revision_loops: revRes.value,
        renewal_days: renewalRes.value,
        onboarding_complete: toOptBool(accOnboarding),
        kpi_report_sent: toOptBool(accKpiSent),
        required_cc: accRequiredCc,
      });
      setAccName("");
      setAccOwner("");
      setAccMrr("");
      setAccSlackHours("");
      setAccOverdue("");
      setAccRevisions("");
      setAccRenewalDays("");
      setAccOnboarding("unknown");
      setAccKpiSent("unknown");
      setAccRequiredCc("");
      onNotify?.(
        `Saved ${saved.name} to Account Pulse (${saved.status}).`,
      );
    } catch (err) {
      const msg =
        err instanceof Error ? err.message : "Could not save account.";
      setAccError(msg);
      onNotify?.(msg);
    }
  };

  const handleDeleteWhaleBrief = async (briefId: string) => {
    try {
      await deleteWhaleBrief.mutateAsync(briefId);
      setActiveBrief(null);
      onNotify?.("Deleted Whale Brief.");
    } catch (err) {
      onNotify?.(
        err instanceof Error ? err.message : "Could not delete Whale Brief.",
      );
    }
  };

  const handleDeleteOpsAccount = async (accountId: string, name: string) => {
    try {
      await deleteAccount.mutateAsync(accountId);
      onNotify?.(`Removed ${name} from Account Pulse.`);
    } catch (err) {
      onNotify?.(
        err instanceof Error ? err.message : `Could not remove ${name}.`,
      );
    }
  };

  const handleShipGateSubmit = async (e: FormEvent) => {
    e.preventDefault();
    try {
      const res = await runShipGate.mutateAsync({
        target_client: sgClient,
        deliverable_title: sgTitle || "Client Deliverable",
        draft_text: sgDraft,
        cc_list: sgCc,
      });
      setActiveShipGate(res);
      setHumanTicks({});
      onNotify?.(
        `Ship Gate inspection complete: ${res.verdict} (${res.catches} catches).`,
      );
    } catch (err) {
      onNotify?.(
        err instanceof Error ? err.message : "Ship Gate inspection failed.",
      );
    }
  };

  const handleSaveShipGateSignoff = async () => {
    if (!displayedShipGate || shipGateHasFail) return;
    try {
      const updated = await recordShipGateSignoff.mutateAsync({
        runId: displayedShipGate.id,
        checkedRowIds,
      });
      setActiveShipGate(updated);
      onNotify?.(
        updated.signed_off_at
          ? `Human sign-off saved for ${updated.target_client}.`
          : `Saved partial review progress for ${updated.target_client}.`,
      );
    } catch (err) {
      onNotify?.(
        err instanceof Error ? err.message : "Could not save human sign-off.",
      );
    }
  };

  const handlePartnerPulseSubmit = async (e: FormEvent) => {
    e.preventDefault();
    try {
      const res = await generatePartnerPulse.mutateAsync({
        week_label: ppWeek,
        capacity_note: ppCapacity,
        decisions_needed: ppDecisions,
      });
      setActivePartnerPulse(res);
      onNotify?.(`Friday Partner Pulse drafted for ${res.week_label}.`);
    } catch (err) {
      onNotify?.(
        err instanceof Error ? err.message : "Could not generate Partner Pulse.",
      );
    }
  };

  const handleSopGrillSubmit = async (e: FormEvent) => {
    e.preventDefault();
    try {
      const res = await evaluateGrillMe.mutateAsync({
        mode: "sop",
        subject: sopSubject,
        answers: sopAnswers,
      });
      setActiveSopGrill(res);
      onNotify?.(
        `SOP Grill scored ${res.score}/100 (${res.verdict}) for ${res.subject}.`,
      );
    } catch (err) {
      onNotify?.(
        err instanceof Error ? err.message : "Could not run SOP Grill.",
      );
    }
  };

  return (
    <div className="space-y-5">
      {/* Studio Header & Role Sub-Tablist */}
      <div className="border-border bg-card rounded-xl border p-4 shadow-xs">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <Layers className="text-primary size-4" aria-hidden="true" />
              <h2 className="text-foreground text-base font-semibold">
                Playbook Studio (Easy Mode)
              </h2>
              <Badge variant="outline" className="text-xs">
                Zero CLI · Slash Skills: /whale-brief · /grill-me · /be-ambitious · /ship-gate
              </Badge>
            </div>
            <p className="text-muted-foreground text-sm">
              Pick your role workspace below. Every workflow enforces missing != zero, locked price floors, and human approval before external sends.
            </p>
          </div>
          {state?.metrics && (
            <div className="flex flex-wrap gap-2 text-xs">
              <Badge variant="secondary">
                {state.metrics.whale_briefs_count} Whale Briefs
              </Badge>
              <Badge variant="secondary">
                {state.metrics.showrunner_preflights_count} Showrunner Checks
              </Badge>
              <Badge variant="secondary">
                {state.metrics.ship_gate_catches_count} QA Catches
              </Badge>
            </div>
          )}
        </div>

        <div
          role="tablist"
          aria-label="Playbook Studio role suites"
          className="border-border mt-4 flex flex-nowrap gap-1 overflow-x-auto border-b pb-px"
        >
          {ROLE_TABS.map((tab, idx) => {
            const selected = roleTab === tab.id;
            return (
              <button
                key={tab.id}
                ref={(el) => {
                  roleRefs.current[tab.id] = el;
                }}
                id={`${tabBaseId}-role-${tab.id}`}
                type="button"
                role="tab"
                aria-selected={selected}
                aria-controls={
                  selected ? `${tabBaseId}-role-panel-${tab.id}` : undefined
                }
                tabIndex={selected ? 0 : -1}
                onClick={() => setRoleTab(tab.id)}
                onKeyDown={(e) => handleRoleKeyDown(e, idx)}
                className={cn(
                  "focus-visible:ring-ring relative inline-flex min-h-11 shrink-0 items-center gap-2 rounded-t-md px-4 py-2 text-sm font-medium whitespace-nowrap transition-colors focus-visible:ring-2 focus-visible:outline-none",
                  selected
                    ? "text-foreground after:border-primary after:absolute after:inset-x-0 after:bottom-0 after:border-b-[3px] after:content-['']"
                    : "text-muted-foreground hover:text-foreground hover:bg-muted/50",
                )}
              >
                <span>{tab.label}</span>
              </button>
            );
          })}
        </div>
      </div>

      {stateQuery.error && (
        <div
          role="alert"
          className="border-destructive/40 bg-destructive/10 text-foreground rounded-lg border px-4 py-3 text-sm"
        >
          Could not load Playbook Studio state:{" "}
          {stateQuery.error instanceof Error
            ? stateQuery.error.message
            : "Unknown error"}
        </div>
      )}

      {/* ================================================================= */}
      {/* ROLE 1: SALES (Whale Brief, Deal Grill Me, Fast Quote)            */}
      {/* ================================================================= */}
      {roleTab === "sales" && (
        <div
          id={`${tabBaseId}-role-panel-sales`}
          role="tabpanel"
          tabIndex={0}
          aria-labelledby={`${tabBaseId}-role-sales`}
          className="space-y-6"
        >
          {/* Card 1: Whale Brief */}
          <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
            <form
              onSubmit={handleWhaleSubmit}
              aria-labelledby={`${tabBaseId}-wb-heading`}
              className="border-border bg-card space-y-4 rounded-xl border p-5 shadow-xs lg:col-span-5"
            >
              <div>
                <h3
                  id={`${tabBaseId}-wb-heading`}
                  className="text-foreground text-base font-semibold"
                >
                  1. Whale Brief (1-Page Pre-Call Battlecard)
                </h3>
                <p className="text-muted-foreground mt-1 text-xs">
                  Fill 3 fields to build a verified statutory/bleed battlecard with 4 parallel tracks and Silent Pass-2 upgrade.
                </p>
              </div>

              <div className="space-y-1.5">
                <label
                  htmlFor={`${tabBaseId}-wb-target`}
                  className="text-foreground block text-xs font-medium"
                >
                  Organization / Prospect Name *
                </label>
                <input
                  id={`${tabBaseId}-wb-target`}
                  type="text"
                  required
                  value={wbTarget}
                  onChange={(e) => setWbTarget(e.target.value)}
                  placeholder="Example County DMO"
                  className="border-input bg-background text-foreground min-h-11 w-full rounded-md border px-3 py-2 text-sm"
                />
              </div>

              <div className="space-y-1.5">
                <label
                  htmlFor={`${tabBaseId}-wb-url`}
                  className="text-foreground block text-xs font-medium"
                >
                  Website Domain or URL
                </label>
                <input
                  id={`${tabBaseId}-wb-url`}
                  type="text"
                  autoCorrect="off"
                  autoCapitalize="none"
                  spellCheck={false}
                  value={wbUrl}
                  onChange={(e) => setWbUrl(e.target.value)}
                  placeholder="https://agency-demo.example"
                  className="border-input bg-background text-foreground min-h-11 w-full rounded-md border px-3 py-2 text-sm"
                />
              </div>

              <div className="space-y-1.5">
                <label
                  htmlFor={`${tabBaseId}-wb-track`}
                  className="text-foreground block text-xs font-medium"
                >
                  Whale Signal Track *
                </label>
                <select
                  id={`${tabBaseId}-wb-track`}
                  value={wbTrack}
                  onChange={(e) => setWbTrack(e.target.value)}
                  className="border-input bg-background text-foreground min-h-11 w-full rounded-md border px-3 py-2 text-sm"
                >
                  {(state?.tracks ?? []).map((t) => (
                    <option key={t.id} value={t.id}>
                      {t.label}
                    </option>
                  ))}
                  {!state?.tracks?.length && (
                    <option value="doj_wcag_2027">
                      DOJ ADA Title II WCAG 2.1 AA Compliance
                    </option>
                  )}
                </select>
              </div>

              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <div className="space-y-1.5">
                  <label
                    htmlFor={`${tabBaseId}-wb-contact`}
                    className="text-foreground block text-xs font-medium"
                  >
                    Buyer Name (optional)
                  </label>
                  <input
                    id={`${tabBaseId}-wb-contact`}
                    type="text"
                    value={wbContact}
                    onChange={(e) => setWbContact(e.target.value)}
                    placeholder="Alex Morgan"
                    className="border-input bg-background text-foreground min-h-11 w-full rounded-md border px-3 py-2 text-sm"
                  />
                </div>
                <div className="space-y-1.5">
                  <label
                    htmlFor={`${tabBaseId}-wb-role`}
                    className="text-foreground block text-xs font-medium"
                  >
                    Buyer Title (optional)
                  </label>
                  <input
                    id={`${tabBaseId}-wb-role`}
                    type="text"
                    value={wbRole}
                    onChange={(e) => setWbRole(e.target.value)}
                    placeholder="Operating Partner"
                    className="border-input bg-background text-foreground min-h-11 w-full rounded-md border px-3 py-2 text-sm"
                  />
                </div>
              </div>

              <div className="space-y-1.5">
                <label
                  htmlFor={`${tabBaseId}-wb-notes`}
                  className="text-foreground block text-xs font-medium"
                >
                  Observed Audit / Call Notes (optional)
                </label>
                <textarea
                  id={`${tabBaseId}-wb-notes`}
                  rows={3}
                  value={wbNotes}
                  onChange={(e) => setWbNotes(e.target.value)}
                  placeholder="Paste axe-core errors, Form D amount, or call notes..."
                  className="border-input bg-background text-foreground w-full rounded-md border px-3 py-2 text-sm"
                />
              </div>

              <Button
                type="submit"
                disabled={createWhaleBrief.isPending}
                className="min-h-11 w-full"
              >
                {createWhaleBrief.isPending
                  ? "Generating Whale Brief..."
                  : "Generate 1-Page Whale Brief"}
              </Button>
            </form>

            {/* Right panel: Active Whale Brief */}
            <div className="border-border bg-card space-y-4 rounded-xl border p-5 shadow-xs lg:col-span-7">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h3 className="text-foreground text-base font-semibold">
                  {displayedBrief
                    ? `Battlecard: ${displayedBrief.target_name}`
                    : "Generated Battlecard"}
                </h3>
                {displayedBrief && (
                  <div className="flex flex-wrap gap-2">
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      className="min-h-10 gap-1.5"
                      onClick={() =>
                        handleCopy(
                          [
                            `Whale Brief: ${displayedBrief.target_name}`,
                            `Track: ${displayedBrief.track_label} (${displayedBrief.acv_range})`,
                            `Clock: ${displayedBrief.clock}`,
                            "",
                            "Talk Tracks:",
                            ...displayedBrief.talk_tracks.map((t) => `- ${t}`),
                            "",
                            "Unverified / Missing:",
                            ...displayedBrief.unverified_gaps.map(
                              (g) => `- ${g}`,
                            ),
                          ].join("\n"),
                          "Whale Brief",
                        )
                      }
                    >
                      <Copy className="size-3.5" aria-hidden="true" />
                      <span>Copy Brief</span>
                    </Button>
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      className="min-h-10 gap-1.5"
                      onClick={() =>
                        downloadHtmlArtifact(
                          `whale-brief-${displayedBrief.id}.html`,
                          displayedBrief.export_html,
                        )
                      }
                    >
                      <Download className="size-3.5" aria-hidden="true" />
                      <span>Download 1-Page HTML/PDF</span>
                    </Button>
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      disabled={deleteWhaleBrief.isPending}
                      className="min-h-11 min-w-11"
                      aria-label={`Delete brief ${displayedBrief.target_name}`}
                      onClick={() => handleDeleteWhaleBrief(displayedBrief.id)}
                    >
                      <Trash2 className="size-4" aria-hidden="true" />
                    </Button>
                  </div>
                )}
              </div>

              {displayedBrief ? (
                <div className="space-y-4 text-sm">
                  <div className="flex flex-wrap gap-2">
                    <Badge variant="default">{displayedBrief.acv_range}</Badge>
                    <Badge variant="secondary">
                      {displayedBrief.track_label}
                    </Badge>
                    <Badge variant="outline">
                      {displayedBrief.holds_preflight}
                    </Badge>
                  </div>
                  <p className="text-foreground">{displayedBrief.summary}</p>
                  <div className="border-border bg-muted/40 rounded-lg border p-3">
                    <h4 className="text-foreground text-xs font-semibold uppercase">
                      4 Parallel Research Tracks
                    </h4>
                    <ul className="text-muted-foreground mt-1.5 list-disc space-y-1 pl-5 text-xs">
                      {displayedBrief.research_tracks.map((track, idx) => (
                        <li key={`${idx}-${track}`}>{track}</li>
                      ))}
                    </ul>
                  </div>
                  <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
                    <div className="border-border rounded-lg border p-3">
                      <h4 className="text-foreground text-xs font-semibold uppercase">
                        3 Plain-English Talk Tracks
                      </h4>
                      <ul className="text-muted-foreground mt-1.5 list-disc space-y-1.5 pl-4 text-xs">
                        {displayedBrief.talk_tracks.map((line, idx) => (
                          <li key={`${idx}-${line}`}>{line}</li>
                        ))}
                      </ul>
                    </div>
                    <div className="border-border rounded-lg border p-3">
                      <h4 className="text-foreground text-xs font-semibold uppercase">
                        Silent Pass-2 Ambition Upgrades
                      </h4>
                      <ul className="text-muted-foreground mt-1.5 list-disc space-y-1.5 pl-4 text-xs">
                        {displayedBrief.pass2_upgrades.map((up, idx) => (
                          <li key={`${idx}-${up}`}>{up}</li>
                        ))}
                      </ul>
                    </div>
                  </div>
                  <div className="border-amber-500/40 bg-amber-500/10 rounded-lg border p-3">
                    <h4 className="text-foreground text-xs font-semibold uppercase">
                      Unverified / Missing Data (Missing != Zero)
                    </h4>
                    <ul className="text-foreground mt-1 list-disc space-y-1 pl-4 text-xs">
                      {displayedBrief.unverified_gaps.map((gap, idx) => (
                        <li key={`${idx}-${gap}`}>{gap}</li>
                      ))}
                    </ul>
                  </div>
                </div>
              ) : (
                <p className="text-muted-foreground text-sm">
                  No Whale Brief generated yet. Fill the 3 fields on the left to create a verified pre-call battlecard.
                </p>
              )}

              {(state?.whale_briefs?.length ?? 0) > 1 && (
                <div className="border-border border-t pt-3">
                  <p className="text-muted-foreground mb-2 text-xs font-medium">
                    Saved Briefs ({state?.whale_briefs.length})
                  </p>
                  <div className="flex flex-wrap gap-2">
                    {state?.whale_briefs.slice(0, 8).map((b) => (
                      <Button
                        key={b.id}
                        type="button"
                        variant={
                          displayedBrief?.id === b.id ? "default" : "outline"
                        }
                        size="sm"
                        className="min-h-9 text-xs"
                        onClick={() => setActiveBrief(b)}
                      >
                        {b.target_name}
                      </Button>
                    ))}
                  </div>
                </div>
              )}
            </div>
          </div>

          {/* Card 2: Interactive Deal Grill Me + Card 3: Guardrailed Fast Quote */}
          <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
            <form
              onSubmit={handleDealGrillSubmit}
              aria-labelledby={`${tabBaseId}-deal-grill-heading`}
              className="border-border bg-card space-y-4 rounded-xl border p-5 shadow-xs"
            >
              <div>
                <h3
                  id={`${tabBaseId}-deal-grill-heading`}
                  className="text-foreground text-base font-semibold"
                >
                  2. Deal Grill Me (Clickable Decision Wizard)
                </h3>
                <p className="text-muted-foreground mt-1 text-xs">
                  Run 15 minutes before any $25k+ call. Click the exact state of each branch to score deal readiness.
                </p>
              </div>
              <div className="space-y-1.5">
                <label
                  htmlFor={`${tabBaseId}-deal-subject`}
                  className="text-foreground block text-xs font-medium"
                >
                  Deal / Account Name *
                </label>
                <input
                  id={`${tabBaseId}-deal-subject`}
                  type="text"
                  required
                  value={dealSubject}
                  onChange={(e) => setDealSubject(e.target.value)}
                  placeholder="Regional HVAC Group"
                  className="border-input bg-background text-foreground min-h-11 w-full rounded-md border px-3 py-2 text-sm"
                />
              </div>

              {(state?.grill_questions?.deal ?? []).map((q) => (
                <fieldset
                  key={q.id}
                  className="border-border space-y-2 rounded-lg border p-3"
                >
                  <legend className="text-foreground px-1 text-xs font-semibold">
                    {q.prompt}
                  </legend>
                  <p className="text-muted-foreground text-xs">{q.why}</p>
                  <div className="space-y-1.5">
                    {q.options.map((opt) => {
                      const radioId = `${tabBaseId}-deal-${q.id}-${opt.id}`;
                      const checked = dealAnswers[q.id] === opt.id;
                      return (
                        <div
                          key={opt.id}
                          className="flex items-start gap-2.5 text-xs"
                        >
                          <input
                            id={radioId}
                            type="radio"
                            name={`deal-${q.id}`}
                            checked={checked}
                            onChange={() =>
                              setDealAnswers((prev) => ({
                                ...prev,
                                [q.id]: opt.id,
                              }))
                            }
                            className="mt-0.5 size-4 shrink-0"
                          />
                          <label
                            htmlFor={radioId}
                            className="text-foreground cursor-pointer leading-snug"
                          >
                            {opt.label}{" "}
                            {opt.recommended && (
                              <Badge variant="outline" className="ml-1 text-[10px]">
                                Target
                              </Badge>
                            )}
                          </label>
                        </div>
                      );
                    })}
                  </div>
                </fieldset>
              ))}

              <div className="space-y-1.5">
                <label
                  htmlFor={`${tabBaseId}-deal-notes`}
                  className="text-foreground block text-xs font-medium"
                >
                  Custom Deal Context (optional)
                </label>
                <textarea
                  id={`${tabBaseId}-deal-notes`}
                  rows={2}
                  value={dealNotes}
                  onChange={(e) => setDealNotes(e.target.value)}
                  className="border-input bg-background text-foreground w-full rounded-md border px-3 py-2 text-sm"
                />
              </div>

              <Button
                type="submit"
                disabled={evaluateGrillMe.isPending}
                className="min-h-11 w-full"
              >
                Score Deal Readiness
              </Button>

              {activeDealGrill && (
                <div className="border-border bg-muted/40 space-y-2 rounded-lg border p-3 text-xs">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-foreground font-semibold">
                      {activeDealGrill.subject}: {activeDealGrill.score}/100
                    </span>
                    <Badge variant={statusBadgeVariant(activeDealGrill.verdict)}>
                      {activeDealGrill.verdict}
                    </Badge>
                  </div>
                  <ul className="text-muted-foreground list-disc space-y-1 pl-4">
                    {activeDealGrill.next_actions.map((act, idx) => (
                      <li key={`${idx}-${act}`}>{act}</li>
                    ))}
                  </ul>
                </div>
              )}
            </form>

            {/* Card 3: Fast Quote */}
            <form
              onSubmit={handleFastQuoteSubmit}
              aria-labelledby={`${tabBaseId}-fq-heading`}
              className="border-border bg-card space-y-4 rounded-xl border p-5 shadow-xs"
            >
              <div>
                <h3
                  id={`${tabBaseId}-fq-heading`}
                  className="text-foreground text-base font-semibold"
                >
                  3. Fast Quote (Locked Price Sheet & AMA Gate)
                </h3>
                <p className="text-muted-foreground mt-1 text-xs">
                  Pulls only from approved tiers. Any price below floor or custom scope triggers leadership escalation automatically.
                </p>
              </div>

              <div className="space-y-1.5">
                <label
                  htmlFor={`${tabBaseId}-fq-prospect`}
                  className="text-foreground block text-xs font-medium"
                >
                  Prospect Name *
                </label>
                <input
                  id={`${tabBaseId}-fq-prospect`}
                  type="text"
                  required
                  value={fqProspect}
                  onChange={(e) => setFqProspect(e.target.value)}
                  placeholder="Example Service Co."
                  className="border-input bg-background text-foreground min-h-11 w-full rounded-md border px-3 py-2 text-sm"
                />
              </div>

              <div className="space-y-1.5">
                <label
                  htmlFor={`${tabBaseId}-fq-tier`}
                  className="text-foreground block text-xs font-medium"
                >
                  Approved Package Tier
                </label>
                <select
                  id={`${tabBaseId}-fq-tier`}
                  value={fqTier}
                  onChange={(e) => handleTierChange(e.target.value)}
                  className="border-input bg-background text-foreground min-h-11 w-full rounded-md border px-3 py-2 text-sm"
                >
                  {(state?.quote_tiers ?? []).map((tier) => (
                    <option key={tier.id} value={tier.id}>
                      {tier.label}
                    </option>
                  ))}
                  {!state?.quote_tiers?.length && (
                    <option value="growth_ai_ops">Growth AI Operations</option>
                  )}
                </select>
              </div>

              <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                <div className="space-y-1">
                  <label
                    htmlFor={`${tabBaseId}-fq-monthly`}
                    className="text-foreground block text-xs font-medium"
                  >
                    Monthly ($)
                  </label>
                  <input
                    id={`${tabBaseId}-fq-monthly`}
                    type="text"
                    inputMode="numeric"
                    value={fqMonthly}
                    onChange={(e) => setFqMonthly(e.target.value)}
                    className="border-input bg-background text-foreground min-h-11 w-full rounded-md border px-3 py-2 text-sm"
                  />
                </div>
                <div className="space-y-1">
                  <label
                    htmlFor={`${tabBaseId}-fq-setup`}
                    className="text-foreground block text-xs font-medium"
                  >
                    Setup ($)
                  </label>
                  <input
                    id={`${tabBaseId}-fq-setup`}
                    type="text"
                    inputMode="numeric"
                    value={fqSetup}
                    onChange={(e) => setFqSetup(e.target.value)}
                    className="border-input bg-background text-foreground min-h-11 w-full rounded-md border px-3 py-2 text-sm"
                  />
                </div>
                <div className="space-y-1">
                  <label
                    htmlFor={`${tabBaseId}-fq-seats`}
                    className="text-foreground block text-xs font-medium"
                  >
                    Seats
                  </label>
                  <input
                    id={`${tabBaseId}-fq-seats`}
                    type="text"
                    inputMode="numeric"
                    value={fqSeats}
                    onChange={(e) => setFqSeats(e.target.value)}
                    className="border-input bg-background text-foreground min-h-11 w-full rounded-md border px-3 py-2 text-sm"
                  />
                </div>
                <div className="space-y-1">
                  <label
                    htmlFor={`${tabBaseId}-fq-term`}
                    className="text-foreground block text-xs font-medium"
                  >
                    Months
                  </label>
                  <input
                    id={`${tabBaseId}-fq-term`}
                    type="text"
                    inputMode="numeric"
                    value={fqTerm}
                    onChange={(e) => setFqTerm(e.target.value)}
                    className="border-input bg-background text-foreground min-h-11 w-full rounded-md border px-3 py-2 text-sm"
                  />
                </div>
              </div>

              <div className="space-y-1.5">
                <label
                  htmlFor={`${tabBaseId}-fq-trigger`}
                  className="text-foreground block text-xs font-medium"
                >
                  Quantified Buyer Trigger
                </label>
                <input
                  id={`${tabBaseId}-fq-trigger`}
                  type="text"
                  value={fqTrigger}
                  onChange={(e) => setFqTrigger(e.target.value)}
                  placeholder="18 missed after-hours calls/week"
                  className="border-input bg-background text-foreground min-h-11 w-full rounded-md border px-3 py-2 text-sm"
                />
              </div>

              <div className="space-y-1.5">
                <label
                  htmlFor={`${tabBaseId}-fq-custom`}
                  className="text-foreground block text-xs font-medium"
                >
                  Custom Non-Standard Scope (leave blank for on-sheet fast approval)
                </label>
                <textarea
                  id={`${tabBaseId}-fq-custom`}
                  rows={2}
                  value={fqCustomScope}
                  onChange={(e) => setFqCustomScope(e.target.value)}
                  className="border-input bg-background text-foreground w-full rounded-md border px-3 py-2 text-sm"
                />
              </div>

              {fqError && (
                <div
                  role="alert"
                  className="border-destructive/40 bg-destructive/10 text-destructive rounded-md border px-3 py-2 text-xs"
                >
                  {fqError}
                </div>
              )}

              <Button
                type="submit"
                disabled={createFastQuote.isPending}
                className="min-h-11 w-full"
              >
                Draft Locked Fast Quote
              </Button>

              {displayedQuote && (
                <div className="border-border bg-muted/40 space-y-2 rounded-lg border p-3 text-xs">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="text-foreground font-semibold">
                      {displayedQuote.prospect_name} ($
                      {displayedQuote.total_contract_value_usd.toLocaleString()}{" "}
                      TCV
                      {displayedQuote.seats > 1 &&
                        displayedQuote.unit_monthly_usd != null
                        ? ` · $${displayedQuote.unit_monthly_usd.toLocaleString()}/seat`
                        : ""}
                      )
                    </span>
                    <Badge
                      variant={statusBadgeVariant(
                        displayedQuote.approval_status,
                      )}
                    >
                      {displayedQuote.approval_status}
                    </Badge>
                  </div>
                  {displayedQuote.escalation_reasons.length > 0 && (
                    <ul className="text-destructive list-disc space-y-1 pl-4">
                      {displayedQuote.escalation_reasons.map((r, idx) => (
                        <li key={`${idx}-${r}`}>{r}</li>
                      ))}
                    </ul>
                  )}
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    className="min-h-10 gap-1.5"
                    onClick={() =>
                      downloadHtmlArtifact(
                        `fast-quote-${displayedQuote.id}.html`,
                        displayedQuote.export_html,
                      )
                    }
                  >
                    <Download className="size-3.5" aria-hidden="true" />
                    <span>Download Quote HTML/PDF</span>
                  </Button>
                </div>
              )}
            </form>
          </div>
        </div>
      )}

      {/* ================================================================= */}
      {/* ROLE 2: SHOWRUNNER (Max Sandbox Preflight, Golden Demos, SOW)     */}
      {/* ================================================================= */}
      {roleTab === "showrunner" && (
        <div
          id={`${tabBaseId}-role-panel-showrunner`}
          role="tabpanel"
          tabIndex={0}
          aria-labelledby={`${tabBaseId}-role-showrunner`}
          className="space-y-6"
        >
          {/* Card 1: 30-Min Pre-Show Preflight & Sandbox Isolation Lock */}
          <div className="border-border bg-card space-y-4 rounded-xl border p-5 shadow-xs">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div>
                <h3 className="text-foreground text-base font-semibold">
                  1. MomoBot Max Showrunner (30-Min Pre-Show Preflight)
                </h3>
                <p className="text-muted-foreground mt-1 text-xs">
                  Run 30 minutes before any live workshop or prospect screen-share. Keeps private client records physically out of the room.
                </p>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <Button
                  type="button"
                  variant={
                    sandboxLocked === true
                      ? "default"
                      : sandboxLocked === false
                        ? "destructive"
                        : "outline"
                  }
                  size="sm"
                  disabled={sandboxBusy}
                  className="min-h-11 gap-1.5"
                  aria-pressed={sandboxLocked === true}
                  onClick={handleToggleSandboxLock}
                >
                  {sandboxLocked === true ? (
                    <Lock className="size-4" aria-hidden="true" />
                  ) : (
                    <Unlock className="size-4" aria-hidden="true" />
                  )}
                  <span>Sandbox Isolation Lock</span>
                </Button>
                <Badge
                  variant={
                    sandboxLocked === true
                      ? "default"
                      : sandboxLocked === false
                        ? "destructive"
                        : "outline"
                  }
                >
                  {sandboxLocked === null
                    ? "LOADING"
                    : sandboxLocked
                      ? "LOCKED"
                      : "UNLOCKED"}
                </Badge>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  className="min-h-11 gap-1.5"
                  onClick={() => onOpenTab?.("rfp")}
                >
                  <FileText className="size-4" aria-hidden="true" />
                  <span>Open RFP Builder</span>
                </Button>
              </div>
            </div>

            <div className="flex flex-wrap items-end gap-3">
              <div className="min-w-60 flex-1 space-y-1.5">
                <label
                  htmlFor={`${tabBaseId}-sr-name`}
                  className="text-foreground block text-xs font-medium"
                >
                  Workshop / Demo Session Label
                </label>
                <input
                  id={`${tabBaseId}-sr-name`}
                  type="text"
                  value={srSessionName}
                  onChange={(e) => setSrSessionName(e.target.value)}
                  className="border-input bg-background text-foreground min-h-11 w-full rounded-md border px-3 py-2 text-sm"
                />
              </div>
              <Button
                type="button"
                disabled={sandboxBusy}
                className="min-h-11 gap-1.5"
                onClick={handleRunPreflight}
              >
                <Play className="size-4" aria-hidden="true" />
                <span>
                  {runPreflight.isPending
                    ? "Checking..."
                    : "Run Live Preflight Check"}
                </span>
              </Button>
            </div>

            {displayedPreflight && (
              <div className="space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="text-foreground text-sm font-semibold">
                    Last Preflight: {displayedPreflight.session_name}
                  </span>
                  <Badge
                    variant={statusBadgeVariant(displayedPreflight.verdict)}
                  >
                    {displayedPreflight.verdict}
                  </Badge>
                </div>
                <div
                  tabIndex={0}
                  role="region"
                  aria-label="Showrunner preflight results"
                  className="border-border overflow-x-auto rounded-lg border"
                >
                  <table className="w-full text-left text-xs">
                    <caption className="sr-only">
                      Showrunner pre-show diagnostic checks
                    </caption>
                    <thead className="bg-muted/60 text-muted-foreground">
                      <tr>
                        <th scope="col" className="px-3 py-2 font-semibold">
                          Check
                        </th>
                        <th scope="col" className="px-3 py-2 font-semibold">
                          Status
                        </th>
                        <th scope="col" className="px-3 py-2 font-semibold">
                          Verified Detail
                        </th>
                      </tr>
                    </thead>
                    <tbody className="divide-border divide-y">
                      {displayedPreflight.checks.map((chk) => (
                        <tr key={chk.id}>
                          <th
                            scope="row"
                            className="text-foreground px-3 py-2 font-medium"
                          >
                            {chk.label}
                          </th>
                          <td className="px-3 py-2">
                            <Badge variant={statusBadgeVariant(chk.status)}>
                              {chk.status}
                            </Badge>
                          </td>
                          <td className="text-muted-foreground px-3 py-2">
                            {chk.detail}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            )}
          </div>

          {/* Card 2: 3 Golden Demo Hotkeys + 15-Second Cached Replay Fallbacks */}
          <div className="border-border bg-card space-y-4 rounded-xl border p-5 shadow-xs">
            <div>
              <h3 className="text-foreground text-base font-semibold">
                2. Golden Demo Prompts & 15-Second Cached Replay Fallbacks
              </h3>
              <p className="text-muted-foreground mt-1 text-xs">
                Click Copy Prompt for zero typing mistakes live. If live API latency ever exceeds 15 seconds, open the deterministic Cached Replay right here.
              </p>
            </div>
            <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
              {(state?.golden_demos ?? []).map((demo) => {
                const replayOpen = openReplayId === demo.id;
                return (
                  <div
                    key={demo.id}
                    className="border-border flex flex-col justify-between gap-3 rounded-lg border p-4"
                  >
                    <div className="space-y-2">
                      <div className="flex items-center justify-between gap-2">
                        <Badge variant="outline">{demo.hotkey}</Badge>
                        <span className="text-muted-foreground text-xs">
                          {demo.duration_label}
                        </span>
                      </div>
                      <h4 className="text-foreground text-sm font-semibold">
                        {demo.title}
                      </h4>
                      <p className="bg-muted/50 text-foreground rounded p-2 font-mono text-xs">
                        {demo.sandbox_prompt}
                      </p>
                    </div>

                    <div className="space-y-2">
                      <div className="flex flex-wrap gap-2">
                        <Button
                          type="button"
                          size="sm"
                          className="min-h-10 flex-1 gap-1.5"
                          onClick={() =>
                            handleCopy(demo.sandbox_prompt, demo.title)
                          }
                        >
                          <Copy className="size-3.5" aria-hidden="true" />
                          <span>Copy Prompt</span>
                        </Button>
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          aria-expanded={replayOpen}
                          className="min-h-10"
                          onClick={() =>
                            setOpenReplayId(replayOpen ? null : demo.id)
                          }
                        >
                          {replayOpen ? "Hide Replay" : "Cached Replay"}
                        </Button>
                      </div>

                      {replayOpen && (
                        <div className="border-primary/30 bg-primary/5 space-y-1.5 rounded-md border p-3 text-xs">
                          <p className="text-foreground font-medium">
                            {demo.cached_replay.summary}
                          </p>
                          <ul className="text-muted-foreground list-disc space-y-1 pl-4">
                            {demo.cached_replay.highlights.map((h, idx) => (
                              <li key={`${idx}-${h}`}>{h}</li>
                            ))}
                          </ul>
                        </div>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          </div>

          {/* Card 3: Teardown-to-SOW Bounded POC Scoper */}
          <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
            <form
              onSubmit={handleTeardownSubmit}
              aria-labelledby={`${tabBaseId}-td-heading`}
              className="border-border bg-card space-y-4 rounded-xl border p-5 shadow-xs lg:col-span-5"
            >
              <div>
                <h3
                  id={`${tabBaseId}-td-heading`}
                  className="text-foreground text-base font-semibold"
                >
                  3. Teardown-to-SOW (Bounded Paid POC Scoper)
                </h3>
                <p className="text-muted-foreground mt-1 text-xs">
                  Stop giving away unbounded free custom builds. Auto-flags ERP, HIPAA/PHI, custom auth, and below-floor sprint scope traps.
                </p>
              </div>
              <div className="space-y-1.5">
                <label
                  htmlFor={`${tabBaseId}-td-prospect`}
                  className="text-foreground block text-xs font-medium"
                >
                  Prospect Name *
                </label>
                <input
                  id={`${tabBaseId}-td-prospect`}
                  type="text"
                  required
                  value={tdProspect}
                  onChange={(e) => setTdProspect(e.target.value)}
                  placeholder="Example Clinic Demo"
                  className="border-input bg-background text-foreground min-h-11 w-full rounded-md border px-3 py-2 text-sm"
                />
              </div>
              <div className="space-y-1.5">
                <label
                  htmlFor={`${tabBaseId}-td-url`}
                  className="text-foreground block text-xs font-medium"
                >
                  Website URL
                </label>
                <input
                  id={`${tabBaseId}-td-url`}
                  type="text"
                  autoCorrect="off"
                  autoCapitalize="none"
                  spellCheck={false}
                  value={tdUrl}
                  onChange={(e) => setTdUrl(e.target.value)}
                  placeholder="https://clinic-demo.example"
                  className="border-input bg-background text-foreground min-h-11 w-full rounded-md border px-3 py-2 text-sm"
                />
              </div>
              <div className="space-y-1.5">
                <label
                  htmlFor={`${tabBaseId}-td-workflow`}
                  className="text-foreground block text-xs font-medium"
                >
                  Target Messy Workflow to Prototype *
                </label>
                <textarea
                  id={`${tabBaseId}-td-workflow`}
                  rows={3}
                  required
                  value={tdWorkflow}
                  onChange={(e) => setTdWorkflow(e.target.value)}
                  placeholder="Describe the workflow and systems involved (e.g. intake forms, CRM sync, ERP, HIPAA)..."
                  className="border-input bg-background text-foreground w-full rounded-md border px-3 py-2 text-sm"
                />
              </div>
              <div className="space-y-1.5">
                <label
                  htmlFor={`${tabBaseId}-td-fee`}
                  className="text-foreground block text-xs font-medium"
                >
                  2-Week Readiness Sprint Fee ($)
                </label>
                <input
                  id={`${tabBaseId}-td-fee`}
                  type="text"
                  inputMode="numeric"
                  value={tdFee}
                  onChange={(e) => setTdFee(e.target.value)}
                  className="border-input bg-background text-foreground min-h-11 w-full rounded-md border px-3 py-2 text-sm"
                />
              </div>
              {tdError && (
                <div
                  role="alert"
                  className="border-destructive/40 bg-destructive/10 text-destructive rounded-md border px-3 py-2 text-xs"
                >
                  {tdError}
                </div>
              )}
              <Button
                type="submit"
                disabled={createTeardown.isPending}
                className="min-h-11 w-full"
              >
                Build Teardown & Bounded SOW
              </Button>
            </form>

            <div className="border-border bg-card space-y-4 rounded-xl border p-5 shadow-xs lg:col-span-7">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h3 className="text-foreground text-base font-semibold">
                  {displayedTeardown
                    ? `Bounded SOW: ${displayedTeardown.prospect_name}`
                    : "Bounded POC Scope Output"}
                </h3>
                {displayedTeardown && (
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    className="min-h-10 gap-1.5"
                    onClick={() =>
                      downloadHtmlArtifact(
                        `teardown-sow-${displayedTeardown.id}.html`,
                        displayedTeardown.export_html,
                      )
                    }
                  >
                    <Download className="size-3.5" aria-hidden="true" />
                    <span>Download SOW HTML/PDF</span>
                  </Button>
                )}
              </div>
              {displayedTeardown ? (
                <div className="space-y-3 text-xs">
                  <div className="flex flex-wrap gap-2">
                    <Badge variant="default">
                      ${displayedTeardown.sprint_fee_usd.toLocaleString()} Fixed
                      Sprint
                    </Badge>
                    <Badge
                      variant={
                        displayedTeardown.requires_engineering_signoff
                          ? "destructive"
                          : "secondary"
                      }
                    >
                      {displayedTeardown.requires_engineering_signoff
                        ? "Engineering Sign-Off Required"
                        : "Standard Bounded Scope"}
                    </Badge>
                  </div>
                  {displayedTeardown.scope_flags.length > 0 && (
                    <div className="border-destructive/40 bg-destructive/10 space-y-1 rounded-lg border p-3">
                      <p className="text-foreground font-semibold">
                        Scope-Creep Detector Flags
                      </p>
                      <ul className="text-foreground list-disc space-y-1 pl-4">
                        {displayedTeardown.scope_flags.map((f, idx) => (
                          <li key={`${idx}-${f.trigger}`}>
                            <strong>{f.risk}:</strong> {f.impact}
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}
                  <div>
                    <h4 className="text-foreground font-semibold uppercase">
                      5-Minute Live Teardown Checks
                    </h4>
                    <ul className="text-muted-foreground mt-1 list-disc space-y-1 pl-4">
                      {displayedTeardown.teardown_checks.map((c, idx) => (
                        <li key={`${idx}-${c}`}>{c}</li>
                      ))}
                    </ul>
                  </div>
                  <div>
                    <h4 className="text-foreground font-semibold uppercase">
                      2-Week Fixed Sprint Deliverables
                    </h4>
                    <ul className="text-muted-foreground mt-1 list-disc space-y-1 pl-4">
                      {displayedTeardown.sow_deliverables.map((d, idx) => (
                        <li key={`${idx}-${d}`}>{d}</li>
                      ))}
                    </ul>
                  </div>
                </div>
              ) : (
                <p className="text-muted-foreground text-sm">
                  Submit a prospect workflow on the left to generate a bounded paid POC SOW with scope-creep detection.
                </p>
              )}
            </div>
          </div>
        </div>
      )}

      {/* ================================================================= */}
      {/* ROLE 3: OPS DESK (Account Pulse, Ship Gate, Partner Pulse, SOP)   */}
      {/* ================================================================= */}
      {roleTab === "ops" && (
        <div
          id={`${tabBaseId}-role-panel-ops`}
          role="tabpanel"
          tabIndex={0}
          aria-labelledby={`${tabBaseId}-role-ops`}
          className="space-y-6"
        >
          {/* Card 1: Account Pulse */}
          <div className="border-border bg-card space-y-4 rounded-xl border p-5 shadow-xs">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div>
                <h3 className="text-foreground text-base font-semibold">
                  1. Account Pulse (Active Roster Churn Radar)
                </h3>
                <p className="text-muted-foreground mt-1 text-xs">
                  Tracks perceived-value silence, delivery misses, and onboarding misalignment. Missing fields show DATA_MISSING (never fake green).
                </p>
              </div>
              {state?.account_pulse && (
                <div className="flex flex-wrap gap-2 text-xs">
                  <Badge variant="destructive">
                    {state.account_pulse.counts.red} Red
                  </Badge>
                  <Badge variant="secondary">
                    {state.account_pulse.counts.yellow} Yellow
                  </Badge>
                  <Badge variant="outline">
                    {state.account_pulse.counts.data_missing} Data Missing
                  </Badge>
                  <Badge variant="default">
                    {state.account_pulse.counts.green} Green
                  </Badge>
                  <Badge variant="outline">
                    At Risk: $
                    {state.account_pulse.revenue_at_risk_usd.toLocaleString()}
                    /mo
                  </Badge>
                </div>
              )}
            </div>

            <form
              onSubmit={handleAccountSubmit}
              aria-label="Add or update active account telemetry"
              className="border-border bg-muted/30 grid grid-cols-1 gap-3 rounded-lg border p-4 sm:grid-cols-2 lg:grid-cols-5"
            >
              <div className="space-y-1">
                <label
                  htmlFor={`${tabBaseId}-acc-name`}
                  className="text-foreground block text-xs font-medium"
                >
                  Account Name *
                </label>
                <input
                  id={`${tabBaseId}-acc-name`}
                  type="text"
                  required
                  value={accName}
                  onChange={(e) => setAccName(e.target.value)}
                  placeholder="Example Heating Demo"
                  className="border-input bg-background text-foreground min-h-10 w-full rounded-md border px-2.5 py-1.5 text-sm"
                />
              </div>
              <div className="space-y-1">
                <label
                  htmlFor={`${tabBaseId}-acc-owner`}
                  className="text-foreground block text-xs font-medium"
                >
                  Account Owner
                </label>
                <input
                  id={`${tabBaseId}-acc-owner`}
                  type="text"
                  value={accOwner}
                  onChange={(e) => setAccOwner(e.target.value)}
                  placeholder="AM Name"
                  className="border-input bg-background text-foreground min-h-10 w-full rounded-md border px-2.5 py-1.5 text-sm"
                />
              </div>
              <div className="space-y-1">
                <label
                  htmlFor={`${tabBaseId}-acc-mrr`}
                  className="text-foreground block text-xs font-medium"
                >
                  Retainer ($/mo)
                </label>
                <input
                  id={`${tabBaseId}-acc-mrr`}
                  type="text"
                  inputMode="numeric"
                  value={accMrr}
                  onChange={(e) => setAccMrr(e.target.value)}
                  placeholder="2500"
                  className="border-input bg-background text-foreground min-h-10 w-full rounded-md border px-2.5 py-1.5 text-sm"
                />
              </div>
              <div className="space-y-1">
                <label
                  htmlFor={`${tabBaseId}-acc-slack`}
                  className="text-foreground block text-xs font-medium"
                >
                  Slack Latency (hrs)
                </label>
                <input
                  id={`${tabBaseId}-acc-slack`}
                  type="text"
                  inputMode="numeric"
                  value={accSlackHours}
                  onChange={(e) => setAccSlackHours(e.target.value)}
                  placeholder="6"
                  className="border-input bg-background text-foreground min-h-10 w-full rounded-md border px-2.5 py-1.5 text-sm"
                />
              </div>
              <div className="space-y-1">
                <label
                  htmlFor={`${tabBaseId}-acc-overdue`}
                  className="text-foreground block text-xs font-medium"
                >
                  Overdue Tasks
                </label>
                <input
                  id={`${tabBaseId}-acc-overdue`}
                  type="text"
                  inputMode="numeric"
                  value={accOverdue}
                  onChange={(e) => setAccOverdue(e.target.value)}
                  placeholder="0"
                  className="border-input bg-background text-foreground min-h-10 w-full rounded-md border px-2.5 py-1.5 text-sm"
                />
              </div>
              <div className="space-y-1">
                <label
                  htmlFor={`${tabBaseId}-acc-rev`}
                  className="text-foreground block text-xs font-medium"
                >
                  Revision Loops
                </label>
                <input
                  id={`${tabBaseId}-acc-rev`}
                  type="text"
                  inputMode="numeric"
                  value={accRevisions}
                  onChange={(e) => setAccRevisions(e.target.value)}
                  placeholder="0"
                  className="border-input bg-background text-foreground min-h-10 w-full rounded-md border px-2.5 py-1.5 text-sm"
                />
              </div>
              <div className="space-y-1">
                <label
                  htmlFor={`${tabBaseId}-acc-onb`}
                  className="text-foreground block text-xs font-medium"
                >
                  Onboarding Done?
                </label>
                <select
                  id={`${tabBaseId}-acc-onb`}
                  value={accOnboarding}
                  onChange={(e) => setAccOnboarding(e.target.value)}
                  className="border-input bg-background text-foreground min-h-10 w-full rounded-md border px-2.5 py-1.5 text-sm"
                >
                  <option value="unknown">Not verified</option>
                  <option value="yes">Yes</option>
                  <option value="no">No</option>
                </select>
              </div>
              <div className="space-y-1">
                <label
                  htmlFor={`${tabBaseId}-acc-kpi`}
                  className="text-foreground block text-xs font-medium"
                >
                  Monthly KPI Sent?
                </label>
                <select
                  id={`${tabBaseId}-acc-kpi`}
                  value={accKpiSent}
                  onChange={(e) => setAccKpiSent(e.target.value)}
                  className="border-input bg-background text-foreground min-h-10 w-full rounded-md border px-2.5 py-1.5 text-sm"
                >
                  <option value="unknown">Not verified</option>
                  <option value="yes">Yes</option>
                  <option value="no">No</option>
                </select>
              </div>
              <div className="space-y-1">
                <label
                  htmlFor={`${tabBaseId}-acc-cc`}
                  className="text-foreground block text-xs font-medium"
                >
                  Required CC (Ship Gate)
                </label>
                <input
                  id={`${tabBaseId}-acc-cc`}
                  type="text"
                  autoCorrect="off"
                  autoCapitalize="none"
                  value={accRequiredCc}
                  onChange={(e) => setAccRequiredCc(e.target.value)}
                  placeholder="am@example.com"
                  className="border-input bg-background text-foreground min-h-10 w-full rounded-md border px-2.5 py-1.5 text-sm"
                />
              </div>
              <div className="flex items-end">
                <Button
                  type="submit"
                  disabled={upsertAccount.isPending}
                  className="min-h-10 w-full"
                >
                  Save Account
                </Button>
              </div>
              {accError && (
                <div
                  role="alert"
                  className="border-destructive/40 bg-destructive/10 text-destructive col-span-full rounded-md border px-3 py-2 text-xs"
                >
                  {accError}
                </div>
              )}
            </form>

            <div
              tabIndex={0}
              role="region"
              aria-label="Active account health table"
              className="border-border overflow-x-auto rounded-lg border"
            >
              <table className="w-full text-left text-xs">
                <caption className="sr-only">
                  Ranked account health and churn risk roster
                </caption>
                <thead className="bg-muted/60 text-muted-foreground">
                  <tr>
                    <th scope="col" className="px-3 py-2 font-semibold">
                      Account
                    </th>
                    <th scope="col" className="px-3 py-2 font-semibold">
                      Status
                    </th>
                    <th scope="col" className="px-3 py-2 font-semibold">
                      Owner / MRR
                    </th>
                    <th scope="col" className="px-3 py-2 font-semibold">
                      Risk Signals & Missing Fields
                    </th>
                    <th scope="col" className="px-3 py-2 font-semibold">
                      48h Action
                    </th>
                    <th scope="col" className="px-3 py-2 font-semibold">
                      Remove
                    </th>
                  </tr>
                </thead>
                <tbody className="divide-border divide-y">
                  {(state?.account_pulse?.accounts ?? []).map((acct) => (
                    <tr key={acct.id}>
                      <th
                        scope="row"
                        className="text-foreground px-3 py-2.5 font-medium"
                      >
                        {acct.name}
                      </th>
                      <td className="px-3 py-2.5">
                        <Badge variant={statusBadgeVariant(acct.status)}>
                          {acct.status}
                        </Badge>
                      </td>
                      <td className="text-muted-foreground px-3 py-2.5">
                        {acct.owner || "UNASSIGNED"} ·{" "}
                        {acct.monthly_retainer_usd != null
                          ? `$${acct.monthly_retainer_usd.toLocaleString()}/mo`
                          : "MRR MISSING"}
                      </td>
                      <td className="text-muted-foreground px-3 py-2.5">
                        {acct.risk_reasons.length > 0 && (
                          <div>{acct.risk_reasons.join("; ")}</div>
                        )}
                        {acct.missing_fields.length > 0 && (
                          <div className="text-amber-700 dark:text-amber-300">
                            DATA MISSING: {acct.missing_fields.join(", ")}
                          </div>
                        )}
                        {acct.risk_reasons.length === 0 &&
                          acct.missing_fields.length === 0 &&
                          "No risk flags."}
                      </td>
                      <td className="text-foreground px-3 py-2.5">
                        {acct.intervention_48h}
                      </td>
                      <td className="px-3 py-2.5">
                        <Button
                          type="button"
                          variant="ghost"
                          size="sm"
                          disabled={deleteAccount.isPending}
                          className="min-h-11 min-w-11"
                          aria-label={`Remove ${acct.name}`}
                          onClick={() =>
                            handleDeleteOpsAccount(acct.id, acct.name)
                          }
                        >
                          <Trash2 className="size-3.5" aria-hidden="true" />
                        </Button>
                      </td>
                    </tr>
                  ))}
                  {!(state?.account_pulse?.accounts?.length ?? 0) && (
                    <tr>
                      <td
                        colSpan={6}
                        className="text-muted-foreground px-3 py-4 text-center"
                      >
                        No accounts tracked in this workspace yet. Add an active account above to populate Account Pulse and Client Firewall checks.
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          </div>

          {/* Card 2: Ship Gate (Blunt Unnamed Preflight Inspection Table) */}
          <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
            <form
              onSubmit={handleShipGateSubmit}
              aria-labelledby={`${tabBaseId}-sg-heading`}
              className="border-border bg-card space-y-4 rounded-xl border p-5 shadow-xs lg:col-span-5"
            >
              <div>
                <h3
                  id={`${tabBaseId}-sg-heading`}
                  className="text-foreground flex items-center gap-2 text-base font-semibold"
                >
                  <ClipboardCheck className="size-4" aria-hidden="true" />
                  <span>2. Ship Gate: Deliverable QA Preflight</span>
                </h3>
                <p className="text-muted-foreground mt-1 text-xs">
                  Unnamed blunt 6-gate inspection table. Catches foreign client leaks, AI disclaimers, em dashes, secrets, unfilled brackets, and missing required CCs.
                </p>
              </div>
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <div className="space-y-1">
                  <label
                    htmlFor={`${tabBaseId}-sg-client`}
                    className="text-foreground block text-xs font-medium"
                  >
                    Target Client *
                  </label>
                  <input
                    id={`${tabBaseId}-sg-client`}
                    type="text"
                    required
                    value={sgClient}
                    onChange={(e) => setSgClient(e.target.value)}
                    placeholder="Example Heating Demo"
                    className="border-input bg-background text-foreground min-h-11 w-full rounded-md border px-3 py-2 text-sm"
                  />
                </div>
                <div className="space-y-1">
                  <label
                    htmlFor={`${tabBaseId}-sg-title`}
                    className="text-foreground block text-xs font-medium"
                  >
                    Deliverable Title
                  </label>
                  <input
                    id={`${tabBaseId}-sg-title`}
                    type="text"
                    value={sgTitle}
                    onChange={(e) => setSgTitle(e.target.value)}
                    placeholder="Monthly Performance Recap"
                    className="border-input bg-background text-foreground min-h-11 w-full rounded-md border px-3 py-2 text-sm"
                  />
                </div>
              </div>
              <div className="space-y-1">
                <label
                  htmlFor={`${tabBaseId}-sg-cc`}
                  className="text-foreground block text-xs font-medium"
                >
                  Planned CC List
                </label>
                <input
                  id={`${tabBaseId}-sg-cc`}
                  type="text"
                  autoCorrect="off"
                  autoCapitalize="none"
                  value={sgCc}
                  onChange={(e) => setSgCc(e.target.value)}
                  placeholder="am@example.com"
                  className="border-input bg-background text-foreground min-h-11 w-full rounded-md border px-3 py-2 text-sm"
                />
              </div>
              <div className="space-y-1">
                <label
                  htmlFor={`${tabBaseId}-sg-draft`}
                  className="text-foreground block text-xs font-medium"
                >
                  Paste Client Copy / Report Text *
                </label>
                <textarea
                  id={`${tabBaseId}-sg-draft`}
                  rows={5}
                  required
                  value={sgDraft}
                  onChange={(e) => setSgDraft(e.target.value)}
                  placeholder="Paste email, slide copy, monthly report, or ad text to inspect..."
                  className="border-input bg-background text-foreground w-full rounded-md border px-3 py-2 text-sm"
                />
              </div>
              <Button
                type="submit"
                disabled={runShipGate.isPending}
                className="min-h-11 w-full"
              >
                Run 6-Gate Preflight Inspection
              </Button>
            </form>

            <div className="border-border bg-card space-y-4 rounded-xl border p-5 shadow-xs lg:col-span-7">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h3 className="text-foreground text-base font-semibold">
                  Preflight Inspection Table
                </h3>
                {displayedShipGate && (
                  <div className="flex flex-wrap items-center gap-2">
                    <Badge
                      variant={statusBadgeVariant(displayedShipGate.verdict)}
                    >
                      {displayedShipGate.verdict}
                    </Badge>
                    {shipGateHasFail ? (
                      <Badge variant="destructive" className="gap-1">
                        <AlertTriangle className="size-3" aria-hidden="true" />
                        BLOCKED: Fix FAIL Rows and Re-Run
                      </Badge>
                    ) : shipGateServerCleared ? (
                      <Badge variant="default" className="gap-1">
                        <CheckCircle2 className="size-3" aria-hidden="true" />
                        Cleared (Signed Off)
                      </Badge>
                    ) : pendingHumanTicks === 0 && requiredTickRows.length > 0 ? (
                      <Badge variant="secondary" className="gap-1">
                        Ready to Save Sign-Off
                      </Badge>
                    ) : pendingHumanTicks === 0 ? (
                      <Badge variant="secondary" className="gap-1">
                        Review Findings and Re-Run
                      </Badge>
                    ) : (
                      <Badge variant="outline" className="gap-1">
                        <AlertTriangle className="size-3" aria-hidden="true" />
                        {pendingHumanTicks} Human Check-Offs Remaining
                      </Badge>
                    )}
                    {!shipGateHasFail &&
                      requiredTickRows.length > 0 &&
                      !shipGateServerCleared && (
                        <Button
                          type="button"
                          size="sm"
                          disabled={
                            pendingHumanTicks > 0 ||
                            recordShipGateSignoff.isPending
                          }
                          className="min-h-10"
                          onClick={handleSaveShipGateSignoff}
                        >
                          {recordShipGateSignoff.isPending
                            ? "Saving..."
                            : "Save Human Sign-Off"}
                        </Button>
                      )}
                  </div>
                )}
              </div>

              {displayedShipGate ? (
                <div
                  tabIndex={0}
                  role="region"
                  aria-label="Ship Gate 6-point inspection results"
                  className="border-border overflow-x-auto rounded-lg border"
                >
                  <table className="w-full text-left text-xs">
                    <caption className="sr-only">
                      Blunt 6-gate deliverable preflight inspection results
                    </caption>
                    <thead className="bg-muted/60 text-muted-foreground">
                      <tr>
                        <th scope="col" className="px-3 py-2 font-semibold">
                          Gate
                        </th>
                        <th scope="col" className="px-3 py-2 font-semibold">
                          Result
                        </th>
                        <th scope="col" className="px-3 py-2 font-semibold">
                          Findings
                        </th>
                        <th scope="col" className="px-3 py-2 font-semibold">
                          Human Sign-Off
                        </th>
                      </tr>
                    </thead>
                    <tbody className="divide-border divide-y">
                      {displayedShipGate.rows.map((row) => {
                        const tickKey = `${displayedShipGate.id}:${row.id}`;
                        const chkId = `${tabBaseId}-tick-${displayedShipGate.id}-${row.id}`;
                        return (
                          <tr key={tickKey}>
                            <th
                              scope="row"
                              className="text-foreground px-3 py-2.5 font-medium"
                            >
                              {row.gate}
                            </th>
                            <td className="px-3 py-2.5">
                              <Badge variant={statusBadgeVariant(row.status)}>
                                {row.status}
                              </Badge>
                            </td>
                            <td className="text-muted-foreground px-3 py-2.5">
                              {row.detail}
                            </td>
                            <td className="px-3 py-2.5">
                              {row.requires_human_tick ? (
                                shipGateHasFail ? (
                                  <span className="text-destructive font-medium">
                                    Blocked until FAIL fixed
                                  </span>
                                ) : (
                                  <div className="flex items-center gap-2">
                                    <input
                                      id={chkId}
                                      type="checkbox"
                                      checked={Boolean(humanTicks[tickKey])}
                                      onChange={(e) =>
                                        setHumanTicks((prev) => ({
                                          ...prev,
                                          [tickKey]: e.target.checked,
                                        }))
                                      }
                                      className="size-4"
                                    />
                                    <label
                                      htmlFor={chkId}
                                      className="text-foreground cursor-pointer"
                                    >
                                      Reviewed
                                      <span className="sr-only">
                                        {`: ${row.gate}`}
                                      </span>
                                    </label>
                                  </div>
                                )
                              ) : (
                                <span className="text-muted-foreground">
                                  Auto-clean
                                </span>
                              )}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              ) : (
                <p className="text-muted-foreground text-sm">
                  Paste any client email, report, or deck copy on the left to run the 6-gate inspection table.
                </p>
              )}
            </div>
          </div>

          {/* Card 3: Friday Partner Pulse + Card 4: SOP Kickoff Grill */}
          <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
            <form
              onSubmit={handlePartnerPulseSubmit}
              aria-labelledby={`${tabBaseId}-pp-heading`}
              className="border-border bg-card space-y-4 rounded-xl border p-5 shadow-xs"
            >
              <div>
                <h3
                  id={`${tabBaseId}-pp-heading`}
                  className="text-foreground text-base font-semibold"
                >
                  3. Friday Partner Pulse (3-5 Lines + 1-Page PDF)
                </h3>
                <p className="text-muted-foreground mt-1 text-xs">
                  Compresses Account Pulse + Ship Gate metrics into a concise Managing Partner brief. Draft only; human reviews and sends manually.
                </p>
              </div>
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <div className="space-y-1">
                  <label
                    htmlFor={`${tabBaseId}-pp-week`}
                    className="text-foreground block text-xs font-medium"
                  >
                    Week Label
                  </label>
                  <input
                    id={`${tabBaseId}-pp-week`}
                    type="text"
                    value={ppWeek}
                    onChange={(e) => setPpWeek(e.target.value)}
                    className="border-input bg-background text-foreground min-h-11 w-full rounded-md border px-3 py-2 text-sm"
                  />
                </div>
                <div className="space-y-1">
                  <label
                    htmlFor={`${tabBaseId}-pp-cap`}
                    className="text-foreground block text-xs font-medium"
                  >
                    Capacity / Bandwidth Note
                  </label>
                  <input
                    id={`${tabBaseId}-pp-cap`}
                    type="text"
                    value={ppCapacity}
                    onChange={(e) => setPpCapacity(e.target.value)}
                    placeholder="AM pod at 82%, 2 slots open"
                    className="border-input bg-background text-foreground min-h-11 w-full rounded-md border px-3 py-2 text-sm"
                  />
                </div>
              </div>
              <div className="space-y-1">
                <label
                  htmlFor={`${tabBaseId}-pp-dec`}
                  className="text-foreground block text-xs font-medium"
                >
                  1-2 Partner Decisions Needed
                </label>
                <textarea
                  id={`${tabBaseId}-pp-dec`}
                  rows={2}
                  value={ppDecisions}
                  onChange={(e) => setPpDecisions(e.target.value)}
                  placeholder="Approve save-call offer on Red account; lock Q1 AM hiring slot."
                  className="border-input bg-background text-foreground w-full rounded-md border px-3 py-2 text-sm"
                />
              </div>
              <Button
                type="submit"
                disabled={generatePartnerPulse.isPending}
                className="min-h-11 w-full"
              >
                Generate 5-Line Partner Pulse & 1-Page Packet
              </Button>

              {displayedPartnerPulse && (
                <div className="border-border bg-muted/40 space-y-3 rounded-lg border p-3 text-xs">
                  <ul className="text-foreground list-disc space-y-1 pl-4">
                    {displayedPartnerPulse.summary_lines.map((line, idx) => (
                      <li key={`${idx}-${line}`}>{line}</li>
                    ))}
                  </ul>
                  <div className="flex flex-wrap gap-2">
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      className="min-h-10 gap-1.5"
                      onClick={() =>
                        handleCopy(
                          displayedPartnerPulse.summary_lines.join("\n"),
                          "5-Line Partner Pulse",
                        )
                      }
                    >
                      <Copy className="size-3.5" aria-hidden="true" />
                      <span>Copy 5-Line Summary</span>
                    </Button>
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      className="min-h-10 gap-1.5"
                      onClick={() =>
                        downloadHtmlArtifact(
                          `partner-pulse-${displayedPartnerPulse.week_label}.html`,
                          displayedPartnerPulse.export_html,
                        )
                      }
                    >
                      <Download className="size-3.5" aria-hidden="true" />
                      <span>Download 1-Page PDF/HTML</span>
                    </Button>
                  </div>
                </div>
              )}
            </form>

            {/* Card 4: SOP Kickoff Grill */}
            <form
              onSubmit={handleSopGrillSubmit}
              aria-labelledby={`${tabBaseId}-sop-heading`}
              className="border-border bg-card space-y-4 rounded-xl border p-5 shadow-xs"
            >
              <div>
                <h3
                  id={`${tabBaseId}-sop-heading`}
                  className="text-foreground text-base font-semibold"
                >
                  4. SOP Grill (Sales-to-AM Kickoff Stress-Test)
                </h3>
                <p className="text-muted-foreground mt-1 text-xs">
                  Run before Day-1 client kickoff to catch SOW mismatches, missing access owners, and unclear CCs early.
                </p>
              </div>
              <div className="space-y-1">
                <label
                  htmlFor={`${tabBaseId}-sop-subject`}
                  className="text-foreground block text-xs font-medium"
                >
                  New Client / SOP Name *
                </label>
                <input
                  id={`${tabBaseId}-sop-subject`}
                  type="text"
                  required
                  value={sopSubject}
                  onChange={(e) => setSopSubject(e.target.value)}
                  placeholder="New Client Onboarding Kickoff"
                  className="border-input bg-background text-foreground min-h-11 w-full rounded-md border px-3 py-2 text-sm"
                />
              </div>

              {(state?.grill_questions?.sop ?? []).map((q) => (
                <fieldset
                  key={q.id}
                  className="border-border space-y-2 rounded-lg border p-3"
                >
                  <legend className="text-foreground px-1 text-xs font-semibold">
                    {q.prompt}
                  </legend>
                  <div className="space-y-1.5">
                    {q.options.map((opt) => {
                      const radioId = `${tabBaseId}-sop-${q.id}-${opt.id}`;
                      return (
                        <div
                          key={opt.id}
                          className="flex items-start gap-2.5 text-xs"
                        >
                          <input
                            id={radioId}
                            type="radio"
                            name={`sop-${q.id}`}
                            checked={sopAnswers[q.id] === opt.id}
                            onChange={() =>
                              setSopAnswers((prev) => ({
                                ...prev,
                                [q.id]: opt.id,
                              }))
                            }
                            className="mt-0.5 size-4 shrink-0"
                          />
                          <label
                            htmlFor={radioId}
                            className="text-foreground cursor-pointer leading-snug"
                          >
                            {opt.label}
                          </label>
                        </div>
                      );
                    })}
                  </div>
                </fieldset>
              ))}

              <Button
                type="submit"
                disabled={evaluateGrillMe.isPending}
                className="min-h-11 w-full"
              >
                Verify Kickoff Readiness
              </Button>

              {activeSopGrill && (
                <div className="border-border bg-muted/40 space-y-2 rounded-lg border p-3 text-xs">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-foreground font-semibold">
                      {activeSopGrill.subject}: {activeSopGrill.score}/100
                    </span>
                    <Badge variant={statusBadgeVariant(activeSopGrill.verdict)}>
                      {activeSopGrill.verdict}
                    </Badge>
                  </div>
                  <ul className="text-muted-foreground list-disc space-y-1 pl-4">
                    {activeSopGrill.next_actions.map((a, idx) => (
                      <li key={`${idx}-${a}`}>{a}</li>
                    ))}
                  </ul>
                </div>
              )}
            </form>
          </div>
        </div>
      )}

      {/* Governance reminder footer */}
      <div className="border-border bg-muted/30 text-muted-foreground flex flex-wrap items-center justify-between gap-2 rounded-lg border px-4 py-2.5 text-xs">
        <span className="inline-flex items-center gap-1.5">
          {sandboxLocked === true ? (
            <ShieldCheck className="size-3.5 text-emerald-600" aria-hidden="true" />
          ) : sandboxLocked === false ? (
            <ShieldAlert className="text-destructive size-3.5" aria-hidden="true" />
          ) : (
            <Lock className="text-muted-foreground size-3.5" aria-hidden="true" />
          )}
          All Playbook Studio state is isolated to your workspace owner scope with zero external auto-sends.
        </span>
      </div>
    </div>
  );
}
