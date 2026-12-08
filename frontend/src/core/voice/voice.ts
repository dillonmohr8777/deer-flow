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
