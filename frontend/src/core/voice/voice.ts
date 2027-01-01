/**
 * Talk to Momo: gateway calls, the agent's browser tools and the transcript
 * draft. No LiveKit imports here, so all of it runs in unit tests.
 *
 * The voice agent holds no gateway credential. It calls the methods below
 * over LiveKit participant RPC, and this tab runs them with the person's own
 * session. Each handler picks its endpoint and the client id itself; the agent
 * only supplies spoken content. Nothing here sends anything to anyone: writes
 * are a draft note or a request in the account manager's inbox.
 */
import { fetch as apiFetch } from "@/core/api/fetcher";
import { getBackendBaseURL } from "@/core/config";

/**
 * The AI and transcription notice, shown before the microphone opens. Must
 * match CONSENT_LINE in backend/app/gateway/routers/voice.py and in
 * voice/momo_voice/persona.py (a backend test checks this file for the words).
 */
export const CONSENT_NOTICE =
  "Hi, I'm Momo, an AI assistant. This conversation is transcribed so your account manager can review it, and the audio is not recorded.";

export type VoiceSession = {
  url: string;
  token: string;
  room: string;
  identity: string;
  conversation_id: string;
  client_id: string;
  audience: "client" | "staff";
  expires_at: string;
  consent: string;
};

export type VoiceStartFailure =
  | "disabled"
  | "forbidden"
  | "not_configured"
  | "failed";

export class VoiceStartError extends Error {
  constructor(
    readonly kind: VoiceStartFailure,
    message: string,
  ) {
    super(message);
    this.name = "VoiceStartError";
  }
}

export const RPC_METHODS = [
  "momo.get_engagement",
  "momo.record_kickoff_answer",
  "momo.get_report_summary",
  "momo.get_weekly_update_preview",
  "momo.request_human",
  "momo.end_call",
] as const;
export type RpcMethod = (typeof RPC_METHODS)[number];
type RpcResult = { ok: boolean; [key: string]: unknown };

/** LiveKit RPC payloads are capped at 15 KiB; data handed to the agent stays well under. */
const MAX_DATA_CHARS = 12_000;
/** Fits both the notes API (20,000) and a portal request body (12,000). */
export const MAX_NOTE_CHARS = 11_500;
const MAX_ANSWERS = 60;

const base = () => `${getBackendBaseURL()}/api`;

async function readJson(response: Response): Promise<unknown> {
  return response.json().catch(() => null);
}

export async function fetchVoiceEnabled(signal?: AbortSignal) {
  const response = await apiFetch(`${base()}/voice/session`, {
    signal,
    cache: "no-store",
  });
  if (!response.ok) return false;
  const body = (await readJson(response)) as { enabled?: unknown } | null;
  return body?.enabled === true;
}

export async function startVoiceSession(
  clientId: string,
): Promise<VoiceSession> {
  let response: Response;
  try {
    response = await apiFetch(`${base()}/voice/session`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ client_id: clientId }),
      cache: "no-store",
    });
  } catch {
    throw new VoiceStartError(
      "failed",
      "Could not reach the server. Check your connection and try again.",
    );
  }
  if (response.ok) return (await response.json()) as VoiceSession;
  if (response.status === 404)
    throw new VoiceStartError(
      "disabled",
      "Talk to Momo is not turned on for this workspace.",
    );
  if (response.status === 401 || response.status === 403)
    throw new VoiceStartError(
      "forbidden",
      "Your account cannot start voice conversations here. Ask your account manager.",
    );
  if (response.status === 503)
    throw new VoiceStartError(
      "not_configured",
      "Voice is turned on but not set up on the server yet. Try again later.",
    );
  throw new VoiceStartError(
    "failed",
    "Could not start the conversation. Try again.",
  );
}

/* ------------------------------------------------------------------ */
/* Transcript and draft                                                 */
/* ------------------------------------------------------------------ */

export type TranscriptLine = {
  id: string;
  speaker: "momo" | "person";
  text: string;
  final: boolean;
};

/** Live transcript: one line per segment, updated in place as words arrive. */
export class TranscriptStore {
  private order: string[] = [];
  private lines = new Map<string, TranscriptLine>();

  upsert(line: TranscriptLine) {
    if (!this.lines.has(line.id)) this.order.push(line.id);
    this.lines.set(line.id, line);
  }

  /** Drops everything said so far (a declined or discarded call). */
  clear() {
    this.order = [];
    this.lines.clear();
  }

  list(): TranscriptLine[] {
    return this.order
      .map((id) => this.lines.get(id)!)
      .filter((line) => line.text.trim().length > 0);
  }
}

export type KickoffAnswer = { question: string; answer: string };

export type DraftInput = {
  clientName: string;
  conversationId: string;
  audience: "client" | "staff";
  startedAt: string;
  summary: string;
  answers: KickoffAnswer[];
  transcript: TranscriptLine[];
};

export function buildDraftNote(input: DraftInput): string {
  const person = input.audience === "client" ? "Client" : "Team member";
  const head = [
    "Talk to Momo voice conversation (draft for account manager review)",
    `Client: ${input.clientName || "Unnamed client"}`,
    `Conversation: ${input.conversationId}`,
    `Started: ${input.startedAt}`,
    "Transcribed by Momo, an AI assistant. No audio was stored and nothing was sent to anyone.",
  ];
  const parts = [head.join("\n")];
  if (input.summary.trim())
    parts.push(`Summary from Momo:\n${input.summary.trim()}`);
  if (input.answers.length)
    parts.push(
      "Kickoff answers:\n" +
        input.answers
          .map((item) => `- Q: ${item.question}\n  A: ${item.answer}`)
          .join("\n"),
    );
  const transcript = input.transcript
    .map(
      (line) =>
        `${line.speaker === "momo" ? "Momo" : person}: ${line.text.trim()}`,
    )
    .join("\n");
  parts.push(`Transcript:\n${transcript || "(no speech captured)"}`);
  const note = parts.join("\n\n");
  if (note.length <= MAX_NOTE_CHARS) return note;
  const marker = "\n(transcript trimmed to fit)";
  return note.slice(0, MAX_NOTE_CHARS - marker.length) + marker;
}

export type SaveTarget = "engagement_note" | "portal_request";

export type SaveContext = {
  audience: "client" | "staff";
  clientId: string;
  conversationId: string;
  workspace?: string;
};

function portalHeaders(workspace?: string): HeadersInit {
  return {
    "Content-Type": "application/json",
    ...(workspace ? { "X-Portal-Workspace": workspace } : {}),
  };
}

async function portalRequest(
  context: SaveContext,
  keyPrefix: string,
  subject: string,
  body: string,
): Promise<{ id?: string } | null> {
  const response = await apiFetch(`${base()}/client-portal/threads`, {
    method: "POST",
    headers: portalHeaders(context.workspace),
    // Same key on a retry, so a conversation never files twice.
    body: JSON.stringify({
      client_id: context.clientId,
      submission_key: `${keyPrefix}-${context.conversationId}`.slice(0, 64),
      subject,
      body,
    }),
    cache: "no-store",
    keepalive: true,
  });
  if (!response.ok) return null;
  return ((await readJson(response)) as { id?: string } | null) ?? {};
}

/**
 * Save the conversation once, as a draft for the account manager. Staff
 * conversations append a kickoff note to the engagement record; when that API
 * is missing or refuses, and for client conversations, it becomes a request in
 * the account manager's inbox.
 */
export async function saveConversationDraft(
  context: SaveContext,
  note: string,
): Promise<SaveTarget> {
  if (context.audience === "staff") {
    const response = await apiFetch(
      `${base()}/engagements/${encodeURIComponent(context.clientId)}/kickoff/notes`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text: note }),
        cache: "no-store",
        keepalive: true,
      },
    ).catch(() => null);
    if (response?.ok) return "engagement_note";
  }
  const saved = await portalRequest(
    context,
    "voice-note",
    "Talk to Momo conversation notes (draft)",
    note,
  );
  if (!saved) throw new Error("The transcript could not be saved.");
  return "portal_request";
}

/* ------------------------------------------------------------------ */
/* Browser tools the agent calls over RPC                               */
/* ------------------------------------------------------------------ */

function clipData(value: unknown): unknown {
  const text = JSON.stringify(value ?? null);
  if (text.length <= MAX_DATA_CHARS) return value;
  return { trimmed: true, text: text.slice(0, MAX_DATA_CHARS) };
}

async function readEndpoint(path: string): Promise<RpcResult> {
  const response = await apiFetch(`${base()}${path}`, {
    cache: "no-store",
  }).catch(() => null);
  if (!response) return { ok: false, status: 0 };
  if (!response.ok) return { ok: false, status: response.status };
  return { ok: true, data: clipData(await readJson(response)) };
}

/** Only what the kickoff needs, and whether each question is answered (not the answer). */
function trimEngagement(data: unknown) {
  const record = (data ?? {}) as {
    client_id?: unknown;
    kickoff?: { objective?: unknown; questions?: unknown };
  };
  const questions = Array.isArray(record.kickoff?.questions)
    ? (record.kickoff.questions as {
        id?: unknown;
        text?: unknown;
        answer?: unknown;
      }[])
    : [];
  return {
    client_id: record.client_id,
    kickoff: {
      objective:
        typeof record.kickoff?.objective === "string"
          ? record.kickoff.objective.slice(0, 600)
          : "",
      questions: questions.slice(0, 40).map((question) => ({
        id: typeof question.id === "string" ? question.id : "",
        text:
          typeof question.text === "string" ? question.text.slice(0, 600) : "",
        answer: question.answer ? "answered" : null,
      })),
    },
  };
}

export type ToolContext = SaveContext & {
  /** Kickoff answers collected in this conversation (saved with the transcript). */
  answers: KickoffAnswer[];
  onAnswer?: (answer: KickoffAnswer) => void;
  onEndRequested: (summary: string, consentDeclined: boolean) => void;
  /** True once the person has said no to the AI and transcription notice. */
  isDeclined?: () => boolean;
  /** Called after a hand-off request was really filed in the inbox. */
  onHandoffFiled?: () => void;
};

const text = (value: unknown, max: number) =>
  typeof value === "string"
    ? value.replace(/\s+/g, " ").trim().slice(0, max)
    : "";

export function createToolHandlers(
  context: ToolContext,
): Record<RpcMethod, (payload: Record<string, unknown>) => Promise<RpcResult>> {
  const client = encodeURIComponent(context.clientId);
  return {
    "momo.get_engagement": async () => {
      const result = await readEndpoint(`/engagements/${client}`);
      return result.ok
        ? { ok: true, data: trimEngagement(result.data) }
        : result;
    },
    "momo.record_kickoff_answer": async (payload) => {
      if (context.isDeclined?.())
        return {
          ok: false,
          status: 403,
          error:
            "The person declined, so nothing can be recorded. End the call politely.",
        };
      const answer = {
        question: text(payload.question, 600),
        answer: text(payload.answer, 4000),
      };
      if (!answer.question || !answer.answer) return { ok: false, status: 422 };
      if (context.answers.length >= MAX_ANSWERS)
        return { ok: false, status: 429 };
      context.answers.push(answer);
      context.onAnswer?.(answer);
      return { ok: true, saved: "draft" };
    },
    "momo.get_report_summary": () =>
      readEndpoint(`/client-reports/${client}/summary`),
    "momo.get_weekly_update_preview": async (payload) => {
      const week = payload.week;
      if (
        typeof week !== "number" ||
        !Number.isInteger(week) ||
        week < 1 ||
        week > 260
      )
        return { ok: false, status: 422 };
      return readEndpoint(`/weekly-updates/${client}/preview?week=${week}`);
    },
    "momo.request_human": async (payload) => {
      // A person who declined gets nothing filed, not even a hand-off.
      if (context.isDeclined?.())
        return {
          ok: false,
          status: 403,
          error:
            "The person declined, so nothing can be filed. End the call politely.",
        };
      const reason =
        text(payload.reason, 1000) || "Asked to talk with a person.";
      const created = await portalRequest(
        context,
        "voice-human",
        "Talk to Momo: please reach out",
        `${reason}\n\nAsked for during a Talk to Momo voice conversation (${context.conversationId}). Momo is an AI assistant; it did not reply or send anything.`,
      ).catch(() => null);
      if (!created) return { ok: false, status: 503 };
      context.onHandoffFiled?.();
      return { ok: true, request_id: created.id ?? null };
    },
    "momo.end_call": async (payload) => {
      context.onEndRequested(
        text(payload.summary, 2000),
        payload.consent_declined === true,
      );
      return { ok: true };
    },
  };
}

export class RpcRefused extends Error {
  constructor(
    readonly code: number,
    message: string,
  ) {
    super(message);
    this.name = "RpcRefused";
  }
}

/**
 * Wrap one handler for LiveKit's ``registerRpcMethod``: only the agent
 * participant may call, the payload must be a JSON object, and the reply is
 * always JSON. Throws ``RpcRefused`` for the caller check and bad payloads.
 */
export function rpcEntry(
  handler: (payload: Record<string, unknown>) => Promise<RpcResult>,
  isAgent: (identity: string) => boolean,
) {
  return async (data: { callerIdentity: string; payload: string }) => {
    if (!isAgent(data.callerIdentity))
      throw new RpcRefused(403, "Only the Momo agent may call this.");
    let payload: unknown;
    try {
      payload = JSON.parse(data.payload || "{}");
    } catch {
      throw new RpcRefused(400, "Payload must be JSON.");
    }
    if (!payload || typeof payload !== "object" || Array.isArray(payload))
      throw new RpcRefused(400, "Payload must be a JSON object.");
    return JSON.stringify(await handler(payload as Record<string, unknown>));
  };
}

/* ------------------------------------------------------------------ */
/* Live voice responsiveness: framing, barge-in, telemetry, reconnect  */
/* ------------------------------------------------------------------ */

export type VoiceTurnState = "idle" | "listening" | "thinking" | "speaking";

/** Target capture frame duration in ms (32 ms = 512 samples @ 16 kHz). */
export const VOICE_TARGET_FRAME_MS = 32;
export const VOICE_CAPTURE_SAMPLE_RATE = 16_000;
export const VOICE_FRAME_SAMPLES_16K = 512;
/** Initial playback lookahead in seconds for a fresh speaking turn (4 ms). */
export const VOICE_PLAYBACK_LOOKAHEAD_SEC = 0.004;
/** Trailing hold after the last scheduled speaker source ends before flipping idle (45 ms). */
export const VOICE_SPEAKING_TAIL_MS = 45;
/** Local speech detection thresholds for <50 ms barge-in while assistant is speaking. */
export const VOICE_BARGE_IN_MIN_RMS = 0.045;
export const VOICE_BARGE_IN_NOISE_MULTIPLIER = 3.2;
export const VOICE_BARGE_IN_CONSECUTIVE_FRAMES = 2;
export const VOICE_BARGE_IN_SUPPRESS_MS = 350;
export const VOICE_BARGE_IN_COOLDOWN_MS = 450;
/** Local silence threshold (matches backend VAD 320 ms) for instant Thinking transition. */
export const VOICE_LOCAL_END_OF_SPEECH_MS = 320;
/** Bounded fast reconnect backoff for transient abnormal socket drops. */
export const VOICE_RECONNECT_DELAYS_MS = [250, 750] as const;

export const AUDIO_CAPTURE_WORKLET_NAME = "momobot-pcm16-capture";

/**
 * Self-contained AudioWorkletProcessor that captures microphone audio off the
 * main UI thread, box-averages to 16 kHz PCM16 LE in 32 ms (512-sample) frames,
 * and transfers zero-copy ArrayBuffers with per-frame RMS and ZCR telemetry.
 */
export const AUDIO_CAPTURE_WORKLET_SOURCE = `
class MomobotPcm16CaptureProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this._targetRate = ${VOICE_CAPTURE_SAMPLE_RATE};
    this._frameSamples = ${VOICE_FRAME_SAMPLES_16K};
    this._out = new Int16Array(this._frameSamples);
    this._outPos = 0;
    this._ratio = Math.max(1, sampleRate / this._targetRate);
    this._acc = 0;
    this._accCount = 0;
    this._phase = 0;
    this._sumSq = 0;
    this._crossings = 0;
    this._prevSign = 0;
  }

  process(inputs) {
    const channel = inputs[0] && inputs[0][0];
    if (!channel || channel.length === 0) return true;
    const ratio = this._ratio;
    for (let i = 0; i < channel.length; i++) {
      this._acc += channel[i];
      this._accCount += 1;
      this._phase += 1;
      if (this._phase >= ratio) {
        this._phase -= ratio;
        let sample = this._acc / Math.max(1, this._accCount);
        this._acc = 0;
        this._accCount = 0;
        if (sample > 1) sample = 1;
        else if (sample < -1) sample = -1;
        const int16 = sample < 0 ? Math.round(sample * 0x8000) : Math.round(sample * 0x7fff);
        this._out[this._outPos++] = int16;
        this._sumSq += sample * sample;
        const sign = sample >= 0 ? 1 : -1;
        if (this._prevSign !== 0 && sign !== this._prevSign) {
          this._crossings += 1;
        }
        this._prevSign = sign;
        if (this._outPos >= this._frameSamples) {
          const rms = Math.sqrt(this._sumSq / this._frameSamples);
          const zcr = this._crossings / this._frameSamples;
          const transfer = this._out;
          this.port.postMessage({ pcm: transfer.buffer, rms, zcr }, [transfer.buffer]);
          this._out = new Int16Array(this._frameSamples);
          this._outPos = 0;
          this._sumSq = 0;
          this._crossings = 0;
          this._prevSign = 0;
        }
      }
    }
    return true;
  }
}
registerProcessor("${AUDIO_CAPTURE_WORKLET_NAME}", MomobotPcm16CaptureProcessor);
`;

/**
 * Pick the smallest Web Audio ScriptProcessorNode power-of-two buffer size that
 * yields ~21-32 ms capture frames (replaces sluggish 4096-sample buffering).
 */
export function pickLowLatencyScriptBufferSize(
  inputSampleRate: number,
): number {
  const safeRate =
    Number.isFinite(inputSampleRate) && inputSampleRate > 0
      ? inputSampleRate
      : 48_000;
  if (safeRate <= 24_000) return 512;
  if (safeRate <= 52_000) return 1024;
  return 2048;
}

export type DownsampledPcmFrame = {
  pcm: Uint8Array;
  rms: number;
  zcr: number;
};

/**
 * Box-filtered anti-aliasing downsampler to 16 kHz signed 16-bit LE PCM plus
 * single-pass RMS amplitude and zero-crossing rate for instant local barge-in.
 */
export function downsampleTo16kPcm16WithRms(
  input: Float32Array,
  inputSampleRate: number,
): DownsampledPcmFrame {
  const safeRate =
    Number.isFinite(inputSampleRate) && inputSampleRate > 0
      ? inputSampleRate
      : VOICE_CAPTURE_SAMPLE_RATE;
  const ratio = Math.max(1, safeRate / VOICE_CAPTURE_SAMPLE_RATE);
  const outLength = Math.max(1, Math.floor(input.length / ratio));
  const pcm = new Int16Array(outLength);

  let sumSq = 0;
  let crossings = 0;
  let prevSign = 0;

  for (let i = 0; i < outLength; i++) {
    const start = Math.floor(i * ratio);
    const end = Math.min(
      input.length,
      Math.max(start + 1, Math.floor((i + 1) * ratio)),
    );
    let acc = 0;
    for (let j = start; j < end; j++) {
      acc += input[j] ?? 0;
    }
    const raw = acc / Math.max(1, end - start);
    const sample = Math.max(-1, Math.min(1, raw));
    pcm[i] = sample < 0 ? Math.round(sample * 0x8000) : Math.round(sample * 0x7fff);
    sumSq += sample * sample;
    const sign = sample >= 0 ? 1 : -1;
    if (prevSign !== 0 && sign !== prevSign) {
      crossings += 1;
    }
    prevSign = sign;
  }

  return {
    pcm: new Uint8Array(pcm.buffer),
    rms: Math.sqrt(sumSq / outLength),
    zcr: crossings / outLength,
  };
}

export type BargeInFrameResult = {
  bargeIn: boolean;
  userSpeaking: boolean;
  speechEnded: boolean;
  threshold: number;
};

/**
 * Adaptive local speech-activity & <50 ms barge-in detector.
 *
 * Uses a bounded ambient noise floor plus a 2-frame (~32-48 ms) voiced-band
 * confirmation while the assistant is speaking, so Maya stops talking the
 * instant the user interrupts without false-triggering on room noise or clicks.
 */
export class LocalBargeInDetector {
  private noiseFloor = 0.005;
  private bargeInFrames = 0;
  private userSpeaking = false;
  private lastUserSpeechAtMs = 0;
  private lastBargeInAtMs = -Infinity;

  constructor(
    private readonly options: {
      minRms?: number;
      noiseMultiplier?: number;
      consecutiveFrames?: number;
      cooldownMs?: number;
      endOfSpeechMs?: number;
    } = {},
  ) {}

  reset(): void {
    this.bargeInFrames = 0;
    this.userSpeaking = false;
    this.lastUserSpeechAtMs = 0;
    this.lastBargeInAtMs = -Infinity;
  }

  processFrame(
    rms: number,
    zcr: number,
    assistantSpeaking: boolean,
    nowMs: number,
  ): BargeInFrameResult {
    const minRms = this.options.minRms ?? VOICE_BARGE_IN_MIN_RMS;
    const multiplier =
      this.options.noiseMultiplier ?? VOICE_BARGE_IN_NOISE_MULTIPLIER;
    const requiredFrames =
      this.options.consecutiveFrames ?? VOICE_BARGE_IN_CONSECUTIVE_FRAMES;
    const cooldownMs = this.options.cooldownMs ?? VOICE_BARGE_IN_COOLDOWN_MS;
    const endOfSpeechMs =
      this.options.endOfSpeechMs ?? VOICE_LOCAL_END_OF_SPEECH_MS;

    const bargeInThreshold = Math.max(minRms, this.noiseFloor * multiplier);
    const listenThreshold = Math.max(minRms * 0.65, this.noiseFloor * 2.5);
    const speechBand = zcr >= 0.004 && zcr <= 0.5;

    if (assistantSpeaking) {
      if (rms >= bargeInThreshold && speechBand) {
        this.bargeInFrames += 1;
        if (
          this.bargeInFrames >= requiredFrames &&
          nowMs - this.lastBargeInAtMs >= cooldownMs
        ) {
          this.bargeInFrames = 0;
          this.lastBargeInAtMs = nowMs;
          this.userSpeaking = true;
          this.lastUserSpeechAtMs = nowMs;
          return {
            bargeIn: true,
            userSpeaking: true,
            speechEnded: false,
            threshold: bargeInThreshold,
          };
        }
      } else {
        this.bargeInFrames = 0;
      }
      return {
        bargeIn: false,
        userSpeaking: this.userSpeaking,
        speechEnded: false,
        threshold: bargeInThreshold,
      };
    }

    this.bargeInFrames = 0;
    if (rms >= listenThreshold && speechBand) {
      this.userSpeaking = true;
      this.lastUserSpeechAtMs = nowMs;
      return {
        bargeIn: false,
        userSpeaking: true,
        speechEnded: false,
        threshold: listenThreshold,
      };
    }

    // Track ambient room noise floor smoothly during quiet non-speech frames.
    if (rms < listenThreshold) {
      this.noiseFloor = Math.max(
        0.002,
        Math.min(0.035, this.noiseFloor * 0.92 + rms * 0.08),
      );
    }

    if (this.userSpeaking && nowMs - this.lastUserSpeechAtMs >= endOfSpeechMs) {
      this.userSpeaking = false;
      return {
        bargeIn: false,
        userSpeaking: false,
        speechEnded: true,
        threshold: listenThreshold,
      };
    }

    return {
      bargeIn: false,
      userSpeaking: this.userSpeaking,
      speechEnded: false,
      threshold: listenThreshold,
    };
  }
}

export type TurnTelemetrySnapshot = {
  turnState: VoiceTurnState;
  lastTurnLatencyMs: number | null;
  lastBargeInStopMs: number | null;
};

/**
 * Tracks live Listening / Thinking / Speaking transitions and measures
 * perceived end-to-first-audio turn latency and barge-in stop latency in ms.
 */
export class TurnLatencyTracker {
  private turnState: VoiceTurnState = "idle";
  private pendingTurnStartMs: number | null = null;
  private lastTurnLatencyMs: number | null = null;
  private lastBargeInStopMs: number | null = null;

  reset(): TurnTelemetrySnapshot {
    this.turnState = "idle";
    this.pendingTurnStartMs = null;
    this.lastTurnLatencyMs = null;
    this.lastBargeInStopMs = null;
    return this.snapshot();
  }

  markLiveListening(): TurnTelemetrySnapshot {
    this.turnState = "listening";
    return this.snapshot();
  }

  markUserTurnSubmitted(nowMs: number): TurnTelemetrySnapshot {
    this.pendingTurnStartMs = nowMs;
    this.turnState = "thinking";
    return this.snapshot();
  }

  markFirstAudioFrame(nowMs: number): TurnTelemetrySnapshot {
    if (this.pendingTurnStartMs !== null) {
      const elapsed = Math.max(0, Math.round(nowMs - this.pendingTurnStartMs));
      if (elapsed <= 30_000) {
        this.lastTurnLatencyMs = elapsed;
      }
      this.pendingTurnStartMs = null;
    }
    this.turnState = "speaking";
    return this.snapshot();
  }

  markAssistantSpeakingStopped(): TurnTelemetrySnapshot {
    if (this.turnState === "speaking") {
      this.turnState = "listening";
    }
    return this.snapshot();
  }

  markBargeInStopped(elapsedMs: number): TurnTelemetrySnapshot {
    this.lastBargeInStopMs = Math.max(0, Math.round(elapsedMs));
    this.pendingTurnStartMs = null;
    this.turnState = "listening";
    return this.snapshot();
  }

  snapshot(): TurnTelemetrySnapshot {
    return {
      turnState: this.turnState,
      lastTurnLatencyMs: this.lastTurnLatencyMs,
      lastBargeInStopMs: this.lastBargeInStopMs,
    };
  }
}

const TRANSIENT_RECONNECT_CLOSE_CODES = new Set([1006, 1011, 1012, 1013]);

/**
 * Decide whether a WebSocket close event merits a fast automatic reconnect.
 * Never reconnects on normal closes (1000), missing codes, policy/auth errors
 * (1008, 4401, 4403, 4429), explicit user stops, consent declines, or past the
 * bounded retry budget.
 */
export function shouldAutoReconnectVoiceClose(
  code: number | undefined,
  attempt: number,
  userStopped: boolean,
  consentDeclined: boolean,
): number | null {
  if (userStopped || consentDeclined) return null;
  if (typeof code !== "number" || !TRANSIENT_RECONNECT_CLOSE_CODES.has(code)) {
    return null;
  }
  return VOICE_RECONNECT_DELAYS_MS[attempt] ?? null;
}
