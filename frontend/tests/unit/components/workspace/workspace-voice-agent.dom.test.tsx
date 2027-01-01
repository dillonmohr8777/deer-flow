import { afterEach, beforeEach, describe, expect, it, rs } from "@rstest/core";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";

import {
  buildWorkspaceVoiceChatBrief,
  WorkspaceVoiceDrawer,
  WorkspaceVoiceTrigger,
} from "@/components/workspace/voice/workspace-voice-agent";

class FakeWebSocket {
  static OPEN = 1;
  static CLOSED = 3;
  static instances: FakeWebSocket[] = [];

  url: string;
  readyState = FakeWebSocket.OPEN;
  sent: string[] = [];
  closed = false;
  onmessage: ((event: MessageEvent) => void) | null = null;
  onerror: ((event: Event) => void) | null = null;
  onclose: ((event: CloseEvent) => void) | null = null;

  constructor(url: string) {
    this.url = url;
    FakeWebSocket.instances.push(this);
  }

  send(data: string) {
    this.sent.push(data);
  }

  close() {
    this.closed = true;
    this.readyState = FakeWebSocket.CLOSED;
    this.onclose?.(new Event("close") as CloseEvent);
  }

  emitJson(payload: unknown) {
    this.onmessage?.(
      new MessageEvent("message", { data: JSON.stringify(payload) }),
    );
  }
}

const originalWebSocket = globalThis.WebSocket;
const originalFetch = globalThis.fetch;

beforeEach(() => {
  globalThis.fetch = rs.fn(async () =>
    new Response(JSON.stringify({ toolkits: [] }), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    }),
  ) as typeof fetch;
});

afterEach(() => {
  cleanup();
  FakeWebSocket.instances = [];
  globalThis.WebSocket = originalWebSocket;
  globalThis.fetch = originalFetch;
});

describe("WorkspaceVoiceAgent inside MomoBot Max chat", () => {
  it("renders trigger and streams live workspace state, transcript, and brief into chat", async () => {
    globalThis.WebSocket = FakeWebSocket as unknown as typeof WebSocket;
    const onSendToChat = rs.fn();
    const onToggle = rs.fn();

    render(
      <div>
        <WorkspaceVoiceTrigger open={true} live={false} onToggle={onToggle} />
        <WorkspaceVoiceDrawer
          open={true}
          autoStart={false}
          workspaceName="Synthetic Sandbox"
          onClose={() => undefined}
          onSendToChat={onSendToChat}
        />
      </div>,
    );

    expect(screen.getByTestId("workspace-voice-trigger")).toBeTruthy();
    fireEvent.click(screen.getByTestId("workspace-voice-start"));

    expect(FakeWebSocket.instances.length).toBe(1);
    const ws = FakeWebSocket.instances[0]!;
    expect(ws.url).toContain("/api/workspace-voice/live");

    ws.emitJson({
      type: "state_update",
      state: {
        workspace_id: "org-1",
        workspace_name: "Synthetic Sandbox",
        projects: [
          {
            id: "p1",
            name: "Launch Hub",
            document_count: 2,
            documents: [{ id: "d1", name: "brand-kit.md" }],
          },
        ],
        approvals: [],
        buffer_connected: true,
        buffer_drafts: [
          {
            id: "draft-1",
            status: "draft",
            text: "Local spotlight draft",
            created_at: "2026-12-08",
          },
        ],
        answers: [
          {
            question: "Primary service vertical?",
            answer: "Home service contractors",
            recorded_at: "08:30:00 UTC",
          },
        ],
        weekly_preview: null,
        handoffs: [],
      },
    });
    ws.emitJson({
      type: "ready",
      voice: "Puck",
      workspace_id: "org-1",
      workspace_name: "Synthetic Sandbox",
      consent: "Hi, I'm Momo, an AI assistant.",
    });
    ws.emitJson({
      type: "output_transcript",
      text: "Your Buffer GBP draft is ready for approval.",
    });
    ws.emitJson({ type: "turn_complete" });

    await waitFor(() => {
      expect(screen.getByTestId("workspace-voice-phase").textContent).toBe(
        "Live",
      );
    });
    expect(
      screen.getAllByText(/Your Buffer GBP draft is ready for approval/).length,
    ).toBeGreaterThanOrEqual(1);

    fireEvent.click(screen.getByTestId("workspace-voice-send-to-chat"));
    expect(onSendToChat).toHaveBeenCalledTimes(1);
    const brief = onSendToChat.mock.calls[0]?.[0] as string;
    expect(brief).toContain("Synthetic Sandbox");
    expect(brief).toContain("Home service contractors");
    expect(brief).toContain("Buffer GBP drafts staged (unpublished): 1");
  });

  it("closes active socket when drawer open prop toggles false", async () => {
    globalThis.WebSocket = FakeWebSocket as unknown as typeof WebSocket;

    const { rerender } = render(
      <WorkspaceVoiceDrawer
        open={true}
        autoStart={false}
        workspaceName="Synthetic Sandbox"
        onClose={() => undefined}
      />,
    );

    fireEvent.click(screen.getByTestId("workspace-voice-start"));
    const ws = FakeWebSocket.instances[0]!;
    ws.emitJson({ type: "ready", consent: "Hi, I'm Momo." });

    await waitFor(() => {
      expect(screen.getByTestId("workspace-voice-phase").textContent).toBe(
        "Live",
      );
    });

    rerender(
      <WorkspaceVoiceDrawer
        open={false}
        workspaceName="Synthetic Sandbox"
        onClose={() => undefined}
      />,
    );
    expect(ws.closed).toBe(true);
  });

  it("withdraws consent, clears handoffs, disables Send brief, and notes prior Buffer drafts", async () => {
    globalThis.WebSocket = FakeWebSocket as unknown as typeof WebSocket;
    const onSendToChat = rs.fn();

    render(
      <WorkspaceVoiceDrawer
        open={true}
        autoStart={false}
        workspaceName="Synthetic Sandbox"
        onClose={() => undefined}
        onSendToChat={onSendToChat}
      />,
    );

    fireEvent.click(screen.getByTestId("workspace-voice-start"));
    const ws = FakeWebSocket.instances[0]!;
    ws.emitJson({
      type: "state_update",
      state: {
        workspace_id: "org-1",
        workspace_name: "Synthetic Sandbox",
        projects: [],
        approvals: [],
        buffer_connected: true,
        buffer_drafts: [],
        answers: [],
        weekly_preview: null,
        handoffs: [
          {
            topic: "Pricing question",
            reason: "Custom package",
            status: "Queued",
            created_at: "08:30:00 UTC",
          },
        ],
      },
    });
    ws.emitJson({
      type: "tool_event",
      name: "stage_buffer_gbp_draft",
      result: { ok: true, live_buffer: true, status: "draft" },
    });
    ws.emitJson({ type: "ready", consent: "Hi, I'm Momo." });

    await waitFor(() => {
      expect(screen.getByTestId("workspace-voice-phase").textContent).toBe(
        "Live",
      );
    });

    const input = screen.getByTestId("workspace-voice-text-input");
    fireEvent.change(input, { target: { value: "I do not consent" } });
    fireEvent.click(screen.getByTestId("workspace-voice-text-send"));

    await waitFor(() => {
      expect(screen.getByTestId("workspace-voice-phase").textContent).toBe(
        "Consent withdrawn",
      );
    });
    expect(ws.closed).toBe(true);
    expect(ws.sent).toEqual([]);
    const sendBtn = screen.getByTestId<HTMLButtonElement>(
      "workspace-voice-send-to-chat",
    );
    expect(sendBtn.disabled).toBe(true);
    expect(
      screen.getByText(/any Buffer draft already staged stays unpublished/i),
    ).toBeTruthy();
  });

  it("renders always-on living mini avatar mode and expands back to center stage", () => {
    const onModeChange = rs.fn();
    render(
      <WorkspaceVoiceDrawer
        open={true}
        autoStart={false}
        mode="mini"
        workspaceName="Synthetic Sandbox"
        accountIntro={{
          project_count: 2,
          project_names: [],
          document_count: 12,
          pending_approvals_count: 3,
          buffer_connected: true,
        }}
        onModeChange={onModeChange}
        onClose={() => undefined}
      />,
    );
    expect(screen.getByTestId("workspace-voice-mini")).toBeTruthy();
    expect(screen.getByTestId("maya-living-avatar")).toBeTruthy();
    fireEvent.click(screen.getByTestId("workspace-voice-expand"));
    expect(onModeChange).toHaveBeenCalledWith("center");
  });

  it("clears the absolute h-12 chat header in center-stage mode so Start live voice is unobstructed", () => {
    render(
      <WorkspaceVoiceDrawer
        open={true}
        autoStart={false}
        mode="center"
        workspaceName="Synthetic Sandbox"
        onClose={() => undefined}
      />,
    );
    const drawer = screen.getByTestId("workspace-voice-drawer");
    expect(drawer.className).toContain("mt-14");
  });

  it("renders real moving Maya idle and speaking videos plus interactive 6-step setup concierge", () => {
    const onSendToChat = rs.fn();
    const onModeChange = rs.fn();
    render(
      <WorkspaceVoiceDrawer
        open={true}
        autoStart={false}
        mode="center"
        workspaceName="Synthetic Sandbox Pt 2"
        accountIntro={{
          project_count: 1,
          project_names: [],
          document_count: 12,
          pending_approvals_count: 2,
          buffer_connected: true,
          integration_steps_total: 6,
          integration_steps_ready: 3,
        }}
        onSendToChat={onSendToChat}
        onModeChange={onModeChange}
        onClose={() => undefined}
      />,
    );
    expect(screen.getByTestId("maya-video-idle")).toBeTruthy();
    expect(screen.getByTestId("maya-lipsync-canvas")).toBeTruthy();
    expect(
      screen.getByTestId("maya-living-avatar").getAttribute("data-lipsync-mode"),
    ).toBe("studio-flow-viseme");
    expect(screen.getByTestId("integration-step-brand_profile")).toBeTruthy();
    expect(screen.getByTestId("integration-step-business_email")).toBeTruthy();
    expect(screen.getByTestId("integration-step-domain_hosting")).toBeTruthy();
    expect(
      screen.getByTestId("integration-step-google_business_profile"),
    ).toBeTruthy();

    fireEvent.click(screen.getByTestId("integration-step-run-business_email"));
    expect(onSendToChat).toHaveBeenCalledTimes(1);
    expect(onSendToChat.mock.calls[0]?.[0]).toContain("Business Email");
    expect(onModeChange).toHaveBeenCalledWith("mini");

    // Verify video error fallback degrades cleanly to poster portrait mode
    fireEvent.error(screen.getByTestId("maya-video-idle"));
    expect(
      screen.getByTestId("maya-living-avatar").getAttribute("data-render-mode"),
    ).toBe("poster");
  });

  it("propagates Maya-queued setup actions over WebSocket and executes them in MomoBot Max", async () => {
    globalThis.WebSocket = FakeWebSocket as unknown as typeof WebSocket;
    const onSendToChat = rs.fn();
    const onModeChange = rs.fn();

    render(
      <WorkspaceVoiceDrawer
        open={true}
        autoStart={false}
        mode="center"
        workspaceName="Synthetic Sandbox Pt 2"
        onSendToChat={onSendToChat}
        onModeChange={onModeChange}
        onClose={() => undefined}
      />,
    );

    fireEvent.click(screen.getByTestId("workspace-voice-start"));
    const ws = FakeWebSocket.instances[0]!;
    ws.emitJson({
      type: "state_update",
      state: {
        workspace_id: "org-pt2",
        workspace_name: "Synthetic Sandbox Pt 2",
        projects: [],
        approvals: [],
        buffer_connected: true,
        buffer_drafts: [],
        answers: [],
        weekly_preview: null,
        handoffs: [],
        pending_setup_actions: [
          {
            step_id: "domain_hosting",
            title: "Domain & Website Hosting",
            chat_prompt: "Show our GoDaddy to Cloudflare DNS checklist read-only.",
            created_at: "10:55:00 UTC",
          },
        ],
      },
    });
    ws.emitJson({ type: "ready", consent: "Hi, I'm Maya." });

    await waitFor(() => {
      expect(screen.getByTestId("workspace-voice-pending-setup")).toBeTruthy();
    });
    fireEvent.click(screen.getByTestId("workspace-voice-run-queued-setup"));
    expect(onSendToChat).toHaveBeenCalledTimes(1);
    expect(onSendToChat.mock.calls[0]?.[0]).toContain("Domain & Website Hosting");
    expect(onModeChange).toHaveBeenCalledWith("mini");
  });

  it("formats a plain-English workspace chat brief without em dashes", () => {
    const brief = buildWorkspaceVoiceChatBrief(
      "Synthetic Workspace",
      {
        workspace_id: "org-1",
        workspace_name: "Synthetic Workspace",
        projects: [],
        approvals: [],
        buffer_connected: true,
        buffer_drafts: [],
        answers: [
          {
            question: "Target counties?",
            answer: "Philadelphia and Main Line",
            recorded_at: "08:31:00 UTC",
          },
        ],
        weekly_preview: null,
        handoffs: [],
      },
      [],
    );
    expect(brief).toContain("Philadelphia and Main Line");
    expect(brief).not.toContain("\u2014");
  });

  it("auto-starts live voice unmuted on open by default without clicking Start and does not reconnect loop on close", async () => {
    globalThis.WebSocket = FakeWebSocket as unknown as typeof WebSocket;

    render(
      <WorkspaceVoiceDrawer
        open={true}
        workspaceName="Synthetic AutoStart Workspace"
        onClose={() => undefined}
      />,
    );

    await waitFor(() => {
      expect(FakeWebSocket.instances.length).toBe(1);
    });
    const ws = FakeWebSocket.instances[0]!;
    expect(ws.url).toContain("/api/workspace-voice/live");
    expect(ws.url).not.toContain("auto_greet=0");

    ws.emitJson({ type: "ready", consent: "Hi, I'm Maya.", auto_greet: true });
    await waitFor(() => {
      expect(screen.getByTestId("workspace-voice-phase").textContent).toBe(
        "Live",
      );
    });
    // Must start unmuted (button offers "Mute", not "Unmute")
    expect(screen.getByTestId("workspace-voice-mute").textContent).toContain(
      "Mute",
    );
    expect(screen.getByTestId("momo-share-screen")).toBeTruthy();

    // If the server closes the socket, it must NOT enter an infinite reconnect loop.
    ws.close();
    await waitFor(() => {
      expect(screen.getByTestId("workspace-voice-phase").textContent).toBe(
        "Always On",
      );
    });
    expect(FakeWebSocket.instances.length).toBe(1);
  });

  it("renders all 8 Google OAuth connectors + PageSpeed/DNS cards and opens opaque OAuth handle on Connect", async () => {
    globalThis.WebSocket = FakeWebSocket as unknown as typeof WebSocket;
    const originalOpen = window.open;
    const openSpy = rs.fn(
      (_url?: string | URL, _target?: string, _features?: string) =>
        ({}) as Window,
    );
    window.open = openSpy;

    globalThis.fetch = rs.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url =
        typeof input === "string"
          ? input
          : input instanceof URL
            ? input.href
            : input.url;
      if (url.includes("/api/integrations/status")) {
        return new Response(
          JSON.stringify({
            toolkits: [
              { toolkit: "gmail", connected: true, connectable: false, reason: null },
              { toolkit: "googleads", connected: false, connectable: true, reason: null },
              { toolkit: "google_analytics", connected: false, connectable: true, reason: null },
            ],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.includes("/api/integrations/connect") && init?.method === "POST") {
        return new Response(
          JSON.stringify({
            handle: "opaque-handle-1234",
            toolkit: "googleads",
            expires_at: "2026-12-08T19:00:00Z",
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      return new Response("{}", { status: 404 });
    }) as typeof fetch;

    try {
      render(
        <WorkspaceVoiceDrawer
          open={true}
          workspaceName="Synthetic Google Hub"
          accountIntro={{
            project_count: 1,
            project_names: [],
            document_count: 6,
            pending_approvals_count: 0,
            buffer_connected: true,
          }}
          onClose={() => undefined}
        />,
      );

      await waitFor(() => {
        expect(FakeWebSocket.instances.length).toBe(1);
      });
      const ws = FakeWebSocket.instances[0]!;
      ws.emitJson({
        type: "state_update",
        state: {
          workspace_id: "org-g",
          workspace_name: "Synthetic Google Hub",
          projects: [],
          approvals: [],
          buffer_connected: true,
          buffer_drafts: [],
          google_audit: {
            ok: true,
            url: "https://preview.example.com/",
            strategy: "mobile",
            scores: { performance: 100, seo: 66 },
            vitals: { lcp: "0.8 s" },
            noindex_detected: true,
            safe_browsing: { available: true, safe: true, matches_count: 0 },
            note: "Staged preview uses noindex until go-live.",
          },
          dns_check: {
            ok: true,
            domain: "example.com",
            dns_changed: false,
            dns_provider: "GoDaddy",
            google_workspace_mx: true,
            mx_records: ["1 smtp.google.com."],
            ns_records: ["ns11.domaincontrol.com."],
            a_records: [],
            spf_present: true,
            dmarc_present: true,
          },
          pending_google_connects: [
            {
              toolkit: "googleads",
              label: "Google Ads",
              reason: "Track conversion leads from Search campaigns.",
              created_at: "18:40:00 UTC",
            },
          ],
          answers: [],
          weekly_preview: null,
          handoffs: [],
        },
      });
      ws.emitJson({ type: "ready", consent: "Hi, I'm Maya." });

      await waitFor(() => {
        expect(screen.getByTestId("workspace-voice-pending-google")).toBeTruthy();
      });

      fireEvent.click(screen.getByTestId("workspace-voice-tab-google"));
      await waitFor(() => {
        expect(screen.getByTestId("workspace-voice-google-panel")).toBeTruthy();
        expect(screen.getByTestId("workspace-voice-google-audit")).toBeTruthy();
        expect(screen.getByTestId("workspace-voice-dns-check")).toBeTruthy();
        expect(screen.getByTestId("google-connect-googleads")).toBeTruthy();
      });

      fireEvent.click(screen.getByTestId("google-connect-googleads"));
      await waitFor(() => {
        expect(openSpy).toHaveBeenCalledTimes(1);
      });
      expect(String(openSpy.mock.calls[0]?.[0] ?? "")).toContain(
        "/api/integrations/connect/opaque-handle-1234/open",
      );
    } finally {
      window.open = originalOpen;
    }
  });

  it("buffers 60+ chunks across suspended AudioContext + turn_complete and drains all on unlock without drops", async () => {
    globalThis.WebSocket = FakeWebSocket as unknown as typeof WebSocket;
    const originalAudioContext = window.AudioContext;
    let startedSources = 0;

    class SuspendedFakeAudioContext {
      state: AudioContextState = "suspended";
      currentTime = 0;
      destination = {};
      private allowResume = false;

      unlockNow() {
        this.allowResume = true;
      }

      async resume() {
        if (this.allowResume) {
          this.state = "running";
        }
      }

      async close() {
        this.state = "closed";
      }

      createAnalyser() {
        return {
          fftSize: 256,
          frequencyBinCount: 128,
          connect: () => undefined,
          getByteTimeDomainData: () => undefined,
        };
      }

      createBuffer(_ch: number, len: number, sr: number) {
        const data = new Float32Array(len);
        return {
          duration: len / sr,
          getChannelData: () => data,
        };
      }

      createBufferSource() {
        return {
          buffer: null as unknown,
          onended: null as (() => void) | null,
          connect: () => undefined,
          start: () => {
            startedSources += 1;
          },
          stop: () => undefined,
        };
      }
    }

    let createdCtx: SuspendedFakeAudioContext | null = null;
    (window as unknown as { AudioContext: unknown }).AudioContext = function () {
      createdCtx = new SuspendedFakeAudioContext();
      return createdCtx;
    };

    try {
      render(
        <WorkspaceVoiceDrawer
          open={true}
          workspaceName="Autoplay Shield Test"
          onClose={() => undefined}
        />,
      );

      await waitFor(() => {
        expect(FakeWebSocket.instances.length).toBe(1);
      });
      const ws = FakeWebSocket.instances[0]!;
      ws.emitJson({ type: "ready", consent: "Hi, I'm Maya." });

      // Push 60 PCM chunks (more than old 48-chunk cap!) + turn_complete while AudioContext is still suspended.
      const pcmChunk = btoa("\x00\x01\x00\x01\x00\x01\x00\x01");
      for (let i = 0; i < 60; i++) {
        ws.emitJson({ type: "audio", data: pcmChunk });
      }
      ws.emitJson({ type: "turn_complete" });

      await waitFor(() => {
        expect(screen.getByTestId("momo-unlock-audio")).toBeTruthy();
      });
      expect(startedSources).toBe(0);

      // Simulate user tap unlocking browser audio -> all 60 buffered chunks must play!
      (createdCtx as SuspendedFakeAudioContext | null)?.unlockNow();
      fireEvent.click(screen.getByTestId("momo-unlock-audio"));

      await waitFor(() => {
        expect(startedSources).toBe(60);
      });
      expect(screen.queryByTestId("momo-unlock-audio")).toBeNull();
    } finally {
      window.AudioContext = originalAudioContext;
    }
  });

  it("immediately stops active screen-share MediaStream tracks when user clicks End call", async () => {
    globalThis.WebSocket = FakeWebSocket as unknown as typeof WebSocket;
    const stopTrackSpy = rs.fn();
    const fakeTrack = {
      stop: stopTrackSpy,
      addEventListener: rs.fn(),
      removeEventListener: rs.fn(),
    };
    const fakeStream = new MediaStream();
    fakeStream.getTracks = () => [fakeTrack as unknown as MediaStreamTrack];
    fakeStream.getVideoTracks = () => [fakeTrack as unknown as MediaStreamTrack];

    const origMediaDevices = navigator.mediaDevices;
    Object.defineProperty(navigator, "mediaDevices", {
      configurable: true,
      value: {
        getDisplayMedia: rs.fn(async () => fakeStream),
        getUserMedia: undefined,
      },
    });

    try {
      render(
        <WorkspaceVoiceDrawer
          open={true}
          workspaceName="Screen Share Cleanup Test"
          onClose={() => undefined}
        />,
      );

      await waitFor(() => {
        expect(FakeWebSocket.instances.length).toBe(1);
      });
      const ws = FakeWebSocket.instances[0]!;
      ws.emitJson({ type: "ready", consent: "Hi, I'm Maya." });

      await waitFor(() => {
        expect(screen.getByTestId("workspace-voice-phase").textContent).toBe(
          "Live",
        );
      });

      fireEvent.click(screen.getByTestId("momo-share-screen"));
      await waitFor(() => {
        expect(screen.getByTestId("momo-screen-preview")).toBeTruthy();
      });

      fireEvent.click(screen.getByTestId("workspace-voice-end"));
      await waitFor(() => {
        expect(stopTrackSpy).toHaveBeenCalled();
        expect(screen.queryByTestId("momo-screen-preview")).toBeNull();
      });
    } finally {
      Object.defineProperty(navigator, "mediaDevices", {
        configurable: true,
        value: origMediaDevices,
      });
    }
  });
});
