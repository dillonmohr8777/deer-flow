"use client";

import { useQuery } from "@tanstack/react-query";
import {
  CheckCircle2Icon,
  ExternalLinkIcon,
  GlobeIcon,
  Maximize2Icon,
  MicIcon,
  MicOffIcon,
  Minimize2Icon,
  PhoneOffIcon,
  RefreshCwIcon,
  SendIcon,
  ShieldCheckIcon,
  SparklesIcon,
  XIcon,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { Tooltip } from "@/components/workspace/tooltip";
import { MayaLivingAvatar } from "@/components/workspace/voice/maya-living-avatar";
import { MomoVideoStage } from "@/components/workspace/voice/momo-video-stage";
import { isVerbalConsentDecline } from "@/components/workspace/voice/talk-to-momo-panel";
import { fetch } from "@/core/api/fetcher";
import { getBackendBaseURL } from "@/core/config";
import { LipSyncDriver } from "@/core/voice/lipsync-engine";
import {
  AUDIO_CAPTURE_WORKLET_NAME,
  AUDIO_CAPTURE_WORKLET_SOURCE,
  downsampleTo16kPcm16WithRms,
  LocalBargeInDetector,
  pickLowLatencyScriptBufferSize,
  shouldAutoReconnectVoiceClose,
  TurnLatencyTracker,
  VOICE_BARGE_IN_SUPPRESS_MS,
  VOICE_PLAYBACK_LOOKAHEAD_SEC,
  VOICE_SPEAKING_TAIL_MS,
  type VoiceTurnState,
} from "@/core/voice/voice";
import { cn } from "@/lib/utils";

export type WorkspaceVoiceAccountIntro = {
  project_count: number;
  project_names: string[];
  document_count: number;
  pending_approvals_count: number;
  buffer_connected: boolean;
  integration_steps_total?: number;
  integration_steps_ready?: number;
};

export type WorkspaceVoiceStatus = {
  enabled: boolean;
  auto_start?: boolean;
  workspace_id?: string;
  workspace_name?: string;
  persona_name?: string;
  voice?: string;
  consent?: string;
  google_apis_ready?: Record<string, boolean>;
  account_intro?: WorkspaceVoiceAccountIntro;
};

export type WorkspaceVoiceGoogleToolkit = {
  toolkit: string;
  label: string;
  description: string;
  connected: boolean;
  connectable: boolean;
  reason?: string | null;
};

export type WorkspaceVoiceGoogleAudit = {
  ok: boolean;
  url: string;
  strategy: string;
  scores: Record<string, number>;
  vitals: Record<string, string>;
  noindex_detected?: boolean;
  safe_browsing?: { available?: boolean; safe?: boolean; matches_count?: number };
  note?: string;
  checked_at?: string;
};

export type WorkspaceVoiceDnsCheck = {
  ok: boolean;
  domain: string;
  dns_changed: boolean;
  dns_provider: string;
  google_workspace_mx: boolean;
  mx_records: string[];
  ns_records: string[];
  a_records: string[];
  spf_present: boolean;
  dmarc_present: boolean;
  checked_at?: string;
};

export type WorkspaceVoiceYouTubeCheck = {
  ok: boolean;
  handle: string;
  found: boolean;
  status: string;
  title?: string;
  subscribers?: string;
  videos?: string;
  views?: string;
  checked_at?: string;
};

export type WorkspaceVoicePendingGoogleConnect = {
  toolkit: string;
  label: string;
  reason: string;
  already_connected?: boolean;
  created_at: string;
};

export type WorkspaceVoiceProject = {
  id: string;
  name: string;
  document_count: number;
  documents: { id: string; name: string }[];
};

export type WorkspaceVoiceApproval = {
  id: string;
  action_type: string;
  title: string;
  target: string;
  status: string;
};

export type WorkspaceVoiceBufferDraft = {
  id: string;
  status: string;
  text: string;
  created_at: string;
};

export type WorkspaceVoiceAnswer = {
  question: string;
  answer: string;
  recorded_at: string;
};

export type WorkspaceVoiceWeeklyPreview = {
  week: number;
  status: string;
  note: string;
  bullets: string[];
  generated_at: string;
};

export type WorkspaceVoiceHandoff = {
  topic: string;
  reason: string;
  status: string;
  created_at: string;
};

export type WorkspaceVoiceIntegrationStep = {
  id: string;
  order: number;
  title: string;
  status: string;
  summary: string;
  owner_action: string;
  momobot_prompt: string;
  owner_note: string;
};

export type WorkspaceVoiceSetupAction = {
  step_id: string;
  title: string;
  chat_prompt: string;
  created_at: string;
};

export type WorkspaceVoiceAutonomySummary = {
  tier: "base" | "pro" | "max";
  view_mode: "agency" | "client";
  execution_mode: "approve_first" | "full_approval_autopilot";
  full_approval_granted: boolean;
  kill_switch_active: boolean;
  daily_ad_spend_cap_usd: number;
  monthly_ad_spend_cap_usd: number;
  enabled_channels?: Record<string, boolean>;
};

export type WorkspaceVoiceProfileConnectItem = {
  id: string;
  label: string;
  category: string;
  connected: boolean;
  connect_url: string;
  owner_action: string;
};

export type WorkspaceVoiceProfileConnectPlan = {
  tier: string;
  connected_count: number;
  total_in_scope: number;
  pending_connect_count: number;
  profiles: WorkspaceVoiceProfileConnectItem[];
  action_queue: WorkspaceVoiceProfileConnectItem[];
};

export type WorkspaceVoiceState = {
  workspace_id: string;
  workspace_name: string;
  projects: WorkspaceVoiceProject[];
  approvals: WorkspaceVoiceApproval[];
  buffer_connected: boolean;
  buffer_drafts: WorkspaceVoiceBufferDraft[];
  google_oauth_toolkits?: WorkspaceVoiceGoogleToolkit[];
  google_apis_ready?: Record<string, boolean>;
  google_audit?: WorkspaceVoiceGoogleAudit | null;
  dns_check?: WorkspaceVoiceDnsCheck | null;
  youtube_check?: WorkspaceVoiceYouTubeCheck | null;
  pending_google_connects?: WorkspaceVoicePendingGoogleConnect[];
  answers: WorkspaceVoiceAnswer[];
  weekly_preview: WorkspaceVoiceWeeklyPreview | null;
  handoffs: WorkspaceVoiceHandoff[];
  integration_steps?: WorkspaceVoiceIntegrationStep[];
  pending_setup_actions?: WorkspaceVoiceSetupAction[];
  profile_connect_plan?: WorkspaceVoiceProfileConnectPlan | null;
  autonomy_policy?: WorkspaceVoiceAutonomySummary | null;
};

export type VoiceChatEntry = {
  id: string;
  speaker: "person" | "momo" | "tool";
  text: string;
  toolName?: string;
};

export type WorkspaceVoiceDisplayMode = "center" | "mini";
type DrawerTab =
  | "setup"
  | "google"
  | "transcript"
  | "kickoff"
  | "buffer"
  | "workspace";
type ConnectionPhase = "idle" | "connecting" | "live" | "declined" | "error";

const DEFAULT_GOOGLE_TOOLKITS: readonly WorkspaceVoiceGoogleToolkit[] = [
  {
    toolkit: "gmail",
    label: "Gmail",
    description: "Business email inbox, triage, and draft replies",
    connected: false,
    connectable: false,
  },
  {
    toolkit: "googlecalendar",
    label: "Google Calendar",
    description: "Workshops, client meetings, and calendar checks",
    connected: false,
    connectable: false,
  },
  {
    toolkit: "googledrive",
    label: "Google Drive",
    description: "Brand kits, logos, and shared campaign folders",
    connected: false,
    connectable: false,
  },
  {
    toolkit: "googlesheets",
    label: "Google Sheets",
    description: "Lead trackers, KPI sheets, and rosters",
    connected: false,
    connectable: false,
  },
  {
    toolkit: "googledocs",
    label: "Google Docs",
    description: "Launch briefs, proposals, and recap notes",
    connected: false,
    connectable: false,
  },
  {
    toolkit: "google_analytics",
    label: "Google Analytics 4",
    description: "Website visitors, conversions, and traffic sources",
    connected: false,
    connectable: false,
  },
  {
    toolkit: "google_search_console",
    label: "Google Search Console",
    description: "Google search clicks, indexing, and local queries",
    connected: false,
    connectable: false,
  },
  {
    toolkit: "googleads",
    label: "Google Ads",
    description: "Search ad campaigns, spend, and conversion tracking",
    connected: false,
    connectable: false,
  },
];

const GOOGLE_TOOLKIT_META = new Map(
  DEFAULT_GOOGLE_TOOLKITS.map((item) => [item.toolkit, item]),
);
const MAX_BUFFERED_AUDIO_BYTES = 2_400_000;

function buildDefaultClientSteps(
  accountIntro?: WorkspaceVoiceAccountIntro,
): WorkspaceVoiceIntegrationStep[] {
  const hasDocs = (accountIntro?.document_count ?? 0) > 0;
  const gbpReady = Boolean(accountIntro?.buffer_connected);
  return [
    {
      id: "brand_profile",
      order: 1,
      title: "Brand & Business Profile",
      status: hasDocs ? "ready" : "pending",
      summary: hasDocs
        ? `${accountIntro?.document_count ?? 0} brand and launch files already loaded in MomoBot.`
        : "Confirm your business name, services, neighborhoods, and logo kit.",
      owner_action: "Confirm your service focus and logo kit with Maya.",
      momobot_prompt:
        "Review our uploaded brand kit and launch briefs in this workspace, confirm our business profile summary in plain English, and flag anything missing before we connect channels.",
      owner_note: "",
    },
    {
      id: "business_email",
      order: 2,
      title: "Business Email (Google Workspace)",
      status: "needs_owner_signin",
      summary:
        "Connect your business mailbox and check email MX records before touching DNS.",
      owner_action:
        "Sign in to your business Google account once so MomoBot can verify it.",
      momobot_prompt:
        "Walk me step by step through connecting our business Google Workspace email to this workspace and verifying MX records so email never drops. Do not send external emails automatically.",
      owner_note: "",
    },
    {
      id: "domain_hosting",
      order: 3,
      title: "Domain & Website Hosting",
      status: "held_for_approval",
      summary:
        "Connect GoDaddy domain to Cloudflare hosting and point to the staged preview site.",
      owner_action:
        "Review exact nameservers first; live DNS stays untouched until you approve.",
      momobot_prompt:
        "Show our exact GoDaddy to Cloudflare DNS and hosting plan from the workspace shelf in plain English, verify current DNS records read-only, and queue the cutover checklist for human approval without changing live DNS.",
      owner_note: "",
    },
    {
      id: "google_business_profile",
      order: 4,
      title: "Google Business Profile (via Buffer)",
      status: gbpReady ? "connected" : "needs_owner_signin",
      summary: gbpReady
        ? "Connected via Buffer with unpublished drafts held safely for human approval."
        : "Connect Google Business Profile via Buffer so posts wait for your approval.",
      owner_action:
        "Review staged drafts or ask Maya to draft a new local update (never auto-publishes).",
      momobot_prompt:
        "Check our connected Google Business Profile via Buffer in this workspace, list all staged unpublished drafts waiting for approval, and summarize our next recommended update without publishing anything live.",
      owner_note: "",
    },
    {
      id: "website_preview",
      order: 5,
      title: "Website Preview Launch Check",
      status: hasDocs ? "ready" : "pending",
      summary:
        "Review staged pages, local service areas, and contact form before going live.",
      owner_action: "Confirm copy, phone/email, and CTA before DNS cutover.",
      momobot_prompt:
        "Summarize our staged website preview pages, contact info, and pre-launch checklist from this workspace in plain English so we can approve go-live without deploying yet.",
      owner_note: "",
    },
    {
      id: "social_growth",
      order: 6,
      title: "Social Channels & Growth Accounts",
      status: "pending",
      summary:
        "Finish Instagram, LinkedIn, Facebook, YouTube, X, TikTok, and analytics when ready.",
      owner_action:
        "Pick which channels to connect next; nothing posts without approval.",
      momobot_prompt:
        "Review our social account rollout brief in this workspace, show which profiles are live vs staged, and give us the simplest next-step order to connect them into Buffer without publishing anything.",
      owner_note: "",
    },
  ];
}

function stepStatusLabel(status: string): { label: string; cls: string } {
  switch (status) {
    case "connected":
      return {
        label: "Connected",
        cls: "bg-emerald-500/15 text-emerald-700 dark:text-emerald-400",
      };
    case "ready":
      return {
        label: "Ready",
        cls: "bg-[#3897CC]/15 text-[#155E86] dark:text-[#3897CC]",
      };
    case "in_progress":
      return {
        label: "In progress",
        cls: "bg-[#E27113]/15 text-[#E27113]",
      };
    case "held_for_approval":
      return {
        label: "Approval held",
        cls: "bg-amber-500/15 text-amber-700 dark:text-amber-400",
      };
    case "needs_owner_signin":
      return {
        label: "Sign-in needed",
        cls: "bg-[#E27113]/15 text-[#E27113]",
      };
    default:
      return {
        label: "Next up",
        cls: "bg-muted text-muted-foreground",
      };
  }
}

const EMPTY_STATE: WorkspaceVoiceState = {
  workspace_id: "",
  workspace_name: "",
  projects: [],
  approvals: [],
  buffer_connected: false,
  buffer_drafts: [],
  answers: [],
  weekly_preview: null,
  handoffs: [],
  integration_steps: [],
  pending_setup_actions: [],
};

export function workspaceVoiceWsURL(
  autoGreet = true,
  binaryAudio = true,
): string {
  const base = getBackendBaseURL();
  const origin =
    base && base.length > 0
      ? base
      : typeof window !== "undefined"
        ? window.location.origin
        : "";
  const wsOrigin = origin.replace(/^http/i, "ws");
  const params = new URLSearchParams();
  if (!autoGreet) params.set("auto_greet", "0");
  if (binaryAudio) params.set("binary_audio", "1");
  const query = params.toString();
  return query
    ? `${wsOrigin}/api/workspace-voice/live?${query}`
    : `${wsOrigin}/api/workspace-voice/live`;
}

export function useWorkspaceVoiceStatus(enabled: boolean) {
  return useQuery({
    queryKey: ["workspace-voice-status"],
    enabled,
    staleTime: 60_000,
    retry: false,
    queryFn: async ({ signal }): Promise<WorkspaceVoiceStatus> => {
      const response = await fetch(
        `${getBackendBaseURL()}/api/workspace-voice/status`,
        { signal, cache: "no-store" },
      );
      if (!response.ok) {
        return { enabled: false };
      }
      return (await response.json()) as WorkspaceVoiceStatus;
    },
  });
}

function decodeBase64(b64: string): Uint8Array {
  const binary = atob(b64);
  const out = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) {
    out[i] = binary.charCodeAt(i);
  }
  return out;
}

export function buildWorkspaceVoiceChatBrief(
  workspaceName: string,
  state: WorkspaceVoiceState,
  entries: VoiceChatEntry[],
): string {
  const lines: string[] = [
    `Voice session brief for ${workspaceName || state.workspace_name || "this workspace"}:`,
  ];
  if (state.answers.length > 0) {
    lines.push("", "Kickoff answers captured:");
    for (const ans of state.answers) {
      lines.push(`- ${ans.question}: ${ans.answer}`);
    }
  }
  if (state.buffer_drafts.length > 0) {
    lines.push(
      "",
      `Buffer GBP drafts staged (unpublished): ${state.buffer_drafts.length}`,
    );
    for (const draft of state.buffer_drafts.slice(0, 3)) {
      lines.push(`- [${draft.status}] ${draft.text.slice(0, 140)}`);
    }
  }
  if (state.weekly_preview) {
    lines.push(
      "",
      `Week ${state.weekly_preview.week} update draft: ${state.weekly_preview.note}`,
    );
  }
  if (state.handoffs.length > 0) {
    lines.push("", "Account manager approvals requested:");
    for (const item of state.handoffs) {
      lines.push(`- ${item.topic}: ${item.reason}`);
    }
  }
  const steps = state.integration_steps ?? [];
  if (steps.length > 0) {
    lines.push("", "Integration setup progress:");
    for (const step of steps) {
      const note = step.owner_note ? ` (${step.owner_note})` : "";
      lines.push(`- ${step.order}. ${step.title}: ${step.status}${note}`);
    }
  }
  const spoken = entries.filter((e) => e.speaker !== "tool").slice(-6);
  if (spoken.length > 0) {
    lines.push("", "Recent voice transcript:");
    for (const item of spoken) {
      const label = item.speaker === "person" ? "User" : "Maya";
      lines.push(`- ${label}: ${item.text}`);
    }
  }
  lines.push(
    "",
    "Please confirm next steps inside this workspace without publishing or changing live DNS.",
  );
  return lines.join("\n");
}

export function WorkspaceVoiceTrigger({
  open,
  live,
  onToggle,
}: {
  open: boolean;
  live: boolean;
  onToggle: () => void;
}) {
  const label = open ? "Hide Maya Live Agent" : "Show Maya Live Agent";
  return (
    <Tooltip content={label}>
      <Button
        type="button"
        size="sm"
        variant={open || live ? "secondary" : "ghost"}
        aria-label={label}
        aria-pressed={open}
        data-testid="workspace-voice-trigger"
        className={cn(
          "gap-1.5 px-2.5 text-xs font-medium",
          live &&
            "border border-[#E27113]/50 bg-[#E27113]/15 text-[#E27113] hover:bg-[#E27113]/25",
        )}
        onClick={onToggle}
      >
        <span className="relative flex items-center">
          <MicIcon className="size-4" />
          <span
            className={cn(
              "absolute -top-0.5 -right-0.5 size-2 rounded-full",
              live ? "bg-[#E27113]" : "bg-emerald-400",
            )}
            aria-hidden="true"
          />
        </span>
        <span className="hidden sm:inline">
          {live ? "Maya Live" : "Maya AM"}
        </span>
      </Button>
    </Tooltip>
  );
}

export function WorkspaceVoiceDrawer({
  open,
  mode = "center",
  autoStart = true,
  workspaceName,
  accountIntro,
  onModeChange,
  onClose,
  onLiveChange,
  onSendToChat,
  chatBusy = false,
}: {
  open: boolean;
  mode?: WorkspaceVoiceDisplayMode;
  autoStart?: boolean;
  workspaceName: string;
  accountIntro?: WorkspaceVoiceAccountIntro;
  onModeChange?: (next: WorkspaceVoiceDisplayMode) => void;
  onClose: () => void;
  onLiveChange?: (live: boolean) => void;
  onSendToChat?: (summary: string) => void;
  chatBusy?: boolean;
}) {
  const [phase, setPhase] = useState<ConnectionPhase>("idle");
  const [turnState, setTurnState] = useState<VoiceTurnState>("idle");
  const [lastTurnLatencyMs, setLastTurnLatencyMs] = useState<number | null>(
    null,
  );
  const [lastBargeInStopMs, setLastBargeInStopMs] = useState<number | null>(
    null,
  );
  const [liveUserPreview, setLiveUserPreview] = useState("");
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [muted, setMuted] = useState(false);
  const [speaking, setSpeaking] = useState(false);
  const [audioLevel, setAudioLevel] = useState(0);
  const [audioBlocked, setAudioBlocked] = useState(false);
  const [latestCaption, setLatestCaption] = useState("");
  const [activeTab, setActiveTab] = useState<DrawerTab>("setup");
  const [textInput, setTextInput] = useState("");
  const [state, setState] = useState<WorkspaceVoiceState>({
    ...EMPTY_STATE,
    workspace_name: workspaceName,
    buffer_connected: accountIntro?.buffer_connected ?? false,
  });
  const [entries, setEntries] = useState<VoiceChatEntry[]>([]);
  const [micWarning, setMicWarning] = useState<string | null>(null);
  const [liveGoogleToolkits, setLiveGoogleToolkits] = useState<
    WorkspaceVoiceGoogleToolkit[] | null
  >(null);
  const [connectingToolkit, setConnectingToolkit] = useState<string | null>(
    null,
  );
  const [googleConnectError, setGoogleConnectError] = useState<string | null>(
    null,
  );
  const [pendingOpenUrl, setPendingOpenUrl] = useState<{
    label: string;
    url: string;
  } | null>(null);
  const [refreshingGoogle, setRefreshingGoogle] = useState(false);
  const [visionResetKey, setVisionResetKey] = useState(0);

  const wsRef = useRef<WebSocket | null>(null);
  const mutedRef = useRef(false);
  const speakingRef = useRef(false);
  const phaseRef = useRef<ConnectionPhase>("idle");
  const sessionReadyRef = useRef(false);
  const userStoppedRef = useRef(false);
  const autoStartedForOpenRef = useRef(false);
  const consentDeclinedRef = useRef(false);
  const createdLiveBufferDraftRef = useRef(false);
  const queuedPromptRef = useRef<string | null>(null);
  const priorPersonLinesRef = useRef(0);
  const pendingInputRef = useRef("");
  const pendingOutputRef = useRef("");
  const pendingAudioChunksRef = useRef<Uint8Array[]>([]);
  const pendingAudioBytesRef = useRef(0);
  const pendingTurnCompleteRef = useRef(false);
  const turnCompleteReceivedRef = useRef(false);
  const awaitingBargeInClearRef = useRef(false);
  const bargeInSuppressUntilRef = useRef(0);
  const reconnectAttemptRef = useRef(0);
  const reconnectTimerRef = useRef<number | null>(null);
  const micStreamRef = useRef<MediaStream | null>(null);
  const micCtxRef = useRef<AudioContext | null>(null);
  const micNodeRef = useRef<AudioNode | null>(null);
  const micSinkRef = useRef<GainNode | null>(null);
  const workletUrlRef = useRef<string | null>(null);
  const playCtxRef = useRef<AudioContext | null>(null);
  const playAnalyserRef = useRef<AnalyserNode | null>(null);
  const lipSyncDriverRef = useRef<LipSyncDriver | null>(null);
  const bargeInDetectorRef = useRef<LocalBargeInDetector | null>(null);
  const latencyTrackerRef = useRef<TurnLatencyTracker | null>(null);
  const startSessionRef = useRef<
    | ((
        initialPrompt?: string,
        options?: { autoGreet?: boolean; preserveReconnectAttempt?: boolean },
      ) => void)
    | null
  >(null);
  const lastMeterReactUpdateRef = useRef(0);
  const nextPlayTimeRef = useRef(0);
  const activeSourcesRef = useRef<Set<AudioBufferSourceNode>>(new Set());
  const meterRafRef = useRef<number | null>(null);
  const speakingTimerRef = useRef<number | null>(null);
  const mountedRef = useRef(true);

  lipSyncDriverRef.current ??= new LipSyncDriver();
  bargeInDetectorRef.current ??= new LocalBargeInDetector();
  latencyTrackerRef.current ??= new TurnLatencyTracker();

  const syncTelemetry = useCallback(
    (snap: {
      turnState: VoiceTurnState;
      lastTurnLatencyMs: number | null;
      lastBargeInStopMs: number | null;
    }) => {
      if (!mountedRef.current) return;
      setTurnState(snap.turnState);
      setLastTurnLatencyMs(snap.lastTurnLatencyMs);
      setLastBargeInStopMs(snap.lastBargeInStopMs);
    },
    [],
  );

  const getAudioTime = useCallback(() => {
    const ctx = playCtxRef.current;
    if (ctx?.state !== "running") return null;
    const ext = ctx as AudioContext & {
      baseLatency?: number;
      outputLatency?: number;
    };
    const latency = (ext.outputLatency ?? 0) + (ext.baseLatency ?? 0);
    return Math.max(0, ctx.currentTime - latency);
  }, []);

  useEffect(() => {
    mutedRef.current = muted;
  }, [muted]);

  useEffect(() => {
    phaseRef.current = phase;
    onLiveChange?.(phase === "live");
  }, [phase, onLiveChange]);

  const stopPlaybackNodes = useCallback(() => {
    pendingAudioChunksRef.current = [];
    pendingAudioBytesRef.current = 0;
    pendingTurnCompleteRef.current = false;
    turnCompleteReceivedRef.current = false;
    speakingRef.current = false;
    for (const src of activeSourcesRef.current) {
      try {
        src.onended = null;
        src.stop();
      } catch {
        // Already stopped.
      }
    }
    activeSourcesRef.current.clear();
    if (playCtxRef.current) {
      nextPlayTimeRef.current = playCtxRef.current.currentTime;
    }
    lipSyncDriverRef.current?.reset();
    if (speakingTimerRef.current !== null) {
      window.clearTimeout(speakingTimerRef.current);
      speakingTimerRef.current = null;
    }
    if (mountedRef.current) {
      setSpeaking(false);
      setAudioLevel(0);
      setAudioBlocked(false);
    }
  }, []);

  const stopAudioAndSocket = useCallback(() => {
    if (reconnectTimerRef.current !== null) {
      window.clearTimeout(reconnectTimerRef.current);
      reconnectTimerRef.current = null;
    }
    sessionReadyRef.current = false;
    awaitingBargeInClearRef.current = false;
    bargeInSuppressUntilRef.current = 0;
    bargeInDetectorRef.current?.reset();
    if (meterRafRef.current !== null) {
      cancelAnimationFrame(meterRafRef.current);
      meterRafRef.current = null;
    }
    if (speakingTimerRef.current !== null) {
      window.clearTimeout(speakingTimerRef.current);
      speakingTimerRef.current = null;
    }
    stopPlaybackNodes();
    if (micNodeRef.current) {
      try {
        micNodeRef.current.disconnect();
      } catch {
        // Ignore teardown race.
      }
      micNodeRef.current = null;
    }
    if (micSinkRef.current) {
      try {
        micSinkRef.current.disconnect();
      } catch {
        // Ignore teardown race.
      }
      micSinkRef.current = null;
    }
    if (workletUrlRef.current) {
      try {
        URL.revokeObjectURL(workletUrlRef.current);
      } catch {
        // Ignore revoke errors.
      }
      workletUrlRef.current = null;
    }
    if (micStreamRef.current) {
      micStreamRef.current.getTracks().forEach((track) => track.stop());
      micStreamRef.current = null;
    }
    if (micCtxRef.current) {
      void micCtxRef.current.close().catch(() => undefined);
      micCtxRef.current = null;
    }
    if (playCtxRef.current) {
      void playCtxRef.current.close().catch(() => undefined);
      playCtxRef.current = null;
    }
    playAnalyserRef.current = null;
    if (wsRef.current) {
      const sock = wsRef.current;
      wsRef.current = null;
      sock.onmessage = null;
      sock.onerror = null;
      sock.onclose = null;
      try {
        sock.close(1000, "Session ended");
      } catch {
        // Ignore already-closed socket.
      }
    }
    if (mountedRef.current) {
      setLiveUserPreview("");
      if (latencyTrackerRef.current) {
        syncTelemetry(latencyTrackerRef.current.reset());
      }
    }
  }, [stopPlaybackNodes, syncTelemetry]);

  useEffect(() => {
    mountedRef.current = true;
    const onPageHide = () => stopAudioAndSocket();
    window.addEventListener("pagehide", onPageHide);
    return () => {
      mountedRef.current = false;
      autoStartedForOpenRef.current = false;
      window.removeEventListener("pagehide", onPageHide);
      stopAudioAndSocket();
    };
  }, [stopAudioAndSocket]);

  useEffect(() => {
    if (!open) {
      stopAudioAndSocket();
      setPhase((prev) => (prev === "declined" ? prev : "idle"));
    }
  }, [open, stopAudioAndSocket]);

  const applyConsentWithdrawal = useCallback(() => {
    consentDeclinedRef.current = true;
    userStoppedRef.current = true;
    queuedPromptRef.current = null;
    stopAudioAndSocket();
    if (mountedRef.current) {
      setVisionResetKey((k) => k + 1);
      setEntries([]);
      setState((prev) => ({
        ...prev,
        answers: [],
        weekly_preview: null,
        handoffs: [],
        pending_setup_actions: [],
      }));
      setLatestCaption(
        createdLiveBufferDraftRef.current
          ? "Consent withdrawn. Local notes cleared; any Buffer draft already staged stays unpublished until deleted in Buffer."
          : "Consent withdrawn. Voice session ended and nothing was kept.",
      );
      setPhase("declined");
    }
  }, [stopAudioAndSocket]);

  const flushPendingTranscript = useCallback(
    (speaker: "person" | "momo") => {
      const ref = speaker === "person" ? pendingInputRef : pendingOutputRef;
      const text = ref.current.trim();
      ref.current = "";
      if (!text) return;

      if (speaker === "person") {
        const declined = isVerbalConsentDecline(
          { id: "live-person", speaker: "person", text, final: true },
          priorPersonLinesRef.current,
        );
        priorPersonLinesRef.current += 1;
        if (declined) {
          applyConsentWithdrawal();
          return;
        }
      }

      if (mountedRef.current) {
        setEntries((prev) => [
          ...prev,
          {
            id: `${speaker}-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
            speaker,
            text,
          },
        ]);
        if (speaker === "momo") {
          setLatestCaption(text);
        }
      }
    },
    [applyConsentWithdrawal],
  );

  const playDecodedPcm24kBytes = useCallback(
    (ctx: AudioContext, bytes: Uint8Array) => {
      const sampleCount = Math.floor(bytes.byteLength / 2);
      if (sampleCount <= 0) return;

      const view = new DataView(
        bytes.buffer,
        bytes.byteOffset,
        sampleCount * 2,
      );
      const buffer = ctx.createBuffer(1, sampleCount, 24_000);
      const channel = buffer.getChannelData(0);
      let peak = 0;
      for (let i = 0; i < sampleCount; i++) {
        const val = view.getInt16(i * 2, true) / 32768;
        channel[i] = val;
        const abs = Math.abs(val);
        if (abs > peak) peak = abs;
      }

      const source = ctx.createBufferSource();
      source.buffer = buffer;
      if (playAnalyserRef.current) {
        source.connect(playAnalyserRef.current);
      } else {
        source.connect(ctx.destination);
      }
      const isFreshTurn = activeSourcesRef.current.size === 0;
      const lookahead = isFreshTurn ? VOICE_PLAYBACK_LOOKAHEAD_SEC : 0;
      const startAt = Math.max(
        ctx.currentTime + lookahead,
        nextPlayTimeRef.current,
      );
      // Feed exact PCM samples + scheduled speaker timestamp into the 0 ms lip-sync driver
      lipSyncDriverRef.current?.pushAudioBuffer(channel, 24_000, startAt);
      source.start(startAt);
      nextPlayTimeRef.current = startAt + buffer.duration;
      activeSourcesRef.current.add(source);
      turnCompleteReceivedRef.current = false;
      speakingRef.current = true;

      if (speakingTimerRef.current !== null) {
        window.clearTimeout(speakingTimerRef.current);
        speakingTimerRef.current = null;
      }
      if (latencyTrackerRef.current) {
        syncTelemetry(
          latencyTrackerRef.current.markFirstAudioFrame(performance.now()),
        );
      }
      if (mountedRef.current) {
        setSpeaking(true);
        if (peak > 0.02) {
          setAudioLevel((prev) => Math.max(prev, Math.min(1, peak * 1.1)));
        }
      }
      source.onended = () => {
        activeSourcesRef.current.delete(source);
        if (activeSourcesRef.current.size === 0 && mountedRef.current) {
          if (speakingTimerRef.current !== null) {
            window.clearTimeout(speakingTimerRef.current);
            speakingTimerRef.current = null;
          }
          const finishSpeaking = () => {
            if (activeSourcesRef.current.size === 0 && mountedRef.current) {
              speakingRef.current = false;
              setSpeaking(false);
              setAudioLevel(0);
              if (latencyTrackerRef.current) {
                syncTelemetry(
                  latencyTrackerRef.current.markAssistantSpeakingStopped(),
                );
              }
            }
          };
          if (turnCompleteReceivedRef.current) {
            finishSpeaking();
          } else {
            speakingTimerRef.current = window.setTimeout(
              finishSpeaking,
              VOICE_SPEAKING_TAIL_MS,
            );
          }
        }
      };
    },
    [syncTelemetry],
  );

  const ensurePlaybackContext = useCallback((): AudioContext | null => {
    const AudioCtx =
      typeof window !== "undefined"
        ? (window.AudioContext ??
          (window as unknown as { webkitAudioContext?: typeof AudioContext })
            .webkitAudioContext)
        : undefined;
    if (!AudioCtx) return null;

    if (!playCtxRef.current) {
      const ctx = new AudioCtx({
        sampleRate: 24_000,
        latencyHint: "interactive",
      });
      const analyser = ctx.createAnalyser();
      analyser.fftSize = 256;
      analyser.connect(ctx.destination);
      playCtxRef.current = ctx;
      playAnalyserRef.current = analyser;
      nextPlayTimeRef.current = ctx.currentTime;

      const data = new Uint8Array(analyser.frequencyBinCount);
      const tick = (now: number) => {
        if (!mountedRef.current || !playAnalyserRef.current) return;
        // Keep React meter updates around ~16 Hz (only while active) so Maya's
        // 60 FPS lip-sync canvas never competes with React reconciliation lag.
        if (
          activeSourcesRef.current.size > 0 &&
          now - lastMeterReactUpdateRef.current >= 60
        ) {
          lastMeterReactUpdateRef.current = now;
          playAnalyserRef.current.getByteTimeDomainData(data);
          let sum = 0;
          for (const sample of data) {
            const v = (sample - 128) / 128;
            sum += v * v;
          }
          const rms = Math.sqrt(sum / data.length);
          setAudioLevel(Math.min(1, rms * 4.5));
        }
        meterRafRef.current = requestAnimationFrame(tick);
      };
      meterRafRef.current = requestAnimationFrame(tick);
    }
    return playCtxRef.current;
  }, []);

  const drainBufferedAudio = useCallback(
    (ctx: AudioContext) => {
      if (ctx.state !== "running") return;
      const queued = pendingAudioChunksRef.current;
      if (queued.length > 0) {
        pendingAudioChunksRef.current = [];
        pendingAudioBytesRef.current = 0;
        nextPlayTimeRef.current = Math.max(
          ctx.currentTime + VOICE_PLAYBACK_LOOKAHEAD_SEC,
          nextPlayTimeRef.current,
        );
        for (const chunk of queued) {
          playDecodedPcm24kBytes(ctx, chunk);
        }
      }
      if (pendingTurnCompleteRef.current) {
        pendingTurnCompleteRef.current = false;
        turnCompleteReceivedRef.current = true;
        lipSyncDriverRef.current?.markTurnComplete(nextPlayTimeRef.current);
      }
      if (mountedRef.current) {
        setAudioBlocked(false);
      }
    },
    [playDecodedPcm24kBytes],
  );

  const unlockAudio = useCallback(() => {
    const ctx = ensurePlaybackContext();
    if (ctx?.state === "suspended") {
      void ctx
        .resume()
        .then(() => {
          if (mountedRef.current && playCtxRef.current === ctx) {
            drainBufferedAudio(ctx);
            setAudioBlocked(false);
          }
        })
        .catch(() => undefined);
    } else if (ctx?.state === "running") {
      drainBufferedAudio(ctx);
      if (mountedRef.current) {
        setAudioBlocked(false);
      }
    }
    if (micCtxRef.current?.state === "suspended") {
      void micCtxRef.current.resume().catch(() => undefined);
    }
  }, [drainBufferedAudio, ensurePlaybackContext]);

  const schedulePcm24kBytes = useCallback(
    (bytes: Uint8Array) => {
      if (bytes.byteLength < 2) return;
      if (awaitingBargeInClearRef.current) {
        if (performance.now() < bargeInSuppressUntilRef.current) {
          // Drop stale in-flight audio from the interrupted assistant turn.
          return;
        }
        awaitingBargeInClearRef.current = false;
      }

      const ctx = ensurePlaybackContext();
      if (!ctx) return;

      if (ctx.state === "suspended") {
        // Buffer opening greeting chunks cleanly (bounded by byte budget) so nothing is lost while browser unlocks audio.
        if (
          pendingAudioBytesRef.current + bytes.byteLength <=
          MAX_BUFFERED_AUDIO_BYTES
        ) {
          pendingAudioChunksRef.current.push(bytes);
          pendingAudioBytesRef.current += bytes.byteLength;
        }
        void ctx
          .resume()
          .then(() => {
            if (
              mountedRef.current &&
              playCtxRef.current === ctx &&
              ctx.state === "running"
            ) {
              drainBufferedAudio(ctx);
            } else if (mountedRef.current && ctx.state === "suspended") {
              setAudioBlocked(true);
            }
          })
          .catch(() => {
            if (mountedRef.current) setAudioBlocked(true);
          });
        if (ctx.state === "suspended" && mountedRef.current) {
          setAudioBlocked(true);
        }
        return;
      }

      if (pendingAudioChunksRef.current.length > 0) {
        drainBufferedAudio(ctx);
      }
      playDecodedPcm24kBytes(ctx, bytes);
    },
    [drainBufferedAudio, ensurePlaybackContext, playDecodedPcm24kBytes],
  );

  const schedulePcm24kAudio = useCallback(
    (b64: string) => {
      schedulePcm24kBytes(decodeBase64(b64));
    },
    [schedulePcm24kBytes],
  );

  const triggerLocalBargeIn = useCallback(
    (sock: WebSocket) => {
      const t0 = performance.now();
      stopPlaybackNodes();
      awaitingBargeInClearRef.current = true;
      bargeInSuppressUntilRef.current = t0 + VOICE_BARGE_IN_SUPPRESS_MS;
      lipSyncDriverRef.current?.beginNextTurn();
      if (pendingOutputRef.current.trim()) {
        flushPendingTranscript("momo");
      }
      const elapsed = performance.now() - t0;
      if (latencyTrackerRef.current) {
        syncTelemetry(latencyTrackerRef.current.markBargeInStopped(elapsed));
      }
      if (sock.readyState === WebSocket.OPEN) {
        try {
          sock.send(JSON.stringify({ type: "barge_in" }));
        } catch {
          // Ignore transient socket send error during barge-in.
        }
      }
    },
    [flushPendingTranscript, stopPlaybackNodes, syncTelemetry],
  );

  useEffect(() => {
    if (!audioBlocked || typeof document === "undefined") return;
    const onUserGesture = () => unlockAudio();
    document.addEventListener("pointerdown", onUserGesture, { capture: true });
    document.addEventListener("keydown", onUserGesture, { capture: true });
    document.addEventListener("touchstart", onUserGesture, { capture: true });
    return () => {
      document.removeEventListener("pointerdown", onUserGesture, {
        capture: true,
      });
      document.removeEventListener("keydown", onUserGesture, { capture: true });
      document.removeEventListener("touchstart", onUserGesture, {
        capture: true,
      });
    };
  }, [audioBlocked, unlockAudio]);

  const refreshGoogleIntegrations = useCallback(async (syncSocket = false) => {
    if (typeof window === "undefined") return;
    setRefreshingGoogle(true);
    try {
      const resp = await fetch(
        `${getBackendBaseURL()}/api/integrations/status`,
        { cache: "no-store" },
      );
      if (!resp.ok) return;
      const body = (await resp.json()) as {
        toolkits?: {
          toolkit: string;
          connected: boolean;
          connectable: boolean;
          reason?: string | null;
        }[];
      };
      const raw = Array.isArray(body.toolkits) ? body.toolkits : [];
      const bySlug = new Map(raw.map((row) => [row.toolkit, row]));
      const merged: WorkspaceVoiceGoogleToolkit[] = DEFAULT_GOOGLE_TOOLKITS.map(
        (meta) => {
          const live = bySlug.get(meta.toolkit);
          return {
            ...meta,
            connected: Boolean(live?.connected),
            connectable: Boolean(live?.connectable),
            reason: live?.reason ?? null,
          };
        },
      );
      if (mountedRef.current) {
        setLiveGoogleToolkits(merged);
      }
      if (syncSocket && wsRef.current?.readyState === WebSocket.OPEN) {
        wsRef.current.send(JSON.stringify({ type: "refresh_state" }));
      }
    } catch {
      // Fall back gracefully when integrations status endpoint is unavailable.
    } finally {
      if (mountedRef.current) {
        setRefreshingGoogle(false);
      }
    }
  }, []);

  useEffect(() => {
    if (!open) return;
    void refreshGoogleIntegrations(false);
    const onFocus = () => {
      void refreshGoogleIntegrations(true);
    };
    window.addEventListener("focus", onFocus);
    return () => {
      window.removeEventListener("focus", onFocus);
    };
  }, [open, refreshGoogleIntegrations]);

  const handleConnectGoogleToolkit = useCallback(async (toolkit: string) => {
    if (!GOOGLE_TOOLKIT_META.has(toolkit)) return;
    setConnectingToolkit(toolkit);
    setGoogleConnectError(null);
    try {
      const resp = await fetch(
        `${getBackendBaseURL()}/api/integrations/connect`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ toolkit }),
        },
      );
      if (!resp.ok) {
        const meta = GOOGLE_TOOLKIT_META.get(toolkit);
        setGoogleConnectError(
          `Could not start ${meta?.label ?? toolkit} sign-in right now (status ${resp.status}).`,
        );
        return;
      }
      const data = (await resp.json()) as { handle?: string };
      if (!data.handle) {
        setGoogleConnectError("Connection handle was not returned.");
        return;
      }
      const openUrl = `${getBackendBaseURL()}/api/integrations/connect/${encodeURIComponent(data.handle)}/open`;
      const opened = window.open(openUrl, "_blank", "noopener,noreferrer");
      if (!opened) {
        const meta = GOOGLE_TOOLKIT_META.get(toolkit);
        setPendingOpenUrl({
          label: meta?.label ?? toolkit,
          url: openUrl,
        });
      } else {
        setPendingOpenUrl(null);
      }
    } catch {
      setGoogleConnectError(
        "Could not reach MomoBot Google sign-in right now.",
      );
    } finally {
      if (mountedRef.current) {
        setConnectingToolkit(null);
      }
    }
  }, []);

  const startMicCapture = useCallback(
    async (sock: WebSocket) => {
      if (
        typeof navigator === "undefined" ||
        !navigator.mediaDevices?.getUserMedia
      ) {
        setMicWarning(
          "Microphone unavailable in this browser. You can still type below to talk to Maya.",
        );
        return;
      }
      try {
        const stream = await navigator.mediaDevices.getUserMedia({
          audio: {
            channelCount: 1,
            sampleRate: { ideal: 16_000 },
            echoCancellation: true,
            noiseSuppression: true,
            autoGainControl: true,
          },
          video: false,
        });
        if (!mountedRef.current || wsRef.current !== sock) {
          stream.getTracks().forEach((t) => t.stop());
          return;
        }
        micStreamRef.current = stream;
        const AudioCtx =
          window.AudioContext ??
          (window as unknown as { webkitAudioContext?: typeof AudioContext })
            .webkitAudioContext;
        if (!AudioCtx) return;
        const ctx = new AudioCtx({ latencyHint: "interactive" });
        micCtxRef.current = ctx;
        if (ctx.state === "suspended") {
          void ctx.resume().catch(() => undefined);
        }
        const source = ctx.createMediaStreamSource(stream);

        const handleCapturedFrame = (
          pcmBuffer: ArrayBuffer,
          rms: number,
          zcr: number,
        ) => {
          if (
            mutedRef.current ||
            !sessionReadyRef.current ||
            sock.readyState !== WebSocket.OPEN
          ) {
            return;
          }
          const nowMs = performance.now();
          const vad = bargeInDetectorRef.current?.processFrame(
            rms,
            zcr,
            speakingRef.current,
            nowMs,
          );
          if (vad?.bargeIn) {
            triggerLocalBargeIn(sock);
          } else if (vad?.speechEnded && !speakingRef.current) {
            if (latencyTrackerRef.current) {
              syncTelemetry(
                latencyTrackerRef.current.markUserTurnSubmitted(nowMs),
              );
            }
          }
          // Stream raw binary 16 kHz PCM16 LE frames directly (zero base64/JSON overhead).
          sock.send(pcmBuffer);
        };

        let attachedWorklet = false;
        if (
          ctx.audioWorklet &&
          typeof AudioWorkletNode !== "undefined" &&
          typeof Blob !== "undefined" &&
          typeof URL !== "undefined" &&
          typeof URL.createObjectURL === "function"
        ) {
          const blob = new Blob([AUDIO_CAPTURE_WORKLET_SOURCE], {
            type: "application/javascript",
          });
          const workletUrl = URL.createObjectURL(blob);
          workletUrlRef.current = workletUrl;
          try {
            await ctx.audioWorklet.addModule(workletUrl);
            URL.revokeObjectURL(workletUrl);
            if (workletUrlRef.current === workletUrl) {
              workletUrlRef.current = null;
            }
            if (!mountedRef.current || wsRef.current !== sock) {
              return;
            }
            const workletNode = new AudioWorkletNode(
              ctx,
              AUDIO_CAPTURE_WORKLET_NAME,
              {
                numberOfInputs: 1,
                numberOfOutputs: 0,
                channelCount: 1,
              },
            );
            workletNode.port.onmessage = (
              ev: MessageEvent<{
                pcm?: ArrayBuffer;
                rms?: number;
                zcr?: number;
              }>,
            ) => {
              const payload = ev.data;
              if (payload?.pcm instanceof ArrayBuffer) {
                handleCapturedFrame(
                  payload.pcm,
                  payload.rms ?? 0,
                  payload.zcr ?? 0,
                );
              }
            };
            source.connect(workletNode);
            micNodeRef.current = workletNode;
            attachedWorklet = true;
          } catch {
            URL.revokeObjectURL(workletUrl);
            if (workletUrlRef.current === workletUrl) {
              workletUrlRef.current = null;
            }
          }
        }

        if (!attachedWorklet) {
          const bufferSize = pickLowLatencyScriptBufferSize(ctx.sampleRate);
          const processor = ctx.createScriptProcessor(bufferSize, 1, 1);
          micNodeRef.current = processor;
          processor.onaudioprocess = (event) => {
            if (
              mutedRef.current ||
              !sessionReadyRef.current ||
              sock.readyState !== WebSocket.OPEN
            ) {
              return;
            }
            const frame = downsampleTo16kPcm16WithRms(
              event.inputBuffer.getChannelData(0),
              ctx.sampleRate,
            );
            const rawBuffer =
              frame.pcm.byteOffset === 0 &&
              frame.pcm.byteLength === frame.pcm.buffer.byteLength
                ? (frame.pcm.buffer as ArrayBuffer)
                : frame.pcm.slice().buffer;
            handleCapturedFrame(rawBuffer, frame.rms, frame.zcr);
          };
          source.connect(processor);
          if (typeof ctx.createGain === "function") {
            const silentSink = ctx.createGain();
            silentSink.gain.value = 0;
            processor.connect(silentSink);
            silentSink.connect(ctx.destination);
            micSinkRef.current = silentSink;
          } else {
            processor.connect(ctx.destination);
          }
        }

        setMicWarning(null);
      } catch {
        if (mountedRef.current) {
          setMicWarning(
            "Microphone access was skipped. Type below to talk to Maya with live voice replies.",
          );
        }
      }
    },
    [syncTelemetry, triggerLocalBargeIn],
  );

  const startSession = useCallback(
    (
      initialPrompt?: string,
      options?: { autoGreet?: boolean; preserveReconnectAttempt?: boolean },
    ) => {
      stopAudioAndSocket();
      if (!options?.preserveReconnectAttempt) {
        reconnectAttemptRef.current = 0;
      }
      userStoppedRef.current = false;
      consentDeclinedRef.current = false;
      createdLiveBufferDraftRef.current = false;
      setMuted(false);
      mutedRef.current = false;
      // Pre-create & attempt to resume playback AudioContext while any user activation is fresh.
      const playCtx = ensurePlaybackContext();
      if (playCtx?.state === "suspended") {
        void playCtx.resume().catch(() => undefined);
      }
      const trimmedInit = initialPrompt?.trim();
      queuedPromptRef.current =
        trimmedInit && trimmedInit.length > 0 ? trimmedInit : null;
      priorPersonLinesRef.current = 0;
      pendingInputRef.current = "";
      pendingOutputRef.current = "";
      setErrorMessage(null);
      setMicWarning(null);
      setPhase("connecting");

      // When user explicitly sends a prompt or auto-reconnects, skip generic auto-greet.
      const shouldAutoGreet = options?.autoGreet ?? !queuedPromptRef.current;
      const sock = new WebSocket(workspaceVoiceWsURL(shouldAutoGreet, true));
      sock.binaryType = "arraybuffer";
      wsRef.current = sock;

      // Pre-warm microphone capture in parallel with WebSocket + Gemini setup handshake.
      void startMicCapture(sock);

      sock.onmessage = (event) => {
        if (!mountedRef.current || consentDeclinedRef.current) return;
        if (event.data instanceof ArrayBuffer) {
          schedulePcm24kBytes(new Uint8Array(event.data));
          return;
        }
        if (ArrayBuffer.isView(event.data)) {
          schedulePcm24kBytes(
            new Uint8Array(
              event.data.buffer,
              event.data.byteOffset,
              event.data.byteLength,
            ),
          );
          return;
        }
        if (typeof Blob !== "undefined" && event.data instanceof Blob) {
          void event.data.arrayBuffer().then((buf) => {
            if (
              mountedRef.current &&
              !consentDeclinedRef.current &&
              wsRef.current === sock
            ) {
              schedulePcm24kBytes(new Uint8Array(buf));
            }
          });
          return;
        }
        let msg: Record<string, unknown>;
        try {
          msg = JSON.parse(String(event.data)) as Record<string, unknown>;
        } catch {
          return;
        }
        const kind = msg.type;
        if (
          kind === "state_update" &&
          msg.state &&
          typeof msg.state === "object"
        ) {
          setState(msg.state as WorkspaceVoiceState);
        } else if (kind === "ready") {
          sessionReadyRef.current = true;
          reconnectAttemptRef.current = 0;
          setPhase("live");
          if (latencyTrackerRef.current) {
            syncTelemetry(latencyTrackerRef.current.markLiveListening());
          }
          if (typeof msg.consent === "string") {
            setLatestCaption(msg.consent);
          }
          const pendingPrompt = queuedPromptRef.current;
          if (pendingPrompt && sock.readyState === WebSocket.OPEN) {
            queuedPromptRef.current = null;
            setEntries((prev) => [
              ...prev,
              {
                id: `person-${Date.now()}`,
                speaker: "person",
                text: pendingPrompt,
              },
            ]);
            lipSyncDriverRef.current?.beginNextTurn();
            if (latencyTrackerRef.current) {
              syncTelemetry(
                latencyTrackerRef.current.markUserTurnSubmitted(
                  performance.now(),
                ),
              );
            }
            sock.send(JSON.stringify({ type: "text", text: pendingPrompt }));
          }
        } else if (
          kind === "input_transcript" &&
          typeof msg.text === "string"
        ) {
          lipSyncDriverRef.current?.beginNextTurn();
          pendingInputRef.current += msg.text;
          const preview = pendingInputRef.current.trim();
          setLiveUserPreview(preview);
          if (
            preview &&
            isVerbalConsentDecline(
              { id: "live-in", speaker: "person", text: preview, final: true },
              priorPersonLinesRef.current,
            )
          ) {
            flushPendingTranscript("person");
          }
        } else if (
          kind === "output_transcript" &&
          typeof msg.text === "string"
        ) {
          if (pendingInputRef.current.trim()) {
            flushPendingTranscript("person");
            setLiveUserPreview("");
          }
          // Do not clear awaitingBargeInClearRef on output_transcript: stale
          // deltas from the interrupted turn may arrive before server `interrupted`.
          if (
            awaitingBargeInClearRef.current &&
            performance.now() < bargeInSuppressUntilRef.current
          ) {
            return;
          }
          lipSyncDriverRef.current?.pushTranscript(msg.text);
          pendingOutputRef.current += msg.text;
          setLatestCaption(pendingOutputRef.current.trim());
        } else if (kind === "audio" && typeof msg.data === "string") {
          schedulePcm24kAudio(msg.data);
        } else if (kind === "interrupted") {
          const t0 = performance.now();
          awaitingBargeInClearRef.current = false;
          bargeInSuppressUntilRef.current = 0;
          stopPlaybackNodes();
          lipSyncDriverRef.current?.beginNextTurn();
          if (pendingOutputRef.current.trim()) {
            flushPendingTranscript("momo");
          }
          if (latencyTrackerRef.current) {
            syncTelemetry(
              latencyTrackerRef.current.markBargeInStopped(
                performance.now() - t0,
              ),
            );
          }
        } else if (kind === "turn_complete") {
          awaitingBargeInClearRef.current = false;
          turnCompleteReceivedRef.current = true;
          setLiveUserPreview("");
          if (
            pendingAudioChunksRef.current.length > 0 ||
            playCtxRef.current?.state === "suspended"
          ) {
            pendingTurnCompleteRef.current = true;
          } else {
            lipSyncDriverRef.current?.markTurnComplete(nextPlayTimeRef.current);
            if (activeSourcesRef.current.size === 0) {
              speakingRef.current = false;
              setSpeaking(false);
              setAudioLevel(0);
              if (latencyTrackerRef.current) {
                syncTelemetry(
                  latencyTrackerRef.current.markAssistantSpeakingStopped(),
                );
              }
            }
          }
          flushPendingTranscript("person");
          flushPendingTranscript("momo");
        } else if (kind === "go_away") {
          if (!userStoppedRef.current && !consentDeclinedRef.current) {
            if (reconnectTimerRef.current !== null) {
              window.clearTimeout(reconnectTimerRef.current);
            }
            reconnectTimerRef.current = window.setTimeout(() => {
              reconnectTimerRef.current = null;
              if (
                mountedRef.current &&
                !userStoppedRef.current &&
                !consentDeclinedRef.current
              ) {
                startSessionRef.current?.(undefined, {
                  autoGreet: false,
                  preserveReconnectAttempt: false,
                });
              }
            }, 100);
          }
        } else if (kind === "tool_event" && typeof msg.name === "string") {
          const toolResult =
            msg.result && typeof msg.result === "object"
              ? (msg.result as Record<string, unknown>)
              : null;
          if (
            msg.name === "stage_buffer_gbp_draft" &&
            toolResult?.live_buffer === true
          ) {
            createdLiveBufferDraftRef.current = true;
          }
          setEntries((prev) => [
            ...prev,
            {
              id: `tool-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
              speaker: "tool",
              toolName: msg.name as string,
              text: `Ran ${msg.name as string}`,
            },
          ]);
        } else if (kind === "error" && typeof msg.message === "string") {
          setErrorMessage(msg.message);
          setPhase("error");
        }
      };

      sock.onerror = () => {
        if (!mountedRef.current || consentDeclinedRef.current) return;
        setErrorMessage("Could not connect to live workspace voice.");
        setPhase("error");
      };

      sock.onclose = (closeEvent) => {
        if (!mountedRef.current || consentDeclinedRef.current) return;
        if (wsRef.current === sock) {
          wsRef.current = null;
          sessionReadyRef.current = false;
          const retryDelay = shouldAutoReconnectVoiceClose(
            closeEvent?.code,
            reconnectAttemptRef.current,
            userStoppedRef.current,
            consentDeclinedRef.current,
          );
          if (retryDelay !== null && phaseRef.current === "live") {
            reconnectAttemptRef.current += 1;
            setPhase("connecting");
            reconnectTimerRef.current = window.setTimeout(() => {
              reconnectTimerRef.current = null;
              if (
                mountedRef.current &&
                !userStoppedRef.current &&
                !consentDeclinedRef.current
              ) {
                startSessionRef.current?.(undefined, {
                  autoGreet: false,
                  preserveReconnectAttempt: true,
                });
              }
            }, retryDelay);
            return;
          }
          setPhase((prev) =>
            prev === "error" || prev === "declined" ? prev : "idle",
          );
        }
      };
    },
    [
      ensurePlaybackContext,
      flushPendingTranscript,
      schedulePcm24kAudio,
      schedulePcm24kBytes,
      startMicCapture,
      stopAudioAndSocket,
      stopPlaybackNodes,
      syncTelemetry,
    ],
  );

  useEffect(() => {
    startSessionRef.current = startSession;
  }, [startSession]);

  const toggleMute = useCallback(() => {
    setMuted((prev) => {
      const next = !prev;
      mutedRef.current = next;
      if (next) {
        bargeInDetectorRef.current?.reset();
        const sock = wsRef.current;
        if (sock?.readyState === WebSocket.OPEN) {
          try {
            sock.send(JSON.stringify({ type: "audio_end" }));
          } catch {
            // Ignore close race on mute.
          }
        }
      }
      return next;
    });
  }, []);

  // Automatically start live voice UNMUTED once per open of an allowlisted workspace!
  useEffect(() => {
    if (!open) {
      userStoppedRef.current = false;
      autoStartedForOpenRef.current = false;
      return;
    }
    if (
      autoStart &&
      !autoStartedForOpenRef.current &&
      phase === "idle" &&
      !userStoppedRef.current &&
      !consentDeclinedRef.current &&
      !wsRef.current
    ) {
      autoStartedForOpenRef.current = true;
      startSession();
    }
  }, [autoStart, open, phase, startSession]);

  const endSession = useCallback(() => {
    userStoppedRef.current = true;
    flushPendingTranscript("person");
    flushPendingTranscript("momo");
    stopAudioAndSocket();
    setVisionResetKey((k) => k + 1);
    setPhase("idle");
  }, [flushPendingTranscript, stopAudioAndSocket]);

  const handleVideoFrame = useCallback((base64Jpeg: string) => {
    const sock = wsRef.current;
    if (sock?.readyState !== WebSocket.OPEN || !base64Jpeg) return;
    sock.send(JSON.stringify({ type: "video", data: base64Jpeg }));
  }, []);

  const sendLivePrompt = useCallback(
    (rawText: string) => {
      const text = rawText.trim();
      if (!text) return;
      const sock = wsRef.current;
      if (sock?.readyState !== WebSocket.OPEN) {
        startSession(text);
        return;
      }

      const declined = isVerbalConsentDecline(
        { id: "typed-person", speaker: "person", text, final: true },
        priorPersonLinesRef.current,
      );
      priorPersonLinesRef.current += 1;

      if (declined) {
        applyConsentWithdrawal();
        return;
      }

      // Immediately stop any active assistant audio when user submits a text turn.
      if (speakingRef.current || activeSourcesRef.current.size > 0) {
        stopPlaybackNodes();
      }
      awaitingBargeInClearRef.current = false;

      setEntries((prev) => [
        ...prev,
        {
          id: `person-${Date.now()}`,
          speaker: "person",
          text,
        },
      ]);
      lipSyncDriverRef.current?.beginNextTurn();
      if (latencyTrackerRef.current) {
        syncTelemetry(
          latencyTrackerRef.current.markUserTurnSubmitted(performance.now()),
        );
      }
      sock.send(JSON.stringify({ type: "text", text }));
    },
    [applyConsentWithdrawal, startSession, stopPlaybackNodes, syncTelemetry],
  );

  const handleSendText = useCallback(
    (event: React.FormEvent) => {
      event.preventDefault();
      const text = textInput.trim();
      if (!text) return;
      const sock = wsRef.current;
      if (sock?.readyState !== WebSocket.OPEN) return;
      setTextInput("");
      sendLivePrompt(text);
    },
    [sendLivePrompt, textInput],
  );

  const canSendBrief = useMemo(
    () =>
      Boolean(onSendToChat) &&
      !chatBusy &&
      phase !== "declined" &&
      (entries.length > 0 ||
        state.answers.length > 0 ||
        state.weekly_preview !== null ||
        state.handoffs.length > 0),
    [
      chatBusy,
      entries.length,
      onSendToChat,
      phase,
      state.answers.length,
      state.handoffs.length,
      state.weekly_preview,
    ],
  );

  const handleSendBriefToChat = useCallback(() => {
    if (!onSendToChat || !canSendBrief) return;
    const summary = buildWorkspaceVoiceChatBrief(
      workspaceName || state.workspace_name,
      state,
      entries,
    );
    onSendToChat(summary);
    onModeChange?.("mini");
  }, [canSendBrief, entries, onModeChange, onSendToChat, state, workspaceName]);

  const resolvedName = state.workspace_name || workspaceName;

  const handleRunSetupStepInChat = useCallback(
    (step: { title: string; chat_prompt: string }) => {
      if (!onSendToChat || chatBusy || phase === "declined") return;
      onSendToChat(
        `Setup step from Maya (${resolvedName}): ${step.title}\n\n${step.chat_prompt}`,
      );
      onModeChange?.("mini");
    },
    [chatBusy, onModeChange, onSendToChat, phase, resolvedName],
  );

  const visibleSteps = useMemo(
    () =>
      state.integration_steps && state.integration_steps.length > 0
        ? state.integration_steps
        : buildDefaultClientSteps(accountIntro),
    [accountIntro, state.integration_steps],
  );

  if (!open) {
    return null;
  }

  const projectCount =
    state.projects.length > 0
      ? state.projects.length
      : (accountIntro?.project_count ?? 0);
  const liveDocCount = state.projects.reduce(
    (acc, p) => acc + p.document_count,
    0,
  );
  const docCount =
    liveDocCount > 0 ? liveDocCount : (accountIntro?.document_count ?? 0);
  const pendingApprovals = state.approvals.filter(
    (item) => item.status === "pending",
  );
  const pendingCount =
    pendingApprovals.length > 0
      ? pendingApprovals.length
      : (accountIntro?.pending_approvals_count ?? 0);
  const bufferReady =
    state.buffer_connected || Boolean(accountIntro?.buffer_connected);

  const readyStepCount = visibleSteps.filter(
    (s) => s.status === "connected" || s.status === "ready",
  ).length;
  const pendingSetupActions = state.pending_setup_actions ?? [];
  const googleToolkits =
    liveGoogleToolkits ??
    (state.google_oauth_toolkits && state.google_oauth_toolkits.length > 0
      ? state.google_oauth_toolkits
      : [...DEFAULT_GOOGLE_TOOLKITS]);
  const googleConnectedCount =
    googleToolkits.filter((t) => t.connected).length + (bufferReady ? 1 : 0);
  const googleTotalCount = googleToolkits.length + 1;
  const pendingGoogleConnects = state.pending_google_connects ?? [];

  // Always-on living, breathing mini-person floating presence while chatting!
  if (mode === "mini") {
    return (
      <aside
        aria-label="Maya always-on mini account manager"
        data-testid="workspace-voice-mini"
        className="fixed right-4 bottom-24 z-40 w-44 overflow-hidden rounded-2xl border border-[#2B373E] bg-[#0E1417] text-[#F4F1EC] shadow-2xl"
      >
        <div className="relative h-36 w-full">
          <MayaLivingAvatar
            speaking={speaking}
            audioLevel={audioLevel}
            turnState={phase === "live" ? turnState : "idle"}
            lipSyncDriver={lipSyncDriverRef.current}
            getAudioTime={getAudioTime}
            variant="mini"
            className="rounded-none"
          />
          <div className="absolute top-2 left-2 flex items-center gap-1.5 rounded-full bg-[#0E1417]/85 px-2 py-0.5 text-[10px] font-semibold backdrop-blur-sm">
            <span
              className={cn(
                "size-2 rounded-full",
                phase === "live"
                  ? turnState === "thinking"
                    ? "animate-pulse bg-[#3897CC]"
                    : turnState === "speaking"
                      ? "bg-[#E27113]"
                      : "bg-emerald-400"
                  : "bg-emerald-400",
              )}
              aria-hidden="true"
            />
            <span>
              {phase === "live"
                ? muted
                  ? "Maya Muted"
                  : turnState === "speaking"
                    ? "Speaking"
                    : turnState === "thinking"
                      ? "Thinking"
                      : "Listening"
                : "Maya Online"}
            </span>
          </div>
          <button
            type="button"
            aria-label="Expand Maya to center stage"
            data-testid="workspace-voice-expand"
            onClick={() => onModeChange?.("center")}
            className="absolute top-2 right-2 rounded-full bg-[#0E1417]/85 p-1 text-[#F4F1EC] hover:bg-[#1A2226]"
          >
            <Maximize2Icon className="size-3.5" />
          </button>
        </div>
        <div className="flex items-center justify-between gap-1 border-t border-[#1F2A30] px-2.5 py-2">
          {phase === "live" ? (
            <>
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={toggleMute}
                data-testid="workspace-voice-mute"
                className="h-6 flex-1 border-[#2B373E] bg-[#1A2226] px-2 text-[11px] text-[#F4F1EC]"
              >
                {muted ? "Unmute" : "Mute"}
              </Button>
              <Button
                type="button"
                size="sm"
                variant="destructive"
                onClick={endSession}
                data-testid="workspace-voice-end"
                className="h-6 px-2 text-[11px]"
              >
                End
              </Button>
            </>
          ) : (
            <Button
              type="button"
              size="sm"
              onClick={() => {
                onModeChange?.("center");
                startSession(
                  `Hi Maya, please introduce the ${resolvedName} account and our live status inside MomoBot.`,
                );
              }}
              data-testid="workspace-voice-mini-talk"
              className="h-6 w-full gap-1 bg-[#E27113] px-2 text-[11px] text-white hover:bg-[#c8610e]"
            >
              <MicIcon className="size-3" />
              Talk to Maya
            </Button>
          )}
        </div>
      </aside>
    );
  }

  return (
    <section
      aria-label="MomoBot Max Live Voice Agent"
      data-testid="workspace-voice-drawer"
      className="border-border bg-card/95 mx-auto mt-14 mb-2 w-full max-w-4xl shrink-0 rounded-2xl border px-3.5 py-3.5 shadow-md sm:px-5"
    >
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <SparklesIcon className="size-4 text-[#E27113]" />
          <span className="text-sm font-semibold">
            Maya · Live AI Account Manager
          </span>
          <span className="text-muted-foreground text-xs">
            · {resolvedName}
          </span>
          <span
            className={cn(
              "rounded-full px-2 py-0.5 text-[11px] font-medium",
              phase === "live"
                ? "bg-[#E27113]/15 text-[#E27113]"
                : phase === "connecting"
                  ? "bg-[#3897CC]/15 text-[#3897CC]"
                  : phase === "error" || phase === "declined"
                    ? "bg-destructive/15 text-destructive"
                    : "bg-emerald-500/15 text-emerald-600 dark:text-emerald-400",
            )}
            data-testid="workspace-voice-phase"
          >
            {phase === "live"
              ? "Live"
              : phase === "connecting"
                ? "Connecting"
                : phase === "declined"
                  ? "Consent withdrawn"
                  : phase === "error"
                    ? "Disconnected"
                    : "Always On"}
          </span>
          {phase === "live" && (
            <span
              data-testid="workspace-voice-turn-state"
              data-turn-state={muted ? "muted" : turnState}
              className={cn(
                "inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-medium",
                muted
                  ? "bg-muted text-muted-foreground"
                  : turnState === "speaking"
                    ? "bg-[#E27113]/15 text-[#E27113]"
                    : turnState === "thinking"
                      ? "bg-[#3897CC]/15 text-[#155E86] dark:text-[#3897CC]"
                      : "bg-emerald-500/15 text-emerald-700 dark:text-emerald-400",
              )}
            >
              <span
                className={cn(
                  "size-1.5 rounded-full",
                  muted
                    ? "bg-muted-foreground"
                    : turnState === "speaking"
                      ? "bg-[#E27113]"
                      : turnState === "thinking"
                        ? "animate-pulse bg-[#3897CC]"
                        : "bg-emerald-500",
                )}
                aria-hidden="true"
              />
              {muted
                ? "Muted"
                : turnState === "speaking"
                  ? "Speaking"
                  : turnState === "thinking"
                    ? "Thinking"
                    : "Listening"}
            </span>
          )}
          {phase === "live" && lastTurnLatencyMs !== null && (
            <span
              data-testid="workspace-voice-latency"
              data-barge-in-ms={
                lastBargeInStopMs !== null
                  ? String(lastBargeInStopMs)
                  : undefined
              }
              title="Time to first audio"
              className="text-muted-foreground bg-muted/60 rounded-full px-2 py-0.5 font-mono text-[10px]"
            >
              {lastTurnLatencyMs} ms
            </span>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          {phase === "live" ? (
            <>
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={toggleMute}
                data-testid="workspace-voice-mute"
                className="h-7 gap-1 px-2.5 text-xs"
              >
                {muted ? (
                  <MicOffIcon className="size-3.5" />
                ) : (
                  <MicIcon className="size-3.5" />
                )}
                {muted ? "Unmute" : "Mute"}
              </Button>
              <Button
                type="button"
                size="sm"
                variant="destructive"
                onClick={endSession}
                data-testid="workspace-voice-end"
                className="h-7 gap-1 px-2.5 text-xs"
              >
                <PhoneOffIcon className="size-3.5" />
                End call
              </Button>
            </>
          ) : (
            <Button
              type="button"
              size="sm"
              disabled={phase === "connecting"}
              onClick={() => startSession()}
              data-testid="workspace-voice-start"
              className="h-7 gap-1 bg-[#E27113] px-3 text-xs text-white hover:bg-[#c8610e]"
            >
              <MicIcon className="size-3.5" />
              {phase === "connecting" ? "Connecting..." : "Start live voice"}
            </Button>
          )}
          {onSendToChat && (
            <Button
              type="button"
              size="sm"
              variant="secondary"
              disabled={!canSendBrief}
              onClick={handleSendBriefToChat}
              data-testid="workspace-voice-send-to-chat"
              className="h-7 gap-1 px-2.5 text-xs"
            >
              <SendIcon className="size-3.5" />
              Send brief to chat
            </Button>
          )}
          {onModeChange && (
            <Tooltip content="Dock Maya as mini living avatar">
              <Button
                type="button"
                size="icon-sm"
                variant="ghost"
                aria-label="Minimize Maya to mini avatar"
                data-testid="workspace-voice-minimize"
                onClick={() => onModeChange("mini")}
              >
                <Minimize2Icon className="size-4" />
              </Button>
            </Tooltip>
          )}
          <Button
            type="button"
            size="icon-sm"
            variant="ghost"
            aria-label="Close voice panel"
            onClick={() => {
              endSession();
              onClose();
            }}
          >
            <XIcon className="size-4" />
          </Button>
        </div>
      </div>

      {/* Live Account Intro strip right inside MomoBot Max center stage */}
      <div className="bg-muted/40 mb-3 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[#2B373E]/20 px-3 py-2 text-xs">
        <div className="flex flex-wrap items-center gap-3">
          <span>
            <strong>{projectCount}</strong> project
            {projectCount === 1 ? "" : "s"}
          </span>
          <span>
            <strong>{docCount}</strong> shelf doc{docCount === 1 ? "" : "s"}
          </span>
          <span>
            <strong>{pendingCount}</strong> pending approval
            {pendingCount === 1 ? "" : "s"}
          </span>
          <span
            className={cn(
              "rounded-full px-2 py-0.5 text-[11px] font-medium",
              bufferReady
                ? "bg-emerald-500/15 text-emerald-700 dark:text-emerald-400"
                : "bg-muted text-muted-foreground",
            )}
          >
            {bufferReady
              ? "Buffer GBP Connected (Drafts Held)"
              : "Buffer GBP Ready to Bind"}
          </span>
          {state.autonomy_policy && (
            <span
              data-testid="workspace-voice-autonomy-badge"
              className={cn(
                "rounded-full px-2 py-0.5 text-[11px] font-medium",
                state.autonomy_policy.kill_switch_active
                  ? "bg-destructive/15 text-destructive"
                  : state.autonomy_policy.execution_mode ===
                      "full_approval_autopilot"
                    ? "bg-emerald-500/15 text-emerald-700 dark:text-emerald-400"
                    : "bg-[#155E86]/15 text-[#155E86] dark:text-[#3897CC]",
              )}
            >
              {state.autonomy_policy.kill_switch_active
                ? "Kill Switch Active"
                : `${state.autonomy_policy.tier.toUpperCase()} · ${
                    state.autonomy_policy.execution_mode ===
                    "full_approval_autopilot"
                      ? "Full-Approval Autopilot"
                      : "Approve First"
                  }`}
            </span>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          {[
            [
              "Connect all profiles (1-prompt)",
              "Call connect_all_profiles right now across all in-scope Google, GBP, Meta, LinkedIn, TikTok, YouTube, Reddit, and Ads profiles, queue every missing 1-click sign-in card beside you, and tell me what is already connected vs ready to click.",
            ],
            [
              "Connect Google apps",
              "Call get_google_stack_status and walk me through which Google accounts I should connect first using the 1-click Connect buttons.",
            ],
            [
              "Audit site speed",
              "Run run_google_pagespeed_audit on our staged preview website (from our workspace shelf) and tell me the live Google PageSpeed and Safe Browsing results in plain English.",
            ],
            [
              "Check live DNS & email",
              "Run check_google_workspace_dns on our workspace domain read-only and tell me our live nameservers and Google Workspace email status without changing DNS.",
            ],
            [
              "Buffer GBP drafts",
              "Check our Google Business Profile drafts in Buffer and summarize what is waiting for approval.",
            ],
          ].map(([label, prompt]) => (
            <button
              key={label}
              type="button"
              onClick={() => sendLivePrompt(prompt!)}
              className="bg-background rounded-full border border-[#3897CC]/40 px-2.5 py-0.5 text-[11px] font-medium hover:bg-[#3897CC]/10"
            >
              {label}
            </button>
          ))}
        </div>
      </div>

      {errorMessage && (
        <div
          role="alert"
          className="bg-destructive/10 text-destructive mb-2.5 rounded-lg px-3 py-2 text-xs"
        >
          {errorMessage}
        </div>
      )}
      {micWarning && (
        <div className="bg-muted text-muted-foreground mb-2.5 rounded-lg px-3 py-1.5 text-xs">
          {micWarning}
        </div>
      )}

      <div className="grid gap-3 lg:grid-cols-[minmax(0,1.15fr)_minmax(0,1fr)]">
        <MomoVideoStage
          clientName={resolvedName}
          speaking={speaking}
          audioLevel={audioLevel}
          lipSyncDriver={lipSyncDriverRef.current}
          getAudioTime={getAudioTime}
          muted={muted}
          live={phase === "live"}
          visionResetKey={visionResetKey}
          audioBlocked={audioBlocked}
          onUnlockAudio={unlockAudio}
          onVideoFrame={handleVideoFrame}
          latestCaption={latestCaption}
          answerCount={state.answers.length}
        />

        <div className="border-border bg-background flex min-h-60 flex-col rounded-xl border">
          <div className="border-border flex flex-wrap items-center gap-1 border-b px-2 py-1.5 text-xs">
            {(
              [
                ["setup", `Setup (${readyStepCount}/${visibleSteps.length})`],
                [
                  "google",
                  `Google (${googleConnectedCount}/${googleTotalCount})`,
                ],
                ["transcript", `Transcript (${entries.length})`],
                ["kickoff", `Kickoff (${state.answers.length})`],
                ["buffer", `Buffer GBP (${state.buffer_drafts.length})`],
                ["workspace", `Workspace (${state.projects.length})`],
              ] as const
            ).map(([tabId, label]) => (
              <button
                key={tabId}
                type="button"
                data-testid={`workspace-voice-tab-${tabId}`}
                onClick={() => setActiveTab(tabId)}
                className={cn(
                  "rounded-md px-2 py-1 font-medium transition-colors",
                  activeTab === tabId
                    ? "bg-[#155E86] text-white"
                    : "text-muted-foreground hover:bg-muted",
                )}
              >
                {label}
              </button>
            ))}
          </div>

          <div className="max-h-60 flex-1 space-y-2 overflow-y-auto p-3 text-xs">
            {activeTab === "setup" && (
              <>
                {state.profile_connect_plan && (
                  <div
                    data-testid="workspace-voice-connect-all-plan"
                    className="rounded-lg border border-[#155E86]/40 bg-[#155E86]/10 p-2"
                  >
                    <div className="flex items-center justify-between gap-2 font-semibold text-[#155E86] dark:text-[#3897CC]">
                      <span>
                        One-Prompt Profile Plan (
                        {state.profile_connect_plan.connected_count}/
                        {state.profile_connect_plan.total_in_scope} connected)
                      </span>
                      <span className="text-[10px] uppercase">
                        {state.profile_connect_plan.tier}
                      </span>
                    </div>
                    <div className="mt-1.5 space-y-1">
                      {state.profile_connect_plan.action_queue
                        .slice(0, 6)
                        .map((item) => (
                          <div
                            key={item.id}
                            className="bg-background flex items-center justify-between gap-2 rounded border px-2 py-1 text-[11px]"
                          >
                            <span className="font-medium">{item.label}</span>
                            <a
                              href={item.connect_url}
                              target="_blank"
                              rel="noopener noreferrer"
                              className="inline-flex shrink-0 items-center gap-1 font-semibold text-[#155E86] hover:underline dark:text-[#3897CC]"
                            >
                              Connect <ExternalLinkIcon className="size-3" />
                            </a>
                          </div>
                        ))}
                    </div>
                  </div>
                )}
                {pendingGoogleConnects.length > 0 && (
                  <div
                    data-testid="workspace-voice-pending-google"
                    className="rounded-lg border border-[#3897CC]/50 bg-[#3897CC]/10 p-2"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <div>
                        <div className="font-semibold text-[#155E86] dark:text-[#3897CC]">
                          Maya suggests: Connect{" "}
                          {pendingGoogleConnects[0]!.label}
                        </div>
                        <div className="text-muted-foreground text-[11px]">
                          {pendingGoogleConnects[0]!.reason}
                        </div>
                      </div>
                      <Button
                        type="button"
                        size="sm"
                        disabled={
                          connectingToolkit ===
                          pendingGoogleConnects[0]!.toolkit
                        }
                        onClick={() =>
                          void handleConnectGoogleToolkit(
                            pendingGoogleConnects[0]!.toolkit,
                          )
                        }
                        data-testid="workspace-voice-connect-suggested-google"
                        className="h-6 shrink-0 gap-1 bg-[#155E86] px-2 text-[11px] text-white hover:bg-[#124e70]"
                      >
                        <ExternalLinkIcon className="size-3" />
                        Connect
                      </Button>
                    </div>
                  </div>
                )}
                {pendingSetupActions.length > 0 && (
                  <div
                    data-testid="workspace-voice-pending-setup"
                    className="rounded-lg border border-[#E27113]/50 bg-[#E27113]/10 p-2"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-semibold text-[#E27113]">
                        Maya queued: {pendingSetupActions[0]!.title}
                      </span>
                      {onSendToChat && (
                        <Button
                          type="button"
                          size="sm"
                          disabled={chatBusy}
                          onClick={() =>
                            handleRunSetupStepInChat(pendingSetupActions[0]!)
                          }
                          data-testid="workspace-voice-run-queued-setup"
                          className="h-6 bg-[#E27113] px-2 text-[11px] text-white hover:bg-[#c8610e]"
                        >
                          Run in MomoBot
                        </Button>
                      )}
                    </div>
                  </div>
                )}
                {visibleSteps.map((step) => {
                  const badge = stepStatusLabel(step.status);
                  return (
                    <div
                      key={step.id}
                      data-testid={`integration-step-${step.id}`}
                      className="border-border rounded-lg border p-2"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-semibold">
                          {step.order}. {step.title}
                        </span>
                        <span
                          className={cn(
                            "shrink-0 rounded-full px-2 py-0.5 text-[10px] font-medium",
                            badge.cls,
                          )}
                        >
                          {badge.label}
                        </span>
                      </div>
                      <p className="text-muted-foreground mt-0.5 text-[11px]">
                        {step.summary}
                      </p>
                      {step.owner_note && (
                        <p className="mt-1 text-[11px] font-medium text-[#155E86] dark:text-[#3897CC]">
                          Note: {step.owner_note}
                        </p>
                      )}
                      <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
                        <button
                          type="button"
                          onClick={() =>
                            sendLivePrompt(
                              `Walk me through step ${step.order} (${step.title}) in plain English and tell me what MomoBot can set up for me right now.`,
                            )
                          }
                          className="rounded-md border border-[#3897CC]/40 px-2 py-0.5 text-[11px] font-medium hover:bg-[#3897CC]/10"
                        >
                          Ask Maya
                        </button>
                        {onSendToChat && (
                          <button
                            type="button"
                            disabled={chatBusy}
                            onClick={() =>
                              handleRunSetupStepInChat({
                                title: step.title,
                                chat_prompt: step.momobot_prompt,
                              })
                            }
                            data-testid={`integration-step-run-${step.id}`}
                            className="rounded-md bg-[#155E86] px-2 py-0.5 text-[11px] font-medium text-white hover:bg-[#124e70] disabled:opacity-50"
                          >
                            Set up in MomoBot
                          </button>
                        )}
                      </div>
                    </div>
                  );
                })}
              </>
            )}

            {activeTab === "google" && (
              <div className="space-y-2" data-testid="workspace-voice-google-panel">
                <div className="flex items-center justify-between gap-2">
                  <span className="font-semibold">
                    Google Stack ({googleConnectedCount}/{googleTotalCount}{" "}
                    connected)
                  </span>
                  <button
                    type="button"
                    disabled={refreshingGoogle}
                    onClick={() => void refreshGoogleIntegrations(true)}
                    className="text-muted-foreground hover:text-foreground inline-flex items-center gap-1 text-[11px]"
                  >
                    <RefreshCwIcon
                      className={cn("size-3", refreshingGoogle && "animate-spin")}
                    />
                    Refresh
                  </button>
                </div>

                {googleConnectError && (
                  <div
                    role="alert"
                    className="bg-destructive/10 text-destructive rounded-lg px-2.5 py-1.5 text-[11px]"
                  >
                    {googleConnectError}
                  </div>
                )}

                {pendingOpenUrl && (
                  <div className="rounded-lg border border-[#E27113]/50 bg-[#E27113]/10 px-2.5 py-1.5 text-[11px]">
                    Browser blocked the popup.{" "}
                    <a
                      href={pendingOpenUrl.url}
                      target="_blank"
                      rel="noopener noreferrer"
                      onClick={() => setPendingOpenUrl(null)}
                      className="font-semibold text-[#E27113] underline"
                    >
                      Open {pendingOpenUrl.label} sign-in
                    </a>
                  </div>
                )}

                {state.google_audit && (
                  <div
                    data-testid="workspace-voice-google-audit"
                    className="rounded-lg border border-emerald-500/40 bg-emerald-500/10 p-2"
                  >
                    <div className="flex items-center justify-between gap-2 font-semibold">
                      <span className="inline-flex items-center gap-1">
                        <ShieldCheckIcon className="size-3.5 text-emerald-600 dark:text-emerald-400" />
                        Google PageSpeed ({state.google_audit.strategy})
                      </span>
                      {state.google_audit.safe_browsing?.available && (
                        <span className="rounded bg-emerald-500/20 px-1.5 py-0.5 text-[10px] text-emerald-700 dark:text-emerald-300">
                          {state.google_audit.safe_browsing.safe
                            ? "Safe Browsing Clean"
                            : "Review Flagged"}
                        </span>
                      )}
                    </div>
                    <div className="mt-1 flex flex-wrap gap-2 text-[11px]">
                      {Object.entries(state.google_audit.scores).map(
                        ([cat, score]) => (
                          <span
                            key={cat}
                            className="bg-background rounded border px-1.5 py-0.5 font-medium"
                          >
                            {cat}: <strong>{score}</strong>
                          </span>
                        ),
                      )}
                    </div>
                    {state.google_audit.note && (
                      <p className="text-muted-foreground mt-1 text-[11px]">
                        {state.google_audit.note}
                      </p>
                    )}
                  </div>
                )}

                {state.dns_check && (
                  <div
                    data-testid="workspace-voice-dns-check"
                    className="rounded-lg border border-[#3897CC]/40 bg-[#3897CC]/10 p-2"
                  >
                    <div className="flex items-center justify-between gap-2 font-semibold">
                      <span className="inline-flex items-center gap-1">
                        <GlobeIcon className="size-3.5 text-[#3897CC]" />
                        DNS: {state.dns_check.domain}
                      </span>
                      <span className="text-muted-foreground text-[10px]">
                        Read-only (0 changes)
                      </span>
                    </div>
                    <div className="mt-1 flex flex-wrap gap-1.5 text-[11px]">
                      <span className="bg-background rounded border px-1.5 py-0.5">
                        Nameservers: <strong>{state.dns_check.dns_provider}</strong>
                      </span>
                      <span className="bg-background rounded border px-1.5 py-0.5">
                        Google Mail MX:{" "}
                        <strong>
                          {state.dns_check.google_workspace_mx
                            ? "Active"
                            : "Not set"}
                        </strong>
                      </span>
                      <span className="bg-background rounded border px-1.5 py-0.5">
                        SPF:{" "}
                        <strong>
                          {state.dns_check.spf_present ? "Yes" : "No"}
                        </strong>
                      </span>
                      <span className="bg-background rounded border px-1.5 py-0.5">
                        DMARC:{" "}
                        <strong>
                          {state.dns_check.dmarc_present ? "Yes" : "No"}
                        </strong>
                      </span>
                    </div>
                  </div>
                )}

                {state.youtube_check && (
                  <div className="border-border rounded-lg border p-2 text-[11px]">
                    <span className="font-semibold">
                      YouTube {state.youtube_check.handle}:{" "}
                    </span>
                    <span>
                      {state.youtube_check.found
                        ? `Live (${state.youtube_check.title ?? "Channel"}, ${state.youtube_check.subscribers ?? "0"} subscribers)`
                        : "Not claimed yet"}
                    </span>
                  </div>
                )}

                {/* Google Business Profile (via Buffer) */}
                <div
                  data-testid="google-toolkit-gbp_buffer"
                  className="border-border flex items-center justify-between gap-2 rounded-lg border p-2"
                >
                  <div>
                    <div className="font-semibold">
                      Google Business Profile (via Buffer)
                    </div>
                    <div className="text-muted-foreground text-[11px]">
                      {bufferReady
                        ? `Connected with ${state.buffer_drafts.length} unpublished draft(s) held`
                        : "Ready to connect via Buffer draft approval queue"}
                    </div>
                  </div>
                  <span
                    className={cn(
                      "shrink-0 rounded-full px-2 py-0.5 text-[10px] font-medium",
                      bufferReady
                        ? "bg-emerald-500/15 text-emerald-700 dark:text-emerald-400"
                        : "bg-muted text-muted-foreground",
                    )}
                  >
                    {bufferReady ? "Connected" : "Pending"}
                  </span>
                </div>

                {/* All 8 live MomoBot Google OAuth connectors */}
                {googleToolkits.map((item) => (
                  <div
                    key={item.toolkit}
                    data-testid={`google-toolkit-${item.toolkit}`}
                    className="border-border flex items-center justify-between gap-2 rounded-lg border p-2"
                  >
                    <div className="min-w-0">
                      <div className="font-semibold">{item.label}</div>
                      <div className="text-muted-foreground truncate text-[11px]">
                        {item.description}
                      </div>
                    </div>
                    {item.connected ? (
                      <span className="inline-flex shrink-0 items-center gap-1 rounded-full bg-emerald-500/15 px-2 py-0.5 text-[10px] font-medium text-emerald-700 dark:text-emerald-400">
                        <CheckCircle2Icon className="size-3" />
                        Connected
                      </span>
                    ) : item.connectable ? (
                      <Button
                        type="button"
                        size="sm"
                        disabled={connectingToolkit === item.toolkit}
                        onClick={() =>
                          void handleConnectGoogleToolkit(item.toolkit)
                        }
                        data-testid={`google-connect-${item.toolkit}`}
                        className="h-6 shrink-0 gap-1 bg-[#155E86] px-2 text-[11px] text-white hover:bg-[#124e70]"
                      >
                        <ExternalLinkIcon className="size-3" />
                        {connectingToolkit === item.toolkit
                          ? "Opening..."
                          : "Connect"}
                      </Button>
                    ) : (
                      <span className="bg-muted text-muted-foreground shrink-0 rounded-full px-2 py-0.5 text-[10px] font-medium">
                        {item.reason === "connect_attempt_held"
                          ? "Sign-in open"
                          : "Ready"}
                      </span>
                    )}
                  </div>
                ))}
              </div>
            )}

            {activeTab === "transcript" && (
              <>
                {entries.length === 0 && !liveUserPreview ? (
                  <p className="text-muted-foreground">
                    Maya is online and ready to introduce {resolvedName}. Click
                    &quot;Start live voice&quot; or pick a quick intro prompt
                    above. Nothing publishes or changes live DNS without human
                    approval.
                  </p>
                ) : (
                  <>
                    {entries.map((entry) => (
                      <div
                        key={entry.id}
                        className={cn(
                          "rounded-lg px-2.5 py-1.5",
                          entry.speaker === "person"
                            ? "text-foreground ml-4 bg-[#155E86]/12"
                            : entry.speaker === "tool"
                              ? "bg-muted text-muted-foreground font-mono text-[11px]"
                              : "bg-muted/70 text-foreground mr-4",
                        )}
                      >
                        {entry.speaker !== "tool" && (
                          <span className="mr-1.5 font-semibold">
                            {entry.speaker === "person" ? "You:" : "Maya:"}
                          </span>
                        )}
                        {entry.text}
                      </div>
                    ))}
                    {liveUserPreview && (
                      <div
                        data-testid="workspace-voice-live-input"
                        className="text-foreground/80 ml-4 rounded-lg border border-dashed border-[#3897CC]/40 bg-[#155E86]/8 px-2.5 py-1.5 italic"
                      >
                        <span className="mr-1.5 font-semibold not-italic">
                          You:
                        </span>
                        {liveUserPreview}
                      </div>
                    )}
                  </>
                )}
              </>
            )}

            {activeTab === "kickoff" && (
              <>
                {state.answers.length === 0 && !state.weekly_preview ? (
                  <p className="text-muted-foreground">
                    Spoken kickoff answers and weekly update previews appear
                    here live as Maya captures them.
                  </p>
                ) : (
                  <>
                    {state.answers.map((item, idx) => (
                      <div
                        key={`${item.recorded_at}-${idx}`}
                        className="border-border rounded-lg border p-2"
                      >
                        <div className="font-semibold">{item.question}</div>
                        <div className="text-muted-foreground mt-0.5">
                          {item.answer}
                        </div>
                      </div>
                    ))}
                    {state.weekly_preview && (
                      <div className="rounded-lg border border-[#3897CC]/40 bg-[#3897CC]/10 p-2.5">
                        <div className="font-semibold">
                          Week {state.weekly_preview.week} Update Draft
                        </div>
                        <p className="mt-1">{state.weekly_preview.note}</p>
                        <div className="text-muted-foreground mt-1 text-[11px]">
                          {state.weekly_preview.status}
                        </div>
                      </div>
                    )}
                  </>
                )}
              </>
            )}

            {activeTab === "buffer" && (
              <>
                <div className="flex items-center justify-between">
                  <span className="font-semibold">
                    {bufferReady
                      ? "Buffer GBP Connected"
                      : "Buffer GBP Not Bound"}
                  </span>
                  <span className="text-muted-foreground text-[11px]">
                    0 published live
                  </span>
                </div>
                {state.buffer_drafts.length === 0 ? (
                  <p className="text-muted-foreground">
                    Start live voice to inspect live Buffer GBP drafts or ask
                    Maya to stage a new unpublished draft.
                  </p>
                ) : (
                  state.buffer_drafts.map((draft) => (
                    <div
                      key={draft.id}
                      className="border-border rounded-lg border p-2"
                    >
                      <div className="flex items-center justify-between text-[11px]">
                        <span className="rounded bg-[#E27113]/15 px-1.5 py-0.5 font-medium text-[#E27113]">
                          {draft.status}
                        </span>
                        <span className="text-muted-foreground font-mono">
                          {draft.id.slice(0, 12)}
                        </span>
                      </div>
                      <p className="mt-1">{draft.text}</p>
                    </div>
                  ))
                )}
              </>
            )}

            {activeTab === "workspace" && (
              <>
                <div className="font-semibold">
                  Projects ({projectCount}) · Pending Approvals ({pendingCount})
                </div>
                {state.projects.map((proj) => (
                  <div
                    key={proj.id}
                    className="border-border rounded-lg border p-2"
                  >
                    <div className="font-medium">{proj.name}</div>
                    <div className="text-muted-foreground mt-0.5 text-[11px]">
                      {proj.document_count} shelf document(s)
                      {proj.documents.length > 0
                        ? `: ${proj.documents
                            .slice(0, 4)
                            .map((d) => d.name)
                            .join(", ")}`
                        : ""}
                    </div>
                  </div>
                ))}
                {state.handoffs.map((card, idx) => (
                  <div
                    key={`${card.created_at}-${idx}`}
                    className="rounded-lg border border-[#E27113]/50 bg-[#E27113]/10 p-2"
                  >
                    <div className="font-semibold">
                      Account Manager Review: {card.topic}
                    </div>
                    <p className="mt-0.5">{card.reason}</p>
                    <div className="text-muted-foreground mt-1 text-[11px]">
                      {card.status}
                    </div>
                  </div>
                ))}
              </>
            )}
          </div>

          <form
            onSubmit={handleSendText}
            className="border-border flex items-center gap-1.5 border-t p-2"
          >
            <input
              type="text"
              value={textInput}
              onChange={(e) => setTextInput(e.target.value)}
              disabled={phase !== "live"}
              placeholder={
                phase === "live"
                  ? "Speak or type to Maya inside this workspace..."
                  : "Start live voice or click a prompt above..."
              }
              data-testid="workspace-voice-text-input"
              className="border-input bg-background flex-1 rounded-md border px-2.5 py-1.5 text-xs outline-none focus:border-[#3897CC] disabled:opacity-50"
            />
            <Button
              type="submit"
              size="sm"
              disabled={phase !== "live" || !textInput.trim()}
              data-testid="workspace-voice-text-send"
              className="h-7 px-2.5 text-xs"
            >
              Send
            </Button>
          </form>
        </div>
      </div>
    </section>
  );
}
