/**
 * Zero-lag, audio-clock-locked dual-layer lip-sync engine for Maya.
 *
 * Combines two real-time tracks synchronized directly to `AudioContext.currentTime`:
 *   1. Exact word-to-viseme phoneme alignment from Gemini Live `output_transcript`
 *      deltas, mapped onto the scheduled PCM playback window.
 *   2. Zero-phase lookahead PCM acoustic analysis (RMS energy, zero-crossing rate,
 *      and 4-band Goertzel formant estimation at 60 Hz) computed on incoming 24 kHz
 *      audio chunks *before* speaker playback so lips shape with 18 ms human
 *      anticipatory co-articulation and close immediately on silence or barge-in.
 */

export const VISEME_IDS = [
  "SIL",
  "PP",
  "FF",
  "TH",
  "DD",
  "KK",
  "CH",
  "SS",
  "RR",
  "AA",
  "EH",
  "IH",
  "EE",
  "OH",
  "OU",
] as const;

export type VisemeId = (typeof VISEME_IDS)[number];

export const VISEME_INDEX_BY_ID: Record<VisemeId, number> = {
  SIL: 0,
  PP: 1,
  FF: 2,
  TH: 3,
  DD: 4,
  KK: 5,
  CH: 6,
  SS: 7,
  RR: 8,
  AA: 9,
  EH: 10,
  IH: 11,
  EE: 12,
  OH: 13,
  OU: 14,
};

export type VisemeToken = {
  viseme: VisemeId;
  weight: number;
};

export type LipSyncFrame = {
  /** Primary viseme sprite index (0..14). */
  primary: number;
  /** Secondary viseme sprite index (0..14) for smooth co-articulation blend. */
  secondary: number;
  /** Cross-blend factor from primary -> secondary in [0, 1]. */
  blend: number;
  /** Opacity of the lower-face lip-sync patch over the live breathing video [0, 1]. */
  overlayAlpha: number;
  /** Instantaneous normalized speech amplitude [0, 1] for radial voice halo / EQ. */
  level: number;
  /** True while acoustic speech energy is active right now. */
  speaking: boolean;
};

type AcousticSlice = {
  time: number;
  energy: number;
  viseme: VisemeId;
};

type ScheduledPhoneme = {
  start: number;
  end: number;
  viseme: VisemeId;
};

const WORD_OVERRIDES: Record<string, VisemeId[]> = {
  a: ["AA"],
  ai: ["EH", "IH"],
  account: ["AA", "KK", "AA", "OU", "DD", "DD"],
  all: ["OH", "DD"],
  and: ["AA", "DD", "DD"],
  approval: ["AA", "PP", "RR", "OU", "FF", "DD"],
  approvals: ["AA", "PP", "RR", "OU", "FF", "DD", "SS"],
  are: ["AA", "RR"],
  business: ["PP", "IH", "SS", "DD", "IH", "SS"],
  call: ["KK", "OH", "DD"],
  can: ["KK", "AA", "DD"],
  chat: ["CH", "AA", "DD"],
  check: ["CH", "EH", "KK"],
  click: ["KK", "DD", "IH", "KK"],
  com: ["KK", "OH", "PP"],
  connect: ["KK", "OH", "DD", "EH", "KK", "DD"],
  connected: ["KK", "OH", "DD", "EH", "KK", "DD", "IH", "DD"],
  dns: ["DD", "EE", "EH", "DD", "SS"],
  do: ["DD", "OU"],
  domain: ["DD", "OH", "PP", "EH", "DD"],
  draft: ["DD", "RR", "AA", "FF", "DD"],
  drafts: ["DD", "RR", "AA", "FF", "DD", "SS"],
  eight: ["EH", "IH", "DD"],
  email: ["EE", "PP", "EH", "DD"],
  everything: ["EH", "FF", "RR", "EE", "TH", "IH", "KK"],
  five: ["FF", "AA", "IH", "FF"],
  for: ["FF", "OH", "RR"],
  four: ["FF", "OH", "RR"],
  from: ["FF", "RR", "AA", "PP"],
  gbp: ["CH", "EE", "PP", "EE", "PP", "EE"],
  get: ["KK", "EH", "DD"],
  go: ["KK", "OH"],
  good: ["KK", "OU", "DD"],
  great: ["KK", "RR", "EH", "DD"],
  have: ["KK", "AA", "FF"],
  hello: ["KK", "EH", "DD", "OH"],
  here: ["KK", "EE", "RR"],
  hey: ["KK", "EH", "IH"],
  hi: ["KK", "AA", "IH"],
  hosting: ["KK", "OH", "SS", "DD", "IH", "KK"],
  how: ["KK", "AA", "OU"],
  i: ["AA", "IH"],
  im: ["AA", "IH", "PP"],
  in: ["IH", "DD"],
  info: ["IH", "DD", "FF", "OH"],
  integration: ["IH", "DD", "DD", "IH", "KK", "RR", "EH", "CH", "AA", "DD"],
  integrations: ["IH", "DD", "DD", "IH", "KK", "RR", "EH", "CH", "AA", "DD", "SS"],
  is: ["IH", "SS"],
  it: ["IH", "DD"],
  its: ["IH", "DD", "SS"],
  just: ["CH", "AA", "SS", "DD"],
  know: ["DD", "OH"],
  launch: ["DD", "OH", "DD", "CH"],
  let: ["DD", "EH", "DD"],
  lets: ["DD", "EH", "DD", "SS"],
  like: ["DD", "AA", "IH", "KK"],
  live: ["DD", "AA", "IH", "FF"],
  local: ["DD", "OH", "KK", "DD"],
  make: ["PP", "EH", "KK"],
  manager: ["PP", "AA", "DD", "IH", "CH", "RR"],
  marketing: ["PP", "AA", "RR", "KK", "IH", "DD", "IH", "KK"],
  max: ["PP", "AA", "KK", "SS"],
  maya: ["PP", "AA", "IH", "AA"],
  me: ["PP", "EE"],
  momo: ["PP", "OH", "PP", "OH"],
  momobot: ["PP", "OH", "PP", "OH", "PP", "AA", "DD"],
  more: ["PP", "OH", "RR"],
  move: ["PP", "OU", "FF"],
  mx: ["EH", "PP", "EH", "KK", "SS"],
  my: ["PP", "AA", "IH"],
  need: ["DD", "EE", "DD"],
  next: ["DD", "EH", "KK", "SS", "DD"],
  no: ["DD", "OH"],
  not: ["DD", "AA", "DD"],
  now: ["DD", "AA", "OU"],
  of: ["AA", "FF"],
  ok: ["OH", "KK", "EH"],
  okay: ["OH", "KK", "EH"],
  on: ["AA", "DD"],
  one: ["OU", "AA", "DD"],
  open: ["OH", "PP", "EH", "DD"],
  or: ["OH", "RR"],
  our: ["AA", "OU", "RR"],
  out: ["AA", "OU", "DD"],
  page: ["PP", "EH", "CH"],
  phone: ["FF", "OH", "DD"],
  post: ["PP", "OH", "SS", "DD"],
  posts: ["PP", "OH", "SS", "DD", "SS"],
  preview: ["PP", "RR", "EE", "FF", "IH", "OU"],
  profile: ["PP", "RR", "OH", "FF", "AA", "IH", "DD"],
  publish: ["PP", "AA", "PP", "DD", "IH", "CH"],
  question: ["KK", "OU", "EH", "SS", "CH", "AA", "DD"],
  ready: ["RR", "EH", "DD", "EE"],
  review: ["RR", "EE", "FF", "IH", "OU"],
  right: ["RR", "AA", "IH", "DD"],
  safe: ["SS", "EH", "FF"],
  say: ["SS", "EH", "IH"],
  see: ["SS", "EE"],
  set: ["SS", "EH", "DD"],
  setup: ["SS", "EH", "DD", "AA", "PP"],
  seven: ["SS", "EH", "FF", "EH", "DD"],
  shelf: ["CH", "EH", "DD", "FF"],
  show: ["CH", "OH"],
  sign: ["SS", "AA", "IH", "DD"],
  site: ["SS", "AA", "IH", "DD"],
  six: ["SS", "IH", "KK", "SS"],
  so: ["SS", "OH"],
  social: ["SS", "OH", "CH", "DD"],
  socials: ["SS", "OH", "CH", "DD", "SS"],
  start: ["SS", "DD", "AA", "RR", "DD"],
  step: ["SS", "DD", "EH", "PP"],
  steps: ["SS", "DD", "EH", "PP", "SS"],
  sure: ["CH", "OH", "RR"],
  talk: ["DD", "OH", "KK"],
  team: ["DD", "EE", "PP"],
  that: ["TH", "AA", "DD"],
  the: ["TH", "AA"],
  their: ["TH", "EH", "RR"],
  them: ["TH", "EH", "PP"],
  then: ["TH", "EH", "DD"],
  there: ["TH", "EH", "RR"],
  these: ["TH", "EE", "SS"],
  they: ["TH", "EH", "IH"],
  this: ["TH", "IH", "SS"],
  three: ["TH", "RR", "EE"],
  through: ["TH", "RR", "OU"],
  time: ["DD", "AA", "IH", "PP"],
  to: ["DD", "OU"],
  today: ["DD", "OU", "DD", "EH", "IH"],
  two: ["DD", "OU"],
  up: ["AA", "PP"],
  update: ["AA", "PP", "DD", "EH", "DD"],
  verify: ["FF", "EH", "RR", "IH", "FF", "AA", "IH"],
  video: ["FF", "IH", "DD", "EE", "OH"],
  voice: ["FF", "OH", "IH", "SS"],
  walk: ["OU", "OH", "KK"],
  want: ["OU", "AA", "DD", "DD"],
  we: ["OU", "EE"],
  website: ["OU", "EH", "PP", "SS", "AA", "IH", "DD"],
  week: ["OU", "EE", "KK"],
  welcome: ["OU", "EH", "DD", "KK", "AA", "PP"],
  were: ["OU", "EE", "RR"],
  what: ["OU", "AA", "DD"],
  when: ["OU", "EH", "DD"],
  where: ["OU", "EH", "RR"],
  will: ["OU", "IH", "DD"],
  with: ["OU", "IH", "TH"],
  without: ["OU", "IH", "TH", "AA", "OU", "DD"],
  work: ["OU", "RR", "KK"],
  workspace: ["OU", "RR", "KK", "SS", "PP", "EH", "SS"],
  would: ["OU", "OU", "DD"],
  yes: ["IH", "EH", "SS"],
  you: ["IH", "OU"],
  your: ["IH", "OH", "RR"],
  youre: ["IH", "OH", "RR"],
  zero: ["SS", "EE", "RR", "OH"],
};

function visemeDurationWeight(v: VisemeId): number {
  switch (v) {
    case "AA":
    case "EH":
    case "EE":
    case "OH":
    case "OU":
      return 1.85;
    case "IH":
    case "RR":
      return 1.35;
    case "FF":
    case "TH":
    case "SS":
    case "CH":
      return 1.05;
    case "SIL":
      return 0.9;
    case "PP":
    case "DD":
    case "KK":
    default:
      return 0.68;
  }
}

function pushToken(out: VisemeToken[], viseme: VisemeId, weightOverride?: number) {
  const prev = out[out.length - 1];
  if (prev?.viseme === viseme) {
    prev.weight = Math.min(2.6, prev.weight + 0.45);
    return;
  }
  out.push({ viseme, weight: weightOverride ?? visemeDurationWeight(viseme) });
}

function wordToVisemes(rawWord: string, out: VisemeToken[]) {
  const w = rawWord.toLowerCase().replace(/[^a-z0-9]/g, "");
  if (!w) return;

  // Map single digits naturally
  const digitWords: Record<string, string> = {
    "0": "zero",
    "1": "one",
    "2": "two",
    "3": "three",
    "4": "four",
    "5": "five",
    "6": "six",
    "7": "seven",
    "8": "eight",
    "9": "nine",
  };
  const norm = digitWords[w] ?? w;
  const override = WORD_OVERRIDES[norm];
  if (override) {
    for (const v of override) pushToken(out, v);
    return;
  }

  let i = 0;
  while (i < norm.length) {
    const rest = norm.slice(i);
    // Trigraphs / suffixes
    if (rest.startsWith("tion") || rest.startsWith("sion")) {
      pushToken(out, "CH");
      pushToken(out, "AA");
      pushToken(out, "DD");
      i += 4;
      continue;
    }
    if (rest.startsWith("igh")) {
      pushToken(out, "AA");
      pushToken(out, "IH");
      i += 3;
      continue;
    }
    if (rest.startsWith("tch")) {
      pushToken(out, "CH");
      i += 3;
      continue;
    }
    // Digraphs
    const pair = norm.slice(i, i + 2);
    if (pair === "th") {
      pushToken(out, "TH");
      i += 2;
      continue;
    }
    if (pair === "sh" || pair === "ch" || pair === "dg") {
      pushToken(out, "CH");
      i += 2;
      continue;
    }
    if (pair === "ph") {
      pushToken(out, "FF");
      i += 2;
      continue;
    }
    if (pair === "wh") {
      pushToken(out, "OU");
      i += 2;
      continue;
    }
    if (pair === "qu") {
      pushToken(out, "KK");
      pushToken(out, "OU");
      i += 2;
      continue;
    }
    if (pair === "ck" || pair === "ng") {
      pushToken(out, "KK");
      i += 2;
      continue;
    }
    if (pair === "oo" || pair === "ew" || pair === "ue") {
      pushToken(out, "OU");
      i += 2;
      continue;
    }
    if (pair === "ee" || pair === "ea" || pair === "ie") {
      pushToken(out, "EE");
      i += 2;
      continue;
    }
    if (pair === "ai" || pair === "ay" || pair === "ey") {
      pushToken(out, "EH");
      pushToken(out, "IH");
      i += 2;
      continue;
    }
    if (pair === "ou" || pair === "ow") {
      pushToken(out, "AA");
      pushToken(out, "OU");
      i += 2;
      continue;
    }
    if (pair === "oi" || pair === "oy") {
      pushToken(out, "OH");
      pushToken(out, "IH");
      i += 2;
      continue;
    }
    if (pair === "au" || pair === "aw" || pair === "oa") {
      pushToken(out, "OH");
      i += 2;
      continue;
    }

    const ch = norm[i]!;
    // Silent trailing 'e' on longer words
    if (ch === "e" && i === norm.length - 1 && norm.length > 2) {
      i += 1;
      continue;
    }

    switch (ch) {
      case "p":
      case "b":
      case "m":
        pushToken(out, "PP");
        break;
      case "f":
      case "v":
        pushToken(out, "FF");
        break;
      case "s":
      case "z":
        pushToken(out, "SS");
        break;
      case "x":
        pushToken(out, "KK");
        pushToken(out, "SS");
        break;
      case "t":
      case "d":
      case "n":
      case "l":
        pushToken(out, "DD");
        break;
      case "k":
      case "g":
      case "h":
        pushToken(out, "KK");
        break;
      case "c": {
        const next = norm[i + 1] ?? "";
        pushToken(out, next === "e" || next === "i" || next === "y" ? "SS" : "KK");
        break;
      }
      case "j":
        pushToken(out, "CH");
        break;
      case "r":
        pushToken(out, "RR");
        break;
      case "w":
        pushToken(out, "OU");
        break;
      case "y":
        pushToken(out, i === norm.length - 1 ? "EE" : "IH");
        break;
      case "a":
        pushToken(out, "AA");
        break;
      case "e":
        pushToken(out, "EH");
        break;
      case "i":
        pushToken(out, "IH");
        break;
      case "o":
        pushToken(out, "OH");
        break;
      case "u":
        pushToken(out, "OU");
        break;
      default:
        break;
    }
    i += 1;
  }
}

/**
 * Converts a live English text chunk into a weighted viseme sequence.
 */
export function textToVisemes(text: string): VisemeToken[] {
  const tokens: VisemeToken[] = [];
  const parts = text.match(/[A-Za-z0-9']+|[.,!?;:\n]+/g);
  if (!parts) return tokens;

  for (const part of parts) {
    if (/^[.,!?;:\n]+$/.test(part)) {
      const heavy = /[.!?\n]/.test(part);
      pushToken(tokens, "SIL", heavy ? 2.1 : 1.15);
      continue;
    }
    wordToVisemes(part, tokens);
  }
  return tokens;
}

/**
 * Fast single-frequency Goertzel power estimator for real-time speech formants.
 */
function goertzelPower(
  samples: Float32Array,
  offset: number,
  length: number,
  targetHz: number,
  sampleRate: number,
): number {
  const radPerSample = (2 * Math.PI * targetHz) / sampleRate;
  const coeff = 2 * Math.cos(radPerSample);
  let s0 = 0;
  let s1 = 0;
  let s2 = 0;
  const end = offset + length;
  for (let i = offset; i < end; i++) {
    s0 = samples[i]! + coeff * s1 - s2;
    s2 = s1;
    s1 = s0;
  }
  const power = s1 * s1 + s2 * s2 - coeff * s1 * s2;
  return Math.max(0, power) / (length * length);
}

/**
 * Classifies one 16.67 ms PCM frame into an articulatory viseme from
 * spectral formant energies + zero-crossing rate.
 */
function classifyAcousticViseme(
  energy: number,
  zcr: number,
  eLow: number,
  eF1: number,
  eF2: number,
  eHigh: number,
): VisemeId {
  if (energy < 0.016) return "SIL";
  const total = eLow + eF1 + eF2 + eHigh + 1e-9;
  const rLow = eLow / total;
  const rF1 = eF1 / total;
  const rF2 = eF2 / total;
  const rHigh = eHigh / total;

  // High-frequency unvoiced sibilants / fricatives (S, SH, F, TH)
  if (zcr > 0.24 || rHigh > 0.32) {
    if (zcr > 0.34) return "SS";
    if (rF2 > 0.25) return "CH";
    return "FF";
  }
  // Very soft voiced consonants / lip-closed transitions
  if (energy < 0.042 && rLow > 0.55) {
    return "PP";
  }
  // Open vowels driven by F1 resonance
  if (rF1 >= rF2 && rF1 >= rLow) {
    if (energy > 0.16) return "AA";
    if (rLow > 0.24) return "OH";
    return "EH";
  }
  // Front spread vowels driven by F2 resonance
  if (rF2 > rF1 && rF2 > rLow) {
    if (energy > 0.11) return "EE";
    return "IH";
  }
  // Low-frequency rounded back vowels / glides (OU, OH, W, R)
  if (rLow > 0.45) {
    return energy > 0.12 ? "OH" : "OU";
  }
  return "DD";
}

function clamp(v: number, lo: number, hi: number): number {
  return Math.max(lo, Math.min(hi, v));
}

export class LipSyncDriver {
  private acoustic: AcousticSlice[] = [];
  private phonemes: ScheduledPhoneme[] = [];
  private transcriptCursor = 0;
  private lastAudioEnd = 0;
  private lastSpeechEnd = 0;
  private turnCompleteAt: number | null = null;

  // Smooth renderer state (no React state churn)
  private currentPrimary = 0;
  private currentSecondary = 0;
  private currentBlend = 0;
  private currentOverlayAlpha = 0;
  private currentLevel = 0;
  private silentDuration = 1.0;

  /**
   * Analyzes an incoming 24 kHz Float32 PCM buffer *ahead* of its AudioContext
   * playback timestamp so rendering has zero lag and 18 ms human anticipation.
   */
  pushAudioBuffer(
    samples: Float32Array,
    sampleRate: number,
    startTimeSec: number,
  ): void {
    const stepSamples = Math.max(128, Math.round(sampleRate / 60)); // ~16.67 ms slices
    const duration = samples.length / sampleRate;
    this.lastAudioEnd = Math.max(this.lastAudioEnd, startTimeSec + duration);
    this.turnCompleteAt = null;

    for (let offset = 0; offset + 64 <= samples.length; offset += stepSamples) {
      const len = Math.min(stepSamples, samples.length - offset);
      let sumSq = 0;
      let crossings = 0;
      let prev = samples[offset]!;
      for (let i = offset; i < offset + len; i++) {
        const s = samples[i]!;
        sumSq += s * s;
        if ((s >= 0 && prev < 0) || (s < 0 && prev >= 0)) crossings += 1;
        prev = s;
      }
      const rms = Math.sqrt(sumSq / len);
      const zcr = crossings / len;

      let viseme: VisemeId = "SIL";
      const sliceTime = startTimeSec + (offset + len * 0.5) / sampleRate;
      if (rms >= 0.016) {
        this.lastSpeechEnd = Math.max(
          this.lastSpeechEnd,
          startTimeSec + (offset + len) / sampleRate,
        );
        const eLow = goertzelPower(samples, offset, len, 280, sampleRate);
        const eF1 = goertzelPower(samples, offset, len, 720, sampleRate);
        const eF2 = goertzelPower(samples, offset, len, 1850, sampleRate);
        const eHigh = goertzelPower(samples, offset, len, 4800, sampleRate);
        viseme = classifyAcousticViseme(rms, zcr, eLow, eF1, eF2, eHigh);
      }

      this.acoustic.push({
        time: sliceTime,
        energy: rms,
        viseme,
      });
    }

    // Keep timeline bounded for long calls
    const pruneBefore = startTimeSec - 4.0;
    if (this.acoustic.length > 600) {
      let cut = 0;
      while (cut < this.acoustic.length && this.acoustic[cut]!.time < pruneBefore) {
        cut += 1;
      }
      if (cut > 0) this.acoustic.splice(0, cut);
    }
  }

  /**
   * Maps a streaming Gemini `output_transcript` text delta onto the active
   * AudioContext playback window so Maya's lips pronounce the exact spoken words.
   */
  pushTranscript(
    textDelta: string,
    nowTimeSec: number,
    scheduledEndSec: number,
  ): void {
    const tokens = textToVisemes(textDelta);
    if (tokens.length === 0) return;

    const totalWeight = tokens.reduce((acc, t) => acc + t.weight, 0);
    // Natural conversational pace: ~72 ms per weight unit (~13-15 visemes/sec)
    const naturalDur = Math.max(0.14, totalWeight * 0.068);
    // Anchor start strictly near the live playback cursor so transcript never lags behind
    const start = Math.max(
      nowTimeSec + 0.01,
      Math.min(this.transcriptCursor, nowTimeSec + 0.45),
    );
    const availableEnd = Math.max(
      scheduledEndSec,
      this.lastAudioEnd,
      start + naturalDur,
    );
    // Cap burst stretch so short words never linger unnaturally
    const dur = Math.min(Math.max(naturalDur, availableEnd - start), naturalDur * 1.45);
    let cursor = start;
    for (const tok of tokens) {
      const sliceDur = (tok.weight / totalWeight) * dur;
      this.phonemes.push({
        start: cursor,
        end: cursor + sliceDur,
        viseme: tok.viseme,
      });
      cursor += sliceDur;
    }
    this.transcriptCursor = cursor;

    const pruneBefore = nowTimeSec - 4.0;
    if (this.phonemes.length > 400) {
      let cut = 0;
      while (cut < this.phonemes.length && this.phonemes[cut]!.end < pruneBefore) {
        cut += 1;
      }
      if (cut > 0) this.phonemes.splice(0, cut);
    }
  }

  markTurnComplete(endTimeSec: number): void {
    this.turnCompleteAt = Math.max(
      this.lastSpeechEnd,
      Math.min(endTimeSec, this.lastAudioEnd || endTimeSec),
    );
  }

  /** Instant shut-off on user barge-in (`interrupted`) or call end. */
  reset(): void {
    this.acoustic = [];
    this.phonemes = [];
    this.transcriptCursor = 0;
    this.lastAudioEnd = 0;
    this.lastSpeechEnd = 0;
    this.turnCompleteAt = null;
    this.currentPrimary = VISEME_INDEX_BY_ID.SIL;
    this.currentSecondary = VISEME_INDEX_BY_ID.SIL;
    this.currentBlend = 0;
    this.currentLevel = 0;
    this.silentDuration = 1.0;
  }

  private lookupAcoustic(t: number): AcousticSlice | null {
    const arr = this.acoustic;
    const n = arr.length;
    if (n === 0) return null;
    if (t < arr[0]!.time - 0.04 || t > arr[n - 1]!.time + 0.04) return null;
    let lo = 0;
    let hi = n - 1;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (arr[mid]!.time < t) lo = mid + 1;
      else hi = mid;
    }
    return arr[lo] ?? null;
  }

  private lookupPhoneme(t: number): {
    current: VisemeId;
    next: VisemeId | null;
    progress: number;
  } | null {
    const arr = this.phonemes;
    for (let i = arr.length - 1; i >= 0; i--) {
      const p = arr[i]!;
      if (t >= p.start && t <= p.end) {
        const span = Math.max(0.001, p.end - p.start);
        const progress = clamp((t - p.start) / span, 0, 1);
        const next = i + 1 < arr.length ? arr[i + 1]!.viseme : null;
        return { current: p.viseme, next, progress };
      }
      if (p.end < t - 0.05) break;
    }
    return null;
  }

  /**
   * Evaluates Maya's exact lip state at the current Web Audio playback clock.
   * Called inside `requestAnimationFrame` at 60 FPS with zero heap churn.
   */
  sampleAt(audioTimeSec: number | null, dtSec: number): LipSyncFrame {
    const dt = clamp(dtSec, 0.004, 0.08);
    // 18 ms human anticipatory lip-shaping lead eliminates perceived A/V lag
    const t = audioTimeSec !== null ? audioTimeSec + 0.018 : -1;
    const slice = t >= 0 ? this.lookupAcoustic(t) : null;
    const rawEnergy = slice ? slice.energy : 0;
    const normLevel = clamp(rawEnergy * 4.4, 0, 1);
    const activeSpeech = rawEnergy >= 0.017;

    // Fast attack (~25 ms), crisp release (~45 ms) for responsive vocal meter
    const levelRate = normLevel > this.currentLevel ? 28 : 18;
    this.currentLevel += (normLevel - this.currentLevel) * (1 - Math.exp(-dt * levelRate));

    if (activeSpeech) {
      this.silentDuration = 0;
    } else {
      this.silentDuration += dt;
    }

    let targetPrimary = VISEME_INDEX_BY_ID.SIL;
    let targetSecondary = VISEME_INDEX_BY_ID.SIL;
    let targetBlend = 0;

    if (activeSpeech) {
      const ph = this.lookupPhoneme(t);
      if (ph && ph.current !== "SIL") {
        targetPrimary = VISEME_INDEX_BY_ID[ph.current];
        if (ph.next && ph.progress > 0.65) {
          targetSecondary = VISEME_INDEX_BY_ID[ph.next];
          targetBlend = (ph.progress - 0.65) / 0.35;
        } else {
          targetSecondary = targetPrimary;
          targetBlend = 0;
        }
      } else if (slice) {
        // Immediate 0 ms formant-driven viseme before first transcript delta arrives
        targetPrimary = VISEME_INDEX_BY_ID[slice.viseme];
        targetSecondary = targetPrimary;
        targetBlend = 0;
      }
    }

    // Smooth co-articulation transition when switching primary visemes
    if (targetPrimary !== this.currentPrimary) {
      // Advance blend quickly (~30 ms) so crisp consonants (P/B/M/F/S) never smear
      if (this.currentSecondary !== targetPrimary) {
        this.currentSecondary = targetPrimary;
        this.currentBlend = 0;
      }
      this.currentBlend = Math.min(1, this.currentBlend + dt * 32);
      if (this.currentBlend >= 0.96) {
        this.currentPrimary = targetPrimary;
        this.currentSecondary = targetSecondary;
        this.currentBlend = targetBlend;
      }
    } else {
      this.currentSecondary = targetSecondary;
      this.currentBlend += (targetBlend - this.currentBlend) * (1 - Math.exp(-dt * 26));
    }

    // Keep lower-face patch locked at 1.0 during active speech and short inter-word pauses
    // (closed SIL lips on pauses), then smoothly fade back into Maya's natural idle smile
    // 450 ms after she finishes speaking.
    const pastTurnEnd =
      this.turnCompleteAt !== null &&
      audioTimeSec !== null &&
      audioTimeSec > this.turnCompleteAt + 0.1;
    const shouldShowOverlay =
      activeSpeech || (!pastTurnEnd && this.silentDuration < 0.42);

    const alphaTarget = shouldShowOverlay ? 1.0 : 0.0;
    const alphaSpeed = shouldShowOverlay ? 30.0 : 6.5;
    this.currentOverlayAlpha +=
      (alphaTarget - this.currentOverlayAlpha) * (1 - Math.exp(-dt * alphaSpeed));
    if (this.currentOverlayAlpha < 0.005) this.currentOverlayAlpha = 0;

    return {
      primary: this.currentPrimary,
      secondary: this.currentSecondary,
      blend: clamp(this.currentBlend, 0, 1),
      overlayAlpha: clamp(this.currentOverlayAlpha, 0, 1),
      level: this.currentLevel,
      speaking: activeSpeech || this.silentDuration < 0.08,
    };
  }
}
