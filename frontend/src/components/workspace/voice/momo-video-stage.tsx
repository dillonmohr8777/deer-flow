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
  latestCaption?: string;
  answerCount: number;
};

/**
 * Live Video & Voice Agent stage rendered while a Talk to Momo room or
 * MomoBot Max workspace voice session is active.
 *
 * Features Maya — an always-on, living, breathing photorealistic 3D WebGL
 * human Account Manager driven by live audio amplitude (`audioLevel` in 0..1)
 * — with an optional, strictly local-only camera self-view preview (never
 * published and never recorded).
 */
export function MomoVideoStage({
  clientName,
  speaking,
  audioLevel,
  lipSyncDriver,
  getAudioTime,
  muted,
  latestCaption,
  answerCount,
}: MomoVideoStageProps) {
  const [cameraOn, setCameraOn] = useState(false);
  const [cameraPending, setCameraPending] = useState(false);
  const [cameraStatus, setCameraStatus] = useState(
    "Camera preview stays on this device.",
  );
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const mountedRef = useRef(true);
  const cameraPendingRef = useRef(false);
  const cameraGenRef = useRef(0);

  const stopCamera = useCallback(() => {
    cameraGenRef.current += 1;
    const active = streamRef.current;
    if (active) {
      active.getTracks().forEach((track) => track.stop());
      streamRef.current = null;
    }
    if (videoRef.current) {
      videoRef.current.srcObject = null;
    }
    if (mountedRef.current) {
      setCameraOn(false);
    }
  }, []);

  useEffect(() => {
    mountedRef.current = true;
    const onPageHide = () => stopCamera();
    window.addEventListener("pagehide", onPageHide);
    return () => {
      mountedRef.current = false;
      window.removeEventListener("pagehide", onPageHide);
      stopCamera();
    };
  }, [stopCamera]);

  useEffect(() => {
    if (cameraOn && videoRef.current && streamRef.current) {
      videoRef.current.srcObject = streamRef.current;
    }
  }, [cameraOn]);

  const toggleCamera = async () => {
    if (cameraPendingRef.current) return;
    if (streamRef.current) {
      stopCamera();
      setCameraStatus("Camera preview stays on this device.");
      return;
    }
    if (
      typeof navigator === "undefined" ||
      !navigator.mediaDevices?.getUserMedia
    ) {
      setCameraStatus("Camera unavailable in this browser.");
      return;
    }
    cameraPendingRef.current = true;
    setCameraPending(true);
    const requestGen = ++cameraGenRef.current;
    try {
      // Video only: microphone audio is managed solely by the live voice track.
      const stream = await navigator.mediaDevices.getUserMedia({
        video: true,
        audio: false,
      });
      if (!mountedRef.current || cameraGenRef.current !== requestGen) {
        stream.getTracks().forEach((track) => track.stop());
        return;
      }
      streamRef.current = stream;
      setCameraOn(true);
      setCameraStatus("Local camera preview is on (not recorded).");
    } catch {
      if (mountedRef.current) {
        setCameraStatus("Camera unavailable. Voice conversation continues.");
      }
    } finally {
      cameraPendingRef.current = false;
      if (mountedRef.current) {
        setCameraPending(false);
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
                : "Maya · Live Account Manager"}
          </span>
          {clientName ? (
            <span className="text-[#8A9296]">· {clientName}</span>
          ) : null}
        </div>
        <div className="flex items-center gap-2">
          <span className="rounded-full bg-[#1A2226] px-2.5 py-0.5 text-[#F4F1EC]">
            {answerCount === 1
              ? "1 answer captured"
              : `${answerCount} answers captured`}
          </span>
          <Button
            type="button"
            size="sm"
            variant="outline"
            aria-pressed={cameraOn}
            disabled={cameraPending}
            onClick={() => void toggleCamera()}
            className="h-7 border-[#3897CC]/60 bg-[#1A2226] px-2.5 text-xs text-[#F4F1EC] hover:bg-[#243138] hover:text-[#F4F1EC]"
          >
            {cameraOn ? "Camera off" : "Camera on"}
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

        {/* Subtle gradient scrim for live equalizer + captions */}
        <div className="pointer-events-none absolute inset-x-0 bottom-0 bg-gradient-to-t from-[#0E1417] via-[#0E1417]/80 to-transparent px-3.5 pt-10 pb-3">
          <div className="flex items-end justify-between gap-3">
            <div
              className="max-w-lg rounded-lg border border-white/10 bg-[#0E1417]/88 px-3 py-1.5 text-xs leading-relaxed text-[#F4F1EC] backdrop-blur-sm"
              data-testid="momo-video-caption"
            >
              {latestCaption?.trim()
                ? latestCaption
                : `Hi! I'm Maya, your AI Account Manager for ${clientName || "this workspace"}. Click Start live voice to walk through your account live.`}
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

        {/* Optional strictly local-only camera PiP */}
        {cameraOn && (
          <div
            className="absolute top-3 right-3 overflow-hidden rounded-lg border-2 border-[#3897CC] bg-[#0E1417] shadow-lg"
            data-testid="momo-local-camera"
          >
            <video
              ref={videoRef}
              muted
              autoPlay
              playsInline
              aria-label="Local camera preview"
              className="h-20 w-28 object-cover"
            />
          </div>
        )}
      </div>

      <div className="border-t border-[#1F2A30] px-3.5 py-1.5 text-center text-[11px] text-[#8A9296]">
        {cameraStatus}
      </div>
    </div>
  );
}
