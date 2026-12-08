import { afterEach, describe, expect, it, rs } from "@rstest/core";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";

import {
  isVerbalConsentDecline,
  TalkToMomoPanel,
  type VoiceDeps,
} from "@/components/workspace/voice/talk-to-momo-panel";
import {
  attachRemoteAudioMeter,
  type ConnectOptions,
} from "@/core/voice/connect";
import {
  CONSENT_NOTICE,
  VoiceStartError,
  type VoiceSession,
} from "@/core/voice/voice";

const mocks = rs.hoisted(() => ({ fetch: rs.fn() }));
rs.mock("@/core/api/fetcher", () => ({ fetch: mocks.fetch }));
rs.mock("@/core/config", () => ({ getBackendBaseURL: () => "" }));

const CONSENT =
  "Hi, I'm Momo, an AI assistant. This conversation is transcribed so your account manager can review it, and the audio is not recorded.";

const SESSION: VoiceSession = {
  url: "wss://livekit.example.test",
  token: "synthetic-token",
  room: "momo-voice-conv123",
  identity: "user-1",
  conversation_id: "conv123",
  client_id: "client-a",
  audience: "client",
  expires_at: "2026-01-01T00:10:00Z",
  consent: CONSENT,
};

const CLIENTS = [{ id: "client-a", name: "Synthetic Alpha" }];

function fakeDeps(overrides: Partial<VoiceDeps> = {}) {
  let options: ConnectOptions | undefined;
  const connection = {
    setMuted: rs.fn(async () => undefined),
    disconnect: rs.fn(async () => undefined),
  };
  const deps = {
    fetchEnabled: rs.fn(async () => true),
    start: rs.fn(async () => SESSION),
    connect: rs.fn(async (_session: VoiceSession, opts: ConnectOptions) => {
      options = opts;
      return connection;
    }),
    save: rs.fn(async () => "portal_request" as const),
    endDelayMs: 0,
    ...overrides,
  };
  return { deps, connection, options: () => options! };
}

async function startCall(deps: Partial<VoiceDeps>) {
  render(
    <TalkToMomoPanel
      clients={CLIENTS}
      workspace="ws-synthetic"
      canDraft={false}
      deps={deps}
    />,
  );
  fireEvent.click(await screen.findByRole("button", { name: "Start" }));
  await screen.findByText("Live");
}

afterEach(() => {
  cleanup();
  mocks.fetch.mockReset();
  mocks.fetch.mockImplementation(() =>
    Promise.reject(new Error("tests use injected deps")),
  );
});

describe("TalkToMomoPanel", () => {
  it("renders nothing for clients when voice is off", async () => {
    const { deps } = fakeDeps({ fetchEnabled: rs.fn(async () => false) });
    const { container } = render(
      <TalkToMomoPanel clients={CLIENTS} canDraft={false} deps={deps} />,
    );
    await waitFor(() => expect(deps.fetchEnabled).toHaveBeenCalled());
    expect(container.textContent).toBe("");
  });

  it("tells staff when voice is off", async () => {
    const { deps } = fakeDeps({ fetchEnabled: rs.fn(async () => false) });
    render(<TalkToMomoPanel clients={CLIENTS} canDraft deps={deps} />);
    expect(
      await screen.findByText(
        "Talk to Momo is not turned on for this workspace.",
      ),
    ).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Start" })).toBeNull();
  });

  it("runs a call: consent, live transcript, mute, end and save as a draft", async () => {
    const { deps, connection, options } = fakeDeps();
    await startCall(deps);
    expect(deps.start).toHaveBeenCalledWith("client-a");
    expect(screen.getByText(CONSENT)).toBeTruthy();

    act(() => {
      options().onTranscript({
        id: "s1",
        speaker: "momo",
        text: "Hi",
        final: false,
      });
      options().onTranscript({
        id: "s1",
        speaker: "momo",
        text: "Hi there",
        final: true,
      });
      options().onTranscript({
        id: "s2",
        speaker: "person",
        text: "Hello",
        final: true,
      });
    });
    const log = screen.getByRole("log", { name: "Live transcript" });
    expect(log.textContent).toContain("Momo: Hi there");
    expect(log.textContent).toContain("You: Hello");

    await act(async () => {
      await options().handlers["momo.record_kickoff_answer"]({
        question: "Which service?",
        answer: "Cleanups",
      });
    });
    expect(screen.getByText("1 answer in the draft")).toBeTruthy();

    const mute = screen.getByRole("button", { name: "Mute" });
    expect(mute.getAttribute("aria-pressed")).toBe("false");
    fireEvent.click(mute);
    const unmute = await screen.findByRole("button", { name: "Unmute" });
    expect(unmute.getAttribute("aria-pressed")).toBe("true");
    expect(connection.setMuted).toHaveBeenCalledWith(true);

    fireEvent.click(screen.getByRole("button", { name: "End call" }));
    expect(
      await screen.findByText(
        "Saved as a draft for your account manager to review. Nothing was sent.",
      ),
    ).toBeTruthy();
    expect(connection.disconnect).toHaveBeenCalledTimes(1);
    expect(deps.save).toHaveBeenCalledTimes(1);
    const [saveContext, note] = (
      deps.save as unknown as { mock: { calls: unknown[][] } }
    ).mock.calls[0] as unknown as [Record<string, unknown>, string];
    expect(saveContext).toEqual({
      audience: "client",
      clientId: "client-a",
      conversationId: "conv123",
      workspace: "ws-synthetic",
    });
    expect(note).toContain("Momo: Hi there\nClient: Hello");
    expect(note).toContain("- Q: Which service?\n  A: Cleanups");

    // The room closing afterwards does not save a second time.
    act(() => options().onDisconnected());
    expect(deps.save).toHaveBeenCalledTimes(1);
  });

  it("saves nothing when the person declines the notice", async () => {
    const { deps, options } = fakeDeps();
    await startCall(deps);
    act(() => {
      options().onTranscript({
        id: "s1",
        speaker: "person",
        text: "No thanks",
        final: true,
      });
    });
    await act(async () => {
      await options().handlers["momo.end_call"]({
        summary: "",
        consent_declined: true,
      });
    });
    expect(
      await screen.findByText(
        "You chose not to continue, so nothing was saved.",
      ),
    ).toBeTruthy();
    expect(deps.save).not.toHaveBeenCalled();
  });

  it("offers a retry when saving fails, with the same note", async () => {
    const save = rs
      .fn<VoiceDeps["save"]>()
      .mockRejectedValueOnce(new Error("offline"))
      .mockResolvedValueOnce("engagement_note");
    const { deps, options } = fakeDeps({ save });
    await startCall(deps);
    act(() => {
      options().onTranscript({
        id: "s1",
        speaker: "person",
        text: "Hello",
        final: true,
      });
    });
    act(() => options().onDisconnected());
    expect(
      await screen.findByText("The conversation was not saved."),
    ).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Try saving again" }));
    expect(
      await screen.findByText(
        "Saved as a draft kickoff note for the account manager. Nothing was sent.",
      ),
    ).toBeTruthy();
    expect(save.mock.calls[1]).toEqual(save.mock.calls[0]);
  });

  it("does not save an empty conversation", async () => {
    const { deps } = fakeDeps();
    await startCall(deps);
    fireEvent.click(screen.getByRole("button", { name: "End call" }));
    expect(
      await screen.findByText("Nothing was said, so nothing was saved."),
    ).toBeTruthy();
    expect(deps.save).not.toHaveBeenCalled();
  });

  it("shows why a call could not start", async () => {
    const { deps } = fakeDeps({
      start: rs.fn(async () => {
        throw new VoiceStartError(
          "forbidden",
          "Your account cannot start voice conversations here. Ask your account manager.",
        );
      }),
    });
    render(<TalkToMomoPanel clients={CLIENTS} canDraft={false} deps={deps} />);
    fireEvent.click(await screen.findByRole("button", { name: "Start" }));
    expect(
      await screen.findByText(
        "Your account cannot start voice conversations here. Ask your account manager.",
      ),
    ).toBeTruthy();
    expect(deps.connect).not.toHaveBeenCalled();
    // Trying again goes back to the notice instead of reopening the call.
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByTestId("talk-to-momo-notice")).toBeTruthy();
    expect(deps.start).toHaveBeenCalledTimes(1);
  });

  it("explains a blocked microphone", async () => {
    const micError = Object.assign(new Error("blocked"), {
      name: "MicrophoneError",
    });
    const { deps } = fakeDeps({
      connect: rs.fn(async () => {
        throw micError;
      }),
    });
    render(<TalkToMomoPanel clients={CLIENTS} canDraft={false} deps={deps} />);
    fireEvent.click(await screen.findByRole("button", { name: "Start" }));
    expect(await screen.findByText(/Allow microphone access/)).toBeTruthy();
  });

  it("lets staff pick which client the call is about", async () => {
    const { deps } = fakeDeps();
    render(
      <TalkToMomoPanel
        clients={[...CLIENTS, { id: "client-b", name: "Synthetic Beta" }]}
        canDraft
        deps={deps}
      />,
    );
    fireEvent.change(await screen.findByRole("combobox", { name: "Client" }), {
      target: { value: "client-b" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Start" }));
    await waitFor(() => expect(deps.start).toHaveBeenCalledWith("client-b"));
  });

  it("shows the AI and transcription notice with Start and Not now before anything starts", async () => {
    const { deps } = fakeDeps();
    render(<TalkToMomoPanel clients={CLIENTS} canDraft={false} deps={deps} />);
    const notice = await screen.findByTestId("talk-to-momo-notice");
    expect(notice.textContent).toContain(CONSENT_NOTICE);
    expect(CONSENT_NOTICE).toBe(CONSENT);
    expect(screen.getByRole("button", { name: "Start" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Not now" })).toBeTruthy();
    // No token, no microphone, nothing saved until Start is pressed.
    expect(deps.start).not.toHaveBeenCalled();
    expect(deps.connect).not.toHaveBeenCalled();
    expect(deps.save).not.toHaveBeenCalled();
  });

  it("stores nothing and never opens the microphone when the person declines before starting", async () => {
    const { deps } = fakeDeps();
    render(<TalkToMomoPanel clients={CLIENTS} canDraft={false} deps={deps} />);
    fireEvent.click(await screen.findByRole("button", { name: "Not now" }));
    expect(
      await screen.findByText(/microphone stayed off and nothing was saved/),
    ).toBeTruthy();
    // Leaving the page afterwards changes nothing either.
    act(() => {
      window.dispatchEvent(new Event("pagehide"));
    });
    cleanup();
    expect(deps.start).not.toHaveBeenCalled();
    expect(deps.connect).not.toHaveBeenCalled();
    expect(deps.save).not.toHaveBeenCalled();
  });

  it("End without saving ends the call and stores nothing, even if the room closes or the page is left afterwards", async () => {
    const { deps, connection, options } = fakeDeps();
    await startCall(deps);
    act(() => {
      options().onTranscript({
        id: "s1",
        speaker: "person",
        text: "Private details",
        final: true,
      });
    });
    await act(async () => {
      await options().handlers["momo.record_kickoff_answer"]({
        question: "Which service?",
        answer: "Cleanups",
      });
    });
    fireEvent.click(screen.getByRole("button", { name: "End without saving" }));
    expect(
      await screen.findByText(
        "The conversation ended without saving. Nothing was saved.",
      ),
    ).toBeTruthy();
    expect(connection.disconnect).toHaveBeenCalledTimes(1);
    expect(screen.queryByText(/Private details/)).toBeNull();
    act(() => options().onDisconnected());
    act(() => {
      window.dispatchEvent(new Event("pagehide"));
    });
    cleanup(); // in-app navigation unmounts the panel
    expect(deps.save).not.toHaveBeenCalled();
  });

  it("says the hand-off request was sent when the call ends without saving after one was filed", async () => {
    const { deps, options } = fakeDeps();
    await startCall(deps);
    mocks.fetch.mockResolvedValueOnce(
      new Response(JSON.stringify({ id: "thread-1" }), { status: 201 }),
    );
    await act(async () => {
      expect(
        await options().handlers["momo.request_human"]({ reason: "Call me" }),
      ).toMatchObject({ ok: true });
    });
    fireEvent.click(screen.getByRole("button", { name: "End without saving" }));
    expect(
      await screen.findByText(
        "Your request for a person was sent. Nothing else was saved.",
      ),
    ).toBeTruthy();
    expect(screen.queryByText(/Nothing was saved\./)).toBeNull();
    expect(deps.save).not.toHaveBeenCalled();
  });

  it("refuses a hand-off after a voice decline, files nothing and says nothing was saved", async () => {
    const { deps, options } = fakeDeps();
    await startCall(deps);
    mocks.fetch.mockClear();
    await act(async () => {
      await options().handlers["momo.end_call"]({
        summary: "",
        consent_declined: true,
      });
    });
    await act(async () => {
      expect(
        await options().handlers["momo.request_human"]({ reason: "Call me" }),
      ).toMatchObject({ ok: false, status: 403 });
    });
    expect(mocks.fetch).not.toHaveBeenCalled();
    expect(
      await screen.findByText(
        "You chose not to continue, so nothing was saved.",
      ),
    ).toBeTruthy();
    expect(deps.save).not.toHaveBeenCalled();
  });

  it("discards when Momo reports a no, even if the page is left during the closing delay", async () => {
    const { deps, options } = fakeDeps({ endDelayMs: 20 });
    await startCall(deps);
    act(() => {
      options().onTranscript({
        id: "s1",
        speaker: "person",
        text: "No thanks",
        final: true,
      });
    });
    await act(async () => {
      await options().handlers["momo.end_call"]({
        summary: "",
        consent_declined: true,
      });
    });
    act(() => {
      window.dispatchEvent(new Event("pagehide"));
    });
    cleanup();
    await new Promise((done) => setTimeout(done, 60));
    expect(deps.save).not.toHaveBeenCalled();
  });

  it("End without saving during Momo's closing delay still wins over the save", async () => {
    const { deps, options } = fakeDeps({ endDelayMs: 20 });
    await startCall(deps);
    act(() => {
      options().onTranscript({
        id: "s1",
        speaker: "person",
        text: "Hello",
        final: true,
      });
    });
    await act(async () => {
      await options().handlers["momo.end_call"]({
        summary: "Done",
        consent_declined: false,
      });
    });
    fireEvent.click(screen.getByRole("button", { name: "End without saving" }));
    expect(
      await screen.findByText(
        "The conversation ended without saving. Nothing was saved.",
      ),
    ).toBeTruthy();
    expect(deps.save).not.toHaveBeenCalled();
  });

  it("saves exactly one draft when a consented call ends normally, and when the page is left mid-call", async () => {
    const first = fakeDeps();
    await startCall(first.deps);
    act(() => {
      first.options().onTranscript({
        id: "s1",
        speaker: "person",
        text: "Hello",
        final: true,
      });
    });
    fireEvent.click(screen.getByRole("button", { name: "End call" }));
    await screen.findByText(/Saved as a draft/);
    act(() => first.options().onDisconnected());
    act(() => {
      window.dispatchEvent(new Event("pagehide"));
    });
    expect(first.deps.save).toHaveBeenCalledTimes(1);
    cleanup();

    const second = fakeDeps();
    await startCall(second.deps);
    act(() => {
      second.options().onTranscript({
        id: "s1",
        speaker: "person",
        text: "Hello",
        final: true,
      });
    });
    act(() => {
      window.dispatchEvent(new Event("pagehide"));
    });
    cleanup();
    await waitFor(() => expect(second.deps.save).toHaveBeenCalledTimes(1));
  });

  it("lets the person drop a conversation that could not be saved", async () => {
    const save = rs.fn<VoiceDeps["save"]>().mockRejectedValue(new Error("x"));
    const { deps, options } = fakeDeps({ save });
    await startCall(deps);
    act(() => {
      options().onTranscript({
        id: "s1",
        speaker: "person",
        text: "Hello",
        final: true,
      });
    });
    act(() => options().onDisconnected());
    fireEvent.click(await screen.findByRole("button", { name: "Discard" }));
    expect(
      await screen.findByText(
        "The conversation ended without saving. Nothing was saved.",
      ),
    ).toBeTruthy();
    expect(save).toHaveBeenCalledTimes(1);
  });

  it("renders the live Momo Video Agent stage, reacts to agent speech, and toggles local-only camera preview", async () => {
    const stopTrack = rs.fn();
    const fakeStream = Object.assign(new MediaStream(), {
      getTracks: () => [{ stop: stopTrack }],
    }) as unknown as MediaStream;
    const getUserMedia = rs.fn(async () => fakeStream);
    const originalMediaDevices = navigator.mediaDevices;
    Object.defineProperty(navigator, "mediaDevices", {
      configurable: true,
      value: { getUserMedia },
    });
    try {
      const { deps, options } = fakeDeps();
      await startCall(deps);

      const stage = screen.getByTestId("momo-video-stage");
      expect(stage.getAttribute("data-speaking")).toBe("false");

      act(() => {
        options().onAudioLevel?.(0.75);
        options().onAgentSpeaking?.(true);
        options().onTranscript({
          id: "s-cap",
          speaker: "momo",
          text: "Let us walk through your kickoff goals.",
          final: true,
        });
      });
      expect(stage.getAttribute("data-speaking")).toBe("true");
      expect(screen.getByTestId("momo-video-caption").textContent).toContain(
        "Let us walk through your kickoff goals.",
      );

      fireEvent.click(screen.getByRole("button", { name: "Camera on" }));
      await waitFor(() =>
        expect(screen.getByTestId("momo-local-camera")).toBeTruthy(),
      );
      expect(getUserMedia).toHaveBeenCalledWith({ video: true, audio: false });

      fireEvent.click(screen.getByRole("button", { name: "End call" }));
      await waitFor(() => expect(stopTrack).toHaveBeenCalled());
    } finally {
      Object.defineProperty(navigator, "mediaDevices", {
        configurable: true,
        value: originalMediaDevices,
      });
    }
  });

  it("latches verbal consent withdrawal deterministically in the browser even without a model end_call", async () => {
    const { deps, options } = fakeDeps();
    await startCall(deps);

    act(() => {
      options().onTranscript({
        id: "s-decline",
        speaker: "person",
        text: "Please do not transcribe this call.",
        final: true,
      });
    });

    // Late handoff and answer recording must both be refused once verbal decline has latched.
    const handoff = await options().handlers["momo.request_human"]({
      reason: "late request",
    });
    expect(handoff.ok).toBe(false);
    expect(handoff.status).toBe(403);

    const answer = await options().handlers["momo.record_kickoff_answer"]({
      question: "Goal?",
      answer: "Grow revenue",
    });
    expect(answer.ok).toBe(false);
    expect(answer.status).toBe(403);

    // Call ends immediately with declined message and saves nothing.
    expect(
      await screen.findByText(
        "You chose not to continue, so nothing was saved.",
      ),
    ).toBeTruthy();
    expect(deps.save).not.toHaveBeenCalled();
  });

  it("matches natural withdrawal phrases including curly apostrophes and opening no without breaking normal speech", async () => {
    const mustLatch: { text: string; prior: number }[] = [
      { text: "No, thanks.", prior: 0 },
      { text: "No, thank you.", prior: 0 },
      { text: "No.", prior: 0 },
      { text: "I withdraw my consent", prior: 2 },
      { text: "I revoke consent.", prior: 1 },
      { text: "I don\u2019t consent", prior: 1 },
      { text: "I don't want this recorded.", prior: 1 },
      { text: "I don't want to be transcribed.", prior: 1 },
      { text: "Stop the transcription.", prior: 1 },
      { text: "Do not keep a transcript of this.", prior: 1 },
      { text: "Delete this conversation.", prior: 1 },
    ];
    for (const item of mustLatch) {
      expect(
        isVerbalConsentDecline(
          { id: "id", speaker: "person", text: item.text, final: true },
          item.prior,
        ),
      ).toBe(true);
    }

    const mustNotLatch: {
      text: string;
      prior: number;
      speaker?: "person" | "momo";
      final?: boolean;
    }[] = [
      { text: "Don't save that date, use Tuesday instead.", prior: 1 },
      { text: "I decline that meeting time, try Thursday.", prior: 1 },
      { text: "Do not record the old phone number, it changed.", prior: 1 },
      { text: "No, thanks.", prior: 1 },
      { text: "Please do not transcribe this call.", prior: 0, final: false },
      {
        text: "I will not record this call.",
        prior: 0,
        speaker: "momo",
        final: true,
      },
    ];
    for (const item of mustNotLatch) {
      expect(
        isVerbalConsentDecline(
          {
            id: "id",
            speaker: item.speaker ?? "person",
            text: item.text,
            final: item.final ?? true,
          },
          item.prior,
        ),
      ).toBe(false);
    }

    // End-to-end check: normal mid-call correction still saves cleanly.
    const { deps, options } = fakeDeps();
    await startCall(deps);
    act(() => {
      options().onTranscript({
        id: "s1",
        speaker: "person",
        text: "Sounds good, let's get started.",
        final: true,
      });
      options().onTranscript({
        id: "s2",
        speaker: "person",
        text: "Don't save that date, use Tuesday instead.",
        final: true,
      });
    });
    fireEvent.click(screen.getByRole("button", { name: "End call" }));
    await screen.findByText(/Saved as a draft/);
    expect(deps.save).toHaveBeenCalledTimes(1);
  });

  it("stops local camera tracks on toggle-off, pagehide, and when getUserMedia resolves after unmount", async () => {
    const stopTrack1 = rs.fn();
    const stopTrackPageHide = rs.fn();
    const stopTrack2 = rs.fn();
    const fakeStream1 = Object.assign(new MediaStream(), {
      getTracks: () => [{ stop: stopTrack1 }],
    }) as unknown as MediaStream;
    const fakeStreamPageHide = Object.assign(new MediaStream(), {
      getTracks: () => [{ stop: stopTrackPageHide }],
    }) as unknown as MediaStream;
    let resolvePending: ((stream: MediaStream) => void) | null = null;
    const pendingPromise = new Promise<MediaStream>((resolve) => {
      resolvePending = resolve;
    });
    const fakeStream2 = Object.assign(new MediaStream(), {
      getTracks: () => [{ stop: stopTrack2 }],
    }) as unknown as MediaStream;
    const getUserMedia = rs
      .fn()
      .mockResolvedValueOnce(fakeStream1)
      .mockResolvedValueOnce(fakeStreamPageHide)
      .mockReturnValueOnce(pendingPromise);
    const originalMediaDevices = navigator.mediaDevices;
    Object.defineProperty(navigator, "mediaDevices", {
      configurable: true,
      value: { getUserMedia },
    });
    try {
      const { deps } = fakeDeps();
      await startCall(deps);

      // Toggle on, then toggle off -> track stops.
      fireEvent.click(screen.getByRole("button", { name: "Camera on" }));
      await waitFor(() =>
        expect(screen.getByRole("button", { name: "Camera off" })).toBeTruthy(),
      );
      fireEvent.click(screen.getByRole("button", { name: "Camera off" }));
      expect(stopTrack1).toHaveBeenCalledTimes(1);

      // Toggle on, then pagehide -> track stops.
      fireEvent.click(screen.getByRole("button", { name: "Camera on" }));
      await waitFor(() =>
        expect(screen.getByRole("button", { name: "Camera off" })).toBeTruthy(),
      );
      act(() => {
        window.dispatchEvent(new Event("pagehide"));
      });
      await waitFor(() => expect(stopTrackPageHide).toHaveBeenCalledTimes(1));

      // Re-start a live call, click twice synchronously while getUserMedia is pending ->
      // only one request, and resolving after unmount immediately stops the late stream's tracks.
      cleanup();
      const second = fakeDeps();
      await startCall(second.deps);
      const btn = screen.getByRole("button", { name: "Camera on" });
      fireEvent.click(btn);
      fireEvent.click(btn);
      expect(getUserMedia).toHaveBeenCalledTimes(3);

      cleanup();
      await act(async () => {
        resolvePending?.(fakeStream2);
        await pendingPromise;
      });
      expect(stopTrack2).toHaveBeenCalledTimes(1);
    } finally {
      Object.defineProperty(navigator, "mediaDevices", {
        configurable: true,
        value: originalMediaDevices,
      });
    }
  });

  it("resumes AudioContext, measures remote speech amplitude, and tears down cleanly in attachRemoteAudioMeter", () => {
    const resume = rs.fn(async () => undefined);
    const close = rs.fn(async () => undefined);
    const disconnect = rs.fn();
    let sampleValue = 200; // non-zero amplitude away from 128 center
    const analyser = {
      fftSize: 0,
      frequencyBinCount: 16,
      getByteTimeDomainData: (arr: Uint8Array) => {
        arr.fill(sampleValue);
      },
    };
    const fakeCtx = {
      resume,
      close,
      createMediaStreamSource: () => ({ connect: rs.fn(), disconnect }),
      createAnalyser: () => analyser,
    };
    const originalAudioContext = globalThis.AudioContext;
    const originalRaf = window.requestAnimationFrame;
    const originalCancelRaf = window.cancelAnimationFrame;
    let rafCallback: FrameRequestCallback | null = null;
    const cancelRaf = rs.fn();
    Object.defineProperty(globalThis, "AudioContext", {
      configurable: true,
      value: function MockAudioContext() {
        return fakeCtx;
      },
    });
    window.requestAnimationFrame = ((cb: FrameRequestCallback) => {
      rafCallback = cb;
      return 42;
    }) as typeof window.requestAnimationFrame;
    window.cancelAnimationFrame = cancelRaf;

    try {
      const levels: number[] = [];
      const speakingStates: boolean[] = [];
      const stop = attachRemoteAudioMeter({} as MediaStreamTrack, {
        onAudioLevel: (level) => levels.push(level),
        onAgentSpeaking: (speaking) => speakingStates.push(speaking),
      });
      expect(resume).toHaveBeenCalledTimes(1);
      expect(rafCallback).not.toBeNull();

      // Tick 1: loud audio -> speaking true, level > 0.5
      rafCallback!(0);
      expect(speakingStates.at(-1)).toBe(true);
      expect((levels.at(-1) ?? 0) > 0.5).toBe(true);

      // Tick 2: silence (128 center) -> speaking false, level 0
      sampleValue = 128;
      rafCallback!(16);
      expect(speakingStates.at(-1)).toBe(false);
      expect(levels.at(-1)).toBe(0);

      // Teardown cleans up rAF, AudioNode, and AudioContext.
      stop();
      expect(cancelRaf).toHaveBeenCalledWith(42);
      expect(disconnect).toHaveBeenCalledTimes(1);
      expect(close).toHaveBeenCalledTimes(1);
    } finally {
      Object.defineProperty(globalThis, "AudioContext", {
        configurable: true,
        value: originalAudioContext,
      });
      window.requestAnimationFrame = originalRaf;
      window.cancelAnimationFrame = originalCancelRaf;
    }
  });
});
