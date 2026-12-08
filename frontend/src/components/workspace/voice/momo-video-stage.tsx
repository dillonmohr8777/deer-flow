"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";

export type MomoVideoStageProps = {
  clientName: string;
  speaking: boolean;
  audioLevel: number;
  muted: boolean;
  latestCaption?: string;
  answerCount: number;
};

/**
 * Live Video & Voice Agent stage rendered while a Talk to Momo room is active.
 *
 * Driven by the remote agent's live WebRTC audio amplitude (`audioLevel` in 0..1)
 * with an optional, strictly local-only camera self-view preview (never published
 * to LiveKit and never recorded).
 */
export function MomoVideoStage({
  clientName,
  speaking,
  audioLevel,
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
      // Video only: microphone audio is managed solely by the LiveKit voice track.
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
  const mouthOpen = speaking
    ? Math.max(4, Math.round(4 + clampedLevel * 18))
    : 3;
  const ringScale = speaking ? 1 + clampedLevel * 0.1 : 1;
  const bars = [0.45, 0.8, 1.0, 0.72, 0.5].map((weight) =>
    speaking ? Math.max(6, Math.round(6 + clampedLevel * weight * 22)) : 5,
  );

  return (
    <div
      className="relative overflow-hidden rounded-xl border border-[#2B373E] bg-[#0E1417] text-[#F4F1EC]"
      data-testid="momo-video-stage"
      data-speaking={speaking ? "true" : "false"}
    >
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#1F2A30] px-4 py-2.5 text-xs">
        <div className="flex items-center gap-2">
          <span
            className={`inline-block h-2.5 w-2.5 rounded-full ${
              speaking ? "bg-[#E27113]" : "bg-[#3897CC]"
            }`}
            aria-hidden="true"
          />
          <span className="font-semibold tracking-wide text-[#F4F1EC]">
            {speaking
              ? "Momo is speaking"
              : muted
                ? "Mic muted"
                : "Momo is listening"}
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

      <div className="relative flex min-h-60 flex-col items-center justify-center px-6 py-7">
        {/* Reactive Momentum avatar stage */}
        <div className="relative flex items-center justify-center">
          <div
            className="flex h-36 w-36 items-center justify-center rounded-full border-2 transition-transform duration-100 motion-reduce:transition-none"
            style={{
              borderColor: speaking ? "#E27113" : "#3897CC",
              transform: `scale(${ringScale.toFixed(3)})`,
              backgroundColor: "#1A2226",
            }}
          >
            <svg
              viewBox="0 0 120 120"
              width="112"
              height="112"
              role="img"
              aria-label="Momo Video Agent avatar"
            >
              {/* Head silhouette */}
              <rect
                x="18"
                y="20"
                width="84"
                height="78"
                rx="26"
                fill="#155E86"
                stroke="#3897CC"
                strokeWidth="3"
              />
              {/* Signal headband stripe */}
              <rect
                x="34"
                y="12"
                width="52"
                height="10"
                rx="5"
                fill="#E27113"
              />
              {/* Face visor */}
              <rect
                x="28"
                y="34"
                width="64"
                height="50"
                rx="16"
                fill="#0E1417"
              />
              {/* Expressive eyes */}
              <circle cx="46" cy="54" r="5.5" fill="#F4F1EC" />
              <circle cx="74" cy="54" r="5.5" fill="#F4F1EC" />
              <circle cx="47.5" cy="53" r="2" fill="#155E86" />
              <circle cx="75.5" cy="53" r="2" fill="#155E86" />
              {/* Audio-reactive talking mouth */}
              <rect
                x="44"
                y={72 - Math.round(mouthOpen / 2)}
                width="32"
                height={mouthOpen}
                rx={Math.max(2, Math.round(mouthOpen / 2))}
                fill={speaking ? "#E27113" : "#3897CC"}
              />
            </svg>
          </div>
        </div>

        {/* Live reactive audio level equalizer */}
        <div
          className="mt-4 flex h-7 items-center justify-center gap-1.5"
          aria-hidden="true"
        >
          {bars.map((height, idx) => (
            <span
              key={idx}
              className="w-1.5 rounded-full transition-[height] duration-75 motion-reduce:transition-none"
              style={{
                height: `${height}px`,
                backgroundColor: speaking ? "#E27113" : "#3897CC",
              }}
            />
          ))}
        </div>

        {/* Live caption bar */}
        <div
          className="mt-4 max-w-xl rounded-lg bg-[#1A2226] px-4 py-2 text-center text-sm text-[#F4F1EC]"
          data-testid="momo-video-caption"
        >
          {latestCaption?.trim()
            ? latestCaption
            : "Momo is ready. Speak naturally to walk through kickoff questions or your weekly plan."}
        </div>

        {/* Optional strictly local-only camera PiP */}
        {cameraOn && (
          <div
            className="absolute right-3 bottom-3 overflow-hidden rounded-lg border-2 border-[#3897CC] bg-[#0E1417]"
            data-testid="momo-local-camera"
          >
            <video
              ref={videoRef}
              muted
              autoPlay
              playsInline
              aria-label="Local camera preview"
              className="h-24 w-32 object-cover"
            />
          </div>
        )}
      </div>

      <div className="border-t border-[#1F2A30] px-4 py-1.5 text-xs text-[#8A9296]">
        {cameraStatus}
      </div>
    </div>
  );
}
