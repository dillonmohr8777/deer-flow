"use client";

import { useQuery } from "@tanstack/react-query";
import {
  MicIcon,
  MicOffIcon,
  PhoneOffIcon,
  SendIcon,
  SparklesIcon,
  XIcon,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { Tooltip } from "@/components/workspace/tooltip";
import { MomoVideoStage } from "@/components/workspace/voice/momo-video-stage";
import { isVerbalConsentDecline } from "@/components/workspace/voice/talk-to-momo-panel";
import { fetch } from "@/core/api/fetcher";
import { getBackendBaseURL } from "@/core/config";
import { cn } from "@/lib/utils";

export type WorkspaceVoiceStatus = {
  enabled: boolean;
  workspace_id?: string;
  workspace_name?: string;
  voice?: string;
  consent?: string;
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

export type WorkspaceVoiceState = {
  workspace_id: string;
  workspace_name: string;
  projects: WorkspaceVoiceProject[];
  approvals: WorkspaceVoiceApproval[];
  buffer_connected: boolean;
  buffer_drafts: WorkspaceVoiceBufferDraft[];
  answers: WorkspaceVoiceAnswer[];
  weekly_preview: WorkspaceVoiceWeeklyPreview | null;
  handoffs: WorkspaceVoiceHandoff[];
};

export type VoiceChatEntry = {
  id: string;
  speaker: "person" | "momo" | "tool";
  text: string;
  toolName?: string;
};

type DrawerTab = "transcript" | "kickoff" | "buffer" | "workspace";
type ConnectionPhase = "idle" | "connecting" | "live" | "declined" | "error";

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
};

export function workspaceVoiceWsURL(): string {
  const base = getBackendBaseURL();
  const origin =
    base && base.length > 0
      ? base
      : typeof window !== "undefined"
        ? window.location.origin
        : "";
  const wsOrigin = origin.replace(/^http/i, "ws");
  return `${wsOrigin}/api/workspace-voice/live`;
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

function encodeBase64(bytes: Uint8Array): string {
  let binary = "";
  const chunkSize = 0x8000;
  for (let i = 0; i < bytes.length; i += chunkSize) {
    binary += String.fromCharCode(...bytes.subarray(i, i + chunkSize));
  }
  return btoa(binary);
}

function decodeBase64(b64: string): Uint8Array {
  const binary = atob(b64);
  const out = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) {
    out[i] = binary.charCodeAt(i);
  }
  return out;
}

function downsampleTo16kPcm16(
  input: Float32Array,
  inputSampleRate: number,
): Uint8Array {
  const targetRate = 16_000;
  const ratio = inputSampleRate / targetRate;
  const outLength = Math.max(1, Math.floor(input.length / ratio));
  const pcm = new Int16Array(outLength);
  for (let i = 0; i < outLength; i++) {
    const idx = Math.min(input.length - 1, Math.floor(i * ratio));
    const sample = Math.max(-1, Math.min(1, input[idx] ?? 0));
    pcm[i] = sample < 0 ? sample * 0x8000 : sample * 0x7fff;
  }
  return new Uint8Array(pcm.buffer);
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
  const spoken = entries.filter((e) => e.speaker !== "tool").slice(-6);
  if (spoken.length > 0) {
    lines.push("", "Recent voice transcript:");
    for (const item of spoken) {
      const label = item.speaker === "person" ? "User" : "Momo";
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
  const label = open ? "Close Voice Agent" : "Open Live Voice Agent";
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
          {live && (
            <span
              className="absolute -top-0.5 -right-0.5 size-2 rounded-full bg-[#E27113]"
              aria-hidden="true"
            />
          )}
        </span>
        <span className="hidden sm:inline">
          {live ? "Voice Live" : "Voice Agent"}
        </span>
      </Button>
    </Tooltip>
  );
}

export function WorkspaceVoiceDrawer({
  open,
  workspaceName,
  onClose,
  onLiveChange,
  onSendToChat,
  chatBusy = false,
}: {
  open: boolean;
  workspaceName: string;
  onClose: () => void;
  onLiveChange?: (live: boolean) => void;
  onSendToChat?: (summary: string) => void;
  chatBusy?: boolean;
}) {
  const [phase, setPhase] = useState<ConnectionPhase>("idle");
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [muted, setMuted] = useState(false);
  const [speaking, setSpeaking] = useState(false);
  const [audioLevel, setAudioLevel] = useState(0);
  const [latestCaption, setLatestCaption] = useState("");
  const [activeTab, setActiveTab] = useState<DrawerTab>("transcript");
  const [textInput, setTextInput] = useState("");
  const [state, setState] = useState<WorkspaceVoiceState>({
    ...EMPTY_STATE,
    workspace_name: workspaceName,
  });
  const [entries, setEntries] = useState<VoiceChatEntry[]>([]);
  const [micWarning, setMicWarning] = useState<string | null>(null);

  const wsRef = useRef<WebSocket | null>(null);
  const mutedRef = useRef(false);
  const consentDeclinedRef = useRef(false);
  const createdLiveBufferDraftRef = useRef(false);
  const priorPersonLinesRef = useRef(0);
  const pendingInputRef = useRef("");
  const pendingOutputRef = useRef("");
  const micStreamRef = useRef<MediaStream | null>(null);
  const micCtxRef = useRef<AudioContext | null>(null);
  const micNodeRef = useRef<ScriptProcessorNode | null>(null);
  const playCtxRef = useRef<AudioContext | null>(null);
  const playAnalyserRef = useRef<AnalyserNode | null>(null);
  const nextPlayTimeRef = useRef(0);
  const activeSourcesRef = useRef<Set<AudioBufferSourceNode>>(new Set());
  const meterRafRef = useRef<number | null>(null);
  const speakingTimerRef = useRef<number | null>(null);
  const mountedRef = useRef(true);

  useEffect(() => {
    mutedRef.current = muted;
  }, [muted]);

  useEffect(() => {
    onLiveChange?.(phase === "live");
  }, [phase, onLiveChange]);

  const stopPlaybackNodes = useCallback(() => {
    for (const src of activeSourcesRef.current) {
      try {
        src.stop();
      } catch {
        // Already stopped.
      }
    }
    activeSourcesRef.current.clear();
    if (playCtxRef.current) {
      nextPlayTimeRef.current = playCtxRef.current.currentTime;
    }
    if (speakingTimerRef.current !== null) {
      window.clearTimeout(speakingTimerRef.current);
      speakingTimerRef.current = null;
    }
    if (mountedRef.current) {
      setSpeaking(false);
      setAudioLevel(0);
    }
  }, []);

  const stopAudioAndSocket = useCallback(() => {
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
      try {
        sock.close(1000, "Session ended");
      } catch {
        // Ignore already-closed socket.
      }
    }
  }, [stopPlaybackNodes]);

  useEffect(() => {
    mountedRef.current = true;
    const onPageHide = () => stopAudioAndSocket();
    window.addEventListener("pagehide", onPageHide);
    return () => {
      mountedRef.current = false;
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
    stopAudioAndSocket();
    if (mountedRef.current) {
      setEntries([]);
      setState((prev) => ({
        ...prev,
        answers: [],
        weekly_preview: null,
        handoffs: [],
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

  const schedulePcm24kAudio = useCallback((b64: string) => {
    const AudioCtx =
      typeof window !== "undefined"
        ? (window.AudioContext ??
          (window as unknown as { webkitAudioContext?: typeof AudioContext })
            .webkitAudioContext)
        : undefined;
    if (!AudioCtx) return;

    if (!playCtxRef.current) {
      const ctx = new AudioCtx({ sampleRate: 24_000 });
      const analyser = ctx.createAnalyser();
      analyser.fftSize = 256;
      analyser.connect(ctx.destination);
      playCtxRef.current = ctx;
      playAnalyserRef.current = analyser;
      nextPlayTimeRef.current = ctx.currentTime;

      const data = new Uint8Array(analyser.frequencyBinCount);
      const tick = () => {
        if (!mountedRef.current || !playAnalyserRef.current) return;
        playAnalyserRef.current.getByteTimeDomainData(data);
        let sum = 0;
        for (const sample of data) {
          const v = (sample - 128) / 128;
          sum += v * v;
        }
        const rms = Math.sqrt(sum / data.length);
        setAudioLevel(Math.min(1, rms * 4.5));
        meterRafRef.current = requestAnimationFrame(tick);
      };
      meterRafRef.current = requestAnimationFrame(tick);
    }

    const ctx = playCtxRef.current;
    if (ctx.state === "suspended") {
      void ctx.resume().catch(() => undefined);
    }
    const bytes = decodeBase64(b64);
    const sampleCount = Math.floor(bytes.byteLength / 2);
    if (sampleCount <= 0) return;

    const view = new DataView(bytes.buffer, bytes.byteOffset, sampleCount * 2);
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
    const startAt = Math.max(ctx.currentTime + 0.015, nextPlayTimeRef.current);
    source.start(startAt);
    nextPlayTimeRef.current = startAt + buffer.duration;
    activeSourcesRef.current.add(source);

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
        }
        speakingTimerRef.current = window.setTimeout(() => {
          if (activeSourcesRef.current.size === 0 && mountedRef.current) {
            setSpeaking(false);
            setAudioLevel(0);
          }
        }, 180);
      }
    };
  }, []);

  const startMicCapture = useCallback(async (sock: WebSocket) => {
    if (
      typeof navigator === "undefined" ||
      !navigator.mediaDevices?.getUserMedia
    ) {
      setMicWarning(
        "Microphone unavailable in this browser. You can still type below to talk to Momo.",
      );
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          channelCount: 1,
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
      const ctx = new AudioCtx();
      micCtxRef.current = ctx;
      if (ctx.state === "suspended") {
        void ctx.resume().catch(() => undefined);
      }
      const source = ctx.createMediaStreamSource(stream);
      const processor = ctx.createScriptProcessor(4096, 1, 1);
      micNodeRef.current = processor;
      processor.onaudioprocess = (event) => {
        if (mutedRef.current || sock.readyState !== WebSocket.OPEN) return;
        const pcm = downsampleTo16kPcm16(
          event.inputBuffer.getChannelData(0),
          ctx.sampleRate,
        );
        sock.send(JSON.stringify({ type: "audio", data: encodeBase64(pcm) }));
      };
      source.connect(processor);
      processor.connect(ctx.destination);
      setMicWarning(null);
    } catch {
      if (mountedRef.current) {
        setMicWarning(
          "Microphone access was skipped. Type below to talk to Momo with live audio replies.",
        );
      }
    }
  }, []);

  const startSession = useCallback(() => {
    stopAudioAndSocket();
    consentDeclinedRef.current = false;
    createdLiveBufferDraftRef.current = false;
    priorPersonLinesRef.current = 0;
    pendingInputRef.current = "";
    pendingOutputRef.current = "";
    setErrorMessage(null);
    setMicWarning(null);
    setPhase("connecting");

    const sock = new WebSocket(workspaceVoiceWsURL());
    wsRef.current = sock;

    sock.onmessage = (event) => {
      if (!mountedRef.current || consentDeclinedRef.current) return;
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
        setPhase("live");
        if (typeof msg.consent === "string") {
          setLatestCaption(msg.consent);
        }
        void startMicCapture(sock);
      } else if (kind === "input_transcript" && typeof msg.text === "string") {
        pendingInputRef.current += msg.text;
        const preview = pendingInputRef.current.trim();
        if (
          preview &&
          isVerbalConsentDecline(
            { id: "live-in", speaker: "person", text: preview, final: true },
            priorPersonLinesRef.current,
          )
        ) {
          flushPendingTranscript("person");
        }
      } else if (kind === "output_transcript" && typeof msg.text === "string") {
        if (pendingInputRef.current.trim()) {
          flushPendingTranscript("person");
        }
        pendingOutputRef.current += msg.text;
        setLatestCaption(pendingOutputRef.current.trim());
      } else if (kind === "audio" && typeof msg.data === "string") {
        schedulePcm24kAudio(msg.data);
      } else if (kind === "interrupted") {
        stopPlaybackNodes();
        if (pendingOutputRef.current.trim()) {
          flushPendingTranscript("momo");
        }
      } else if (kind === "turn_complete") {
        flushPendingTranscript("person");
        flushPendingTranscript("momo");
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

    sock.onclose = () => {
      if (!mountedRef.current || consentDeclinedRef.current) return;
      if (wsRef.current === sock) {
        wsRef.current = null;
        setPhase((prev) =>
          prev === "error" || prev === "declined" ? prev : "idle",
        );
      }
    };
  }, [
    flushPendingTranscript,
    schedulePcm24kAudio,
    startMicCapture,
    stopAudioAndSocket,
    stopPlaybackNodes,
  ]);

  const endSession = useCallback(() => {
    flushPendingTranscript("person");
    flushPendingTranscript("momo");
    stopAudioAndSocket();
    setPhase("idle");
  }, [flushPendingTranscript, stopAudioAndSocket]);

  const handleSendText = useCallback(
    (event: React.FormEvent) => {
      event.preventDefault();
      const text = textInput.trim();
      const sock = wsRef.current;
      if (!text || sock?.readyState !== WebSocket.OPEN) return;

      const declined = isVerbalConsentDecline(
        { id: "typed-person", speaker: "person", text, final: true },
        priorPersonLinesRef.current,
      );
      priorPersonLinesRef.current += 1;
      setTextInput("");

      if (declined) {
        applyConsentWithdrawal();
        return;
      }

      setEntries((prev) => [
        ...prev,
        {
          id: `person-${Date.now()}`,
          speaker: "person",
          text,
        },
      ]);
      sock.send(JSON.stringify({ type: "text", text }));
    },
    [applyConsentWithdrawal, textInput],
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
  }, [canSendBrief, entries, onSendToChat, state, workspaceName]);

  if (!open) {
    return null;
  }

  const pendingApprovals = state.approvals.filter(
    (item) => item.status === "pending",
  );

  return (
    <section
      aria-label="MomoBot Max Live Voice Agent"
      data-testid="workspace-voice-drawer"
      className="border-border bg-card/95 mx-auto w-full max-w-(--container-width-md) shrink-0 border-b px-3 py-3 shadow-sm sm:px-4"
    >
      <div className="mb-2.5 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <SparklesIcon className="size-4 text-[#E27113]" />
          <span className="text-sm font-semibold">Momo Live Voice Agent</span>
          <span className="text-muted-foreground text-xs">
            · {state.workspace_name || workspaceName}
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
                    : "bg-muted text-muted-foreground",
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
                    : "Ready"}
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          {phase === "live" ? (
            <>
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={() => setMuted((prev) => !prev)}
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
              onClick={startSession}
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

      <div className="grid gap-3 lg:grid-cols-[minmax(0,1.05fr)_minmax(0,1fr)]">
        <MomoVideoStage
          clientName={state.workspace_name || workspaceName}
          speaking={speaking}
          audioLevel={audioLevel}
          muted={muted}
          latestCaption={latestCaption}
          answerCount={state.answers.length}
        />

        <div className="border-border bg-background flex min-h-60 flex-col rounded-xl border">
          <div className="border-border flex items-center gap-1 border-b px-2 py-1.5 text-xs">
            {(
              [
                ["transcript", `Transcript (${entries.length})`],
                ["kickoff", `Kickoff (${state.answers.length})`],
                ["buffer", `Buffer GBP (${state.buffer_drafts.length})`],
                ["workspace", `Workspace (${state.projects.length})`],
              ] as const
            ).map(([tabId, label]) => (
              <button
                key={tabId}
                type="button"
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

          <div className="max-h-56 flex-1 space-y-2 overflow-y-auto p-3 text-xs">
            {activeTab === "transcript" && (
              <>
                {entries.length === 0 ? (
                  <p className="text-muted-foreground">
                    Click &quot;Start live voice&quot; to talk with Momo inside
                    this workspace. Nothing publishes or changes live DNS
                    without human approval.
                  </p>
                ) : (
                  entries.map((entry) => (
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
                          {entry.speaker === "person" ? "You:" : "Momo:"}
                        </span>
                      )}
                      {entry.text}
                    </div>
                  ))
                )}
              </>
            )}

            {activeTab === "kickoff" && (
              <>
                {state.answers.length === 0 && !state.weekly_preview ? (
                  <p className="text-muted-foreground">
                    Spoken kickoff answers and weekly update previews appear
                    here live as Momo captures them.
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
                    {state.buffer_connected
                      ? "Buffer GBP Connected"
                      : "Buffer GBP Not Bound"}
                  </span>
                  <span className="text-muted-foreground text-[11px]">
                    0 published live
                  </span>
                </div>
                {state.buffer_drafts.length === 0 ? (
                  <p className="text-muted-foreground">
                    Ask Momo to stage a Google Business Profile draft and it
                    will land here strictly as an unpublished draft.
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
                  Projects ({state.projects.length}) · Pending Approvals (
                  {pendingApprovals.length})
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
                  ? "Speak or type to Momo inside this workspace..."
                  : "Start live voice first to talk or type..."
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
