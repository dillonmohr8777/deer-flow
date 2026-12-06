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
  TalkToMomoPanel,
  type VoiceDeps,
} from "@/components/workspace/voice/talk-to-momo-panel";
import type { ConnectOptions } from "@/core/voice/connect";
import { VoiceStartError, type VoiceSession } from "@/core/voice/voice";

rs.mock("@/core/api/fetcher", () => ({
  fetch: () => Promise.reject(new Error("tests use injected deps")),
}));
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
  fireEvent.click(await screen.findByRole("button", { name: "Talk to Momo" }));
  await screen.findByText("Live");
}

afterEach(() => {
  cleanup();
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
    expect(screen.queryByRole("button", { name: "Talk to Momo" })).toBeNull();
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
    fireEvent.click(
      await screen.findByRole("button", { name: "Talk to Momo" }),
    );
    expect(
      await screen.findByText(
        "Your account cannot start voice conversations here. Ask your account manager.",
      ),
    ).toBeTruthy();
    expect(deps.connect).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Try again" })).toBeTruthy();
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
    fireEvent.click(
      await screen.findByRole("button", { name: "Talk to Momo" }),
    );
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
    fireEvent.click(screen.getByRole("button", { name: "Talk to Momo" }));
    await waitFor(() => expect(deps.start).toHaveBeenCalledWith("client-b"));
  });
});
