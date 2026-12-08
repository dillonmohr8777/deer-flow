"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { MayaLivingAvatar } from "@/components/workspace/voice/maya-living-avatar";
import type { LipSyncDriver } from "@/core/voice/lipsync-engine";

export type MomoVideoStageProps = {
  clientName: string;
  speaking: boolean;
  audioLevel: number;
  lipSyncDriver?: LipSyncDriver | null;
  getAudioTime?: () => number | null;
  muted: boolean;
  live?: boolean;
  visionResetKey?: number;
  audioBlocked?: boolean;
  onUnlockAudio?: () => void;
  onVideoFrame?: (base64Jpeg: string) => void;
  latestCaption?: string;
  answerCount: number;
};

type VisionSource = "none" | "camera" | "screen";

const VISION_FRAME_INTERVAL_MS = 1_000;
const VISION_MAX_WIDTH = 768;

/**
 * Live Video & Voice Agent stage rendered inside MomoBot Max workspace chat.
 *
 * Features Maya (an always-on, living, breathing human Account Manager with
 * zero-lag Google AI Studio optical-flow lip sync) plus optional live camera or screen sharing
 * (1 FPS JPEG vision frames streamed to Gemini 4 Live Proactive Video while
 * active, never recorded).
 */
export function MomoVideoStage({
  clientName,
  speaking,
  audioLevel,
  lipSyncDriver,
  getAudioTime,
  muted,
  live = false,
  visionResetKey = 0,
  audioBlocked = false,
  onUnlockAudio,
  onVideoFrame,
  latestCaption,
  answerCount,
}: MomoVideoStageProps) {
  const [visionSource, setVisionSource] = useState<VisionSource>("none");
  const [mediaPending, setMediaPending] = useState(false);
  const [mediaStatus, setMediaStatus] = useState(
    "Camera and screen share stay off until you turn one on (never recorded).",
  );
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const trackCleanupRef = useRef<(() => void) | null>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const mountedRef = useRef(true);
  const pendingRef = useRef(false);
  const genRef = useRef(0);
  const onVideoFrameRef = useRef(onVideoFrame);
  onVideoFrameRef.current = onVideoFrame;

  const stopVision = useCallback(() => {
    genRef.current += 1;
    if (trackCleanupRef.current) {
      trackCleanupRef.current();
      trackCleanupRef.current = null;
    }
    const active = streamRef.current;
    if (active) {
      active.getTracks().forEach((track) => {
        track.stop();
      });
      streamRef.current = null;
    }
    if (videoRef.current) {
      videoRef.current.srcObject = null;
    }
    if (mountedRef.current) {
      setVisionSource("none");
    }
  }, []);

  useEffect(() => {
    mountedRef.current = true;
    const onPageHide = () => stopVision();
    window.addEventListener("pagehide", onPageHide);
    return () => {
      mountedRef.current = false;
      window.removeEventListener("pagehide", onPageHide);
      stopVision();
    };
  }, [stopVision]);

  // Immediately stop active camera or screen share whenever End call or consent withdrawal fires.
  useEffect(() => {
    if (visionResetKey > 0) {
      stopVision();
      setMediaStatus(
        "Camera and screen share stopped when the live session ended.",
      );
    }
  }, [visionResetKey, stopVision]);

  useEffect(() => {
    if (visionSource !== "none" && videoRef.current && streamRef.current) {
      videoRef.current.srcObject = streamRef.current;
    }
  }, [visionSource]);

  // Stream 1 FPS JPEG vision frames to Gemini 4 Live Proactive Video when active.
  useEffect(() => {
    if (!live || visionSource === "none" || !onVideoFrameRef.current) return;
    if (typeof document === "undefined") return;

    const captureFrame = () => {
      const video = videoRef.current;
      const emit = onVideoFrameRef.current;
      if (!video || !emit || video.readyState < 2 || video.videoWidth <= 0) {
        return;
      }
      const scale = Math.min(1, VISION_MAX_WIDTH / video.videoWidth);
      const w = Math.max(1, Math.round(video.videoWidth * scale));
      const h = Math.max(1, Math.round(video.videoHeight * scale));
      canvasRef.current ??= document.createElement("canvas");
      const canvas = canvasRef.current;
      if (canvas.width !== w || canvas.height !== h) {
        canvas.width = w;
        canvas.height = h;
      }
      const ctx = canvas.getContext("2d");
      if (!ctx) return;
      ctx.drawImage(video, 0, 0, w, h);
      const dataUrl = canvas.toDataURL("image/jpeg", 0.68);
      const commaIdx = dataUrl.indexOf(",");
      if (commaIdx > 0) {
        emit(dataUrl.slice(commaIdx + 1));
      }
    };

    const timer = window.setInterval(captureFrame, VISION_FRAME_INTERVAL_MS);
    return () => {
      window.clearInterval(timer);
    };
  }, [live, visionSource]);

  const startVision = async (kind: "camera" | "screen") => {
    if (pendingRef.current) return;
    if (visionSource === kind && streamRef.current) {
      stopVision();
      setMediaStatus(
        "Camera and screen share stay off until you turn one on (never recorded).",
      );
      return;
    }
    stopVision();

    const md = typeof navigator !== "undefined" ? navigator.mediaDevices : null;
    if (kind === "camera" && !md?.getUserMedia) {
      setMediaStatus("Camera unavailable in this browser.");
      return;
    }
    if (kind === "screen" && !md?.getDisplayMedia) {
      setMediaStatus("Screen share is unavailable in this browser.");
      return;
    }

    pendingRef.current = true;
    setMediaPending(true);
    const requestGen = ++genRef.current;
    try {
      const stream =
        kind === "screen"
          ? await md!.getDisplayMedia({
              video: { frameRate: { ideal: 2, max: 5 } },
              audio: false,
            })
          : await md!.getUserMedia({
              video: true,
              audio: false,
            });
      if (!mountedRef.current || genRef.current !== requestGen) {
        stream.getTracks().forEach((t) => t.stop());
        return;
      }
      const primaryTrack = stream.getVideoTracks()[0];
      if (primaryTrack) {
        const onTrackEnded = () => {
          if (streamRef.current === stream) {
            stopVision();
            if (mountedRef.current) {
              setMediaStatus(
                kind === "screen"
                  ? "Screen share ended. Voice conversation continues."
                  : "Camera turned off. Voice conversation continues.",
              );
            }
          }
        };
        primaryTrack.addEventListener("ended", onTrackEnded);
        trackCleanupRef.current = () =>
          primaryTrack.removeEventListener("ended", onTrackEnded);
      }
      streamRef.current = stream;
      setVisionSource(kind);
      setMediaStatus(
        kind === "screen"
          ? "Live screen share active: Maya can see your tab to guide setup (not recorded)."
          : "Live camera active: Maya can see your preview while live (not recorded).",
      );
    } catch {
      if (mountedRef.current) {
        setMediaStatus(
          kind === "screen"
            ? "Screen share cancelled. Voice conversation continues."
            : "Camera unavailable. Voice conversation continues.",
        );
      }
    } finally {
      pendingRef.current = false;
      if (mountedRef.current) {
        setMediaPending(false);
      }
    }
  };

  const clampedLevel = Math.max(
    0,
    Math.min(1, Number.isFinite(audioLevel) ? audioLevel : 0),
  );
  const bars = [
    0.32, 0.55, 0.78, 0.94, 0.68, 1.0, 0.84, 0.62, 0.92, 0.74, 0.88, 0.58, 0.42,
    0.3,
  ].map((weight, idx) => ({
    height: speaking
      ? Math.max(5, Math.round(5 + clampedLevel * weight * 20))
      : 4,
    accent: idx % 4 === 1 || idx === 5,
  }));

  return (
    <div
      className="relative overflow-hidden rounded-xl border border-[#2B373E] bg-[#0E1417] text-[#F4F1EC]"
      data-testid="momo-video-stage"
      data-speaking={speaking ? "true" : "false"}
    >
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#1F2A30] px-3.5 py-2 text-xs">
        <div className="flex items-center gap-2">
          <span
            className={`inline-block h-2.5 w-2.5 rounded-full ${
              speaking ? "bg-[#E27113]" : "bg-emerald-400"
            }`}
            aria-hidden="true"
          />
          <span className="font-semibold tracking-wide text-[#F4F1EC]">
            {speaking
              ? "Maya is speaking"
              : muted
                ? "Mic muted"
                : live
                  ? "Maya is listening"
                  : "Maya · Live Account Manager"}
          </span>
          {clientName ? (
            <span className="text-[#8A9296]">· {clientName}</span>
          ) : null}
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="rounded-full bg-[#1A2226] px-2.5 py-0.5 text-[#F4F1EC]">
            {answerCount === 1
              ? "1 answer captured"
              : `${answerCount} answers captured`}
          </span>
          <Button
            type="button"
            size="sm"
            variant="outline"
            aria-pressed={visionSource === "screen"}
            disabled={mediaPending}
            data-testid="momo-share-screen"
            onClick={() => void startVision("screen")}
            className="h-7 border-[#E27113]/60 bg-[#1A2226] px-2.5 text-xs text-[#F4F1EC] hover:bg-[#243138] hover:text-[#F4F1EC]"
          >
            {visionSource === "screen" ? "Stop sharing" : "Share screen"}
          </Button>
          <Button
            type="button"
            size="sm"
            variant="outline"
            aria-pressed={visionSource === "camera"}
            disabled={mediaPending}
            data-testid="momo-camera-toggle"
            onClick={() => void startVision("camera")}
            className="h-7 border-[#3897CC]/60 bg-[#1A2226] px-2.5 text-xs text-[#F4F1EC] hover:bg-[#243138] hover:text-[#F4F1EC]"
          >
            {visionSource === "camera" ? "Camera off" : "Camera on"}
          </Button>
        </div>
      </div>

      <div className="relative">
        <MayaLivingAvatar
          speaking={speaking}
          audioLevel={clampedLevel}
          lipSyncDriver={lipSyncDriver}
          getAudioTime={getAudioTime}
          variant="stage"
          className="max-h-72 rounded-none"
        />

        {/* One-tap unlock shield ONLY when browser autoplay temporarily holds AudioContext */}
        {audioBlocked && onUnlockAudio && (
          <button
            type="button"
            onClick={onUnlockAudio}
            data-testid="momo-unlock-audio"
            className="absolute top-3 left-1/2 z-20 -translate-x-1/2 rounded-full border border-[#E27113] bg-[#0E1417]/95 px-4 py-1.5 text-xs font-semibold text-[#F4F1EC] shadow-lg backdrop-blur-sm hover:bg-[#E27113]"
          >
            Tap anywhere to hear Maya live (unmuted)
          </button>
        )}

        {/* Subtle gradient scrim for live equalizer + captions */}
        <div className="pointer-events-none absolute inset-x-0 bottom-0 bg-gradient-to-t from-[#0E1417] via-[#0E1417]/80 to-transparent px-3.5 pt-10 pb-3">
          <div className="flex items-end justify-between gap-3">
            <div
              className="max-w-lg rounded-lg border border-white/10 bg-[#0E1417]/88 px-3 py-1.5 text-xs leading-relaxed text-[#F4F1EC] backdrop-blur-sm"
              data-testid="momo-video-caption"
            >
              {latestCaption?.trim()
                ? latestCaption
                : `Connecting Maya live for ${clientName || "this workspace"}...`}
            </div>
            <div
              className="flex h-6 shrink-0 items-center gap-1 rounded-full bg-[#0E1417]/85 px-2.5 py-1"
              aria-hidden="true"
            >
              {bars.map((bar, idx) => (
                <span
                  key={idx}
                  className="w-1 rounded-full transition-[height] duration-75 motion-reduce:transition-none"
                  style={{
                    height: `${bar.height}px`,
                    backgroundColor:
                      speaking && bar.accent ? "#E27113" : "#3897CC",
                  }}
                />
              ))}
            </div>
          </div>
        </div>

        {/* Live screen share or camera PiP */}
        {visionSource !== "none" && (
          <div
            className="absolute top-3 right-3 overflow-hidden rounded-lg border-2 border-[#3897CC] bg-[#0E1417] shadow-lg"
            data-testid={
              visionSource === "screen"
                ? "momo-screen-preview"
                : "momo-local-camera"
            }
          >
            <video
              ref={videoRef}
              muted
              autoPlay
              playsInline
              aria-label={
                visionSource === "screen"
                  ? "Live screen share preview"
                  : "Local camera preview"
              }
              className="h-20 w-28 object-cover"
            />
            <span className="absolute bottom-1 left-1 rounded bg-[#0E1417]/85 px-1.5 py-0.5 text-[9px] font-semibold text-[#F4F1EC]">
              {visionSource === "screen" ? "Screen live" : "Camera"}
            </span>
          </div>
        )}
      </div>

      <div className="border-t border-[#1F2A30] px-3.5 py-1.5 text-center text-[11px] text-[#8A9296]">
        {mediaStatus}
      </div>
    </div>
  );
}
