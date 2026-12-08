/**
 * The LiveKit side of Talk to Momo. Loaded only when a person presses the
 * button, so livekit-client stays out of the inbox bundle until it is used.
 */
import {
  type RemoteTrack,
  Room,
  RoomEvent,
  RpcError,
  Track,
} from "livekit-client";

import {
  RPC_METHODS,
  RpcRefused,
  rpcEntry,
  type createToolHandlers,
  type TranscriptLine,
  type VoiceSession,
} from "./voice";

export type VoiceConnection = {
  setMuted(muted: boolean): Promise<void>;
  disconnect(): Promise<void>;
};

export type ConnectOptions = {
  handlers: ReturnType<typeof createToolHandlers>;
  onTranscript: (line: TranscriptLine) => void;
  onDisconnected: () => void;
  onAudioLevel?: (level: number) => void;
  onAgentSpeaking?: (speaking: boolean) => void;
};

export class MicrophoneError extends Error {
  constructor() {
    super("Microphone access was blocked.");
    this.name = "MicrophoneError";
  }
}

/** Transcripts the agent publishes for both sides of the conversation. */
const TRANSCRIPTION_TOPIC = "lk.transcription";

/**
 * Attach a Web Audio AnalyserNode meter to a remote audio track to drive the
 * Momo stage's speaking indicator and equalizer. Purely visual; degrades
 * silently if Web Audio is unavailable or blocked.
 */
export function attachRemoteAudioMeter(
  mediaTrack: MediaStreamTrack | undefined,
  callbacks: {
    onAudioLevel?: (level: number) => void;
    onAgentSpeaking?: (speaking: boolean) => void;
  },
): () => void {
  if (!callbacks.onAudioLevel && !callbacks.onAgentSpeaking) {
    return () => undefined;
  }
  if (
    !mediaTrack ||
    typeof window === "undefined" ||
    typeof AudioContext === "undefined" ||
    typeof MediaStream === "undefined"
  ) {
    return () => undefined;
  }
  try {
    const ctx = new AudioContext();
    if (typeof ctx.resume === "function") {
      void ctx.resume().catch(() => undefined);
    }
    const source = ctx.createMediaStreamSource(new MediaStream([mediaTrack]));
    const analyser = ctx.createAnalyser();
    analyser.fftSize = 256;
    source.connect(analyser);
    const samples = new Uint8Array(analyser.frequencyBinCount);
    let rafId = 0;
    let stopped = false;
    let lastLevel = -1;
    let lastSpeaking: boolean | null = null;

    const tick = () => {
      if (stopped) return;
      analyser.getByteTimeDomainData(samples);
      let sumSq = 0;
      for (const sample of samples) {
        const normalized = (sample - 128) / 128;
        sumSq += normalized * normalized;
      }
      const rms = samples.length ? Math.sqrt(sumSq / samples.length) : 0;
      const level = Math.min(1, rms * 4.5);
      const speaking = level > 0.06;
      if (Math.abs(level - lastLevel) >= 0.02 || level === 0) {
        lastLevel = level;
        callbacks.onAudioLevel?.(level);
      }
      if (speaking !== lastSpeaking) {
        lastSpeaking = speaking;
        callbacks.onAgentSpeaking?.(speaking);
      }
      rafId = window.requestAnimationFrame(tick);
    };
    rafId = window.requestAnimationFrame(tick);
    return () => {
      if (stopped) return;
      stopped = true;
      window.cancelAnimationFrame(rafId);
      try {
        source.disconnect();
      } catch {
        // Ignore disconnect errors on already-closed nodes.
      }
      void ctx.close().catch(() => undefined);
    };
  } catch {
    // Meter is purely visual; never break live audio if AudioContext fails.
    return () => undefined;
  }
}

export async function connectVoiceRoom(
  session: VoiceSession,
  options: ConnectOptions,
): Promise<VoiceConnection> {
  const room = new Room({ adaptiveStream: true, dynacast: true });
  const isAgent = (identity: string) =>
    room.remoteParticipants.get(identity)?.isAgent === true;

  for (const method of RPC_METHODS) {
    const entry = rpcEntry(options.handlers[method], isAgent);
    room.registerRpcMethod(method, async (data) => {
      try {
        return await entry(data);
      } catch (error) {
        if (error instanceof RpcRefused)
          throw new RpcError(error.code, error.message);
        throw error;
      }
    });
  }

  // User speech arrives as a new stream per interim result (full text each
  // time); Momo's speech arrives as one stream of deltas. Both share a segment
  // id, so keeping the latest text per stream and upserting by segment works
  // for both.
  room.registerTextStreamHandler(TRANSCRIPTION_TOPIC, (reader, participant) => {
    const id = reader.info.attributes?.["lk.segment_id"] ?? reader.info.id;
    const speaker =
      participant.identity === session.identity ? "person" : "momo";
    void (async () => {
      let text = "";
      try {
        for await (const chunk of reader) {
          text += chunk;
          options.onTranscript({ id, speaker, text, final: false });
        }
      } catch {
        // A cut stream keeps whatever arrived.
      }
      options.onTranscript({ id, speaker, text, final: true });
    })();
  });

  let stopMeter: (() => void) | null = null;
  let meteredTrackSid: string | null = null;
  const clearMeter = () => {
    stopMeter?.();
    stopMeter = null;
    meteredTrackSid = null;
    options.onAudioLevel?.(0);
    options.onAgentSpeaking?.(false);
  };

  const startAudioMeter = (track: RemoteTrack) => {
    clearMeter();
    meteredTrackSid = track.sid ?? null;
    stopMeter = attachRemoteAudioMeter(track.mediaStreamTrack, {
      onAudioLevel: options.onAudioLevel,
      onAgentSpeaking: options.onAgentSpeaking,
    });
  };

  room.on(RoomEvent.TrackSubscribed, (track: RemoteTrack) => {
    if (track.kind !== Track.Kind.Audio) return;
    const element = track.attach();
    element.hidden = true;
    document.body.appendChild(element);
    startAudioMeter(track);
  });
  room.on(RoomEvent.TrackUnsubscribed, (track: RemoteTrack) => {
    if (
      track.kind === Track.Kind.Audio &&
      (!meteredTrackSid || track.sid === meteredTrackSid)
    ) {
      clearMeter();
    }
    track.detach().forEach((element) => element.remove());
  });
  room.on(RoomEvent.Disconnected, () => {
    clearMeter();
    room.remoteParticipants.forEach((participant) =>
      participant.audioTrackPublications.forEach((publication) =>
        publication.track?.detach().forEach((element) => element.remove()),
      ),
    );
    options.onDisconnected();
  });

  await room.connect(session.url, session.token);
  try {
    await room.localParticipant.setMicrophoneEnabled(true);
  } catch {
    await room.disconnect();
    throw new MicrophoneError();
  }
  await room.startAudio().catch(() => undefined);

  return {
    async setMuted(muted) {
      await room.localParticipant.setMicrophoneEnabled(!muted);
    },
    async disconnect() {
      clearMeter();
      await room.disconnect();
    },
  };
}
