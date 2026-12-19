"use client";

import {
  AlertTriangle,
  ArrowRight,
  BadgeCheck,
  Briefcase,
  Check,
  CheckCircle2,
  Copy,
  Download,
  ExternalLink,
  Eye,
  EyeOff,
  FileText,
  KeyRound,
  Lock,
  Plus,
  Save,
  Send,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Trash2,
  Upload,
  X,
} from "lucide-react";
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
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import {
  useDeleteUpworkGig,
  useGenerateUpworkProposal,
  useGhlPipelines,
  useGhlStatus,
  useImportUpworkGigs,
  usePromoteUpworkGigToRfp,
  usePushUpworkGigToGhl,
  useUpdateUpworkGig,
  useUpdateUpworkProfile,
  useUpworkGigs,
  useUpworkProfile,
} from "@/core/tools/hooks";
import {
  UPWORK_MIN_HOURLY_RATE_USD,
  type ToolPanelProps,
  type UpworkGig,
  type UpworkGigRecommendation,
  type UpworkGigStage,
  type UpworkPortfolioCase,
  type UpworkProfile,
  type UpworkRetainerTier,
  type UpworkScoreBreakdown,
  type UpworkScreeningAnswer,
  type UpworkSpecializedProfile,
} from "@/core/tools/types";
import { cn } from "@/lib/utils";

type UpworkSubView = "pipeline" | "profile";
type IntakeMode = "paste" | "structured" | "csv";
type GigFilterKey =
  | "all"
  | "qualified"
  | "apply_now"
  | "applied"
  | "interviewing"
  | "won_mrr"
  | "skipped";

const FIELD_CLASS =
  "border-input bg-background text-foreground focus-visible:ring-ring min-h-10 w-full min-w-0 rounded-md border px-3 py-2 text-sm shadow-xs focus-visible:outline-none focus-visible:ring-2 disabled:cursor-not-allowed disabled:opacity-60";

const STAGE_OPTIONS: readonly { value: UpworkGigStage; label: string }[] = [
  { value: "discovered", label: "Discovered" },
  { value: "shortlisted", label: "Shortlisted" },
  { value: "proposal_drafted", label: "Proposal Drafted" },
  { value: "applied", label: "Applied" },
  { value: "interviewing", label: "Interviewing" },
  { value: "won_mrr", label: "Won MRR" },
  { value: "lost", label: "Lost" },
  { value: "skipped", label: "Skipped: Below $50/hr Floor" },
];

const FILTER_OPTIONS: readonly { id: GigFilterKey; label: string }[] = [
  { id: "all", label: "All" },
  { id: "qualified", label: "Qualified >= $50/hr" },
  { id: "apply_now", label: "Apply Now" },
  { id: "applied", label: "Applied" },
  { id: "interviewing", label: "Interviewing" },
  { id: "won_mrr", label: "Won MRR" },
  { id: "skipped", label: "Skipped < $50/hr" },
];

const SCORE_AXES: readonly {
  key: keyof UpworkScoreBreakdown;
  label: string;
  max: number;
}[] = [
  { key: "retainer_fit", label: "Retainer Fit", max: 20 },
  { key: "rate_quality", label: "Rate Quality (>= $50/hr)", max: 20 },
  { key: "client_quality", label: "Client Quality", max: 20 },
  { key: "connects_roi", label: "Connects ROI", max: 20 },
  { key: "stack_match", label: "Stack Match", max: 20 },
];

const DEFAULT_BRAND_ASSET_CARDS = [
  {
    key: "logo_square_png",
    label: "Square Agency Avatar (512px PNG)",
    usage: "Upload as Upwork Agency Logo and Avatar",
    src: "/tools/brand/momentum-ai-logo-512.png",
    filename: "momentum-ai-logo-512.png",
    surfaceClass: "bg-white text-slate-900",
    imgClass: "h-20 w-20 object-contain",
  },
  {
    key: "logo_horizontal_svg",
    label: "Horizontal Primary Lockup (SVG)",
    usage: "Use in proposals, portfolio covers, and Loom intros",
    src: "/tools/brand/momentum-ai-logo-horizontal.svg",
    filename: "momentum-ai-logo-horizontal.svg",
    surfaceClass: "bg-white text-slate-900",
    imgClass: "h-10 w-auto max-w-full object-contain",
  },
  {
    key: "mark_dark_png",
    label: "AMA Dark Brand Mark (PNG)",
    usage: "Use on dark case study thumbnails and banners",
    src: "/tools/brand/ama-mark-dark.png",
    filename: "ama-mark-dark.png",
    surfaceClass: "bg-slate-950 text-slate-100",
    imgClass: "h-20 w-20 object-contain",
  },
  {
    key: "wordmark_svg",
    label: "AMA Wordmark (SVG)",
    usage: "Use for clean headers and agency collateral",
    src: "/tools/brand/ama-wordmark.svg",
    filename: "ama-wordmark.svg",
    surfaceClass: "bg-white text-slate-900",
    imgClass: "h-10 w-auto max-w-full object-contain",
  },
] as const;

const DEFAULT_SPECIALIZED_PROFILES: readonly UpworkSpecializedProfile[] = [
  {
    slug: "ai-agents-automation",
    title: "AI Agents & Automation",
    headline: "Managed AI Agents, Voice Receptionists & Workflow Automation",
    hourly_rate_usd: 125,
    overview:
      "We design, deploy, and operate production AI agents for service businesses and growth teams. Every build starts with a focused 2-week quick win and transitions into a monitored monthly retainer with clear KPI ownership.",
    skills: [
      "AI Agents",
      "LangGraph",
      "Python",
      "FastAPI",
      "Voice AI",
      "Workflow Automation",
    ],
  },
  {
    slug: "ghl-crm-revops",
    title: "GoHighLevel CRM & Revenue Ops",
    headline: "GoHighLevel API v2 Architecture, Pipelines & Automated Follow-Up",
    hourly_rate_usd: 110,
    overview:
      "We turn GoHighLevel into a clean revenue operating system: API v2 integrations, multi-stage pipelines, lead-routing workflows, speed-to-lead automation, and executive reporting dashboards.",
    skills: [
      "GoHighLevel",
      "GHL API v2",
      "CRM Architecture",
      "Webhooks",
      "Revenue Operations",
    ],
  },
  {
    slug: "linkedin-outbound-growth",
    title: "LinkedIn & Outbound Growth",
    headline: "B2B Outbound Pipeline Systems, LinkedIn Sequencing & CRM Sync",
    hourly_rate_usd: 95,
    overview:
      "We build repeatable B2B outbound pipelines connecting LinkedIn Developer API workflows, prospect enrichment, multi-step follow-ups, and automated CRM deal creation with strict deliverability hygiene.",
    skills: [
      "B2B Lead Generation",
      "LinkedIn API",
      "Outbound Sales Systems",
      "CRM Sync",
      "Copywriting",
    ],
  },
  {
    slug: "fullstack-web-seo",
    title: "Full-Stack Web & SEO",
    headline: "High-Converting Next.js Websites, CRO Landing Pages & Technical SEO",
    hourly_rate_usd: 100,
    overview:
      "We ship fast, conversion-focused Next.js and React web apps paired with technical SEO, analytics attribution, and ongoing monthly optimization retainers.",
    skills: [
      "Next.js",
      "TypeScript",
      "React",
      "Technical SEO",
      "Conversion Rate Optimization",
    ],
  },
];

const DEFAULT_RETAINER_TIERS: readonly UpworkRetainerTier[] = [
  {
    name: "Growth Automation Retainer",
    monthly_usd: 2500,
    summary: "Managed workflows, CRM sync, and monthly optimization.",
    deliverables: [
      "Core AI workflow monitoring",
      "GoHighLevel pipeline & webhook maintenance",
      "Bi-weekly KPI review",
    ],
  },
  {
    name: "Managed Agent Services",
    monthly_usd: 5000,
    summary: "Dedicated production AI agents plus outbound and RevOps scale.",
    deliverables: [
      "Multi-agent workflows and voice/chat tuning",
      "Bi-directional GHL and LinkedIn automation",
      "Weekly iteration sprint and reporting",
    ],
  },
  {
    name: "Enterprise AI Partner",
    monthly_usd: 8500,
    summary: "Full-stack AI engineering, custom integrations, and priority SLA.",
    deliverables: [
      "Custom API integrations and governance",
      "Dedicated engineering sprint capacity",
      "Executive ROI dashboard and SLA coverage",
    ],
  },
];

const CURRENCY_FMT = new Intl.NumberFormat("en-US", {
  style: "currency",
  currency: "USD",
  maximumFractionDigits: 0,
});

function formatCurrency(value: number | null | undefined): string {
  const safe = typeof value === "number" && Number.isFinite(value) ? value : 0;
  return CURRENCY_FMT.format(safe);
}

function isSafeHttpUrl(raw?: string | null): boolean {
  if (!raw) return false;
  try {
    const parsed = new URL(raw);
    return parsed.protocol === "https:" || parsed.protocol === "http:";
  } catch {
    return false;
  }
}

function formatGigRate(gig: UpworkGig): string {
  if (gig.contract_type === "fixed" || gig.fixed_budget_usd) {
    const budget = gig.fixed_budget_usd
      ? formatCurrency(gig.fixed_budget_usd)
      : "Fixed";
    if (gig.effective_hourly_usd) {
      return `${budget} (~$${Math.round(gig.effective_hourly_usd)}/hr)`;
    }
    return budget;
  }
  if (gig.hourly_min_usd && gig.hourly_max_usd) {
    return `$${Math.round(gig.hourly_min_usd)}-$${Math.round(gig.hourly_max_usd)}/hr`;
  }
  if (gig.hourly_max_usd) {
    return `Up to $${Math.round(gig.hourly_max_usd)}/hr`;
  }
  if (gig.hourly_min_usd) {
    return `$${Math.round(gig.hourly_min_usd)}+/hr`;
  }
  if (gig.effective_hourly_usd) {
    return `$${Math.round(gig.effective_hourly_usd)}/hr`;
  }
  return "Rate not specified";
}

function recommendationBadge(
  rec: UpworkGigRecommendation,
  belowFloor: boolean,
): { label: string; className: string } {
  if (belowFloor || rec === "skip_below_floor") {
    return {
      label: "Skipped: Below $50/hr Floor",
      className:
        "border-rose-600/40 bg-rose-600/15 text-rose-800 dark:text-rose-300",
    };
  }
  if (rec === "apply_now") {
    return {
      label: "Apply Now",
      className:
        "border-emerald-600/40 bg-emerald-600/15 text-emerald-800 dark:text-emerald-300",
    };
  }
  if (rec === "strong_fit") {
    return {
      label: "Strong Fit",
      className: "border-sky-600/40 bg-sky-600/15 text-sky-900 dark:text-sky-300",
    };
  }
  if (rec === "review") {
    return {
      label: "Review",
      className:
        "border-amber-600/40 bg-amber-500/15 text-amber-900 dark:text-amber-300",
    };
  }
  return {
    label: "Skip",
    className: "border-border bg-muted text-muted-foreground",
  };
}

function previewRateFloorFromRawText(rawText: string): {
  status: "unknown" | "ok" | "below_floor";
  message: string;
} {
  const text = rawText.trim();
  if (!text) {
    return { status: "unknown", message: "" };
  }
  // Hourly range e.g. $25-$40/hr or $50 - $90 / hr
  const rangeMatch =
    /\$\s*(\d+(?:\.\d+)?)\s*(?:-|to)\s*\$?\s*(\d+(?:\.\d+)?)\s*(?:\/\s*hr|per\s*hour|hourly)/i.exec(
      text,
    );
  if (rangeMatch?.[1] && rangeMatch[2]) {
    const low = Number(rangeMatch[1]);
    const high = Number(rangeMatch[2]);
    if (high < UPWORK_MIN_HOURLY_RATE_USD) {
      return {
        status: "below_floor",
        message: `Detected $${low}-$${high}/hr (below $${UPWORK_MIN_HOURLY_RATE_USD}/hr floor). Importing will auto-reject and mark Skipped: Below $50/hr Floor.`,
      };
    }
    return {
      status: "ok",
      message: `Detected $${low}-$${high}/hr. Meets the $${UPWORK_MIN_HOURLY_RATE_USD}/hr minimum floor.`,
    };
  }
  // Single hourly e.g. $35/hr
  const singleMatch = /\$\s*(\d+(?:\.\d+)?)\s*(?:\/\s*hr|per\s*hour|hourly)/i.exec(
    text,
  );
  if (singleMatch?.[1]) {
    const rate = Number(singleMatch[1]);
    if (rate < UPWORK_MIN_HOURLY_RATE_USD) {
      return {
        status: "below_floor",
        message: `Detected $${rate}/hr (below $${UPWORK_MIN_HOURLY_RATE_USD}/hr floor). Importing will auto-reject and mark Skipped: Below $50/hr Floor.`,
      };
    }
    return {
      status: "ok",
      message: `Detected $${rate}/hr. Meets the $${UPWORK_MIN_HOURLY_RATE_USD}/hr minimum floor.`,
    };
  }
  // Fixed budget e.g. Fixed-price $300
  const fixedMatch = /(?:fixed(?:\s*price)?|budget)[:\s]*\$\s*([\d,]+)/i.exec(
    text,
  );
  if (fixedMatch?.[1]) {
    const budget = Number(fixedMatch[1].replace(/,/g, ""));
    const hasRetainer = /retainer|ongoing|monthly|long[- ]term/i.test(text);
    if (budget < 500 && !hasRetainer) {
      return {
        status: "below_floor",
        message: `Detected fixed budget $${budget} without retainer signal (below $500 / $50/hr floor). Will be marked Skipped: Below $50/hr Floor.`,
      };
    }
    return {
      status: "ok",
      message: `Detected fixed budget ${formatCurrency(budget)}. Ready to score for MRR fit.`,
    };
  }
  return {
    status: "unknown",
    message: `Server enforces the $${UPWORK_MIN_HOURLY_RATE_USD}/hr hard floor automatically on import.`,
  };
}

function previewStructuredFloor(params: {
  contractType: "hourly" | "fixed";
  hourlyMin: string;
  hourlyMax: string;
  fixedBudget: string;
  estimatedHours: string;
  description: string;
}): { status: "unknown" | "ok" | "below_floor"; message: string } {
  if (params.contractType === "hourly") {
    const min = params.hourlyMin.trim() ? Number(params.hourlyMin) : null;
    const max = params.hourlyMax.trim() ? Number(params.hourlyMax) : null;
    const effective = max ?? min;
    if (effective === null || !Number.isFinite(effective)) {
      return { status: "unknown", message: "" };
    }
    if (effective < UPWORK_MIN_HOURLY_RATE_USD) {
      return {
        status: "below_floor",
        message: `Rate $${effective}/hr is below the $${UPWORK_MIN_HOURLY_RATE_USD}/hr hard floor. Will be rejected and marked Skipped: Below $50/hr Floor.`,
      };
    }
    return {
      status: "ok",
      message: `Rate $${effective}/hr meets the $${UPWORK_MIN_HOURLY_RATE_USD}/hr minimum floor.`,
    };
  }
  const budget = params.fixedBudget.trim() ? Number(params.fixedBudget) : null;
  const hours = params.estimatedHours.trim()
    ? Number(params.estimatedHours)
    : null;
  if (budget === null || !Number.isFinite(budget)) {
    return { status: "unknown", message: "" };
  }
  if (hours && Number.isFinite(hours) && hours > 0) {
    const implied = budget / hours;
    if (implied < UPWORK_MIN_HOURLY_RATE_USD) {
      return {
        status: "below_floor",
        message: `Implied effective rate $${Math.round(implied)}/hr is below the $${UPWORK_MIN_HOURLY_RATE_USD}/hr floor. Will be marked Skipped: Below $50/hr Floor.`,
      };
    }
    return {
      status: "ok",
      message: `Implied rate $${Math.round(implied)}/hr meets the $${UPWORK_MIN_HOURLY_RATE_USD}/hr floor.`,
    };
  }
  const hasRetainer = /retainer|ongoing|monthly|long[- ]term/i.test(
    params.description,
  );
  if (budget < 500 && !hasRetainer) {
    return {
      status: "below_floor",
      message: `Fixed budget ${formatCurrency(budget)} is below $500 without retainer signals. Will be marked Skipped: Below $50/hr Floor.`,
    };
  }
  return {
    status: "ok",
    message: `Fixed budget ${formatCurrency(budget)} qualifies for MRR scoring.`,
  };
}

function openNativeDialog(dialog: HTMLDialogElement | null): void {
  if (!dialog) return;
  if (typeof dialog.showModal === "function") {
    if (!dialog.open) dialog.showModal();
  } else {
    dialog.setAttribute("open", "");
  }
}

function closeNativeDialog(dialog: HTMLDialogElement | null): void {
  if (!dialog) return;
  if (typeof dialog.close === "function" && dialog.open) {
    dialog.close();
  } else {
    dialog.removeAttribute("open");
  }
}

async function copyTextToClipboard(text: string): Promise<boolean> {
  if (typeof navigator !== "undefined" && navigator.clipboard?.writeText) {
    await navigator.clipboard.writeText(text);
    return true;
  }
  return false;
}

export function UpworkToolPanel({ onNotify, onOpenTab }: ToolPanelProps) {
  const uid = useId();
  const [subView, setSubView] = useState<UpworkSubView>("pipeline");
  const subViewTabRefs = useRef<Record<UpworkSubView, HTMLButtonElement | null>>(
    {
      pipeline: null,
      profile: null,
    },
  );

  const [statusMessage, setStatusMessage] = useState<string | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [copiedKey, setCopiedKey] = useState<string | null>(null);

  // Data queries
  const gigsQuery = useUpworkGigs();
  const profileQuery = useUpworkProfile();
  const ghlStatusQuery = useGhlStatus();
  const ghlConnected = Boolean(
    ghlStatusQuery.data?.connected ?? ghlStatusQuery.data?.configured,
  );

  const allGigs = useMemo(() => gigsQuery.data?.gigs ?? [], [gigsQuery.data]);
  const minFloorUsd =
    gigsQuery.data?.min_hourly_rate_usd ?? UPWORK_MIN_HOURLY_RATE_USD;

  // Compute fallback metrics if backend omitted any key
  const metrics = useMemo(() => {
    if (gigsQuery.data?.metrics) return gigsQuery.data.metrics;
    const qualified = allGigs.filter((g) => !g.below_rate_floor);
    const skipped = allGigs.filter((g) => g.below_rate_floor);
    return {
      min_hourly_rate_usd: minFloorUsd,
      total_gigs: allGigs.length,
      qualified_gigs: qualified.length,
      skipped_below_floor: skipped.length,
      projected_monthly_mrr_usd: qualified.reduce(
        (acc, g) => acc + (g.estimated_monthly_mrr_usd || 0),
        0,
      ),
      won_monthly_mrr_usd: qualified
        .filter((g) => g.stage === "won_mrr")
        .reduce((acc, g) => acc + (g.estimated_monthly_mrr_usd || 0), 0),
      connects_spent: allGigs.reduce((acc, g) => acc + (g.connects_spent || 0), 0),
    };
  }, [allGigs, gigsQuery.data?.metrics, minFloorUsd]);

  // Mutations
  const importGigsMutation = useImportUpworkGigs();
  const updateGigMutation = useUpdateUpworkGig();
  const deleteGigMutation = useDeleteUpworkGig();
  const generateProposalMutation = useGenerateUpworkProposal();
  const promoteRfpMutation = usePromoteUpworkGigToRfp();
  const pushGhlMutation = usePushUpworkGigToGhl();
  const updateProfileMutation = useUpdateUpworkProfile();

  // Intake form state
  const [intakeMode, setIntakeMode] = useState<IntakeMode>("paste");
  const [rawListingText, setRawListingText] = useState("");
  const [csvBatchText, setCsvBatchText] = useState("");
  const [structTitle, setStructTitle] = useState("");
  const [structUrl, setStructUrl] = useState("");
  const [structType, setStructType] = useState<"hourly" | "fixed">("hourly");
  const [structHourlyMin, setStructHourlyMin] = useState("65");
  const [structHourlyMax, setStructHourlyMax] = useState("125");
  const [structFixedBudget, setStructFixedBudget] = useState("");
  const [structEstHours, setStructEstHours] = useState("");
  const [structDuration, setStructDuration] = useState("3 to 6 months");
  const [structClientSpend, setStructClientSpend] = useState("");
  const [structPaymentVerified, setStructPaymentVerified] = useState(true);
  const [structConnects, setStructConnects] = useState("12");
  const [structSkills, setStructSkills] = useState(
    "AI Agents, GoHighLevel, Automation",
  );
  const [structDescription, setStructDescription] = useState("");
  const [intakeError, setIntakeError] = useState<string | null>(null);

  // Filter & selection state
  const [activeFilter, setActiveFilter] = useState<GigFilterKey>("all");
  const [searchTerm, setSearchTerm] = useState("");
  const [selectedGigId, setSelectedGigId] = useState<string | null>(null);
  const [confirmDeleteGigId, setConfirmDeleteGigId] = useState<string | null>(
    null,
  );

  // Active gig editor state
  const [gigStage, setGigStage] = useState<UpworkGigStage>("discovered");
  const [gigProposedRate, setGigProposedRate] = useState("");
  const [gigProposedRateError, setGigProposedRateError] = useState<
    string | null
  >(null);
  const [gigConnectsSpent, setGigConnectsSpent] = useState("0");
  const [gigNotes, setGigNotes] = useState("");
  const [retainerHook, setRetainerHook] = useState(true);
  const [proposalTone, setProposalTone] = useState<
    "direct" | "executive" | "technical"
  >("direct");
  const [customAngle, setCustomAngle] = useState("");
  const [coverLetter, setCoverLetter] = useState("");
  const [screeningAnswers, setScreeningAnswers] = useState<
    UpworkScreeningAnswer[]
  >([]);
  const [loomOutline, setLoomOutline] = useState<string[]>([]);

  // Push to GHL modal state
  const ghlDialogRef = useRef<HTMLDialogElement | null>(null);
  const [ghlModalOpen, setGhlModalOpen] = useState(false);
  const [ghlPipelineId, setGhlPipelineId] = useState("");
  const [ghlStageId, setGhlStageId] = useState("");
  const ghlPipelinesQuery = useGhlPipelines(ghlModalOpen && ghlConnected);
  const ghlPipelines = useMemo(
    () => ghlPipelinesQuery.data ?? [],
    [ghlPipelinesQuery.data],
  );

  // Profile Kit form state
  const [profileAgencyName, setProfileAgencyName] = useState("Momentum AI");
  const [profileHeadline, setProfileHeadline] = useState("");
  const [profileOverview, setProfileOverview] = useState("");
  const [profileMinRate, setProfileMinRate] = useState("50");
  const [profileTargetRate, setProfileTargetRate] = useState("125");
  const [profileRetainerFloor, setProfileRetainerFloor] = useState("2500");
  const [profileRateError, setProfileRateError] = useState<string | null>(null);
  const [profileMinRateError, setProfileMinRateError] = useState<string | null>(
    null,
  );
  const [profileSkills, setProfileSkills] = useState<string[]>([]);
  const [newSkillInput, setNewSkillInput] = useState("");
  const [profileSpecialized, setProfileSpecialized] = useState<
    UpworkSpecializedProfile[]
  >(() => [...DEFAULT_SPECIALIZED_PROFILES]);
  const [profileCases, setProfileCases] = useState<UpworkPortfolioCase[]>([]);
  const [profileRetainerTiers, setProfileRetainerTiers] = useState<
    UpworkRetainerTier[]
  >(() => [...DEFAULT_RETAINER_TIERS]);
  const [newCaseTitle, setNewCaseTitle] = useState("");
  const [newCaseClientType, setNewCaseClientType] = useState("");
  const [newCaseOutcome, setNewCaseOutcome] = useState("");
  const [newCaseStack, setNewCaseStack] = useState("");

  // Optional Upwork API v2 OAuth credentials (write-only)
  const [oauthApiKey, setOauthApiKey] = useState("");
  const [oauthApiSecret, setOauthApiSecret] = useState("");
  const [showOauthSecret, setShowOauthSecret] = useState(false);

  // Hydrate Profile Kit state when server profile arrives
  useEffect(() => {
    const p: UpworkProfile | undefined = profileQuery.data;
    if (!p) return;
    setProfileAgencyName(p.agency_name || "Momentum AI");
    setProfileHeadline(p.headline || "");
    setProfileOverview(p.overview || "");
    setProfileMinRate(
      String(Math.max(UPWORK_MIN_HOURLY_RATE_USD, p.min_hourly_rate_usd || 50)),
    );
    setProfileTargetRate(
      String(
        Math.max(UPWORK_MIN_HOURLY_RATE_USD, p.target_hourly_rate_usd || 125),
      ),
    );
    setProfileRetainerFloor(String(p.retainer_floor_usd || 2500));
    setProfileSkills(Array.isArray(p.skills) ? p.skills : []);
    setProfileSpecialized(
      Array.isArray(p.specialized_profiles) && p.specialized_profiles.length > 0
        ? p.specialized_profiles
        : [...DEFAULT_SPECIALIZED_PROFILES],
    );
    setProfileCases(Array.isArray(p.portfolio_cases) ? p.portfolio_cases : []);
    setProfileRetainerTiers(
      Array.isArray(p.retainer_tiers) && p.retainer_tiers.length > 0
        ? p.retainer_tiers
        : [...DEFAULT_RETAINER_TIERS],
    );
  }, [profileQuery.data]);

  // Filtered and sorted gigs (mrr_score desc)
  const filteredGigs = useMemo(() => {
    const q = searchTerm.trim().toLowerCase();
    const list = allGigs.filter((gig) => {
      if (activeFilter === "qualified" && gig.below_rate_floor) return false;
      if (
        activeFilter === "apply_now" &&
        (gig.below_rate_floor || gig.recommendation !== "apply_now")
      ) {
        return false;
      }
      if (activeFilter === "applied" && gig.stage !== "applied") return false;
      if (activeFilter === "interviewing" && gig.stage !== "interviewing") {
        return false;
      }
      if (activeFilter === "won_mrr" && gig.stage !== "won_mrr") return false;
      if (
        activeFilter === "skipped" &&
        !gig.below_rate_floor &&
        gig.stage !== "skipped"
      ) {
        return false;
      }
      if (!q) return true;
      return (
        gig.title.toLowerCase().includes(q) ||
        (gig.description ?? "").toLowerCase().includes(q) ||
        (gig.skills ?? []).some((s) => s.toLowerCase().includes(q))
      );
    });
    return [...list].sort((a, b) => {
      if (b.mrr_score !== a.mrr_score) return b.mrr_score - a.mrr_score;
      return (
        (b.estimated_monthly_mrr_usd || 0) - (a.estimated_monthly_mrr_usd || 0)
      );
    });
  }, [allGigs, activeFilter, searchTerm]);

  const selectedGig: UpworkGig | null = useMemo(() => {
    if (selectedGigId) {
      const match = filteredGigs.find((g) => g.id === selectedGigId);
      if (match) return match;
    }
    return filteredGigs[0] ?? null;
  }, [filteredGigs, selectedGigId]);

  // Hydrate gig inspector fields whenever selected gig changes
  useEffect(() => {
    if (!selectedGig) {
      setGigStage("discovered");
      setGigProposedRate("");
      setGigProposedRateError(null);
      setGigConnectsSpent("0");
      setGigNotes("");
      setCoverLetter("");
      setScreeningAnswers([]);
      setLoomOutline([]);
      return;
    }
    setGigStage(selectedGig.stage);
    const rateVal =
      selectedGig.proposed_rate_usd ?? selectedGig.recommended_bid_hourly_usd;
    setGigProposedRate(rateVal ? String(rateVal) : "");
    setGigProposedRateError(null);
    setGigConnectsSpent(String(selectedGig.connects_spent ?? 0));
    setGigNotes(selectedGig.notes ?? "");
    setCoverLetter(selectedGig.proposal_text ?? "");
    setScreeningAnswers(
      Array.isArray(selectedGig.screening_answers)
        ? selectedGig.screening_answers
        : [],
    );
    setLoomOutline(
      Array.isArray(selectedGig.loom_outline) ? selectedGig.loom_outline : [],
    );
  }, [selectedGig]);

  useEffect(() => {
    if (ghlModalOpen) {
      openNativeDialog(ghlDialogRef.current);
    } else {
      closeNativeDialog(ghlDialogRef.current);
    }
  }, [ghlModalOpen]);

  const rawFloorPreview = useMemo(
    () => previewRateFloorFromRawText(rawListingText),
    [rawListingText],
  );

  const structuredFloorPreview = useMemo(
    () =>
      previewStructuredFloor({
        contractType: structType,
        hourlyMin: structHourlyMin,
        hourlyMax: structHourlyMax,
        fixedBudget: structFixedBudget,
        estimatedHours: structEstHours,
        description: structDescription,
      }),
    [
      structType,
      structHourlyMin,
      structHourlyMax,
      structFixedBudget,
      structEstHours,
      structDescription,
    ],
  );

  const brandAssetCards = useMemo(() => {
    const assets = profileQuery.data?.brand_assets;
    return DEFAULT_BRAND_ASSET_CARDS.map((card) => ({
      ...card,
      src: assets?.[card.key] ?? card.src,
    }));
  }, [profileQuery.data?.brand_assets]);

  function announce(msg: string) {
    setErrorMessage(null);
    setStatusMessage(msg);
    onNotify?.(msg);
  }

  function showError(err: unknown, fallback: string) {
    const msg = err instanceof Error && err.message ? err.message : fallback;
    setErrorMessage(msg);
    setStatusMessage(null);
  }

  async function handleCopy(key: string, text: string, label: string) {
    try {
      await copyTextToClipboard(text);
      setCopiedKey(key);
      window.setTimeout(() => {
        setCopiedKey((curr) => (curr === key ? null : curr));
      }, 2000);
      announce(`Copied ${label} to clipboard.`);
    } catch {
      showError(null, `Clipboard access blocked while copying ${label}.`);
    }
  }

  function handleSubViewKeyDown(
    event: KeyboardEvent<HTMLButtonElement>,
    current: UpworkSubView,
  ) {
    if (
      event.key === "ArrowRight" ||
      event.key === "ArrowLeft" ||
      event.key === "Home" ||
      event.key === "End"
    ) {
      event.preventDefault();
      const next: UpworkSubView =
        event.key === "Home"
          ? "pipeline"
          : event.key === "End"
            ? "profile"
            : current === "pipeline"
              ? "profile"
              : "pipeline";
      setSubView(next);
      subViewTabRefs.current[next]?.focus();
    }
  }

  async function handleImportSubmit(event: FormEvent) {
    event.preventDefault();
    setIntakeError(null);
    try {
      if (intakeMode === "paste") {
        if (!rawListingText.trim()) {
          setIntakeError("Paste an Upwork job listing before importing.");
          return;
        }
        const res = await importGigsMutation.mutateAsync({
          raw_text: rawListingText.trim(),
        });
        setRawListingText("");
        if (res.gigs[0]) setSelectedGigId(res.gigs[0].id);
        announce(
          `Imported ${res.imported} gig (${res.qualified} qualified >= $50/hr, ${res.skipped_below_floor} skipped below $50/hr floor).`,
        );
        return;
      }

      if (intakeMode === "csv") {
        if (!csvBatchText.trim()) {
          setIntakeError("Paste or upload CSV rows before importing.");
          return;
        }
        const res = await importGigsMutation.mutateAsync({
          csv_text: csvBatchText.trim(),
        });
        setCsvBatchText("");
        if (res.gigs[0]) setSelectedGigId(res.gigs[0].id);
        announce(
          `Batch imported ${res.imported} gigs (${res.qualified} qualified, ${res.skipped_below_floor} skipped below $50/hr floor).`,
        );
        return;
      }

      if (!structTitle.trim()) {
        setIntakeError("Enter a gig title before importing.");
        return;
      }
      const skills = structSkills
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean);
      const res = await importGigsMutation.mutateAsync({
        gigs: [
          {
            title: structTitle.trim(),
            url: structUrl.trim() || undefined,
            contract_type: structType,
            hourly_min_usd:
              structType === "hourly" && structHourlyMin.trim()
                ? Number(structHourlyMin)
                : null,
            hourly_max_usd:
              structType === "hourly" && structHourlyMax.trim()
                ? Number(structHourlyMax)
                : null,
            fixed_budget_usd:
              structType === "fixed" && structFixedBudget.trim()
                ? Number(structFixedBudget)
                : null,
            estimated_hours:
              structType === "fixed" && structEstHours.trim()
                ? Number(structEstHours)
                : null,
            duration: structDuration.trim() || undefined,
            client_spend_usd: structClientSpend.trim()
              ? Number(structClientSpend)
              : null,
            payment_verified: structPaymentVerified,
            connects_required: structConnects.trim()
              ? Number(structConnects)
              : undefined,
            skills,
            description: structDescription.trim() || undefined,
          },
        ],
      });
      setStructTitle("");
      setStructUrl("");
      setStructDescription("");
      if (res.gigs[0]) setSelectedGigId(res.gigs[0].id);
      announce(
        res.skipped_below_floor > 0
          ? `Imported gig and marked Skipped: Below $50/hr Floor.`
          : `Imported qualified gig (${res.qualified} >= $50/hr).`,
      );
    } catch (err) {
      showError(err, "Could not import Upwork gig.");
    }
  }

  async function handleSaveGigUpdates(event: FormEvent) {
    event.preventDefault();
    if (!selectedGig) return;
    const connectsSpent = Math.max(0, Number(gigConnectsSpent) || 0);

    if (selectedGig.below_rate_floor) {
      setGigProposedRateError(null);
      try {
        await updateGigMutation.mutateAsync({
          gigId: selectedGig.id,
          payload: {
            stage: "skipped",
            connects_spent: connectsSpent,
            notes: gigNotes,
          },
        });
        announce(`Updated "${selectedGig.title}".`);
      } catch (err) {
        showError(err, "Could not save gig updates.");
      }
      return;
    }

    const trimmedRate = gigProposedRate.trim();
    const numericRate = trimmedRate ? Number(trimmedRate) : undefined;
    if (
      numericRate !== undefined &&
      (!Number.isFinite(numericRate) || numericRate < UPWORK_MIN_HOURLY_RATE_USD)
    ) {
      setGigProposedRateError(
        `Proposed rate must be at least $${UPWORK_MIN_HOURLY_RATE_USD}/hr.`,
      );
      return;
    }
    setGigProposedRateError(null);
    try {
      await updateGigMutation.mutateAsync({
        gigId: selectedGig.id,
        payload: {
          stage: gigStage,
          proposed_rate_usd: numericRate,
          connects_spent: connectsSpent,
          notes: gigNotes,
          proposal_text: coverLetter,
          screening_answers: screeningAnswers,
          loom_outline: loomOutline,
        },
      });
      announce(`Updated "${selectedGig.title}".`);
    } catch (err) {
      showError(err, "Could not save gig updates.");
    }
  }

  async function handleGenerateProposal() {
    if (!selectedGig) return;
    if (selectedGig.below_rate_floor) {
      setErrorMessage(
        "Proposal generation is blocked for gigs below the $50/hr minimum rate floor.",
      );
      return;
    }
    try {
      const res = await generateProposalMutation.mutateAsync({
        gigId: selectedGig.id,
        payload: {
          retainer_hook: retainerHook,
          tone: proposalTone,
          custom_angle: customAngle.trim() || undefined,
        },
      });
      setCoverLetter(res.proposal_text);
      setScreeningAnswers(res.screening_answers ?? []);
      setLoomOutline(res.loom_outline ?? []);
      if (res.recommended_bid_hourly_usd) {
        setGigProposedRate(String(res.recommended_bid_hourly_usd));
      }
      announce(
        `Generated MRR proposal at $${res.recommended_bid_hourly_usd}/hr (est. ${formatCurrency(res.estimated_monthly_mrr_usd)}/mo).`,
      );
    } catch (err) {
      showError(err, "Could not generate Upwork proposal.");
    }
  }

  async function handlePromoteToRfp() {
    if (!selectedGig || selectedGig.below_rate_floor) return;
    try {
      const res = await promoteRfpMutation.mutateAsync(selectedGig.id);
      announce(`Promoted "${selectedGig.title}" to full RFP "${res.rfp.title}".`);
      onOpenTab?.("rfp");
    } catch (err) {
      showError(err, "Could not promote gig to RFP.");
    }
  }

  async function handlePushGigToGhl(event: FormEvent) {
    event.preventDefault();
    if (!selectedGig) return;
    try {
      const res = await pushGhlMutation.mutateAsync({
        gigId: selectedGig.id,
        payload: {
          pipeline_id: ghlPipelineId.trim() || undefined,
          stage_id: ghlStageId.trim() || undefined,
        },
      });
      setGhlModalOpen(false);
      announce(
        res.opportunity_id
          ? `Pushed Upwork gig to GHL (Opportunity ${res.opportunity_id}).`
          : (res.detail ?? "Pushed Upwork gig to GoHighLevel."),
      );
    } catch (err) {
      showError(err, "Could not push gig to GoHighLevel.");
    }
  }

  async function handleDeleteGig(gigId: string) {
    try {
      await deleteGigMutation.mutateAsync(gigId);
      setConfirmDeleteGigId(null);
      if (selectedGigId === gigId) setSelectedGigId(null);
      announce("Deleted Upwork gig.");
    } catch (err) {
      showError(err, "Could not delete Upwork gig.");
    }
  }

  function validateTargetRate(raw: string): boolean {
    const val = Number(raw);
    if (!Number.isFinite(val) || val < UPWORK_MIN_HOURLY_RATE_USD) {
      setProfileRateError(
        `Target hourly rate must be at least $${UPWORK_MIN_HOURLY_RATE_USD}/hr (hard floor enforced).`,
      );
      return false;
    }
    setProfileRateError(null);
    return true;
  }

  function validateMinRate(raw: string): boolean {
    const val = Number(raw);
    if (!Number.isFinite(val) || val < UPWORK_MIN_HOURLY_RATE_USD) {
      setProfileMinRateError(
        `Minimum hourly floor cannot be below $${UPWORK_MIN_HOURLY_RATE_USD}/hr.`,
      );
      return false;
    }
    setProfileMinRateError(null);
    return true;
  }

  async function handleSaveProfile(event: FormEvent) {
    event.preventDefault();
    const minOk = validateMinRate(profileMinRate);
    const targetOk = validateTargetRate(profileTargetRate);
    if (!minOk || !targetOk) return;

    const minNum = Number(profileMinRate);
    const targetNum = Number(profileTargetRate);
    const retainerNum = Math.max(500, Number(profileRetainerFloor) || 2500);

    try {
      await updateProfileMutation.mutateAsync({
        agency_name: profileAgencyName.trim() || "Momentum AI",
        headline: profileHeadline.trim(),
        overview: profileOverview.trim(),
        min_hourly_rate_usd: minNum,
        target_hourly_rate_usd: targetNum,
        retainer_floor_usd: retainerNum,
        retainer_tiers: profileRetainerTiers,
        specialized_profiles: profileSpecialized,
        skills: profileSkills,
        portfolio_cases: profileCases,
      });
      announce("Saved Momentum AI Upwork Agency Profile Kit.");
    } catch (err) {
      showError(err, "Could not save Upwork profile.");
    }
  }

  async function handleSaveUpworkOauth(event: FormEvent) {
    event.preventDefault();
    if (!oauthApiKey.trim() && !oauthApiSecret.trim()) {
      setErrorMessage("Enter an Upwork API key or secret before saving.");
      return;
    }
    try {
      await updateProfileMutation.mutateAsync({
        api_key: oauthApiKey.trim() || undefined,
        api_secret: oauthApiSecret.trim() || undefined,
      });
      setOauthApiKey("");
      setOauthApiSecret("");
      setShowOauthSecret(false);
      announce("Saved encrypted Upwork API v2 OAuth credentials.");
    } catch (err) {
      showError(err, "Could not save Upwork API credentials.");
    }
  }

  function addProfileSkill() {
    const cleaned = newSkillInput.trim();
    if (!cleaned) return;
    if (!profileSkills.includes(cleaned)) {
      setProfileSkills((prev) => [...prev, cleaned]);
    }
    setNewSkillInput("");
  }

  function addPortfolioCase() {
    if (!newCaseTitle.trim() || !newCaseOutcome.trim()) return;
    setProfileCases((prev) => [
      ...prev,
      {
        title: newCaseTitle.trim(),
        client_type: newCaseClientType.trim() || "B2B Service Business",
        outcome: newCaseOutcome.trim(),
        stack: newCaseStack
          .split(",")
          .map((s) => s.trim())
          .filter(Boolean),
      },
    ]);
    setNewCaseTitle("");
    setNewCaseClientType("");
    setNewCaseOutcome("");
    setNewCaseStack("");
  }

  function buildFullProposalClipboard(): string {
    const parts: string[] = [];
    if (coverLetter.trim()) {
      parts.push(coverLetter.trim());
    }
    if (screeningAnswers.length > 0) {
      parts.push(
        "\nSCREENING QUESTION ANSWERS:\n" +
          screeningAnswers
            .map((item, idx) => `${idx + 1}. ${item.question}\n${item.answer}`)
            .join("\n\n"),
      );
    }
    if (loomOutline.length > 0) {
      parts.push(
        "\n60-SECOND LOOM SCRIPT OUTLINE:\n" +
          loomOutline.map((line, idx) => `${idx + 1}. ${line}`).join("\n"),
      );
    }
    return parts.join("\n\n");
  }

  const selectedPipelineObj = ghlPipelines.find((p) => p.id === ghlPipelineId);

  return (
    <div className="space-y-5">
      {/* Live status & error banners */}
      {statusMessage ? (
        <div
          role="status"
          aria-live="polite"
          className="border-emerald-600/30 bg-emerald-500/10 text-emerald-900 dark:text-emerald-200 flex items-center justify-between gap-3 rounded-lg border px-4 py-2.5 text-sm"
        >
          <span className="flex items-center gap-2">
            <CheckCircle2 className="size-4 shrink-0" aria-hidden="true" />
            {statusMessage}
          </span>
          <button
            type="button"
            className="text-xs underline underline-offset-2"
            onClick={() => setStatusMessage(null)}
          >
            Dismiss
          </button>
        </div>
      ) : null}

      {errorMessage ? (
        <div
          role="alert"
          className="border-destructive/40 bg-destructive/10 text-destructive flex items-center justify-between gap-3 rounded-lg border px-4 py-2.5 text-sm"
        >
          <span className="flex items-center gap-2">
            <AlertTriangle className="size-4 shrink-0" aria-hidden="true" />
            {errorMessage}
          </span>
          <button
            type="button"
            className="text-xs underline underline-offset-2"
            onClick={() => setErrorMessage(null)}
          >
            Dismiss
          </button>
        </div>
      ) : null}

      {/* Top MRR Pipeline Strip */}
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 xl:grid-cols-6">
        <div className="border-emerald-600/40 bg-emerald-600/10 flex flex-col justify-between rounded-xl border p-3.5">
          <span className="text-emerald-900 dark:text-emerald-300 flex items-center gap-1.5 text-xs font-semibold">
            <ShieldCheck className="size-4 shrink-0" aria-hidden="true" />
            Hard Rate Floor
          </span>
          <p className="text-emerald-950 dark:text-emerald-100 mt-1.5 text-base font-bold">
            Min ${Math.round(minFloorUsd)}/hr Enforced
          </p>
        </div>

        <div className="bg-card rounded-xl border p-3.5">
          <span className="text-muted-foreground text-xs font-medium">
            Qualified Gigs
          </span>
          <p
            data-testid="upwork-kpi-qualified"
            className="mt-1.5 text-2xl font-bold tabular-nums"
          >
            {metrics.qualified_gigs}
          </p>
        </div>

        <div className="bg-card rounded-xl border p-3.5">
          <span className="text-muted-foreground text-xs font-medium">
            Filtered Below $50/hr
          </span>
          <p
            data-testid="upwork-kpi-filtered"
            className="mt-1.5 text-2xl font-bold text-rose-700 tabular-nums dark:text-rose-400"
          >
            {metrics.skipped_below_floor}
          </p>
        </div>

        <div className="bg-card rounded-xl border p-3.5">
          <span className="text-muted-foreground text-xs font-medium">
            Projected Monthly MRR
          </span>
          <p
            data-testid="upwork-kpi-projected-mrr"
            className="mt-1.5 text-2xl font-bold tabular-nums"
          >
            {formatCurrency(metrics.projected_monthly_mrr_usd)}
          </p>
        </div>

        <div className="bg-card rounded-xl border p-3.5">
          <span className="text-muted-foreground text-xs font-medium">
            Won Monthly MRR
          </span>
          <p
            data-testid="upwork-kpi-won-mrr"
            className="mt-1.5 text-2xl font-bold text-emerald-700 tabular-nums dark:text-emerald-400"
          >
            {formatCurrency(metrics.won_monthly_mrr_usd)}
          </p>
        </div>

        <div className="bg-card rounded-xl border p-3.5">
          <span className="text-muted-foreground text-xs font-medium">
            Connects Spent
          </span>
          <p
            data-testid="upwork-kpi-connects"
            className="mt-1.5 text-2xl font-bold tabular-nums"
          >
            {metrics.connects_spent}
          </p>
        </div>
      </div>

      {/* Sub-view Tablist: Gig Scout & MRR Pipeline | Momentum AI Profile Kit */}
      <div
        role="tablist"
        aria-label="Upwork workspace views"
        className="border-border flex flex-nowrap gap-2 overflow-x-auto border-b pb-1"
      >
        <button
          ref={(node) => {
            subViewTabRefs.current.pipeline = node;
          }}
          id={`${uid}-tab-pipeline`}
          type="button"
          role="tab"
          aria-selected={subView === "pipeline"}
          tabIndex={subView === "pipeline" ? 0 : -1}
          onClick={() => setSubView("pipeline")}
          onKeyDown={(e) => handleSubViewKeyDown(e, "pipeline")}
          className={cn(
            "focus-visible:ring-ring relative inline-flex shrink-0 items-center gap-2 rounded-t-md px-4 py-2.5 text-sm font-medium whitespace-nowrap transition-colors focus-visible:ring-2 focus-visible:outline-none",
            subView === "pipeline"
              ? "text-foreground after:border-primary after:absolute after:inset-x-0 after:bottom-0 after:border-b-2"
              : "text-muted-foreground hover:text-foreground",
          )}
        >
          <Briefcase className="size-4" aria-hidden="true" />
          Gig Scout &amp; MRR Pipeline
        </button>

        <button
          ref={(node) => {
            subViewTabRefs.current.profile = node;
          }}
          id={`${uid}-tab-profile`}
          type="button"
          role="tab"
          aria-selected={subView === "profile"}
          tabIndex={subView === "profile" ? 0 : -1}
          onClick={() => setSubView("profile")}
          onKeyDown={(e) => handleSubViewKeyDown(e, "profile")}
          className={cn(
            "focus-visible:ring-ring relative inline-flex shrink-0 items-center gap-2 rounded-t-md px-4 py-2.5 text-sm font-medium whitespace-nowrap transition-colors focus-visible:ring-2 focus-visible:outline-none",
            subView === "profile"
              ? "text-foreground after:border-primary after:absolute after:inset-x-0 after:bottom-0 after:border-b-2"
              : "text-muted-foreground hover:text-foreground",
          )}
        >
          <BadgeCheck className="size-4" aria-hidden="true" />
          Momentum AI Profile Kit (AMA Branded)
        </button>
      </div>

      {/* SUB-VIEW 1: GIG SCOUT & MRR PIPELINE */}
      {subView === "pipeline" ? (
        <div
          role="tabpanel"
          aria-labelledby={`${uid}-tab-pipeline`}
          className="space-y-5"
        >
          {/* Quick Gig Intake Card */}
          <Card className="gap-4 py-5">
            <CardHeader className="px-6 pb-0">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <CardTitle className="text-base">Quick Gig Intake</CardTitle>
                  <CardDescription>
                    Paste an Upwork job post, enter structured details, or batch
                    import CSV. Any gig under $50/hr is automatically rejected
                    and marked Skipped: Below $50/hr Floor.
                  </CardDescription>
                </div>
                <div
                  role="group"
                  aria-label="Gig intake mode"
                  className="bg-muted inline-flex rounded-lg p-1"
                >
                  {(
                    [
                      { id: "paste", label: "Paste Listing" },
                      { id: "structured", label: "Structured Form" },
                      { id: "csv", label: "CSV Batch" },
                    ] as const
                  ).map((mode) => (
                    <button
                      key={mode.id}
                      type="button"
                      aria-pressed={intakeMode === mode.id}
                      onClick={() => {
                        setIntakeMode(mode.id);
                        setIntakeError(null);
                      }}
                      className={cn(
                        "rounded-md px-3 py-1.5 text-xs font-medium transition-colors",
                        intakeMode === mode.id
                          ? "bg-background text-foreground shadow-xs"
                          : "text-muted-foreground hover:text-foreground",
                      )}
                    >
                      {mode.label}
                    </button>
                  ))}
                </div>
              </div>
            </CardHeader>

            <CardContent className="px-6">
              <form
                onSubmit={handleImportSubmit}
                aria-label="Upwork gig intake"
                className="space-y-3"
              >
                {intakeMode === "paste" ? (
                  <div className="space-y-2">
                    <label
                      htmlFor={`${uid}-raw-gig`}
                      className="text-sm font-medium"
                    >
                      Raw Upwork Job Listing
                    </label>
                    <Textarea
                      id={`${uid}-raw-gig`}
                      name="raw_text"
                      rows={4}
                      value={rawListingText}
                      onChange={(e) => setRawListingText(e.target.value)}
                      placeholder="Paste title, hourly range ($75-$125/hr) or fixed budget, client spend, payment verified status, skills, and description..."
                    />
                    {rawFloorPreview.message ? (
                      <p
                        role={
                          rawFloorPreview.status === "below_floor"
                            ? "alert"
                            : "status"
                        }
                        className={cn(
                          "flex items-center gap-1.5 rounded-md border px-3 py-2 text-xs font-medium",
                          rawFloorPreview.status === "below_floor"
                            ? "border-rose-600/40 bg-rose-600/10 text-rose-800 dark:text-rose-300"
                            : rawFloorPreview.status === "ok"
                              ? "border-emerald-600/30 bg-emerald-500/10 text-emerald-800 dark:text-emerald-300"
                              : "border-border bg-muted/40 text-muted-foreground",
                        )}
                      >
                        {rawFloorPreview.status === "below_floor" ? (
                          <ShieldAlert
                            className="size-4 shrink-0"
                            aria-hidden="true"
                          />
                        ) : (
                          <ShieldCheck
                            className="size-4 shrink-0"
                            aria-hidden="true"
                          />
                        )}
                        {rawFloorPreview.message}
                      </p>
                    ) : null}
                  </div>
                ) : null}

                {intakeMode === "structured" ? (
                  <div className="space-y-3">
                    <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
                      <div className="space-y-1">
                        <label
                          htmlFor={`${uid}-struct-title`}
                          className="text-xs font-medium"
                        >
                          Job Title <span aria-hidden="true">*</span>
                        </label>
                        <Input
                          id={`${uid}-struct-title`}
                          value={structTitle}
                          onChange={(e) => setStructTitle(e.target.value)}
                          placeholder="AI Voice Agent & GoHighLevel RevOps Partner"
                          required
                        />
                      </div>
                      <div className="space-y-1">
                        <label
                          htmlFor={`${uid}-struct-url`}
                          className="text-xs font-medium"
                        >
                          Upwork Job URL
                        </label>
                        <Input
                          id={`${uid}-struct-url`}
                          type="url"
                          value={structUrl}
                          onChange={(e) => setStructUrl(e.target.value)}
                          placeholder="https://www.upwork.com/jobs/~01..."
                        />
                      </div>
                    </div>

                    <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
                      <div className="space-y-1">
                        <label
                          htmlFor={`${uid}-struct-type`}
                          className="text-xs font-medium"
                        >
                          Contract Type
                        </label>
                        <select
                          id={`${uid}-struct-type`}
                          className={FIELD_CLASS}
                          value={structType}
                          onChange={(e) =>
                            setStructType(e.target.value as "hourly" | "fixed")
                          }
                        >
                          <option value="hourly">Hourly</option>
                          <option value="fixed">Fixed Price</option>
                        </select>
                      </div>

                      {structType === "hourly" ? (
                        <>
                          <div className="space-y-1">
                            <label
                              htmlFor={`${uid}-struct-hmin`}
                              className="text-xs font-medium"
                            >
                              Hourly Min (USD)
                            </label>
                            <Input
                              id={`${uid}-struct-hmin`}
                              type="number"
                              min={0}
                              value={structHourlyMin}
                              onChange={(e) =>
                                setStructHourlyMin(e.target.value)
                              }
                            />
                          </div>
                          <div className="space-y-1">
                            <label
                              htmlFor={`${uid}-struct-hmax`}
                              className="text-xs font-medium"
                            >
                              Hourly Max (USD)
                            </label>
                            <Input
                              id={`${uid}-struct-hmax`}
                              type="number"
                              min={0}
                              value={structHourlyMax}
                              onChange={(e) =>
                                setStructHourlyMax(e.target.value)
                              }
                            />
                          </div>
                        </>
                      ) : (
                        <>
                          <div className="space-y-1">
                            <label
                              htmlFor={`${uid}-struct-fixed`}
                              className="text-xs font-medium"
                            >
                              Fixed Budget (USD)
                            </label>
                            <Input
                              id={`${uid}-struct-fixed`}
                              type="number"
                              min={0}
                              value={structFixedBudget}
                              onChange={(e) =>
                                setStructFixedBudget(e.target.value)
                              }
                              placeholder="4000"
                            />
                          </div>
                          <div className="space-y-1">
                            <label
                              htmlFor={`${uid}-struct-hours`}
                              className="text-xs font-medium"
                            >
                              Est. Hours
                            </label>
                            <Input
                              id={`${uid}-struct-hours`}
                              type="number"
                              min={1}
                              value={structEstHours}
                              onChange={(e) =>
                                setStructEstHours(e.target.value)
                              }
                              placeholder="40"
                            />
                          </div>
                        </>
                      )}

                      <div className="space-y-1">
                        <label
                          htmlFor={`${uid}-struct-spend`}
                          className="text-xs font-medium"
                        >
                          Client Spend (USD)
                        </label>
                        <Input
                          id={`${uid}-struct-spend`}
                          type="number"
                          min={0}
                          value={structClientSpend}
                          onChange={(e) => setStructClientSpend(e.target.value)}
                          placeholder="50000"
                        />
                      </div>

                      <div className="space-y-1">
                        <label
                          htmlFor={`${uid}-struct-connects`}
                          className="text-xs font-medium"
                        >
                          Connects
                        </label>
                        <Input
                          id={`${uid}-struct-connects`}
                          type="number"
                          min={0}
                          value={structConnects}
                          onChange={(e) => setStructConnects(e.target.value)}
                        />
                      </div>
                    </div>

                    <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
                      <div className="space-y-1">
                        <label
                          htmlFor={`${uid}-struct-duration`}
                          className="text-xs font-medium"
                        >
                          Duration
                        </label>
                        <Input
                          id={`${uid}-struct-duration`}
                          value={structDuration}
                          onChange={(e) => setStructDuration(e.target.value)}
                        />
                      </div>
                      <div className="space-y-1">
                        <label
                          htmlFor={`${uid}-struct-skills`}
                          className="text-xs font-medium"
                        >
                          Skills (comma-separated)
                        </label>
                        <Input
                          id={`${uid}-struct-skills`}
                          value={structSkills}
                          onChange={(e) => setStructSkills(e.target.value)}
                        />
                      </div>
                      <div className="flex items-end pb-2">
                        <label className="inline-flex items-center gap-2 text-xs font-medium">
                          <input
                            type="checkbox"
                            checked={structPaymentVerified}
                            onChange={(e) =>
                              setStructPaymentVerified(e.target.checked)
                            }
                            className="size-4 accent-emerald-600"
                          />
                          Payment Verified Client
                        </label>
                      </div>
                    </div>

                    <div className="space-y-1">
                      <label
                        htmlFor={`${uid}-struct-desc`}
                        className="text-xs font-medium"
                      >
                        Job Description
                      </label>
                      <Textarea
                        id={`${uid}-struct-desc`}
                        rows={2}
                        value={structDescription}
                        onChange={(e) => setStructDescription(e.target.value)}
                        placeholder="Scope details, retainer signals, deliverables..."
                      />
                    </div>

                    {structuredFloorPreview.message ? (
                      <p
                        role={
                          structuredFloorPreview.status === "below_floor"
                            ? "alert"
                            : "status"
                        }
                        className={cn(
                          "flex items-center gap-1.5 rounded-md border px-3 py-2 text-xs font-medium",
                          structuredFloorPreview.status === "below_floor"
                            ? "border-rose-600/40 bg-rose-600/10 text-rose-800 dark:text-rose-300"
                            : "border-emerald-600/30 bg-emerald-500/10 text-emerald-800 dark:text-emerald-300",
                        )}
                      >
                        {structuredFloorPreview.status === "below_floor" ? (
                          <ShieldAlert
                            className="size-4 shrink-0"
                            aria-hidden="true"
                          />
                        ) : (
                          <ShieldCheck
                            className="size-4 shrink-0"
                            aria-hidden="true"
                          />
                        )}
                        {structuredFloorPreview.message}
                      </p>
                    ) : null}
                  </div>
                ) : null}

                {intakeMode === "csv" ? (
                  <div className="space-y-2">
                    <div className="flex items-center justify-between gap-2">
                      <label
                        htmlFor={`${uid}-csv-text`}
                        className="text-sm font-medium"
                      >
                        CSV Batch Import
                      </label>
                      <label
                        htmlFor={`${uid}-csv-file`}
                        className="text-primary inline-flex cursor-pointer items-center gap-1 text-xs font-medium underline underline-offset-2"
                      >
                        <Upload className="size-3.5" aria-hidden="true" />
                        Load .csv file
                      </label>
                      <input
                        id={`${uid}-csv-file`}
                        type="file"
                        accept=".csv,text/csv"
                        className="sr-only"
                        onChange={(e) => {
                          const file = e.target.files?.[0];
                          if (!file) return;
                          void file.text().then((text) => setCsvBatchText(text));
                          e.target.value = "";
                        }}
                      />
                    </div>
                    <Textarea
                      id={`${uid}-csv-text`}
                      rows={4}
                      value={csvBatchText}
                      onChange={(e) => setCsvBatchText(e.target.value)}
                      placeholder="title,url,contract_type,hourly_min_usd,hourly_max_usd,client_spend_usd,payment_verified,skills"
                    />
                  </div>
                ) : null}

                {intakeError ? (
                  <p role="alert" className="text-destructive text-xs">
                    {intakeError}
                  </p>
                ) : null}

                <div className="flex items-center justify-end gap-2">
                  <Button
                    type="submit"
                    size="sm"
                    disabled={importGigsMutation.isPending}
                  >
                    <Plus className="size-4" aria-hidden="true" />
                    {importGigsMutation.isPending
                      ? "Scoring & Importing..."
                      : "Import & Enforce $50/hr Floor"}
                  </Button>
                </div>
              </form>
            </CardContent>
          </Card>

          {/* Filter Bar */}
          <div
            role="search"
            aria-label="Filter and search Upwork gigs"
            className="bg-card flex flex-wrap items-center justify-between gap-3 rounded-xl border p-3.5"
          >
            <div
              role="group"
              aria-label="Filter Upwork gigs"
              className="flex flex-wrap items-center gap-1.5"
            >
              {FILTER_OPTIONS.map((opt) => {
                const active = activeFilter === opt.id;
                return (
                  <button
                    key={opt.id}
                    type="button"
                    aria-pressed={active}
                    onClick={() => setActiveFilter(opt.id)}
                    className={cn(
                      "focus-visible:ring-ring rounded-full border px-3 py-1.5 text-xs font-medium transition-colors focus-visible:ring-2 focus-visible:outline-none",
                      active
                        ? "border-primary bg-primary text-primary-foreground"
                        : "border-border bg-background text-muted-foreground hover:text-foreground",
                    )}
                  >
                    {opt.label}
                  </button>
                );
              })}
            </div>

            <div className="w-full sm:w-64">
              <label htmlFor={`${uid}-gig-search`} className="sr-only">
                Search Upwork gigs
              </label>
              <Input
                id={`${uid}-gig-search`}
                type="search"
                value={searchTerm}
                onChange={(e) => setSearchTerm(e.target.value)}
                placeholder="Search title, skill, description..."
              />
            </div>
          </div>

          {/* Split Gig List + Detail Inspector */}
          <div className="grid grid-cols-1 gap-5 xl:grid-cols-[380px_minmax(0,1fr)]">
            {/* Left Gig Cards List */}
            <div className="min-w-0 space-y-2.5">
              {gigsQuery.isLoading ? (
                <Card>
                  <CardContent className="text-muted-foreground py-10 text-center text-sm">
                    Loading Upwork gigs...
                  </CardContent>
                </Card>
              ) : filteredGigs.length === 0 ? (
                <Card>
                  <CardContent className="py-10 text-center">
                    <p className="text-sm font-medium">
                      No gigs match this filter
                    </p>
                    <p className="text-muted-foreground mt-1 text-xs">
                      Import a listing above or switch filters to review
                      qualified opportunities and filtered gigs.
                    </p>
                  </CardContent>
                </Card>
              ) : (
                <ul className="space-y-2.5" role="list">
                  {filteredGigs.map((gig) => {
                    const selected = gig.id === selectedGig?.id;
                    const badge = recommendationBadge(
                      gig.recommendation,
                      gig.below_rate_floor,
                    );
                    return (
                      <li key={gig.id}>
                        <button
                          type="button"
                          onClick={() => {
                            setSelectedGigId(gig.id);
                            setConfirmDeleteGigId(null);
                          }}
                          aria-current={selected ? "true" : undefined}
                          className={cn(
                            "hover:bg-accent/50 focus-visible:ring-ring w-full rounded-xl border p-3.5 text-left transition-colors focus-visible:ring-2 focus-visible:outline-none",
                            selected
                              ? "border-primary bg-accent/40"
                              : "border-border bg-card",
                            gig.below_rate_floor && "opacity-85",
                          )}
                        >
                          <div className="flex items-start justify-between gap-2">
                            <span className="line-clamp-2 text-sm font-semibold">
                              {gig.title}
                            </span>
                            <Badge
                              variant="outline"
                              className={cn(
                                "shrink-0 font-mono text-xs",
                                gig.below_rate_floor
                                  ? "border-rose-600/40 bg-rose-600/15 text-rose-800 dark:text-rose-300"
                                  : "border-emerald-600/40 bg-emerald-600/10 text-emerald-800 dark:text-emerald-300",
                              )}
                            >
                              {gig.mrr_score}/100
                            </Badge>
                          </div>

                          <div className="mt-2 flex flex-wrap items-center gap-1.5">
                            <Badge variant="outline" className={badge.className}>
                              {badge.label}
                            </Badge>
                            {gig.payment_verified ? (
                              <Badge variant="secondary" className="text-[11px]">
                                Verified
                              </Badge>
                            ) : null}
                            {gig.client_spend_usd ? (
                              <Badge variant="outline" className="text-[11px]">
                                {formatCurrency(gig.client_spend_usd)} spent
                              </Badge>
                            ) : null}
                          </div>

                          <div className="mt-2.5 flex items-center justify-between gap-2 text-xs">
                            <span className="text-muted-foreground">
                              {formatGigRate(gig)}
                            </span>
                            <span className="font-semibold tabular-nums">
                              {gig.below_rate_floor
                                ? "$0/mo"
                                : `${formatCurrency(gig.estimated_monthly_mrr_usd)}/mo`}
                            </span>
                          </div>
                        </button>
                      </li>
                    );
                  })}
                </ul>
              )}
            </div>

            {/* Right Split Detail Inspector + Proposal Studio */}
            <div className="min-w-0 space-y-5">
              {!selectedGig ? (
                <Card>
                  <CardContent className="py-14 text-center">
                    <ShieldCheck
                      className="text-muted-foreground mx-auto mb-3 size-8"
                      aria-hidden="true"
                    />
                    <h2 className="text-base font-semibold">
                      Select a gig to inspect MRR fit and draft proposals
                    </h2>
                    <p className="text-muted-foreground mt-1 text-sm">
                      Every qualified opportunity (&gt;= $50/hr) includes a
                      5-axis score, recommended bid, Phase 1 to Phase 2 monthly
                      retainer pitch, screening answers, and 60-second Loom
                      outline.
                    </p>
                  </CardContent>
                </Card>
              ) : (
                <>
                  {/* Detail Inspector Card */}
                  <Card className="gap-4 py-5">
                    <CardHeader className="px-6 pb-0">
                      <div className="flex flex-wrap items-start justify-between gap-3">
                        <div className="min-w-0 space-y-1.5">
                          <div className="flex flex-wrap items-center gap-2">
                            <Badge
                              variant="outline"
                              className={
                                recommendationBadge(
                                  selectedGig.recommendation,
                                  selectedGig.below_rate_floor,
                                ).className
                              }
                            >
                              {
                                recommendationBadge(
                                  selectedGig.recommendation,
                                  selectedGig.below_rate_floor,
                                ).label
                              }
                            </Badge>
                            {selectedGig.payment_verified ? (
                              <Badge variant="secondary">
                                Payment Verified
                              </Badge>
                            ) : (
                              <Badge variant="outline">
                                Payment Unverified
                              </Badge>
                            )}
                            {selectedGig.client_spend_usd ? (
                              <Badge variant="outline">
                                Client Spend:{" "}
                                {formatCurrency(selectedGig.client_spend_usd)}
                              </Badge>
                            ) : null}
                            {selectedGig.ghl_opportunity_id ? (
                              <Badge
                                variant="outline"
                                className="border-sky-600/30 bg-sky-500/10 text-sky-900 dark:text-sky-300"
                              >
                                GHL Synced
                              </Badge>
                            ) : null}
                          </div>
                          <h2 className="text-lg leading-none font-semibold">
                            {selectedGig.title}
                          </h2>
                          <CardDescription>
                            {formatGigRate(selectedGig)}
                            {selectedGig.duration
                              ? ` | ${selectedGig.duration}`
                              : ""}
                            {selectedGig.connects_required
                              ? ` | ${selectedGig.connects_required} Connects required`
                              : ""}
                          </CardDescription>
                        </div>

                        <div className="flex flex-wrap items-center gap-2">
                          {isSafeHttpUrl(selectedGig.url) ? (
                            <Button asChild size="sm" variant="outline">
                              <a
                                href={selectedGig.url}
                                target="_blank"
                                rel="noopener noreferrer"
                              >
                                <ExternalLink
                                  className="size-4"
                                  aria-hidden="true"
                                />
                                Open Upwork Job
                              </a>
                            </Button>
                          ) : null}

                          {confirmDeleteGigId === selectedGig.id ? (
                            <div className="flex items-center gap-1.5">
                              <Button
                                type="button"
                                size="sm"
                                variant="destructive"
                                disabled={deleteGigMutation.isPending}
                                onClick={() =>
                                  void handleDeleteGig(selectedGig.id)
                                }
                              >
                                Confirm Delete
                              </Button>
                              <Button
                                type="button"
                                size="sm"
                                variant="ghost"
                                onClick={() => setConfirmDeleteGigId(null)}
                              >
                                Cancel
                              </Button>
                            </div>
                          ) : (
                            <Button
                              type="button"
                              size="icon-sm"
                              variant="ghost"
                              aria-label={`Delete gig ${selectedGig.title}`}
                              onClick={() =>
                                setConfirmDeleteGigId(selectedGig.id)
                              }
                            >
                              <Trash2 className="size-4" aria-hidden="true" />
                            </Button>
                          )}
                        </div>
                      </div>
                    </CardHeader>

                    <CardContent className="space-y-5 px-6">
                      {/* Hard Floor Rejection Banner */}
                      {selectedGig.below_rate_floor ? (
                        <div
                          role="alert"
                          className="border-rose-600/40 bg-rose-600/10 text-rose-900 dark:text-rose-200 flex items-start gap-3 rounded-lg border p-3.5 text-sm"
                        >
                          <ShieldAlert
                            className="mt-0.5 size-5 shrink-0"
                            aria-hidden="true"
                          />
                          <div>
                            <p className="font-semibold">
                              Skipped: Below $50/hr Floor
                            </p>
                            <p className="mt-0.5 text-xs">
                              {selectedGig.rejection_reason ??
                                "Below $50/hr minimum rate floor."}{" "}
                              Proposal generation and RFP promotion are locked
                              to protect Momentum AI margin standards.
                            </p>
                          </div>
                        </div>
                      ) : null}

                      {/* 3 Key Numbers */}
                      <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                        <div className="bg-muted/40 rounded-lg border p-3">
                          <p className="text-muted-foreground text-xs font-medium">
                            MRR Fit Score
                          </p>
                          <p className="mt-1 text-2xl font-bold tabular-nums">
                            {selectedGig.mrr_score} / 100
                          </p>
                        </div>
                        <div className="bg-muted/40 rounded-lg border p-3">
                          <p className="text-muted-foreground text-xs font-medium">
                            Projected Monthly MRR
                          </p>
                          <p className="mt-1 text-2xl font-bold tabular-nums">
                            {selectedGig.below_rate_floor
                              ? "$0/mo"
                              : `${formatCurrency(selectedGig.estimated_monthly_mrr_usd)}/mo`}
                          </p>
                        </div>
                        <div className="bg-muted/40 rounded-lg border p-3">
                          <p className="text-muted-foreground text-xs font-medium">
                            Recommended Bid
                          </p>
                          <p className="mt-1 text-2xl font-bold tabular-nums">
                            {selectedGig.below_rate_floor
                              ? "Blocked (< $50/hr)"
                              : `$${Math.max(
                                  UPWORK_MIN_HOURLY_RATE_USD,
                                  Math.round(
                                    selectedGig.recommended_bid_hourly_usd ??
                                      UPWORK_MIN_HOURLY_RATE_USD,
                                  ),
                                )}/hr`}
                          </p>
                        </div>
                      </div>

                      {/* 5-Axis MRR Fit Score Breakdown */}
                      <div className="space-y-2.5">
                        <h3 className="text-xs font-semibold tracking-wide uppercase">
                          5-Axis MRR Fit Score Breakdown
                        </h3>
                        <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                          {SCORE_AXES.map((axis) => {
                            const rawVal =
                              selectedGig.score_breakdown?.[axis.key] ?? 0;
                            const val = Math.min(
                              axis.max,
                              Math.max(0, rawVal),
                            );
                            const pct = Math.min(
                              100,
                              Math.max(0, Math.round((val / axis.max) * 100)),
                            );
                            return (
                              <div key={axis.key} className="space-y-1">
                                <div className="flex items-center justify-between text-xs">
                                  <span className="font-medium">
                                    {axis.label}
                                  </span>
                                  <span className="text-muted-foreground tabular-nums">
                                    {val} / {axis.max}
                                  </span>
                                </div>
                                <div
                                  role="progressbar"
                                  aria-label={axis.label}
                                  aria-valuemin={0}
                                  aria-valuemax={axis.max}
                                  aria-valuenow={val}
                                  className="bg-muted h-2 w-full overflow-hidden rounded-full"
                                >
                                  <div
                                    className={cn(
                                      "h-full rounded-full transition-all",
                                      selectedGig.below_rate_floor
                                        ? "bg-rose-600"
                                        : "bg-emerald-600 dark:bg-emerald-500",
                                    )}
                                    style={{ width: `${pct}%` }}
                                  />
                                </div>
                              </div>
                            );
                          })}
                        </div>
                      </div>

                      {selectedGig.description ? (
                        <div className="bg-muted/30 rounded-lg border p-3.5">
                          <h3 className="text-xs font-semibold tracking-wide uppercase">
                            Job Description
                          </h3>
                          <p className="text-muted-foreground mt-1.5 text-xs leading-relaxed whitespace-pre-wrap">
                            {selectedGig.description}
                          </p>
                          {(selectedGig.skills?.length ?? 0) > 0 ? (
                            <div className="mt-2.5 flex flex-wrap gap-1.5">
                              {selectedGig.skills?.map((skill) => (
                                <Badge key={skill} variant="secondary">
                                  {skill}
                                </Badge>
                              ))}
                            </div>
                          ) : null}
                        </div>
                      ) : null}

                      {/* Stage, Rate & Connects Tracker Form */}
                      <form
                        onSubmit={handleSaveGigUpdates}
                        aria-label="Update Upwork gig pipeline stage"
                        className="space-y-3 border-t pt-4"
                      >
                        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                          <div className="space-y-1">
                            <label
                              htmlFor={`${uid}-gig-stage`}
                              className="text-xs font-medium"
                            >
                              Pipeline Stage
                            </label>
                            <select
                              id={`${uid}-gig-stage`}
                              className={FIELD_CLASS}
                              value={gigStage}
                              disabled={selectedGig.below_rate_floor}
                              onChange={(e) =>
                                setGigStage(e.target.value as UpworkGigStage)
                              }
                            >
                              {STAGE_OPTIONS.map((opt) => (
                                <option key={opt.value} value={opt.value}>
                                  {opt.label}
                                </option>
                              ))}
                            </select>
                          </div>

                          <div className="space-y-1">
                            <label
                              htmlFor={`${uid}-gig-proposed-rate`}
                              className="text-xs font-medium"
                            >
                              Proposed Rate (USD/hr, min $50)
                            </label>
                            <Input
                              id={`${uid}-gig-proposed-rate`}
                              type="number"
                              min={UPWORK_MIN_HOURLY_RATE_USD}
                              step={5}
                              disabled={selectedGig.below_rate_floor}
                              value={gigProposedRate}
                              aria-invalid={
                                gigProposedRateError ? "true" : undefined
                              }
                              aria-describedby={
                                gigProposedRateError
                                  ? `${uid}-gig-rate-err`
                                  : undefined
                              }
                              onChange={(e) => {
                                setGigProposedRate(e.target.value);
                                if (gigProposedRateError) {
                                  setGigProposedRateError(null);
                                }
                              }}
                            />
                            {gigProposedRateError ? (
                              <p
                                id={`${uid}-gig-rate-err`}
                                role="alert"
                                className="text-destructive text-xs"
                              >
                                {gigProposedRateError}
                              </p>
                            ) : null}
                          </div>

                          <div className="space-y-1">
                            <label
                              htmlFor={`${uid}-gig-connects`}
                              className="text-xs font-medium"
                            >
                              Connects Spent
                            </label>
                            <Input
                              id={`${uid}-gig-connects`}
                              type="number"
                              min={0}
                              value={gigConnectsSpent}
                              onChange={(e) =>
                                setGigConnectsSpent(e.target.value)
                              }
                            />
                          </div>
                        </div>

                        <div className="space-y-1">
                          <label
                            htmlFor={`${uid}-gig-notes`}
                            className="text-xs font-medium"
                          >
                            Internal Deal Notes
                          </label>
                          <Input
                            id={`${uid}-gig-notes`}
                            value={gigNotes}
                            onChange={(e) => setGigNotes(e.target.value)}
                            placeholder="Decision maker context, Loom link, follow-up date..."
                          />
                        </div>

                        <div className="flex justify-end">
                          <Button
                            type="submit"
                            size="sm"
                            variant="outline"
                            disabled={updateGigMutation.isPending}
                          >
                            <Save className="size-4" aria-hidden="true" />
                            {updateGigMutation.isPending
                              ? "Saving..."
                              : "Save Gig Updates"}
                          </Button>
                        </div>
                      </form>
                    </CardContent>
                  </Card>

                  {/* Proposal & Retainer Pitch Studio */}
                  <Card className="gap-4 py-5">
                    <CardHeader className="px-6 pb-0">
                      <div className="flex flex-wrap items-start justify-between gap-3">
                        <div>
                          <CardTitle className="text-base">
                            Proposal &amp; Retainer Pitch Studio
                          </CardTitle>
                          <CardDescription>
                            Land-and-expand cover letter bridging Phase 1 Quick
                            Win into a Phase 2 Monthly Retainer, plus screening
                            answers and a 60-second Loom outline.
                          </CardDescription>
                        </div>

                        <Button
                          type="button"
                          size="sm"
                          disabled={
                            selectedGig.below_rate_floor ||
                            generateProposalMutation.isPending
                          }
                          onClick={() => void handleGenerateProposal()}
                        >
                          <Sparkles className="size-4" aria-hidden="true" />
                          {generateProposalMutation.isPending
                            ? "Generating..."
                            : "Generate MRR Proposal"}
                        </Button>
                      </div>
                    </CardHeader>

                    <CardContent className="space-y-4 px-6">
                      {selectedGig.below_rate_floor ? (
                        <div
                          role="alert"
                          className="border-rose-600/30 bg-rose-600/10 text-rose-900 dark:text-rose-200 flex items-center gap-2 rounded-lg border px-3.5 py-2.5 text-xs font-medium"
                        >
                          <Lock className="size-4 shrink-0" aria-hidden="true" />
                          Generate MRR Proposal is disabled: this gig falls
                          below the mandatory $50/hr floor.
                        </div>
                      ) : (
                        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                          <div className="space-y-1">
                            <label
                              htmlFor={`${uid}-pitch-tone`}
                              className="text-xs font-medium"
                            >
                              Tone
                            </label>
                            <select
                              id={`${uid}-pitch-tone`}
                              className={FIELD_CLASS}
                              value={proposalTone}
                              onChange={(e) =>
                                setProposalTone(
                                  e.target.value as
                                    | "direct"
                                    | "executive"
                                    | "technical",
                                )
                              }
                            >
                              <option value="direct">Direct &amp; Operator</option>
                              <option value="executive">Executive ROI</option>
                              <option value="technical">
                                Technical Architecture
                              </option>
                            </select>
                          </div>

                          <div className="space-y-1">
                            <label
                              htmlFor={`${uid}-pitch-angle`}
                              className="text-xs font-medium"
                            >
                              Custom Angle (optional)
                            </label>
                            <Input
                              id={`${uid}-pitch-angle`}
                              value={customAngle}
                              onChange={(e) => setCustomAngle(e.target.value)}
                              placeholder="Highlight GHL v2 sync + 14-day pilot"
                            />
                          </div>

                          <div className="flex items-end pb-2">
                            <label className="inline-flex items-center gap-2 text-xs font-medium">
                              <input
                                type="checkbox"
                                checked={retainerHook}
                                onChange={(e) =>
                                  setRetainerHook(e.target.checked)
                                }
                                className="size-4 accent-emerald-600"
                              />
                              Include Phase 1 to Phase 2 Retainer Bridge
                            </label>
                          </div>
                        </div>
                      )}

                      <div className="space-y-1.5">
                        <label
                          htmlFor={`${uid}-cover-letter`}
                          className="text-sm font-medium"
                        >
                          Cover Letter (Phase 1 Quick Win to Phase 2 Monthly
                          Retainer)
                        </label>
                        <Textarea
                          id={`${uid}-cover-letter`}
                          rows={8}
                          disabled={selectedGig.below_rate_floor}
                          value={coverLetter}
                          onChange={(e) => setCoverLetter(e.target.value)}
                          placeholder={
                            selectedGig.below_rate_floor
                              ? "Locked for gigs below $50/hr."
                              : "Click Generate MRR Proposal to draft a tailored cover letter..."
                          }
                        />
                      </div>

                      {/* Screening Question Answers */}
                      {screeningAnswers.length > 0 ? (
                        <div className="space-y-2.5">
                          <h3 className="text-xs font-semibold tracking-wide uppercase">
                            Screening Question Answers
                          </h3>
                          {screeningAnswers.map((qa, idx) => (
                            <div
                              key={idx}
                              className="bg-muted/30 space-y-1.5 rounded-lg border p-3"
                            >
                              <label
                                htmlFor={`${uid}-qa-${idx}`}
                                className="block text-xs font-semibold"
                              >
                                Q{idx + 1}: {qa.question}
                              </label>
                              <Textarea
                                id={`${uid}-qa-${idx}`}
                                rows={2}
                                value={qa.answer}
                                onChange={(e) => {
                                  const nextVal = e.target.value;
                                  setScreeningAnswers((prev) =>
                                    prev.map((row, rowIdx) =>
                                      rowIdx === idx
                                        ? { ...row, answer: nextVal }
                                        : row,
                                    ),
                                  );
                                }}
                                className="text-xs"
                              />
                            </div>
                          ))}
                        </div>
                      ) : null}

                      {/* 60-Second Loom Script Outline */}
                      {loomOutline.length > 0 ? (
                        <div className="bg-muted/30 space-y-2 rounded-lg border p-3.5">
                          <h3 className="text-xs font-semibold tracking-wide uppercase">
                            60-Second Loom Script Outline
                          </h3>
                          <ol className="list-decimal space-y-1 pl-5 text-xs">
                            {loomOutline.map((bullet, idx) => (
                              <li key={idx}>{bullet}</li>
                            ))}
                          </ol>
                        </div>
                      ) : null}

                      {/* Proposal Studio Action Bar */}
                      <div className="flex flex-wrap items-center justify-between gap-2 border-t pt-3">
                        <div className="flex flex-wrap items-center gap-2">
                          <Button
                            type="button"
                            size="sm"
                            variant="outline"
                            disabled={!coverLetter.trim()}
                            onClick={() =>
                              void handleCopy(
                                "proposal",
                                buildFullProposalClipboard(),
                                "Upwork proposal",
                              )
                            }
                          >
                            {copiedKey === "proposal" ? (
                              <Check className="size-4" aria-hidden="true" />
                            ) : (
                              <Copy className="size-4" aria-hidden="true" />
                            )}
                            {copiedKey === "proposal"
                              ? "Copied"
                              : "Copy Proposal"}
                          </Button>

                          {isSafeHttpUrl(selectedGig.url) ? (
                            <Button asChild size="sm" variant="outline">
                              <a
                                href={selectedGig.url}
                                target="_blank"
                                rel="noopener noreferrer"
                              >
                                <ExternalLink
                                  className="size-4"
                                  aria-hidden="true"
                                />
                                Open Upwork Job
                              </a>
                            </Button>
                          ) : null}
                        </div>

                        <div className="flex flex-wrap items-center gap-2">
                          <Button
                            type="button"
                            size="sm"
                            variant="outline"
                            disabled={
                              selectedGig.below_rate_floor ||
                              promoteRfpMutation.isPending
                            }
                            onClick={() => void handlePromoteToRfp()}
                          >
                            <FileText className="size-4" aria-hidden="true" />
                            {promoteRfpMutation.isPending
                              ? "Promoting..."
                              : "Promote to Full RFP"}
                            <ArrowRight
                              className="size-3.5"
                              aria-hidden="true"
                            />
                          </Button>

                          <Button
                            type="button"
                            size="sm"
                            disabled={
                              selectedGig.below_rate_floor ||
                              pushGhlMutation.isPending
                            }
                            onClick={() => {
                              setGhlPipelineId("");
                              setGhlStageId("");
                              setGhlModalOpen(true);
                            }}
                          >
                            <Send className="size-4" aria-hidden="true" />
                            Push to GHL
                          </Button>
                        </div>
                      </div>
                    </CardContent>
                  </Card>
                </>
              )}
            </div>
          </div>
        </div>
      ) : null}

      {/* SUB-VIEW 2: MOMENTUM AI PROFILE KIT (AMA BRANDED) */}
      {subView === "profile" ? (
        <div
          role="tabpanel"
          aria-labelledby={`${uid}-tab-profile`}
          className="space-y-5"
        >
          {/* Official AMA Website Logos Gallery */}
          <Card className="gap-4 py-5">
            <CardHeader className="px-6 pb-0">
              <CardTitle className="text-base">
                Official Momentum AI (AMA) Brand Assets for Upwork
              </CardTitle>
              <CardDescription>
                Download verified AMA website logos for your Upwork Agency
                Avatar, portfolio covers, and proposal headers.
              </CardDescription>
            </CardHeader>

            <CardContent className="grid grid-cols-1 gap-4 px-6 sm:grid-cols-2 xl:grid-cols-4">
              {brandAssetCards.map((asset) => (
                <div
                  key={asset.key}
                  className="bg-card flex flex-col justify-between rounded-xl border p-3.5"
                >
                  <div>
                    <div
                      className={cn(
                        "flex h-28 items-center justify-center rounded-lg border p-3",
                        asset.surfaceClass,
                      )}
                    >
                      <img
                        src={asset.src}
                        alt={asset.label}
                        className={asset.imgClass}
                      />
                    </div>
                    <h3 className="mt-3 text-sm font-semibold">
                      {asset.label}
                    </h3>
                    <p className="text-muted-foreground mt-0.5 text-xs">
                      {asset.usage}
                    </p>
                  </div>
                  <Button
                    asChild
                    size="sm"
                    variant="outline"
                    className="mt-3 w-full"
                  >
                    <a href={asset.src} download={asset.filename}>
                      <Download className="size-4" aria-hidden="true" />
                      Download {asset.filename.endsWith(".png") ? "PNG" : "SVG"}
                    </a>
                  </Button>
                </div>
              ))}
            </CardContent>
          </Card>

          {/* Editable Momentum AI Agency Profile Form */}
          <Card className="gap-4 py-5">
            <CardHeader className="px-6 pb-0">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div>
                  <CardTitle className="text-base">
                    Momentum AI Agency Profile
                  </CardTitle>
                  <CardDescription>
                    Enforces a strict $50/hr minimum rate floor and $2,500/mo
                    retainer positioning across all Upwork bids.
                  </CardDescription>
                </div>
                <Badge
                  variant="outline"
                  className="border-emerald-600/40 bg-emerald-600/10 text-emerald-800 dark:text-emerald-300"
                >
                  Hard Floor: Min $50/hr
                </Badge>
              </div>
            </CardHeader>

            <CardContent className="px-6">
              <form
                onSubmit={handleSaveProfile}
                aria-label="Momentum AI Upwork Agency Profile"
                className="space-y-4"
                noValidate
              >
                <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                  <div className="space-y-1.5">
                    <label
                      htmlFor={`${uid}-agency-name`}
                      className="text-sm font-medium"
                    >
                      Agency Name
                    </label>
                    <Input
                      id={`${uid}-agency-name`}
                      name="agency_name"
                      value={profileAgencyName}
                      onChange={(e) => setProfileAgencyName(e.target.value)}
                    />
                  </div>

                  <div className="space-y-1.5">
                    <div className="flex items-center justify-between">
                      <label
                        htmlFor={`${uid}-agency-headline`}
                        className="text-sm font-medium"
                      >
                        Agency Headline
                      </label>
                      <Button
                        type="button"
                        size="sm"
                        variant="ghost"
                        className="h-7 px-2 text-xs"
                        onClick={() =>
                          void handleCopy(
                            "headline",
                            profileHeadline,
                            "Agency Headline",
                          )
                        }
                      >
                        {copiedKey === "headline" ? (
                          <Check className="size-3.5" aria-hidden="true" />
                        ) : (
                          <Copy className="size-3.5" aria-hidden="true" />
                        )}
                        Copy
                      </Button>
                    </div>
                    <Input
                      id={`${uid}-agency-headline`}
                      name="headline"
                      value={profileHeadline}
                      onChange={(e) => setProfileHeadline(e.target.value)}
                      placeholder="AI Agents, GoHighLevel RevOps & Managed Automation Partner"
                    />
                  </div>
                </div>

                <div className="space-y-1.5">
                  <div className="flex items-center justify-between">
                    <label
                      htmlFor={`${uid}-agency-overview`}
                      className="text-sm font-medium"
                    >
                      Agency Overview
                    </label>
                    <Button
                      type="button"
                      size="sm"
                      variant="ghost"
                      className="h-7 px-2 text-xs"
                      onClick={() =>
                        void handleCopy(
                          "overview",
                          profileOverview,
                          "Agency Overview",
                        )
                      }
                    >
                      {copiedKey === "overview" ? (
                        <Check className="size-3.5" aria-hidden="true" />
                      ) : (
                        <Copy className="size-3.5" aria-hidden="true" />
                      )}
                      Copy Overview
                    </Button>
                  </div>
                  <Textarea
                    id={`${uid}-agency-overview`}
                    name="overview"
                    rows={5}
                    value={profileOverview}
                    onChange={(e) => setProfileOverview(e.target.value)}
                  />
                </div>

                {/* Rate Controls with Hard $50/hr Floor */}
                <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
                  <div className="space-y-1.5">
                    <label
                      htmlFor={`${uid}-min-rate`}
                      className="text-sm font-medium"
                    >
                      Minimum Hourly Rate Floor (USD/hr)
                    </label>
                    <Input
                      id={`${uid}-min-rate`}
                      name="min_hourly_rate_usd"
                      type="number"
                      min={UPWORK_MIN_HOURLY_RATE_USD}
                      step={5}
                      value={profileMinRate}
                      aria-invalid={profileMinRateError ? "true" : undefined}
                      aria-describedby={
                        profileMinRateError
                          ? `${uid}-min-rate-err`
                          : `${uid}-min-rate-help`
                      }
                      onBlur={(e) => validateMinRate(e.target.value)}
                      onChange={(e) => {
                        setProfileMinRate(e.target.value);
                        if (profileMinRateError) setProfileMinRateError(null);
                      }}
                    />
                    <p
                      id={`${uid}-min-rate-help`}
                      className="text-muted-foreground text-xs"
                    >
                      Hard floor: cannot be set below $50/hr.
                    </p>
                    {profileMinRateError ? (
                      <p
                        id={`${uid}-min-rate-err`}
                        role="alert"
                        className="text-destructive text-xs font-medium"
                      >
                        {profileMinRateError}
                      </p>
                    ) : null}
                  </div>

                  <div className="space-y-1.5">
                    <label
                      htmlFor={`${uid}-target-rate`}
                      className="text-sm font-medium"
                    >
                      Target Hourly Rate (USD/hr)
                    </label>
                    <Input
                      id={`${uid}-target-rate`}
                      name="target_hourly_rate_usd"
                      type="number"
                      min={UPWORK_MIN_HOURLY_RATE_USD}
                      step={5}
                      value={profileTargetRate}
                      aria-invalid={profileRateError ? "true" : undefined}
                      aria-describedby={
                        profileRateError
                          ? `${uid}-target-rate-err`
                          : `${uid}-target-rate-help`
                      }
                      onBlur={(e) => validateTargetRate(e.target.value)}
                      onChange={(e) => {
                        setProfileTargetRate(e.target.value);
                        if (profileRateError) setProfileRateError(null);
                      }}
                    />
                    <p
                      id={`${uid}-target-rate-help`}
                      className="text-muted-foreground text-xs"
                    >
                      Minimum $50/hr enforced (recommended $125/hr).
                    </p>
                    {profileRateError ? (
                      <p
                        id={`${uid}-target-rate-err`}
                        role="alert"
                        className="text-destructive text-xs font-medium"
                      >
                        {profileRateError}
                      </p>
                    ) : null}
                  </div>

                  <div className="space-y-1.5">
                    <label
                      htmlFor={`${uid}-retainer-floor`}
                      className="text-sm font-medium"
                    >
                      Monthly Retainer Floor (USD/mo)
                    </label>
                    <Input
                      id={`${uid}-retainer-floor`}
                      name="retainer_floor_usd"
                      type="number"
                      min={500}
                      step={250}
                      value={profileRetainerFloor}
                      onChange={(e) => setProfileRetainerFloor(e.target.value)}
                    />
                    <p className="text-muted-foreground text-xs">
                      Standard MRR floor: $2,500/mo.
                    </p>
                  </div>
                </div>

                {/* Retainer Tiers Display */}
                <div className="space-y-2">
                  <h3 className="text-xs font-semibold tracking-wide uppercase">
                    Standard MRR Retainer Tiers
                  </h3>
                  <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
                    {profileRetainerTiers.map((tier, idx) => (
                      <div
                        key={`${tier.name}-${idx}`}
                        className="bg-muted/30 rounded-lg border p-3.5"
                      >
                        <div className="flex items-baseline justify-between gap-2">
                          <span className="text-sm font-semibold">
                            {tier.name}
                          </span>
                          <span className="text-emerald-700 dark:text-emerald-400 text-sm font-bold tabular-nums">
                            {formatCurrency(tier.monthly_usd)}/mo
                          </span>
                        </div>
                        <p className="text-muted-foreground mt-1 text-xs">
                          {tier.summary}
                        </p>
                        {tier.deliverables.length > 0 ? (
                          <ul className="mt-2 list-disc space-y-0.5 pl-4 text-xs">
                            {tier.deliverables.map((item, dIdx) => (
                              <li key={dIdx}>{item}</li>
                            ))}
                          </ul>
                        ) : null}
                      </div>
                    ))}
                  </div>
                </div>

                {/* Skills Tags Editor */}
                <div className="space-y-2">
                  <div className="flex items-center justify-between gap-2">
                    <label
                      htmlFor={`${uid}-new-skill`}
                      className="text-sm font-medium"
                    >
                      Skills Tags ({profileSkills.length})
                    </label>
                    <Button
                      type="button"
                      size="sm"
                      variant="ghost"
                      className="h-7 px-2 text-xs"
                      onClick={() =>
                        void handleCopy(
                          "skills",
                          profileSkills.join(", "),
                          "Skills list",
                        )
                      }
                    >
                      {copiedKey === "skills" ? (
                        <Check className="size-3.5" aria-hidden="true" />
                      ) : (
                        <Copy className="size-3.5" aria-hidden="true" />
                      )}
                      Copy Skills
                    </Button>
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    {profileSkills.map((skill) => (
                      <Badge
                        key={skill}
                        variant="secondary"
                        className="gap-1 pr-1"
                      >
                        {skill}
                        <button
                          type="button"
                          aria-label={`Remove skill ${skill}`}
                          onClick={() =>
                            setProfileSkills((prev) =>
                              prev.filter((item) => item !== skill),
                            )
                          }
                          className="hover:text-destructive rounded-full p-0.5"
                        >
                          <X className="size-3" aria-hidden="true" />
                        </button>
                      </Badge>
                    ))}
                  </div>
                  <div className="flex gap-2">
                    <Input
                      id={`${uid}-new-skill`}
                      value={newSkillInput}
                      onChange={(e) => setNewSkillInput(e.target.value)}
                      placeholder="Add Upwork skill tag..."
                      onKeyDown={(e) => {
                        if (e.key === "Enter" && !e.nativeEvent.isComposing) {
                          e.preventDefault();
                          addProfileSkill();
                        }
                      }}
                    />
                    <Button
                      type="button"
                      variant="outline"
                      onClick={addProfileSkill}
                    >
                      Add Skill
                    </Button>
                  </div>
                </div>

                <div className="flex justify-end border-t pt-3">
                  <Button
                    type="submit"
                    disabled={updateProfileMutation.isPending}
                  >
                    <Save className="size-4" aria-hidden="true" />
                    {updateProfileMutation.isPending
                      ? "Saving Profile..."
                      : "Save Momentum AI Profile"}
                  </Button>
                </div>
              </form>
            </CardContent>
          </Card>

          {/* 4 Specialized Profiles with 1-Click Copy */}
          <Card className="gap-4 py-5">
            <CardHeader className="px-6 pb-0">
              <CardTitle className="text-base">
                4 Specialized Upwork Profiles (1-Click Copy)
              </CardTitle>
              <CardDescription>
                Copy ready-to-paste specialized profiles directly into Upwork
                Agency &amp; Freelancer specialized tabs.
              </CardDescription>
            </CardHeader>

            <CardContent className="grid grid-cols-1 gap-4 px-6 lg:grid-cols-2">
              {profileSpecialized.map((spec, idx) => {
                const copyId = `spec-${spec.slug}`;
                const formatted = [
                  `Title: ${spec.title}`,
                  `Headline: ${spec.headline}`,
                  `Hourly Rate: $${Math.max(UPWORK_MIN_HOURLY_RATE_USD, spec.hourly_rate_usd)}/hr`,
                  "",
                  spec.overview,
                  "",
                  `Skills: ${spec.skills.join(", ")}`,
                ].join("\n");
                return (
                  <div
                    key={spec.slug || idx}
                    className="bg-muted/20 flex flex-col justify-between space-y-3 rounded-xl border p-4"
                  >
                    <div className="space-y-2">
                      <div className="flex items-start justify-between gap-2">
                        <div>
                          <h3 className="text-sm font-semibold">
                            {spec.title}
                          </h3>
                          <p className="text-muted-foreground text-xs">
                            {spec.headline}
                          </p>
                        </div>
                        <Badge
                          variant="outline"
                          className="shrink-0 font-mono text-xs"
                        >
                          $
                          {Math.max(
                            UPWORK_MIN_HOURLY_RATE_USD,
                            spec.hourly_rate_usd,
                          )}
                          /hr
                        </Badge>
                      </div>

                      <p className="text-xs leading-relaxed">{spec.overview}</p>

                      <div className="flex flex-wrap gap-1">
                        {spec.skills.map((skill) => (
                          <Badge
                            key={skill}
                            variant="secondary"
                            className="text-[11px]"
                          >
                            {skill}
                          </Badge>
                        ))}
                      </div>
                    </div>

                    <div className="flex items-center justify-end border-t pt-2.5">
                      <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        onClick={() =>
                          void handleCopy(copyId, formatted, spec.title)
                        }
                      >
                        {copiedKey === copyId ? (
                          <Check className="size-4" aria-hidden="true" />
                        ) : (
                          <Copy className="size-4" aria-hidden="true" />
                        )}
                        {copiedKey === copyId
                          ? "Copied"
                          : `Copy ${spec.title}`}
                      </Button>
                    </div>
                  </div>
                );
              })}
            </CardContent>
          </Card>

          {/* Portfolio Case Studies */}
          <Card className="gap-4 py-5">
            <CardHeader className="px-6 pb-0">
              <CardTitle className="text-base">
                Portfolio Case Studies
              </CardTitle>
              <CardDescription>
                Verified outcomes ready to copy into Upwork Portfolio entries
                and proposals.
              </CardDescription>
            </CardHeader>

            <CardContent className="space-y-4 px-6">
              {profileCases.length === 0 ? (
                <p className="text-muted-foreground text-sm">
                  No portfolio case studies added yet. Add one below and save
                  the profile.
                </p>
              ) : (
                <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
                  {profileCases.map((item, idx) => {
                    const copyId = `case-${idx}`;
                    const copyBody = `${item.title} (${item.client_type})\nOutcome: ${item.outcome}\nStack: ${item.stack.join(", ")}`;
                    return (
                      <div
                        key={`${item.title}-${idx}`}
                        className="rounded-xl border p-3.5"
                      >
                        <div className="flex items-start justify-between gap-2">
                          <div>
                            <h3 className="text-sm font-semibold">
                              {item.title}
                            </h3>
                            <p className="text-muted-foreground text-xs">
                              {item.client_type}
                            </p>
                          </div>
                          <div className="flex items-center gap-1">
                            <Button
                              type="button"
                              size="icon-sm"
                              variant="ghost"
                              aria-label={`Copy case study ${item.title}`}
                              onClick={() =>
                                void handleCopy(copyId, copyBody, item.title)
                              }
                            >
                              {copiedKey === copyId ? (
                                <Check className="size-3.5" aria-hidden="true" />
                              ) : (
                                <Copy className="size-3.5" aria-hidden="true" />
                              )}
                            </Button>
                            <Button
                              type="button"
                              size="icon-sm"
                              variant="ghost"
                              aria-label={`Remove case study ${item.title}`}
                              onClick={() =>
                                setProfileCases((prev) =>
                                  prev.filter((_, i) => i !== idx),
                                )
                              }
                            >
                              <Trash2 className="size-3.5" aria-hidden="true" />
                            </Button>
                          </div>
                        </div>
                        <p className="mt-2 text-xs">{item.outcome}</p>
                        {item.stack.length > 0 ? (
                          <div className="mt-2 flex flex-wrap gap-1">
                            {item.stack.map((tech) => (
                              <Badge
                                key={tech}
                                variant="outline"
                                className="text-[11px]"
                              >
                                {tech}
                              </Badge>
                            ))}
                          </div>
                        ) : null}
                      </div>
                    );
                  })}
                </div>
              )}

              {/* Add Portfolio Case Study Inline Form */}
              <div className="bg-muted/30 grid grid-cols-1 gap-3 rounded-lg border p-3.5 sm:grid-cols-2 lg:grid-cols-4">
                <Input
                  aria-label="Case study title"
                  placeholder="Case study title"
                  value={newCaseTitle}
                  onChange={(e) => setNewCaseTitle(e.target.value)}
                />
                <Input
                  aria-label="Client type"
                  placeholder="Client type (e.g. Home Services)"
                  value={newCaseClientType}
                  onChange={(e) => setNewCaseClientType(e.target.value)}
                />
                <Input
                  aria-label="Verified outcome"
                  placeholder="Measurable outcome"
                  value={newCaseOutcome}
                  onChange={(e) => setNewCaseOutcome(e.target.value)}
                />
                <div className="flex gap-2">
                  <Input
                    aria-label="Tech stack comma separated"
                    placeholder="Stack (GHL, Next.js)"
                    value={newCaseStack}
                    onChange={(e) => setNewCaseStack(e.target.value)}
                  />
                  <Button
                    type="button"
                    variant="outline"
                    onClick={addPortfolioCase}
                  >
                    <Plus className="size-4" aria-hidden="true" />
                    Add
                  </Button>
                </div>
              </div>
            </CardContent>
          </Card>

          {/* Optional Upwork API v2 OAuth Credentials Form (Masked) */}
          <Card className="gap-4 py-5">
            <CardHeader className="px-6 pb-0">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <CardTitle className="flex items-center gap-2 text-base">
                    <KeyRound className="size-4" aria-hidden="true" />
                    Optional Upwork API v2 OAuth Credentials
                  </CardTitle>
                  <CardDescription>
                    Encrypted at rest with Fernet. Plaintext secrets are never
                    returned to the browser.
                  </CardDescription>
                </div>
                <Badge
                  variant={
                    profileQuery.data?.api_configured ? "default" : "outline"
                  }
                >
                  {profileQuery.data?.api_configured
                    ? "Credentials Stored (Masked)"
                    : "Optional / Not Connected"}
                </Badge>
              </div>
            </CardHeader>

            <CardContent className="px-6">
              {profileQuery.data?.api_key_masked ||
              profileQuery.data?.api_secret_masked ? (
                <div className="bg-muted/40 mb-4 flex flex-wrap gap-4 rounded-lg border px-3.5 py-2.5 text-xs">
                  <span>
                    Stored API Key:{" "}
                    <code className="font-mono">
                      {profileQuery.data.api_key_masked ?? "Not set"}
                    </code>
                  </span>
                  <span>
                    Stored API Secret:{" "}
                    <code className="font-mono">
                      {profileQuery.data.api_secret_masked ?? "Not set"}
                    </code>
                  </span>
                </div>
              ) : null}

              <form
                onSubmit={handleSaveUpworkOauth}
                aria-label="Upwork API v2 credentials"
                className="grid grid-cols-1 gap-4 sm:grid-cols-2"
              >
                <div className="space-y-1.5">
                  <label
                    htmlFor={`${uid}-upwork-api-key`}
                    className="text-sm font-medium"
                  >
                    Upwork API Key / Client ID
                  </label>
                  <Input
                    id={`${uid}-upwork-api-key`}
                    name="api_key"
                    type="text"
                    autoComplete="off"
                    autoCorrect="off"
                    autoCapitalize="none"
                    spellCheck={false}
                    value={oauthApiKey}
                    onChange={(e) => setOauthApiKey(e.target.value)}
                    placeholder="Enter new Upwork Client ID"
                  />
                </div>

                <div className="space-y-1.5">
                  <div className="flex items-center justify-between">
                    <label
                      htmlFor={`${uid}-upwork-api-secret`}
                      className="text-sm font-medium"
                    >
                      Upwork API Secret
                    </label>
                    <button
                      type="button"
                      aria-pressed={showOauthSecret}
                      aria-label={
                        showOauthSecret ? "Hide API secret" : "Show API secret"
                      }
                      onClick={() => setShowOauthSecret((prev) => !prev)}
                      className="text-muted-foreground hover:text-foreground inline-flex items-center gap-1 text-xs"
                    >
                      {showOauthSecret ? (
                        <EyeOff className="size-3.5" aria-hidden="true" />
                      ) : (
                        <Eye className="size-3.5" aria-hidden="true" />
                      )}
                      {showOauthSecret ? "Hide" : "Show"}
                    </button>
                  </div>
                  <Input
                    id={`${uid}-upwork-api-secret`}
                    name="api_secret"
                    type={showOauthSecret ? "text" : "password"}
                    autoComplete="new-password"
                    value={oauthApiSecret}
                    onChange={(e) => setOauthApiSecret(e.target.value)}
                    placeholder="Enter new Upwork API Secret"
                  />
                </div>

                <div className="flex justify-end sm:col-span-2">
                  <Button
                    type="submit"
                    size="sm"
                    variant="outline"
                    disabled={updateProfileMutation.isPending}
                  >
                    <Lock className="size-4" aria-hidden="true" />
                    Save Encrypted Credentials
                  </Button>
                </div>
              </form>
            </CardContent>
          </Card>
        </div>
      ) : null}

      {/* Native <dialog> Modal: Push Upwork Gig to GHL */}
      <dialog
        ref={ghlDialogRef}
        aria-labelledby={`${uid}-upwork-ghl-heading`}
        onClose={() => setGhlModalOpen(false)}
        className="bg-background text-foreground border-border m-auto w-[min(480px,calc(100vw-2rem))] rounded-xl border p-0 shadow-xl backdrop:bg-black/60 backdrop:overflow-hidden backdrop:overscroll-contain [&:modal]:overscroll-contain"
      >
        <div className="border-border flex items-center justify-between border-b px-6 py-4">
          <h1
            id={`${uid}-upwork-ghl-heading`}
            className="text-lg font-semibold"
          >
            Push Upwork Gig to GoHighLevel
          </h1>
          <Button
            type="button"
            size="icon-sm"
            variant="ghost"
            aria-label="Close Push to GHL dialog"
            onClick={() => setGhlModalOpen(false)}
          >
            <X className="size-4" aria-hidden="true" />
          </Button>
        </div>

        <form
          onSubmit={handlePushGigToGhl}
          aria-labelledby={`${uid}-upwork-ghl-heading`}
          className="space-y-4 p-6"
        >
          {!ghlConnected ? (
            <div className="border-amber-600/30 bg-amber-500/10 text-amber-900 dark:text-amber-200 rounded-lg border p-3 text-xs">
              <p className="font-medium">
                GoHighLevel API v2 is not connected yet.
              </p>
              <p className="mt-1">
                Connect your GHL Private Integration Token in the GHL APIs tab,
                or push directly if configured server-side.
              </p>
              {onOpenTab ? (
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  className="mt-2"
                  onClick={() => {
                    setGhlModalOpen(false);
                    onOpenTab("ghl");
                  }}
                >
                  Open GHL APIs Tab
                </Button>
              ) : null}
            </div>
          ) : null}

          {ghlPipelines.length > 0 ? (
            <>
              <div className="space-y-1.5">
                <label
                  htmlFor={`${uid}-upwork-ghl-pipe`}
                  className="text-sm font-medium"
                >
                  GHL Pipeline
                </label>
                <select
                  id={`${uid}-upwork-ghl-pipe`}
                  className={FIELD_CLASS}
                  value={ghlPipelineId}
                  onChange={(e) => {
                    setGhlPipelineId(e.target.value);
                    const pipe = ghlPipelines.find(
                      (p) => p.id === e.target.value,
                    );
                    setGhlStageId(pipe?.stages[0]?.id ?? "");
                  }}
                >
                  <option value="">Use default pipeline</option>
                  {ghlPipelines.map((pipe) => (
                    <option key={pipe.id} value={pipe.id}>
                      {pipe.name}
                    </option>
                  ))}
                </select>
              </div>
              {selectedPipelineObj && selectedPipelineObj.stages.length > 0 ? (
                <div className="space-y-1.5">
                  <label
                    htmlFor={`${uid}-upwork-ghl-stage`}
                    className="text-sm font-medium"
                  >
                    Pipeline Stage
                  </label>
                  <select
                    id={`${uid}-upwork-ghl-stage`}
                    className={FIELD_CLASS}
                    value={ghlStageId}
                    onChange={(e) => setGhlStageId(e.target.value)}
                  >
                    {selectedPipelineObj.stages.map((st) => (
                      <option key={st.id} value={st.id}>
                        {st.name}
                      </option>
                    ))}
                  </select>
                </div>
              ) : null}
            </>
          ) : (
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div className="space-y-1.5">
                <label
                  htmlFor={`${uid}-upwork-ghl-pipe-id`}
                  className="text-sm font-medium"
                >
                  Pipeline ID (optional)
                </label>
                <Input
                  id={`${uid}-upwork-ghl-pipe-id`}
                  value={ghlPipelineId}
                  onChange={(e) => setGhlPipelineId(e.target.value)}
                  placeholder="Default pipeline"
                />
              </div>
              <div className="space-y-1.5">
                <label
                  htmlFor={`${uid}-upwork-ghl-stage-id`}
                  className="text-sm font-medium"
                >
                  Stage ID (optional)
                </label>
                <Input
                  id={`${uid}-upwork-ghl-stage-id`}
                  value={ghlStageId}
                  onChange={(e) => setGhlStageId(e.target.value)}
                  placeholder="First stage"
                />
              </div>
            </div>
          )}

          <div className="flex items-center justify-end gap-2 pt-2">
            <Button
              type="button"
              variant="outline"
              onClick={() => setGhlModalOpen(false)}
            >
              Cancel
            </Button>
            <Button type="submit" disabled={pushGhlMutation.isPending}>
              <Send className="size-4" aria-hidden="true" />
              {pushGhlMutation.isPending ? "Pushing..." : "Confirm Push to GHL"}
            </Button>
          </div>
        </form>
      </dialog>
    </div>
  );
}
