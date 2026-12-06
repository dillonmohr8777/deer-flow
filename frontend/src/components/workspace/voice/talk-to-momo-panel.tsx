"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import {
  ErrorState,
  StatusTag,
  WorkingState,
} from "@/components/workspace/page-body";
import type { ConnectOptions, VoiceConnection } from "@/core/voice/connect";
import {
  buildDraftNote,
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
  | { kind: "declined" }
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

  const connection = useRef<VoiceConnection | null>(null);
  const finishing = useRef(false);
  const live = useRef<{
    session: VoiceSession;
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

  const finish = useCallback(
    async (summary = "", consentDeclined = false, delayMs = 0) => {
      const current = live.current;
      if (finishing.current || !current) return;
      finishing.current = true;
      if (delayMs > 0) await new Promise((done) => setTimeout(done, delayMs));
      await connection.current?.disconnect().catch(() => undefined);
      connection.current = null;
      live.current = null;
      if (consentDeclined) {
        setPhase({ name: "ended", outcome: { kind: "declined" } });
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

  // Leaving the page mid-call still files the draft (requests use keepalive).
  const finishRef = useRef(finish);
  useEffect(() => {
    finishRef.current = finish;
  }, [finish]);
  useEffect(() => {
    const onLeave = () => void finishRef.current();
    window.addEventListener("pagehide", onLeave);
    return () => {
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
    finishing.current = false;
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
    const answers: KickoffAnswer[] = [];
    const transcript = new TranscriptStore();
    live.current = {
      session,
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
      onEndRequested: (summary, declined) =>
        void finish(summary, declined, deps.endDelayMs),
    });
    try {
      connection.current = await deps.connect(session, {
        handlers,
        onTranscript: (line) => {
          transcript.upsert(line);
          setLines(transcript.list());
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
    setPhase({ name: "live", session });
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
            Answer kickoff questions out loud. Momo is an AI assistant. The
            conversation is transcribed for your account manager, and the audio
            is not recorded.
          </p>
        </div>
        {phase.name === "live" && <StatusTag tone="active">Live</StatusTag>}
      </div>

      {(phase.name === "ready" || phase.name === "ended") && (
        <div className="mt-3 flex flex-wrap items-end gap-3">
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
          <Button onClick={() => void begin()}>
            {phase.name === "ended"
              ? "Start another conversation"
              : "Talk to Momo"}
          </Button>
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
              <Button variant="outline" onClick={() => void begin()}>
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
              You chose not to continue, so nothing was saved.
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
                  <Button
                    variant="outline"
                    onClick={() => void saveDraft(note, context)}
                  >
                    Try saving again
                  </Button>
                );
              })()}
            />
          )}
        </div>
      )}

      {phase.name === "live" && (
        <div className="mt-3 flex flex-col gap-3">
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
