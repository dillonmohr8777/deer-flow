import { runInNewContext } from "node:vm";

import { afterEach, beforeEach, describe, expect, it, rs } from "@rstest/core";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";

import { MayaLivingAvatar } from "@/components/workspace/voice/maya-living-avatar";
import {
  WorkspaceVoiceDrawer,
  workspaceVoiceWsURL,
} from "@/components/workspace/voice/workspace-voice-agent";
import {
  AUDIO_CAPTURE_WORKLET_NAME,
  AUDIO_CAPTURE_WORKLET_SOURCE,
  downsampleTo16kPcm16WithRms,
  LocalBargeInDetector,
  pickLowLatencyScriptBufferSize,
  shouldAutoReconnectVoiceClose,
  TurnLatencyTracker,
  VOICE_BARGE_IN_CONSECUTIVE_FRAMES,
  VOICE_FRAME_SAMPLES_16K,
  VOICE_SPEAKING_TAIL_MS,
  VOICE_TARGET_FRAME_MS,
} from "@/core/voice/voice";

class InteractiveFakeWebSocket {
  static OPEN = 1;
  static CLOSED = 3;
  static instances: InteractiveFakeWebSocket[] = [];

  url: string;
  binaryType = "blob";
  readyState = InteractiveFakeWebSocket.OPEN;
  sentText: string[] = [];
  sentBinary: ArrayBuffer[] = [];
  closed = false;
  onmessage: ((event: MessageEvent) => void) | null = null;
  onerror: ((event: Event) => void) | null = null;
  onclose: ((event: CloseEvent) => void) | null = null;

  constructor(url: string) {
    this.url = url;
    InteractiveFakeWebSocket.instances.push(this);
  }

  send(data: string | ArrayBuffer) {
    if (data instanceof ArrayBuffer) {
      this.sentBinary.push(data);
    } else {
      this.sentText.push(data);
    }
  }

  close(code = 1000) {
    this.closed = true;
    this.readyState = InteractiveFakeWebSocket.CLOSED;
    this.onclose?.({ code } as CloseEvent);
  }

  emitJson(payload: unknown) {
    this.onmessage?.(
      new MessageEvent("message", { data: JSON.stringify(payload) }),
    );
  }

  emitBinary(bytes: Uint8Array) {
    const buf = bytes.slice().buffer;
    this.onmessage?.(new MessageEvent("message", { data: buf }));
  }
}

type FakeSourceNode = {
  buffer: unknown;
  onended: (() => void) | null;
  connect: ReturnType<typeof rs.fn>;
  start: ReturnType<typeof rs.fn>;
  stop: ReturnType<typeof rs.fn>;
};

class LowLatencyFakeAudioContext {
  static created: LowLatencyFakeAudioContext[] = [];
  static createdOptions: (AudioContextOptions | undefined)[] = [];

  state: AudioContextState = "running";
  currentTime = 1.0;
  sampleRate: number;
  destination = {};
  sources: FakeSourceNode[] = [];
  processorBufferSizes: number[] = [];
  processorCallback:
    | ((ev: { inputBuffer: { getChannelData: (ch: number) => Float32Array } }) => void)
    | null = null;
  gainValues: number[] = [];

  constructor(options?: AudioContextOptions) {
    this.sampleRate = options?.sampleRate ?? 48_000;
    LowLatencyFakeAudioContext.created.push(this);
    LowLatencyFakeAudioContext.createdOptions.push(options);
  }

  async resume() {
    this.state = "running";
  }

  async close() {
    this.state = "closed";
  }

  createAnalyser() {
    return {
      fftSize: 256,
      frequencyBinCount: 128,
      connect: rs.fn(),
      getByteTimeDomainData: (arr: Uint8Array) => arr.fill(128),
    };
  }

  createGain() {
    const gain = { value: 1 };
    const gainValues = this.gainValues;
    return {
      gain: new Proxy(gain, {
        set(target, prop, value: number) {
          if (prop === "value") gainValues.push(value);
          target.value = value;
          return true;
        },
      }),
      connect: rs.fn(),
      disconnect: rs.fn(),
    };
  }

  createMediaStreamSource() {
    return { connect: rs.fn(), disconnect: rs.fn() };
  }

  createScriptProcessor(bufferSize: number) {
    this.processorBufferSizes.push(bufferSize);
    const setCallback = (
      cb:
        | ((ev: {
            inputBuffer: { getChannelData: (ch: number) => Float32Array };
          }) => void)
        | null,
    ) => {
      this.processorCallback = cb;
    };
    return {
      set onaudioprocess(
        cb:
          | ((ev: {
              inputBuffer: { getChannelData: (ch: number) => Float32Array };
            }) => void)
          | null,
      ) {
        setCallback(cb);
      },
      connect: rs.fn(),
      disconnect: rs.fn(),
    };
  }

  createBuffer(_ch: number, len: number, sr: number) {
    const data = new Float32Array(len);
    return {
      duration: len / sr,
      getChannelData: () => data,
    };
  }

  createBufferSource(): FakeSourceNode {
    const src: FakeSourceNode = {
      buffer: null,
      onended: null,
      connect: rs.fn(),
      start: rs.fn(),
      stop: rs.fn(),
    };
    this.sources.push(src);
    return src;
  }
}

function makeSineWave(
  length: number,
  sampleRate: number,
  freqHz: number,
  amplitude: number,
): Float32Array {
  const out = new Float32Array(length);
  for (let i = 0; i < length; i++) {
    out[i] = amplitude * Math.sin((2 * Math.PI * freqHz * i) / sampleRate);
  }
  return out;
}

function makePcm24kChunk(sampleCount = 480): Uint8Array {
  const int16 = new Int16Array(sampleCount);
  for (let i = 0; i < sampleCount; i++) {
    int16[i] = Math.round(0.45 * 32767 * Math.sin((2 * Math.PI * 300 * i) / 24_000));
  }
  return new Uint8Array(int16.buffer);
}

const originalWebSocket = globalThis.WebSocket;
const originalFetch = globalThis.fetch;
const originalAudioContext = window.AudioContext;
const originalMediaDevices = navigator.mediaDevices;

beforeEach(() => {
  InteractiveFakeWebSocket.instances = [];
  LowLatencyFakeAudioContext.created = [];
  LowLatencyFakeAudioContext.createdOptions = [];
  globalThis.WebSocket =
    InteractiveFakeWebSocket as unknown as typeof WebSocket;
  (window as unknown as { AudioContext: unknown }).AudioContext =
    LowLatencyFakeAudioContext;
  globalThis.fetch = rs.fn(async () =>
    new Response(JSON.stringify({ toolkits: [] }), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    }),
  ) as typeof fetch;
});

afterEach(() => {
  cleanup();
  globalThis.WebSocket = originalWebSocket;
  globalThis.fetch = originalFetch;
  window.AudioContext = originalAudioContext;
  Object.defineProperty(navigator, "mediaDevices", {
    configurable: true,
    value: originalMediaDevices,
  });
});

describe("Voice responsiveness primitives", () => {
  it("targets snappy 20-32ms audio capture framing instead of legacy 4096-sample chunks", () => {
    expect(VOICE_TARGET_FRAME_MS).toBeLessThanOrEqual(40);
    expect(VOICE_FRAME_SAMPLES_16K).toBe(512);
    expect(VOICE_SPEAKING_TAIL_MS).toBeLessThanOrEqual(60);

    // 16kHz -> 512 samples (32ms); 48kHz -> 1024 samples (21.3ms); never sluggish 4096.
    expect(pickLowLatencyScriptBufferSize(16_000)).toBe(512);
    expect(pickLowLatencyScriptBufferSize(48_000)).toBe(1024);
    expect(pickLowLatencyScriptBufferSize(96_000)).toBe(2048);

    const wave48k = makeSineWave(1024, 48_000, 440, 0.3);
    const frame = downsampleTo16kPcm16WithRms(wave48k, 48_000);
    // 1024 @ 48kHz -> 341 @ 16kHz -> 682 bytes (21.3ms PCM16 LE)
    expect(frame.pcm.byteLength).toBe(341 * 2);
    expect(frame.rms).toBeGreaterThan(0.18);
    expect(frame.zcr).toBeGreaterThan(0.03);
    expect(frame.zcr).toBeLessThan(0.12);

    const silence = downsampleTo16kPcm16WithRms(new Float32Array(1024), 48_000);
    expect(silence.rms).toBe(0);

    // Execute the inline AudioWorkletProcessor DSP source to prove valid syntax & 32ms (1024-byte) framing.
    type WorkletMsg = { pcm: ArrayBuffer; rms: number; zcr: number };
    type WorkletCtor = new () => { process: (inputs: Float32Array[][]) => boolean };
    const posted: WorkletMsg[] = [];
    let registeredName = "";
    let RegisteredProc: WorkletCtor | null = null;
    class BaseAudioWorkletProcessor {
      port = {
        postMessage: (msg: WorkletMsg) => {
          posted.push(msg);
        },
      };
    }
    runInNewContext(AUDIO_CAPTURE_WORKLET_SOURCE, {
      AudioWorkletProcessor: BaseAudioWorkletProcessor,
      sampleRate: 48_000,
      registerProcessor: (name: string, ctor: WorkletCtor) => {
        registeredName = name;
        RegisteredProc = ctor;
      },
      Int16Array,
      Math,
    });
    expect(registeredName).toBe(AUDIO_CAPTURE_WORKLET_NAME);
    expect(RegisteredProc).not.toBeNull();
    const proc = new RegisteredProc!();
    for (let q = 0; q < 12; q++) {
      const quantum = new Float32Array(128);
      for (let i = 0; i < 128; i++) {
        quantum[i] =
          0.25 * Math.sin((2 * Math.PI * 440 * (q * 128 + i)) / 48_000);
      }
      proc.process([[quantum]]);
    }
    expect(posted).toHaveLength(1);
    expect(posted[0]!.pcm.byteLength).toBe(VOICE_FRAME_SAMPLES_16K * 2);
    expect(posted[0]!.rms).toBeGreaterThan(0.16);
    expect(posted[0]!.zcr).toBeGreaterThan(0.04);
  });

  it("triggers local barge-in within 2 frames (<50ms) and ignores ambient room noise", () => {
    const detector = new LocalBargeInDetector();
    expect(VOICE_BARGE_IN_CONSECUTIVE_FRAMES).toBe(2);

    // Quiet room noise never triggers barge-in.
    for (let i = 0; i < 6; i++) {
      const r = detector.processFrame(0.008, 0.06, true, i * 21);
      expect(r.bargeIn).toBe(false);
    }

    // DC thump (zcr ~ 0) never false-triggers barge-in.
    expect(detector.processFrame(0.25, 0.0, true, 200).bargeIn).toBe(false);
    expect(detector.processFrame(0.25, 0.0, true, 221).bargeIn).toBe(false);

    // 2 consecutive speech frames (21ms apart -> <50ms) trigger immediate barge-in!
    const f1 = detector.processFrame(0.16, 0.055, true, 300);
    expect(f1.bargeIn).toBe(false);
    const f2 = detector.processFrame(0.18, 0.055, true, 321);
    expect(f2.bargeIn).toBe(true);

    // Local end-of-speech fires cleanly after 320ms silence while listening.
    expect(detector.processFrame(0.004, 0.02, false, 500).speechEnded).toBe(
      false,
    );
    expect(detector.processFrame(0.004, 0.02, false, 650).speechEnded).toBe(
      true,
    );
  });

  it("tracks Listening -> Thinking -> Speaking latency telemetry and bounded transient reconnects", () => {
    const tracker = new TurnLatencyTracker();
    expect(tracker.markLiveListening().turnState).toBe("listening");
    expect(tracker.markUserTurnSubmitted(1000).turnState).toBe("thinking");
    const spoken = tracker.markFirstAudioFrame(1285);
    expect(spoken.turnState).toBe("speaking");
    expect(spoken.lastTurnLatencyMs).toBe(285);
    const barged = tracker.markBargeInStopped(4);
    expect(barged.turnState).toBe("listening");
    expect(barged.lastBargeInStopMs).toBe(4);

    // Reconnects fast only on transient abnormal codes, never on normal/auth/user stop.
    expect(shouldAutoReconnectVoiceClose(1006, 0, false, false)).toBe(250);
    expect(shouldAutoReconnectVoiceClose(1011, 1, false, false)).toBe(750);
    expect(shouldAutoReconnectVoiceClose(1006, 2, false, false)).toBeNull();
    expect(shouldAutoReconnectVoiceClose(1000, 0, false, false)).toBeNull();
    expect(shouldAutoReconnectVoiceClose(undefined, 0, false, false)).toBeNull();
    expect(shouldAutoReconnectVoiceClose(4403, 0, false, false)).toBeNull();
    expect(shouldAutoReconnectVoiceClose(1006, 0, true, false)).toBeNull();
    expect(shouldAutoReconnectVoiceClose(1006, 0, false, true)).toBeNull();

    expect(workspaceVoiceWsURL(true, true)).toContain("binary_audio=1");
    expect(workspaceVoiceWsURL(false, true)).toContain("auto_greet=0");
  });
});

describe("WorkspaceVoiceDrawer live responsiveness, binary audio, and instant barge-in", () => {
  it("pre-warms interactive AudioContext + low-latency 1024-sample binary mic capture, performs <50ms local barge-in, and suppresses stale audio until server interrupted", async () => {
    const stopTrack = rs.fn();
    const fakeStream = Object.assign(new MediaStream(), {
      getTracks: () => [{ stop: stopTrack }],
    }) as unknown as MediaStream;
    const getUserMedia = rs.fn(async () => fakeStream);
    Object.defineProperty(navigator, "mediaDevices", {
      configurable: true,
      value: { getUserMedia },
    });

    render(
      <WorkspaceVoiceDrawer
        open={true}
        autoStart={false}
        workspaceName="Responsiveness Lab"
        onClose={() => undefined}
      />,
    );

    fireEvent.click(screen.getByTestId("workspace-voice-start"));

    // Mic pre-warming starts immediately on click BEFORE server sends `ready`.
    await waitFor(() => {
      expect(getUserMedia).toHaveBeenCalledTimes(1);
    });
    expect(LowLatencyFakeAudioContext.createdOptions[0]).toMatchObject({
      sampleRate: 24_000,
      latencyHint: "interactive",
    });

    const ws = InteractiveFakeWebSocket.instances[0]!;
    expect(ws.binaryType).toBe("arraybuffer");
    expect(ws.url).toContain("binary_audio=1");

    // Find the mic AudioContext (second AudioContext created, 48kHz default) and check low-latency buffer size.
    await waitFor(() => {
      expect(LowLatencyFakeAudioContext.created.length).toBeGreaterThanOrEqual(2);
    });
    const playCtx = LowLatencyFakeAudioContext.created[0]!;
    const micCtx = LowLatencyFakeAudioContext.created[1]!;
    expect(micCtx.processorBufferSizes).toEqual([1024]);
    expect(micCtx.gainValues).toContain(0);

    // Before `ready`, mic frames are safely gated and not sent early.
    const speechFrame = makeSineWave(1024, 48_000, 440, 0.25);
    act(() => {
      micCtx.processorCallback?.({
        inputBuffer: { getChannelData: () => speechFrame },
      });
    });
    expect(ws.sentBinary.length).toBe(0);

    // Server sends ready -> state becomes Listening and mic streams raw binary PCM16 frames.
    act(() => {
      ws.emitJson({ type: "ready", consent: "Hi, I'm Maya." });
    });
    await waitFor(() => {
      expect(screen.getByTestId("workspace-voice-turn-state").textContent).toBe(
        "Listening",
      );
    });

    // User sends a text prompt -> immediately flips to Thinking.
    const input = screen.getByTestId("workspace-voice-text-input");
    fireEvent.change(input, { target: { value: "Check my site speed" } });
    fireEvent.click(screen.getByTestId("workspace-voice-text-send"));
    await waitFor(() => {
      expect(screen.getByTestId("workspace-voice-turn-state").textContent).toBe(
        "Thinking",
      );
    });

    // Backend streams binary 24kHz PCM audio -> zero-copy playback starts, state flips to Speaking, latency readout renders!
    const pcm24k = makePcm24kChunk(480);
    act(() => {
      ws.emitBinary(pcm24k);
    });
    await waitFor(() => {
      expect(screen.getByTestId("workspace-voice-turn-state").textContent).toBe(
        "Speaking",
      );
      expect(screen.getByTestId("workspace-voice-latency")).toBeTruthy();
      expect(
        screen.getByTestId("maya-living-avatar").getAttribute("data-speaking"),
      ).toBe("true");
    });
    expect(playCtx.sources.length).toBe(1);
    const activeSource = playCtx.sources[0]!;

    // INSTANT BARGE-IN: user speaks 2 consecutive 21ms voiced frames while Maya is talking!
    const bargeStart = performance.now();
    act(() => {
      micCtx.processorCallback?.({
        inputBuffer: { getChannelData: () => speechFrame },
      });
      micCtx.processorCallback?.({
        inputBuffer: { getChannelData: () => speechFrame },
      });
    });
    const bargeElapsed = performance.now() - bargeStart;
    expect(bargeElapsed).toBeLessThan(50);

    // Active speaker buffer is stopped IMMEDIATELY, binary mic frames flowed, barge_in sent, avatar silenced!
    expect(activeSource.stop).toHaveBeenCalledTimes(1);
    expect(ws.sentBinary.length).toBe(2);
    expect(ws.sentBinary[0]!.byteLength).toBe(341 * 2);
    expect(ws.sentText.some((m) => m.includes('"type":"barge_in"'))).toBe(true);
    await waitFor(() => {
      expect(
        screen.getByTestId("maya-living-avatar").getAttribute("data-speaking"),
      ).toBe("false");
      expect(screen.getByTestId("workspace-voice-turn-state").textContent).toBe(
        "Listening",
      );
    });

    // Stale output_transcript AND stale in-flight audio arriving BEFORE server `interrupted`
    // must NOT clear barge-in suppression or leak interrupted audio back into playback!
    act(() => {
      ws.emitJson({
        type: "output_transcript",
        text: "stale trailing fragment from interrupted turn",
      });
      ws.emitBinary(pcm24k);
    });
    expect(playCtx.sources.length).toBe(1);

    // Server sends `interrupted`, clearing suppression -> new turn audio plays immediately!
    act(() => {
      ws.emitJson({ type: "interrupted" });
      ws.emitBinary(pcm24k);
    });
    expect(playCtx.sources.length).toBe(2);

    // Clicking Mute sends `audio_end` immediately to flush server VAD buffer.
    fireEvent.click(screen.getByTestId("workspace-voice-mute"));
    expect(ws.sentText.some((m) => m.includes('"type":"audio_end"'))).toBe(
      true,
    );
    expect(screen.getByTestId("workspace-voice-turn-state").textContent).toBe(
      "Muted",
    );
  });

  it("flips Speaking -> Listening immediately on turn_complete source end, shows live user transcript, and fast-reconnects on transient 1006 drop", async () => {
    render(
      <WorkspaceVoiceDrawer
        open={true}
        autoStart={false}
        workspaceName="Reconnect Lab"
        onClose={() => undefined}
      />,
    );

    fireEvent.click(screen.getByTestId("workspace-voice-start"));
    const ws1 = InteractiveFakeWebSocket.instances[0]!;
    const playCtx = LowLatencyFakeAudioContext.created[0]!;

    act(() => {
      ws1.emitJson({ type: "ready", consent: "Hi, I'm Maya." });
      ws1.emitJson({ type: "input_transcript", text: "Can you check Gmail" });
    });

    fireEvent.click(screen.getByTestId("workspace-voice-tab-transcript"));
    await waitFor(() => {
      expect(
        screen.getByTestId("workspace-voice-live-input").textContent,
      ).toContain("Can you check Gmail");
    });

    // Play audio + turn_complete -> ending the last source immediately resets speaking (0ms wait!).
    act(() => {
      ws1.emitBinary(makePcm24kChunk(480));
      ws1.emitJson({ type: "turn_complete" });
    });
    expect(playCtx.sources.length).toBe(1);
    act(() => {
      playCtx.sources[0]!.onended?.();
    });
    await waitFor(() => {
      expect(screen.getByTestId("workspace-voice-turn-state").textContent).toBe(
        "Listening",
      );
      expect(
        screen.getByTestId("maya-living-avatar").getAttribute("data-speaking"),
      ).toBe("false");
    });

    // Transient abnormal drop (1006) triggers fast bounded reconnect with auto_greet=0.
    act(() => {
      ws1.close(1006);
    });
    await waitFor(
      () => {
        expect(InteractiveFakeWebSocket.instances.length).toBe(2);
      },
      { timeout: 1000 },
    );
    const ws2 = InteractiveFakeWebSocket.instances[1]!;
    expect(ws2.url).toContain("auto_greet=0");
    expect(ws2.url).toContain("binary_audio=1");

    // Clean normal close (1000) does NOT reconnect loop.
    act(() => {
      ws2.emitJson({ type: "ready", consent: "Hi, I'm Maya." });
      ws2.close(1000);
    });
    await new Promise((r) => setTimeout(r, 320));
    expect(InteractiveFakeWebSocket.instances.length).toBe(2);
  });

  it("resets MayaLivingAvatar DOM speaking/viseme attributes immediately on barge-in and surfaces thinking state", () => {
    const { rerender } = render(
      <MayaLivingAvatar speaking={true} audioLevel={0.6} turnState="speaking" />,
    );
    const avatar = screen.getByTestId("maya-living-avatar");
    expect(avatar.getAttribute("data-speaking")).toBe("true");
    expect(avatar.getAttribute("data-turn-state")).toBe("speaking");

    // Instant barge-in reset to thinking/listening.
    rerender(
      <MayaLivingAvatar speaking={false} audioLevel={0} turnState="thinking" />,
    );
    expect(avatar.getAttribute("data-speaking")).toBe("false");
    expect(avatar.getAttribute("data-viseme")).toBe("SIL");
    expect(avatar.getAttribute("data-turn-state")).toBe("thinking");
  });
});
