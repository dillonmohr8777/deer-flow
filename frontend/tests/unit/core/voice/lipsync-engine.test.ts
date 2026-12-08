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
    driver.pushTranscript("Papa open", 1.0, 1.6);
    driver.markTurnComplete(1.6);

    // Early in "Papa" (t=1.01 -> lookahead 1.028): starts with PP / AA
    const visited = new Set<string>();
    for (let t = 1.01; t <= 1.56; t += 0.025) {
      const f = driver.sampleAt(t, 0.016);
      expect(f.overlayAlpha).toBeGreaterThan(0.2);
      visited.add(VISEME_IDS[f.primary]!);
    }
    expect(visited.has("PP")).toBe(true);
    expect(visited.has("AA")).toBe(true);
    expect(visited.has("OH")).toBe(true);

    // Immediately after speech ends (t=1.65..2.2): returns cleanly to SIL closed lips and fades overlay back to idle
    let lastFrame = driver.sampleAt(1.65, 0.016);
    for (let t = 1.68; t <= 2.35; t += 0.025) {
      lastFrame = driver.sampleAt(t, 0.025);
    }
    expect(lastFrame.primary).toBe(VISEME_INDEX_BY_ID.SIL);
    expect(lastFrame.speaking).toBe(false);
    expect(lastFrame.overlayAlpha).toBeLessThan(0.25);
  });

  it("classifies acoustic formants at 0 ms lag before any transcript delta arrives", () => {
    const driver = new LipSyncDriver();
    // F1 open vowel (~720 Hz) -> AA/OH/EH
    driver.pushAudioBuffer(synthTone(720, 0.25, 24_000, 0.5), 24_000, 0.0);
    // F2 bright vowel (~1850 Hz) -> EE/IH
    driver.pushAudioBuffer(synthTone(1850, 0.25, 24_000, 0.5), 24_000, 0.25);
    // High sibilant (~4800 Hz) -> SS/CH/FF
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
    driver.pushTranscript("Marketing", 2.0, 2.4);
    for (let i = 0; i < 6; i++) driver.sampleAt(2.05 + i * 0.016, 0.016);

    driver.reset();
    const after = driver.sampleAt(2.15, 0.016);
    expect(after.primary).toBe(VISEME_INDEX_BY_ID.SIL);
    expect(after.speaking).toBe(false);
    expect(after.level).toBe(0);
  });
});
