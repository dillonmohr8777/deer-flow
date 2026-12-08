import fs from "node:fs";
import path from "node:path";

import { describe, expect, it } from "@rstest/core";

import {
  LipSyncDriver,
  textToVisemes,
  VISEME_IDS,
  VISEME_INDEX_BY_ID,
} from "@/core/voice/lipsync-engine";

function synthTone(
  hz: number,
  durationSec: number,
  sampleRate = 24_000,
  amplitude = 0.45,
): Float32Array {
  const n = Math.round(durationSec * sampleRate);
  const out = new Float32Array(n);
  for (let i = 0; i < n; i++) {
    out[i] = amplitude * Math.sin((2 * Math.PI * hz * i) / sampleRate);
  }
  return out;
}

describe("LipSyncDriver zero-lag phoneme + formant engine", () => {
  it("converts English marketing and workspace phrases into distinct articulatory visemes", () => {
    const tokens = textToVisemes("Welcome to your phone marketing workspace! Open Buffer now.");
    const ids = tokens.map((t) => t.viseme);
    expect(ids).toContain("OU"); // Welcome / to / now
    expect(ids).toContain("PP"); // Marketing / Open / Buffer
    expect(ids).toContain("FF"); // phone / Buffer
    expect(ids).toContain("AA"); // Marketing / now
    expect(ids).toContain("SS"); // workspace
    expect(ids).toContain("SIL"); // exclamation pause
  });

  it("drives exact spoken word visemes on the AudioContext clock and closes immediately on silence", () => {
    const driver = new LipSyncDriver();
    const speech = synthTone(720, 0.6, 24_000, 0.5);
    const silence = new Float32Array(Math.round(0.5 * 24_000));

    driver.pushAudioBuffer(speech, 24_000, 1.0);
    driver.pushAudioBuffer(silence, 24_000, 1.6);
    driver.pushTranscript("Papa open");
    driver.markTurnComplete(1.6);

    const visited = new Set<string>();
    for (let t = 1.01; t <= 1.56; t += 0.025) {
      const f = driver.sampleAt(t, 0.016);
      expect(f.overlayAlpha).toBeGreaterThan(0.2);
      visited.add(VISEME_IDS[f.primary]!);
    }
    expect(visited.has("PP")).toBe(true);
    expect(visited.has("AA")).toBe(true);
    expect(visited.has("OH")).toBe(true);

    // Immediately after speech ends (t=1.65..2.35): returns cleanly to SIL closed lips and fades overlay back to idle
    let lastFrame = driver.sampleAt(1.65, 0.016);
    for (let t = 1.68; t <= 2.35; t += 0.025) {
      lastFrame = driver.sampleAt(t, 0.025);
    }
    expect(lastFrame.primary).toBe(VISEME_INDEX_BY_ID.SIL);
    expect(lastFrame.speaking).toBe(false);
    expect(lastFrame.overlayAlpha).toBeLessThan(0.25);
  });

  it("anchors multi-burst faster-than-real-time transcript strictly on the audio timeline without pulling words early", () => {
    const driver = new LipSyncDriver();
    // Simulate Gemini buffering 3.0 s of audio ahead while playback clock is still at t=0.05 s
    driver.pushAudioBuffer(synthTone(720, 1.0, 24_000, 0.45), 24_000, 1.0);
    driver.pushTranscript("Mama papa");
    driver.pushAudioBuffer(synthTone(720, 1.0, 24_000, 0.45), 24_000, 2.0);
    driver.pushTranscript("See keep free");
    driver.pushAudioBuffer(synthTone(720, 1.0, 24_000, 0.45), 24_000, 3.0);
    driver.pushTranscript("Two blue move");

    // During [1.0, 1.8]: mouth should pronounce "Mama papa" (PP / AA), NOT future "See" (SS / EE) or "Two" (OU)
    const earlyVisited = new Set<string>();
    for (let t = 1.01; t <= 1.6; t += 0.02) {
      earlyVisited.add(VISEME_IDS[driver.sampleAt(t, 0.016).primary]!);
    }
    expect(earlyVisited.has("PP")).toBe(true);
    expect(earlyVisited.has("AA")).toBe(true);
    expect(earlyVisited.has("SS")).toBe(false);

    // Later during [2.0, 3.0]: mouth pronounces "See keep free" (SS / EE / FF)
    const midVisited = new Set<string>();
    for (let t = 2.0; t <= 2.95; t += 0.02) {
      midVisited.add(VISEME_IDS[driver.sampleAt(t, 0.016).primary]!);
    }
    expect(midVisited.has("SS") || midVisited.has("EE") || midVisited.has("FF")).toBe(true);
  });

  it("flushes pre-audio transcript onto turn 2 audio start and keeps suspended context closed", () => {
    const driver = new LipSyncDriver();
    // Turn 1 completes at t=2.0
    driver.pushAudioBuffer(synthTone(720, 0.4, 24_000, 0.45), 24_000, 1.0);
    driver.markTurnComplete(1.4);

    // Suspended AudioContext returns null -> stays closed SIL
    const suspended = driver.sampleAt(null, 0.016);
    expect(suspended.primary).toBe(VISEME_INDEX_BY_ID.SIL);
    expect(suspended.speaking).toBe(false);

    // Late trailing Turn 1 transcript arriving after markTurnComplete is dropped
    driver.pushTranscript("stale trailing text");

    // User initiates Turn 2; Turn 2 transcript arrives slightly before Turn 2 audio at t=12.0
    driver.beginNextTurn();
    driver.pushTranscript("Five phone");
    driver.pushAudioBuffer(synthTone(720, 0.9, 24_000, 0.45), 24_000, 12.0);
    const t2Visited = new Set<string>();
    for (let t = 12.01; t <= 12.8; t += 0.02) {
      t2Visited.add(VISEME_IDS[driver.sampleAt(t, 0.016).primary]!);
    }
    expect(t2Visited.has("FF")).toBe(true);
    expect(t2Visited.has("SS")).toBe(false); // stale text did not leak into Turn 2
  });

  it("shifts future transcript intervals forward across a 0.4 s mid-turn network underrun gap", () => {
    const driver = new LipSyncDriver();
    // Chunk 1 plays [1.0, 1.3], but transcript spans further ahead (~0.8 s)
    driver.pushAudioBuffer(synthTone(720, 0.3, 24_000, 0.45), 24_000, 1.0);
    driver.pushTranscript("Mama five phone");
    // 0.4 s network stall -> Chunk 2 resumes at t=1.7 (gap from 1.3 to 1.7)
    driver.pushAudioBuffer(synthTone(720, 0.7, 24_000, 0.45), 24_000, 1.7);

    // Post-gap audio [1.7, 2.3] should still receive the shifted "five phone" FF visemes
    const postGapVisited = new Set<string>();
    for (let t = 1.71; t <= 2.25; t += 0.02) {
      postGapVisited.add(VISEME_IDS[driver.sampleAt(t, 0.016).primary]!);
    }
    expect(postGapVisited.has("FF")).toBe(true);
  });

  it("recovers cleanly on a new turn after a mid-turn barge-in reset", () => {
    const driver = new LipSyncDriver();
    driver.pushAudioBuffer(synthTone(720, 1.0, 24_000, 0.45), 24_000, 5.0);
    driver.pushTranscript("See keep free");
    driver.reset();

    // New turn immediately after barge-in at t=5.4 with "Papa" (PP/AA)
    driver.pushAudioBuffer(synthTone(720, 0.6, 24_000, 0.45), 24_000, 5.4);
    driver.pushTranscript("Papa");
    const visited = new Set<string>();
    for (let t = 5.41; t <= 5.9; t += 0.02) {
      visited.add(VISEME_IDS[driver.sampleAt(t, 0.016).primary]!);
    }
    expect(visited.has("PP")).toBe(true);
    expect(visited.has("SS")).toBe(false);
  });

  it("memoizes duplicate sampleAt calls at the same audio timestamp", () => {
    const driver = new LipSyncDriver();
    driver.pushAudioBuffer(synthTone(720, 0.5, 24_000, 0.45), 24_000, 0.5);
    const a = driver.sampleAt(0.6, 0.016);
    const b = driver.sampleAt(0.6, 0.016);
    expect(b).toEqual(a);
  });

  it("classifies acoustic formants at 0 ms lag before any transcript delta arrives", () => {
    const driver = new LipSyncDriver();
    driver.pushAudioBuffer(synthTone(720, 0.25, 24_000, 0.5), 24_000, 0.0);
    driver.pushAudioBuffer(synthTone(1850, 0.25, 24_000, 0.5), 24_000, 0.25);
    driver.pushAudioBuffer(synthTone(4800, 0.25, 24_000, 0.5), 24_000, 0.5);

    let f1 = driver.sampleAt(0.05, 0.016);
    for (let i = 0; i < 6; i++) f1 = driver.sampleAt(0.06 + i * 0.016, 0.016);
    expect(["AA", "OH", "EH"]).toContain(VISEME_IDS[f1.primary]);

    let f2 = driver.sampleAt(0.3, 0.016);
    for (let i = 0; i < 6; i++) f2 = driver.sampleAt(0.31 + i * 0.016, 0.016);
    expect(["EE", "IH"]).toContain(VISEME_IDS[f2.primary]);

    let fHigh = driver.sampleAt(0.55, 0.016);
    for (let i = 0; i < 6; i++) fHigh = driver.sampleAt(0.56 + i * 0.016, 0.016);
    expect(["SS", "CH", "FF"]).toContain(VISEME_IDS[fHigh.primary]);
  });

  it("resets immediately to SIL on user barge-in interruption", () => {
    const driver = new LipSyncDriver();
    driver.pushAudioBuffer(synthTone(720, 0.4, 24_000, 0.5), 24_000, 2.0);
    driver.pushTranscript("Marketing");
    for (let i = 0; i < 6; i++) driver.sampleAt(2.05 + i * 0.016, 0.016);

    driver.reset();
    const after = driver.sampleAt(2.15, 0.016);
    expect(after.primary).toBe(VISEME_INDEX_BY_ID.SIL);
    expect(after.speaking).toBe(false);
    expect(after.level).toBe(0);
  });

  it("ships upright lighting-matched v3 Maya viseme & optical-flow assets", () => {
    const voiceDir = path.resolve(
      process.cwd(),
      "public/momentum/voice",
    );
    const trackPath = path.join(voiceDir, "maya-idle-track.json");
    const spritePath = path.join(voiceDir, "maya-visemes.webp");
    const flowPath = path.join(voiceDir, "maya-visemes-flow.png");
    const idlePath = path.join(voiceDir, "maya-idle-loop.mp4");

    expect(fs.statSync(spritePath).size).toBeGreaterThan(20_000);
    expect(fs.statSync(flowPath).size).toBeGreaterThan(20_000);
    expect(fs.statSync(idlePath).size).toBeGreaterThan(100_000);

    const track = JSON.parse(fs.readFileSync(trackPath, "utf-8")) as {
      version: number;
      videoWidth: number;
      videoHeight: number;
      fps: number;
      frameCount: number;
      flowMaxPx: number;
      patch: { w: number; h: number; cols: number; rows: number };
      visemes: string[];
      frames: number[][];
    };
    expect(track.version).toBe(3);
    expect(track.visemes).toEqual([...VISEME_IDS]);
    expect(track.patch.cols * track.patch.rows).toBe(VISEME_IDS.length);
    expect(track.flowMaxPx).toBeGreaterThan(0);
    expect(track.frames.length).toBe(track.frameCount);
    for (const row of track.frames) {
      expect(row.length).toBe(7);
      const angleRad = row[3]!;
      // Guarantee Maya stays upright (<= 3 deg) so lip-sync patch never distorts on a 16 deg head tilt
      expect(Math.abs(angleRad)).toBeLessThan(0.055);
      for (const gain of row.slice(4, 7)) {
        expect(gain).toBeGreaterThanOrEqual(0.9);
        expect(gain).toBeLessThanOrEqual(1.1);
      }
    }
  });
});
