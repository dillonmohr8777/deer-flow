import { beforeEach, describe, expect, it, rs } from "@rstest/core";

import {
  buildDraftNote,
  createToolHandlers,
  fetchVoiceEnabled,
  MAX_NOTE_CHARS,
  RPC_METHODS,
  RpcRefused,
  rpcEntry,
  saveConversationDraft,
  startVoiceSession,
  TranscriptStore,
  VoiceStartError,
} from "@/core/voice/voice";

const mocks = rs.hoisted(() => ({ fetch: rs.fn() }));
rs.mock("@/core/api/fetcher", () => ({ fetch: mocks.fetch }));
rs.mock("@/core/config", () => ({ getBackendBaseURL: () => "" }));

const json = (status: number, body: unknown = {}) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });

type Call = [string, RequestInit | undefined];
const calls = () => mocks.fetch.mock.calls as Call[];
const bodyOf = (call: Call) =>
  JSON.parse(call[1]?.body as string) as Record<string, unknown>;

const context = (overrides = {}) => ({
  audience: "client" as const,
  clientId: "client-a",
  conversationId: "conv123",
  workspace: "ws-synthetic",
  answers: [] as { question: string; answer: string }[],
  onEndRequested: rs.fn(),
  ...overrides,
});

beforeEach(() => {
  mocks.fetch.mockReset();
});

describe("starting a session", () => {
  it("reads the on or off status", async () => {
    mocks.fetch.mockResolvedValueOnce(json(200, { enabled: true }));
    expect(await fetchVoiceEnabled()).toBe(true);
    mocks.fetch.mockResolvedValueOnce(json(200, { enabled: false }));
    expect(await fetchVoiceEnabled()).toBe(false);
    mocks.fetch.mockResolvedValueOnce(json(401));
    expect(await fetchVoiceEnabled()).toBe(false);
    expect(calls()[0]![0]).toBe("/api/voice/session");
  });

  it.each([
    [404, "disabled"],
    [403, "forbidden"],
    [401, "forbidden"],
    [503, "not_configured"],
    [500, "failed"],
  ])("maps %s to %s", async (status, kind) => {
    mocks.fetch.mockResolvedValueOnce(json(status));
    const error = await startVoiceSession("client-a").catch((e: unknown) => e);
    expect(error).toBeInstanceOf(VoiceStartError);
    expect((error as VoiceStartError).kind).toBe(kind);
    expect(bodyOf(calls()[0]!)).toEqual({ client_id: "client-a" });
  });

  it("maps a network failure to failed", async () => {
    mocks.fetch.mockRejectedValueOnce(new TypeError("offline"));
    await expect(startVoiceSession("client-a")).rejects.toMatchObject({
      kind: "failed",
    });
  });
});

describe("agent tools run in the browser", () => {
  it("exposes only read and draft methods", () => {
    const handlers = createToolHandlers(context());
    expect(Object.keys(handlers).sort()).toEqual([...RPC_METHODS].sort());
    for (const word of ["send", "approve", "publish", "delete", "email"])
      expect(RPC_METHODS.some((name) => name.includes(word))).toBe(false);
  });

  it("trims the engagement to questions and whether each is answered", async () => {
    mocks.fetch.mockResolvedValueOnce(
      json(200, {
        client_id: "client-a",
        owner_email: "owner@example.test",
        kickoff: {
          objective: "Grow synthetic bookings",
          questions: [
            { id: "q-1", text: "Which service?", answer: "Private words" },
            { id: "q-2", text: "Who approves?", answer: null },
          ],
        },
      }),
    );
    const result = await createToolHandlers(context())["momo.get_engagement"](
      {},
    );
    expect(calls()[0]![0]).toBe("/api/engagements/client-a");
    expect(JSON.stringify(result)).not.toContain("Private words");
    expect(JSON.stringify(result)).not.toContain("owner@example.test");
    expect(result).toMatchObject({
      ok: true,
      data: {
        kickoff: {
          objective: "Grow synthetic bookings",
          questions: [
            { id: "q-1", answer: "answered" },
            { id: "q-2", answer: null },
          ],
        },
      },
    });
  });

  it("reports a refused or missing endpoint as not ok", async () => {
    const handlers = createToolHandlers(context());
    mocks.fetch.mockResolvedValueOnce(json(403));
    expect(await handlers["momo.get_report_summary"]({})).toEqual({
      ok: false,
      status: 403,
    });
    mocks.fetch.mockRejectedValueOnce(new TypeError("offline"));
    expect(await handlers["momo.get_engagement"]({})).toEqual({
      ok: false,
      status: 0,
    });
  });

  it("validates the week before reading a weekly preview", async () => {
    const handlers = createToolHandlers(context());
    for (const week of [0, 261, 2.5, "3"])
      expect(
        await handlers["momo.get_weekly_update_preview"]({ week }),
      ).toEqual({ ok: false, status: 422 });
    expect(mocks.fetch).not.toHaveBeenCalled();
    mocks.fetch.mockResolvedValueOnce(json(200, { headline: "Synthetic" }));
    await handlers["momo.get_weekly_update_preview"]({ week: 4 });
    expect(calls()[0]![0]).toBe("/api/weekly-updates/client-a/preview?week=4");
  });

  it("keeps kickoff answers in the draft without any request", async () => {
    const ctx = context();
    const handlers = createToolHandlers(ctx);
    expect(
      await handlers["momo.record_kickoff_answer"]({
        question: "Which service?",
        answer: "  Spring\ncleanups ",
      }),
    ).toEqual({ ok: true, saved: "draft" });
    expect(ctx.answers).toEqual([
      { question: "Which service?", answer: "Spring cleanups" },
    ]);
    expect(
      await handlers["momo.record_kickoff_answer"]({
        question: "",
        answer: "x",
      }),
    ).toEqual({ ok: false, status: 422 });
    expect(mocks.fetch).not.toHaveBeenCalled();
  });

  it("files a handoff as a request in the account manager inbox", async () => {
    mocks.fetch.mockResolvedValueOnce(json(201, { id: "thread-1" }));
    const result = await createToolHandlers(context())["momo.request_human"]({
      reason: "Wants to change the budget",
    });
    expect(result).toEqual({ ok: true, request_id: "thread-1" });
    const [url, init] = calls()[0]!;
    expect(url).toBe("/api/client-portal/threads");
    expect(init?.headers).toMatchObject({
      "X-Portal-Workspace": "ws-synthetic",
    });
    expect(bodyOf(calls()[0]!)).toMatchObject({
      client_id: "client-a",
      submission_key: "voice-human-conv123",
      subject: "Talk to Momo: please reach out",
    });
    mocks.fetch.mockResolvedValueOnce(json(403));
    expect(
      await createToolHandlers(context())["momo.request_human"]({}),
    ).toEqual({ ok: false, status: 503 });
  });

  it("refuses a handoff once the person declined, and files nothing", async () => {
    const onHandoffFiled = rs.fn();
    const result = await createToolHandlers(
      context({ isDeclined: () => true, onHandoffFiled }),
    )["momo.request_human"]({ reason: "Call me" });
    expect(result).toMatchObject({ ok: false, status: 403 });
    expect(typeof (result as { error?: unknown }).error).toBe("string");
    expect(mocks.fetch).not.toHaveBeenCalled();
    expect(onHandoffFiled).not.toHaveBeenCalled();
  });

  it("reports a filed handoff, and only a filed one", async () => {
    const onHandoffFiled = rs.fn();
    mocks.fetch.mockResolvedValueOnce(json(403));
    await createToolHandlers(context({ onHandoffFiled }))["momo.request_human"](
      {},
    );
    expect(onHandoffFiled).not.toHaveBeenCalled();
    mocks.fetch.mockResolvedValueOnce(json(201, { id: "t" }));
    await createToolHandlers(
      context({ isDeclined: () => false, onHandoffFiled }),
    )["momo.request_human"]({});
    expect(onHandoffFiled).toHaveBeenCalledTimes(1);
  });

  it("passes end_call to the panel", async () => {
    const ctx = context();
    await createToolHandlers(ctx)["momo.end_call"]({
      summary: "Talked about goals",
      consent_declined: true,
    });
    expect(ctx.onEndRequested).toHaveBeenCalledWith("Talked about goals", true);
  });
});

describe("rpc entry", () => {
  const handler = rs.fn(async () => ({ ok: true }));

  it("only answers the agent participant", async () => {
    const entry = rpcEntry(handler, (id) => id === "agent-1");
    await expect(
      entry({ callerIdentity: "someone-else", payload: "{}" }),
    ).rejects.toBeInstanceOf(RpcRefused);
    expect(handler).not.toHaveBeenCalled();
    expect(await entry({ callerIdentity: "agent-1", payload: "" })).toBe(
      '{"ok":true}',
    );
  });

  it.each(["not json", "[]", "3"])("refuses payload %s", async (payload) => {
    const entry = rpcEntry(handler, () => true);
    await expect(
      entry({ callerIdentity: "agent-1", payload }),
    ).rejects.toMatchObject({ code: 400 });
  });
});

describe("transcript and draft", () => {
  it("updates a segment in place", () => {
    const store = new TranscriptStore();
    store.upsert({ id: "s1", speaker: "momo", text: "Hi", final: false });
    store.upsert({ id: "s2", speaker: "person", text: "Hello", final: true });
    store.upsert({ id: "s1", speaker: "momo", text: "Hi there", final: true });
    store.upsert({ id: "s3", speaker: "person", text: "  ", final: true });
    expect(store.list().map((line) => line.text)).toEqual([
      "Hi there",
      "Hello",
    ]);
  });

  const draft = {
    clientName: "Synthetic Alpha",
    conversationId: "conv123",
    audience: "client" as const,
    startedAt: "2026-01-01T00:00:00.000Z",
    summary: "Goals covered",
    answers: [{ question: "Which service?", answer: "Cleanups" }],
    transcript: [
      { id: "1", speaker: "momo" as const, text: "Hi", final: true },
      { id: "2", speaker: "person" as const, text: "Hello", final: true },
    ],
  };

  it("labels the note as a draft and says nothing was sent", () => {
    const note = buildDraftNote(draft);
    expect(note).toContain("draft for account manager review");
    expect(note).toContain("nothing was sent to anyone");
    expect(note).toContain("No audio was stored");
    expect(note).toContain("Momo: Hi\nClient: Hello");
    expect(note).toContain("- Q: Which service?\n  A: Cleanups");
    expect(buildDraftNote({ ...draft, audience: "staff" })).toContain(
      "Team member: Hello",
    );
  });

  it("trims long transcripts to fit the save targets", () => {
    const transcript = Array.from({ length: 400 }, (_, index) => ({
      id: String(index),
      speaker: "person" as const,
      text: "words ".repeat(20),
      final: true,
    }));
    const note = buildDraftNote({ ...draft, transcript });
    expect(note.length).toBeLessThanOrEqual(MAX_NOTE_CHARS);
    expect(note.endsWith("(transcript trimmed to fit)")).toBe(true);
  });
});

describe("saving the conversation", () => {
  const save = (audience: "client" | "staff") =>
    saveConversationDraft(
      {
        audience,
        clientId: "client-a",
        conversationId: "conv123",
        workspace: "ws-synthetic",
      },
      "note text",
    );

  it("staff conversations become an engagement kickoff note", async () => {
    mocks.fetch.mockResolvedValueOnce(json(201, { id: "note-1" }));
    expect(await save("staff")).toBe("engagement_note");
    expect(calls()[0]![0]).toBe("/api/engagements/client-a/kickoff/notes");
    expect(bodyOf(calls()[0]!)).toEqual({ text: "note text" });
  });

  it.each([403, 404, 405, 503])(
    "falls back to a portal request when the notes API answers %s",
    async (status) => {
      mocks.fetch
        .mockResolvedValueOnce(json(status))
        .mockResolvedValueOnce(json(201, { id: "thread-1" }));
      expect(await save("staff")).toBe("portal_request");
      expect(calls()[1]![0]).toBe("/api/client-portal/threads");
    },
  );

  it("client conversations become one idempotent portal request", async () => {
    mocks.fetch.mockResolvedValue(json(201, { id: "thread-1" }));
    expect(await save("client")).toBe("portal_request");
    expect(await save("client")).toBe("portal_request");
    expect(calls()).toHaveLength(2);
    const keys = calls().map((call) => bodyOf(call).submission_key);
    expect(keys).toEqual(["voice-note-conv123", "voice-note-conv123"]);
    expect(calls()[0]![1]?.headers).toMatchObject({
      "X-Portal-Workspace": "ws-synthetic",
    });
    expect(calls()[0]![1]?.keepalive).toBe(true);
  });

  it("throws when nothing could be saved", async () => {
    mocks.fetch.mockResolvedValueOnce(json(500));
    await expect(save("client")).rejects.toThrow("could not be saved");
  });
});
