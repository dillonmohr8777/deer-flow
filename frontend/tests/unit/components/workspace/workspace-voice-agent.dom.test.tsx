import { afterEach, describe, expect, it, rs } from "@rstest/core";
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

afterEach(() => {
  cleanup();
  FakeWebSocket.instances = [];
  globalThis.WebSocket = originalWebSocket;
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
    ).toBe("musetalk-viseme");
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
});
