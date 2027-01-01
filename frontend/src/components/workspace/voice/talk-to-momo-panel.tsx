"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import {
  ErrorState,
  StatusTag,
  WorkingState,
} from "@/components/workspace/page-body";
import { MomoVideoStage } from "@/components/workspace/voice/momo-video-stage";
import type { ConnectOptions, VoiceConnection } from "@/core/voice/connect";
import {
  buildDraftNote,
  CONSENT_NOTICE,
  createToolHandlers,
  fetchVoiceEnabled,
  type KickoffAnswer,
  saveConversationDraft,
  type SaveContext,
  type SaveTarget,
  startVoiceSession,
  TranscriptStore,
  type TranscriptLine,
  type VoiceSession,
  VoiceStartError,
} from "@/core/voice/voice";

export type VoiceDeps = {
  fetchEnabled: () => Promise<boolean>;
  start: (clientId: string) => Promise<VoiceSession>;
  connect: (
    session: VoiceSession,
    options: ConnectOptions,
  ) => Promise<VoiceConnection>;
  save: (context: SaveContext, note: string) => Promise<SaveTarget>;
  /** Lets Momo finish its last sentence before the call closes. */
  endDelayMs: number;
};

const HANDOFF_SENT_NOTE =
  "Your request for a person was sent. Nothing else was saved.";

const defaultDeps: VoiceDeps = {
  fetchEnabled: () => fetchVoiceEnabled(),
  start: startVoiceSession,
  connect: async (session, options) =>
    (await import("@/core/voice/connect")).connectVoiceRoom(session, options),
  save: saveConversationDraft,
  endDelayMs: 2500,
};

type Outcome =
  | { kind: "saved"; target: SaveTarget }
  | { kind: "declined"; handoffFiled: boolean }
  | { kind: "not_started" }
  | { kind: "discarded"; handoffFiled: boolean }
  | { kind: "empty" }
  | { kind: "save_failed"; note: string; context: SaveContext };

type Phase =
  | { name: "checking" }
  | { name: "off" }
  | { name: "ready" }
  | { name: "starting" }
  | { name: "live"; session: VoiceSession }
  | { name: "saving" }
  | { name: "ended"; outcome: Outcome }
  | { name: "error"; message: string };

const MIC_MESSAGE =
  "Momo needs your microphone. Allow microphone access for this site and try again.";

const EXPLICIT_CONSENT_DECLINE_RE = new RegExp(
  [
    // Explicit consent refusal, withdrawal, or revocation.
    String.raw`\b(?:do\s+not|don't)\s+consent\b`,
    String.raw`\b(?:withdraw|revoke|rescind)\s+(?:my\s+)?consent\b`,
    String.raw`\b(?:i\s+)?(?:opt\s*out|decline)\s+(?:of\s+)?(?:this\s+)?(?:consent|transcription|transcribing|recording|the\s+call|this\s+call)\b`,
    // Transcription refusal (scoped to transcript/transcribe).
    String.raw`\b(?:do\s+not|don't|stop|no)\s+(?:the\s+|any\s+|this\s+)?transcrib\w*\b`,
    String.raw`\b(?:do\s+not|don't|stop)\s+(?:the\s+|any\s+|this\s+)?transcript(?:ion)?\b`,
    String.raw`\b(?:do\s+not|don't)\s+(?:want\s+(?:(?:this|it|me|us|the\s+call|this\s+call|this\s+conversation)\s+)?(?:to\s+be\s+)?|keep\s+(?:a\s+|the\s+|this\s+)?|save\s+(?:a\s+|the\s+|this\s+)?)(?:transcrib\w*|transcript)\b`,
    // Recording refusal scoped to the call/conversation/speaker (not "record the old phone number").
    String.raw`\b(?:do\s+not|don't|stop)\s+record(?:ing)?\s+(?:this|me|us|the\s+call|this\s+call|this\s+conversation|the\s+conversation)\b`,
    String.raw`\b(?:do\s+not|don't)\s+want\s+(?:(?:this|it|me|us|the\s+call|this\s+call|this\s+conversation)\s+)?(?:to\s+be\s+)?record(?:ed|ing)\b`,
    // Saving or deleting the call/conversation/transcript itself (not "save that date").
    String.raw`\b(?:do\s+not|don't)\s+(?:save|keep)\s+(?:this\s+call|the\s+call|this\s+conversation|the\s+conversation|anything\s+from\s+this\s+call)\b`,
    String.raw`\b(?:delete|discard|erase)\s+(?:this\s+call|the\s+call|this\s+conversation|the\s+conversation|the\s+transcript|this\s+transcript)\b`,
  ].join("|"),
  "i",
);

const OPENING_NO_RE =
  /^\s*(?:no(?:\s*,?\s*(?:thanks|thank\s+you|please|i\s+don't|i\s+do\s+not))?|nope|nah|decline|i\s+decline|stop)\s*[.!?]*\s*$/i;

export function isVerbalConsentDecline(
  line: TranscriptLine,
  priorPersonLines: number,
): boolean {
  if (line.speaker !== "person" || !line.final) return false;
  const text = line.text.replace(/[\u2018\u2019\u2032]/g, "'").trim();
  if (!text) return false;
  if (EXPLICIT_CONSENT_DECLINE_RE.test(text)) return true;
  // On the person's opening response to Momo's consent notice, a bare or polite "no" withdraws consent.
  return priorPersonLines === 0 && OPENING_NO_RE.test(text);
}

export function TalkToMomoPanel({
  clients,
  workspace,
  canDraft,
  deps: depsOverride,
}: {
  clients: { id: string; name: string }[];
  workspace?: string;
  canDraft: boolean;
  deps?: Partial<VoiceDeps>;
}) {
  const [deps] = useState<VoiceDeps>(() => ({
    ...defaultDeps,
    ...depsOverride,
  }));
  const [phase, setPhase] = useState<Phase>({ name: "checking" });
  const [clientId, setClientId] = useState("");
  const [muted, setMuted] = useState(false);
  const [lines, setLines] = useState<TranscriptLine[]>([]);
  const [answerCount, setAnswerCount] = useState(0);
  const [audioLevel, setAudioLevel] = useState(0);
  const [agentSpeaking, setAgentSpeaking] = useState(false);

  const connection = useRef<VoiceConnection | null>(null);
  const finishing = useRef(false);
  const mounted = useRef(true);
  // Set the moment the person (or Momo, on their "no") declines. Read after
  // every await, so a decline that arrives mid-exit still wins over a save.
  const discarding = useRef(false);
  // True once Momo filed a "please reach out" request in the inbox mid-call.
  // That request is an explicit action, so a discard cannot take it back and
  // the outcome message must say so.
  const handoffFiled = useRef(false);
  // Outlives `live` (cleared when the call finishes), so a hand-off asked for
  // after a decline is still refused.
  const declinedByPerson = useRef(false);
  const live = useRef<{
    session: VoiceSession;
    consented: boolean;
    declined: boolean;
    clientName: string;
    startedAt: string;
    answers: KickoffAnswer[];
    transcript: TranscriptStore;
  } | null>(null);

  useEffect(() => {
    let cancelled = false;
    void deps
      .fetchEnabled()
      .catch(() => false)
      .then((enabled) => {
        if (!cancelled) setPhase(enabled ? { name: "ready" } : { name: "off" });
      });
    return () => {
      cancelled = true;
    };
  }, [deps]);

  const selectedClient =
    clients.find((client) => client.id === clientId) ?? clients[0];

  const saveDraft = useCallback(
    async (note: string, context: SaveContext) => {
      setPhase({ name: "saving" });
      try {
        const target = await deps.save(context, note);
        setPhase({ name: "ended", outcome: { kind: "saved", target } });
      } catch {
        setPhase({
          name: "ended",
          outcome: { kind: "save_failed", note, context },
        });
      }
    },
    [deps],
  );

  // One exit for every way a call ends. A call is saved only when the person
  // consented (pressed Start on the notice) and did not decline or choose
  // "End without saving". Everything else drops the transcript and the
  // answers without any request. pagehide, a closed room and in-app
  // navigation all come through here with no options.
  const finish = useCallback(
    async (
      options: {
        summary?: string;
        discard?: boolean;
        delayMs?: number;
      } = {},
    ) => {
      const { summary = "", discard = false, delayMs = 0 } = options;
      if (discard) discarding.current = true;
      const current = live.current;
      if (finishing.current || !current) return;
      finishing.current = true;
      if (delayMs > 0) await new Promise((done) => setTimeout(done, delayMs));
      await connection.current?.disconnect().catch(() => undefined);
      connection.current = null;
      live.current = null;
      if (discarding.current || !current.consented) {
        const declinedByVoice = current.declined;
        current.answers.length = 0;
        current.transcript.clear();
        if (mounted.current) {
          setLines([]);
          setAnswerCount(0);
          setPhase({
            name: "ended",
            outcome: {
              kind: declinedByVoice ? "declined" : "discarded",
              handoffFiled: handoffFiled.current,
            },
          });
        }
        return;
      }
      const transcript = current.transcript.list();
      if (!transcript.length && !current.answers.length) {
        setPhase({ name: "ended", outcome: { kind: "empty" } });
        return;
      }
      const { session } = current;
      const note = buildDraftNote({
        clientName: current.clientName,
        conversationId: session.conversation_id,
        audience: session.audience,
        startedAt: current.startedAt,
        summary,
        answers: current.answers,
        transcript,
      });
      await saveDraft(note, {
        audience: session.audience,
        clientId: session.client_id,
        conversationId: session.conversation_id,
        workspace,
      });
    },
    [saveDraft, workspace],
  );

  // Leaving the page (or the view) mid-call ends it the same way: a consented
  // call still files its draft (requests use keepalive), anything else is dropped.
  const finishRef = useRef(finish);
  useEffect(() => {
    finishRef.current = finish;
  }, [finish]);
  useEffect(() => {
    mounted.current = true;
    const onLeave = () => void finishRef.current();
    window.addEventListener("pagehide", onLeave);
    return () => {
      mounted.current = false;
      window.removeEventListener("pagehide", onLeave);
      onLeave();
    };
  }, []);

  const begin = async () => {
    if (!selectedClient) return;
    setPhase({ name: "starting" });
    setLines([]);
    setAnswerCount(0);
    setMuted(false);
    setAudioLevel(0);
    setAgentSpeaking(false);
    finishing.current = false;
    discarding.current = false;
    handoffFiled.current = false;
    declinedByPerson.current = false;
    let session: VoiceSession;
    try {
      session = await deps.start(selectedClient.id);
    } catch (error) {
      setPhase({
        name: "error",
        message:
          error instanceof VoiceStartError
            ? error.message
            : "Could not start the conversation. Try again.",
      });
      return;
    }
    if (!mounted.current) return; // left the view before the token came back: no microphone
    const answers: KickoffAnswer[] = [];
    const transcript = new TranscriptStore();
    live.current = {
      session,
      // Pressing Start on the notice is the consent. Momo also asks out loud.
      consented: true,
      declined: false,
      clientName: selectedClient.name,
      startedAt: new Date().toISOString(),
      answers,
      transcript,
    };
    const handlers = createToolHandlers({
      audience: session.audience,
      clientId: session.client_id,
      conversationId: session.conversation_id,
      workspace,
      answers,
      onAnswer: () => setAnswerCount(answers.length),
      isDeclined: () => declinedByPerson.current,
      onHandoffFiled: () => {
        handoffFiled.current = true;
      },
      onEndRequested: (summary, declined) => {
        if (declined) declinedByPerson.current = true;
        if (declined && live.current) {
          live.current.consented = false;
          live.current.declined = true;
        }
        void finish({
          summary,
          discard: declined,
          delayMs: deps.endDelayMs,
        });
      },
    });
    let opened: VoiceConnection;
    try {
      opened = await deps.connect(session, {
        handlers,
        onTranscript: (line) => {
          if (declinedByPerson.current) return;
          const priorPersonLines = transcript
            .list()
            .filter(
              (item) => item.speaker === "person" && item.id !== line.id,
            ).length;
          if (isVerbalConsentDecline(line, priorPersonLines)) {
            declinedByPerson.current = true;
            discarding.current = true;
            if (live.current) {
              live.current.consented = false;
              live.current.declined = true;
              live.current.answers.length = 0;
              live.current.transcript.clear();
            }
            setLines([]);
            setAnswerCount(0);
            void finish({ discard: true, delayMs: 0 });
            return;
          }
          transcript.upsert(line);
          setLines(transcript.list());
        },
        onAudioLevel: (level) => {
          if (mounted.current) setAudioLevel(level);
        },
        onAgentSpeaking: (speaking) => {
          if (mounted.current) setAgentSpeaking(speaking);
        },
        onDisconnected: () => void finish(),
      });
    } catch (error) {
      live.current = null;
      setPhase({
        name: "error",
        message:
          error instanceof Error && error.name === "MicrophoneError"
            ? MIC_MESSAGE
            : "Could not connect to the voice service. Try again.",
      });
      return;
    }
    if (finishing.current) {
      // The call ended (or the view closed) while the microphone was opening.
      await opened.disconnect().catch(() => undefined);
      return;
    }
    connection.current = opened;
    setPhase({ name: "live", session });
  };

  const declineBeforeStart = () => {
    // Nothing has been requested yet: no token, no microphone, no transcript.
    setLines([]);
    setAnswerCount(0);
    setPhase({ name: "ended", outcome: { kind: "not_started" } });
  };

  const dropUnsaved = () => {
    setPhase({
      name: "ended",
      outcome: { kind: "discarded", handoffFiled: handoffFiled.current },
    });
  };

  const toggleMute = async () => {
    const next = !muted;
    await connection.current?.setMuted(next).catch(() => undefined);
    setMuted(next);
  };

  if (phase.name === "checking") return null;
  if (phase.name === "off") {
    if (!canDraft) return null;
    return (
      <p
        className="text-muted-foreground mb-5 text-sm"
        data-testid="talk-to-momo-off"
      >
        Talk to Momo is not turned on for this workspace.
      </p>
    );
  }
  if (!clients.length) return null;

  return (
    <section
      aria-labelledby="talk-to-momo-title"
      className="bg-card mb-5 rounded-lg border p-4"
      data-testid="talk-to-momo"
    >
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0">
          <h2 id="talk-to-momo-title" className="text-base font-semibold">
            Talk to Momo
          </h2>
          <p className="text-muted-foreground text-sm">
            Answer kickoff questions live with the Momo Video &amp; Voice Agent.
          </p>
        </div>
        {phase.name === "live" && <StatusTag tone="active">Live</StatusTag>}
      </div>

      {(phase.name === "ready" || phase.name === "ended") && (
        <div className="mt-3 flex flex-col gap-3">
          <div
            className="bg-muted rounded p-3 text-sm"
            data-testid="talk-to-momo-notice"
          >
            <p>{CONSENT_NOTICE}</p>
            <p className="text-muted-foreground mt-1">
              Your microphone stays off until you press Start. If you would
              rather not, press Not now and nothing is recorded or saved.
            </p>
          </div>
          <div className="flex flex-wrap items-end gap-3">
            {clients.length > 1 && (
              <label className="flex min-w-48 flex-col gap-1 text-sm">
                Client
                <select
                  className="bg-background min-h-11 rounded border p-2"
                  value={selectedClient?.id ?? ""}
                  onChange={(event) => setClientId(event.target.value)}
                >
                  {clients.map((client) => (
                    <option key={client.id} value={client.id}>
                      {client.name}
                    </option>
                  ))}
                </select>
              </label>
            )}
            <Button onClick={() => void begin()}>Start</Button>
            <Button variant="outline" onClick={declineBeforeStart}>
              Not now
            </Button>
          </div>
        </div>
      )}

      {phase.name === "starting" && (
        <div className="mt-3">
          <WorkingState label="Connecting to Momo" />
        </div>
      )}

      {phase.name === "saving" && (
        <div className="mt-3">
          <WorkingState label="Saving the conversation" />
        </div>
      )}

      {phase.name === "error" && (
        <div className="mt-3">
          <ErrorState
            message={phase.message}
            action={
              <Button
                variant="outline"
                onClick={() => setPhase({ name: "ready" })}
              >
                Try again
              </Button>
            }
          />
        </div>
      )}

      {phase.name === "ended" && (
        <div className="mt-3" role="status">
          {phase.outcome.kind === "saved" && (
            <p className="text-sm">
              {phase.outcome.target === "engagement_note"
                ? "Saved as a draft kickoff note for the account manager. Nothing was sent."
                : "Saved as a draft for your account manager to review. Nothing was sent."}
            </p>
          )}
          {phase.outcome.kind === "declined" && (
            <p className="text-sm">
              {phase.outcome.handoffFiled
                ? HANDOFF_SENT_NOTE
                : "You chose not to continue, so nothing was saved."}
            </p>
          )}
          {phase.outcome.kind === "not_started" && (
            <p className="text-sm">
              No conversation was started, the microphone stayed off and nothing
              was saved.
            </p>
          )}
          {phase.outcome.kind === "discarded" && (
            <p className="text-sm">
              {phase.outcome.handoffFiled
                ? HANDOFF_SENT_NOTE
                : "The conversation ended without saving. Nothing was saved."}
            </p>
          )}
          {phase.outcome.kind === "empty" && (
            <p className="text-sm">Nothing was said, so nothing was saved.</p>
          )}
          {phase.outcome.kind === "save_failed" && (
            <ErrorState
              message="The conversation was not saved."
              detail="Keep this page open and try again."
              action={(() => {
                const { note, context } = phase.outcome;
                return (
                  <div className="flex flex-wrap gap-2">
                    <Button
                      variant="outline"
                      onClick={() => void saveDraft(note, context)}
                    >
                      Try saving again
                    </Button>
                    <Button variant="outline" onClick={dropUnsaved}>
                      Discard
                    </Button>
                  </div>
                );
              })()}
            />
          )}
        </div>
      )}

      {phase.name === "live" && (
        <div className="mt-3 flex flex-col gap-3">
          <MomoVideoStage
            clientName={selectedClient?.name ?? ""}
            speaking={agentSpeaking}
            audioLevel={audioLevel}
            muted={muted}
            latestCaption={lines[lines.length - 1]?.text}
            answerCount={answerCount}
          />
          <p className="bg-muted rounded p-3 text-sm">
            {phase.session.consent}
          </p>
          <div className="flex flex-wrap items-center gap-2">
            <Button
              variant="outline"
              aria-pressed={muted}
              onClick={() => void toggleMute()}
            >
              {muted ? "Unmute" : "Mute"}
            </Button>
            <Button variant="destructive" onClick={() => void finish()}>
              End call
            </Button>
            <Button
              variant="outline"
              onClick={() => void finish({ discard: true })}
            >
              End without saving
            </Button>
            <span className="text-muted-foreground text-sm">
              {answerCount === 1
                ? "1 answer in the draft"
                : `${answerCount} answers in the draft`}
            </span>
          </div>
          <div
            role="log"
            aria-live="polite"
            aria-label="Live transcript"
            className="max-h-72 overflow-y-auto rounded border p-3 text-sm"
          >
            {lines.length === 0 ? (
              <p className="text-muted-foreground">
                Momo will start talking in a moment.
              </p>
            ) : (
              lines.map((line) => (
                <p
                  key={line.id}
                  className={line.final ? "" : "text-muted-foreground"}
                >
                  <span className="font-medium">
                    {line.speaker === "momo" ? "Momo" : "You"}:
                  </span>{" "}
                  {line.text}
                </p>
              ))
            )}
          </div>
        </div>
      )}
    </section>
  );
}
