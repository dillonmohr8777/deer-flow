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
};

export class MicrophoneError extends Error {
  constructor() {
    super("Microphone access was blocked.");
    this.name = "MicrophoneError";
  }
}

/** Transcripts the agent publishes for both sides of the conversation. */
const TRANSCRIPTION_TOPIC = "lk.transcription";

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

  room.on(RoomEvent.TrackSubscribed, (track: RemoteTrack) => {
    if (track.kind !== Track.Kind.Audio) return;
    const element = track.attach();
    element.hidden = true;
    document.body.appendChild(element);
  });
  room.on(RoomEvent.TrackUnsubscribed, (track: RemoteTrack) => {
    track.detach().forEach((element) => element.remove());
  });
  room.on(RoomEvent.Disconnected, () => {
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
      await room.disconnect();
    },
  };
}
