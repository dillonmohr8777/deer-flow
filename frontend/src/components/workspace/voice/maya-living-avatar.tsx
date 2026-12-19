"use client";

import { useEffect, useRef, useState } from "react";

import {
  type LipSyncDriver,
  VISEME_IDS,
  VISEME_INDEX_BY_ID,
} from "@/core/voice/lipsync-engine";
import { cn } from "@/lib/utils";

const PORTRAIT_URL = "/momentum/voice/maya-account-manager.webp";
const DEPTH_URL = "/momentum/voice/maya-depth.png";
const IDLE_VIDEO_URL = "/momentum/voice/maya-idle-loop.mp4?v=3";
const VISEME_SPRITE_URL = "/momentum/voice/maya-visemes.webp?v=3";
const VISEME_FLOW_URL = "/momentum/voice/maya-visemes-flow.png?v=3";
const IDLE_TRACK_URL = "/momentum/voice/maya-idle-track.json?v=3";

type IdleFaceTrack = {
  version?: number;
  videoWidth: number;
  videoHeight: number;
  fps: number;
  frameCount: number;
  flowMaxPx?: number;
  patch: {
    w: number;
    h: number;
    cols: number;
    rows: number;
    offsetX: number;
    offsetY: number;
    drawW: number;
    drawH: number;
  };
  frames: number[][];
};

type LipSyncAssets = {
  sprite: HTMLImageElement;
  flow: HTMLImageElement | null;
  track: IdleFaceTrack;
};

let cachedLipSyncAssetsPromise: Promise<LipSyncAssets> | null = null;

function loadLipSyncAssets(): Promise<LipSyncAssets> {
  cachedLipSyncAssetsPromise ??= Promise.all([
    loadImage(VISEME_SPRITE_URL),
    loadImage(VISEME_FLOW_URL).catch(() => null),
    fetch(IDLE_TRACK_URL).then((res) => {
      if (!res.ok) throw new Error(`Failed loading ${IDLE_TRACK_URL}`);
      return res.json() as Promise<IdleFaceTrack>;
    }),
  ])
    .then(([sprite, flow, track]) => ({ sprite, flow, track }))
    .catch((err) => {
      cachedLipSyncAssetsPromise = null;
      throw err;
    });
  return cachedLipSyncAssetsPromise;
}

const LIP_FLOW_VERTEX = `
  precision highp float;
  attribute vec2 aQuad;
  uniform vec2 uStageSize;
  uniform vec2 uOrigin;
  uniform float uCoverScale;
  uniform vec2 uPivot;
  uniform float uFaceScale;
  uniform float uFaceAngle;
  uniform vec2 uOffset;
  uniform vec2 uDrawSize;
  varying vec2 vLocalUV;
  void main() {
    vec2 local = (uOffset + aQuad * uDrawSize) * uFaceScale;
    float c = cos(uFaceAngle);
    float s = sin(uFaceAngle);
    vec2 rotated = vec2(c * local.x - s * local.y, s * local.x + c * local.y);
    vec2 vid = uPivot + rotated;
    vec2 css = uOrigin + vid * uCoverScale;
    vec2 ndc = vec2(
      (css.x / max(1.0, uStageSize.x)) * 2.0 - 1.0,
      1.0 - (css.y / max(1.0, uStageSize.y)) * 2.0
    );
    vLocalUV = aQuad;
    gl_Position = vec4(ndc, 0.0, 1.0);
  }
`;

const LIP_FLOW_FRAGMENT = `
  precision highp float;
  uniform sampler2D uSprite;
  uniform sampler2D uFlow;
  uniform float uHasFlow;
  uniform vec2 uGrid;
  uniform vec2 uPatchSize;
  uniform float uFlowMaxPx;
  uniform vec2 uPrimaryCell;
  uniform vec2 uSecondaryCell;
  uniform float uBlend;
  uniform float uOverlayAlpha;
  uniform vec3 uColorGain;
  varying vec2 vLocalUV;

  vec2 cellToAtlas(vec2 localUV, vec2 cell) {
    vec2 pad = 0.5 / max(vec2(1.0), uPatchSize);
    vec2 safe = clamp(localUV, pad, 1.0 - pad);
    return (cell + safe) / uGrid;
  }

  vec2 sampleFlowUV(vec2 localUV, vec2 cell) {
    vec2 enc = texture2D(uFlow, cellToAtlas(localUV, cell)).rg;
    vec2 px = ((enc * 255.0 - 128.0) / 127.0) * uFlowMaxPx;
    return px / max(vec2(1.0), uPatchSize);
  }

  void main() {
    vec4 baseSample = texture2D(uSprite, cellToAtlas(vLocalUV, uPrimaryCell));
    vec3 rgb = baseSample.rgb;
    float envAlpha = baseSample.a;

    if (uBlend > 0.015) {
      float t = smoothstep(0.0, 1.0, uBlend);
      if (uHasFlow > 0.5) {
        vec2 fP = sampleFlowUV(vLocalUV, uPrimaryCell);
        vec2 fS = sampleFlowUV(vLocalUV, uSecondaryCell);
        vec2 d = fS - fP;
        vec3 cP = texture2D(uSprite, cellToAtlas(vLocalUV - uBlend * d, uPrimaryCell)).rgb;
        vec3 cS = texture2D(uSprite, cellToAtlas(vLocalUV + (1.0 - uBlend) * d, uSecondaryCell)).rgb;
        rgb = mix(cP, cS, t);
      } else {
        vec3 cS = texture2D(uSprite, cellToAtlas(vLocalUV, uSecondaryCell)).rgb;
        rgb = mix(baseSample.rgb, cS, t);
      }
    }

    rgb = clamp(rgb * uColorGain, 0.0, 1.0);
    float a = envAlpha * uOverlayAlpha;
    gl_FragColor = vec4(rgb * a, a);
  }
`;

const COLS = 96;
const ROWS = 72;
const ASPECT = 1200 / 896;
const DISTANCE = 5.8;
const RELIEF = 0.54;
const TAU = 2 * Math.PI;
const DEG = Math.PI / 180;

const TOOTH_EDGE = [
  323.75, 325, 325.75, 326.75, 327.75, 328.5, 329.25, 329.5, 330.25, 330.75,
  330.75, 332, 333, 332, 333, 333, 334, 333, 334, 335, 335, 335, 334, 334, 334,
  334, 334, 334, 333, 332, 332, 331, 330, 331, 330, 328, 328, 326, 326.75,
  326.5, 325.5, 324.5, 323.5, 322.25, 321.25,
];

function clamp(x: number, lo: number, hi: number): number {
  return Math.max(lo, Math.min(hi, x));
}

function smooth(lo: number, hi: number, x: number): number {
  const k = clamp((x - lo) / (hi - lo), 0, 1);
  return k * k * (3 - 2 * k);
}

const SURFACE_GLSL = `
  const float aspect = ${ASPECT.toFixed(9)};
  const float cameraDistance = ${DISTANCE.toFixed(2)};
  const float relief = ${RELIEF.toFixed(3)};
  const vec2 headCenter = vec2(.560, .285);
  const vec2 shouldersCenter = vec2(.520, .680);
  const vec2 mouthCenter = vec2(.5633, .3672);
  const vec2 upperLipArch = vec2(.5633, .3560);
  const vec2 lowerLipBottom = vec2(.5633, .3817);
  const vec2 chinBottom = vec2(.5633, .4219);
  vec3 onRay(vec2 uv, float z) {
    vec2 xy = vec2((uv.x - .5) * 2.0 * aspect, 1.0 - 2.0 * uv.y);
    return vec3(xy * (1.0 - z / cameraDistance), z);
  }
  float border(vec2 uv) {
    vec2 fade = smoothstep(vec2(0.0), vec2(.14, .14), min(uv, 1.0 - uv));
    return fade.x * fade.y;
  }
  float region(vec2 uv, vec2 center, vec2 radii, float inside) {
    return 1.0 - smoothstep(inside, 1.0, length((uv - center) / radii));
  }
  float sculptedDepth(vec2 uv, float measured) {
    float face = region(uv, vec2(.56, .300), vec2(.097, .143), .64);
    float z = mix(measured, .76, .57 * face);
    float room = max(1.0 - smoothstep(.24, .36, uv.x), smoothstep(.705, .80, uv.x));
    float desk = smoothstep(-.025, .095, uv.y - (1.045 - .277 * uv.x));
    return mix(z, .116, .91 * room * (1.0 - desk)) * border(uv);
  }
  mat2 turn(float angle) {
    float c = cos(angle), s = sin(angle);
    return mat2(c, s, -s, c);
  }
`;

const MESH_VERTEX = `
  precision highp float;
  attribute vec3 aSurface;
  uniform mat4 uCamera;
  uniform float uPivotZ;
  uniform vec4 uPose;
  uniform vec2 uFace;
  varying vec2 vUV;
  varying float vHead;
  ${SURFACE_GLSL}
  void main() {
    vec2 uv = aSurface.xy;
    vec3 p = onRay(uv, sculptedDepth(uv, aSurface.z) * relief);
    float head = region(uv, headCenter + vec2(0.0, .014), vec2(.185, .242), .61);
    float chest = region(uv, shouldersCenter, vec2(.232, .309), .23);
    float jaw = smoothstep(mouthCenter.y, lowerLipBottom.y + .008, uv.y)
              * (1.0 - smoothstep(chinBottom.y - .008, chinBottom.y + .042, uv.y))
              * (1.0 - smoothstep(.027, .086, abs(uv.x - mouthCenter.x)));
    vec2 cheekUV = vec2(abs(uv.x - mouthCenter.x), uv.y);
    float cheek = region(cheekUV, vec2(.052, upperLipArch.y - .013), vec2(.036, .040), .12);
    p.y += uFace.x * (.0046 * cheek - .0115 * jaw);
    p.z += uFace.x * (.004 * cheek + .006 * jaw);
    vec3 pivot = onRay(headCenter, uPivotZ);
    vec3 local = p - pivot;
    local.yz = turn(uPose.y) * local.yz;
    local.xz = turn(-uPose.x) * local.xz;
    local.xy = turn(uPose.z) * local.xy;
    p = mix(p, pivot + local, head);
    p.y += uPose.w * (.013 * chest + .0038 * head);
    p.z += uPose.w * .022 * chest;
    vHead = head;
    vUV = uv;
    gl_Position = uCamera * vec4(p, 1.0);
  }
`;

const MESH_FRAGMENT = `
  precision highp float;
  uniform sampler2D uPortrait, uDepth, uBite;
  uniform vec2 uDepthTexel, uFace, uAngles;
  uniform vec4 uPose;
  varying vec2 vUV;
  varying float vHead;
  ${SURFACE_GLSL}
  const vec2 eyeRadii = vec2(.0175, .0088);
  const vec2 mouthRadii = vec2(.032, .015);
  const vec2 leftEye = vec2(.5258, .2734), rightEye = vec2(.5950, .2690);

  vec3 eyelid(vec3 base, vec2 uv, vec2 eye, float closure) {
    float x = (uv.x - eye.x) / (1.18 * eyeRadii.x);
    if (abs(x) > 1.0 || abs(uv.y - eye.y) > .028) return base;
    float arch = pow(max(0.0, 1.0 - x * x), .72);
    float seam = eye.y + .0042 - x * .0017;
    float top = seam - 1.20 * eyeRadii.y * arch;
    float bottom = seam + .51 * eyeRadii.y * arch;
    float lift = .0018 * arch * closure;
    float edge = mix(top, bottom - lift, closure);
    float band = top - .011 * arch - .002;
    float soft = .0011;
    if (uv.y > bottom - lift && uv.y < bottom + .011) {
      float pull = lift * (1.0 - smoothstep(bottom, bottom + .011, uv.y));
      base = texture2D(uPortrait, uv + vec2(0.0, pull)).rgb;
    }
    float mask = smoothstep(band, band + .0035, uv.y)
               * (1.0 - smoothstep(edge - soft, edge + soft, uv.y))
               * smoothstep(0.0, .22, arch);
    if (mask <= 0.0) return base;
    float across = clamp((uv.y - band) / (edge - band), 0.0, 1.0);
    vec2 donor = eye + vec2(x * .013, -.0168 + .003 * x * x - .001 * x + (across - .5) * .003);
    vec2 spread = vec2(.0038, .0009);
    vec3 skin = .4 * texture2D(uPortrait, donor).rgb
              + .3 * texture2D(uPortrait, donor - spread).rgb
              + .3 * texture2D(uPortrait, donor + spread).rgb;
    vec2 pores = uv - vec2(0.0, .070);
    vec3 detail = texture2D(uPortrait, pores).rgb
                - .5 * (texture2D(uPortrait, pores + vec2(.0026, .0018)).rgb
                      + texture2D(uPortrait, pores - vec2(.0026, .0018)).rgb);
    skin *= .91 + .15 * arch * sin(3.14159 * across) - .07 * smoothstep(.72, 1.0, across);
    skin += .56 * detail;
    float lash = 1.0 - smoothstep(.0002, .0019, abs(uv.y - edge + .0007));
    skin = mix(skin, skin * vec3(.30, .23, .22), lash * arch * .88);
    return mix(base, skin, mask * smoothstep(0.0, .20, closure));
  }

  vec3 lips(vec3 base, vec2 uv, float jaw) {
    float x = (uv.x - mouthCenter.x) / (1.19 * mouthRadii.x);
    if (abs(x) >= 1.0 || uv.y < upperLipArch.y || uv.y > chinBottom.y) return base;
    float width = 1.0 - smoothstep(.19, 1.0, abs(x));
    float trace = texture2D(uBite, vec2((1200.0 * uv.x - 629.5) / 90.0, .5)).r;
    float bite = (316.0 + (255.0 / 8.0) * trace) / 896.0;
    float peak = smoothstep(.28, .92, jaw);
    float gap = .34 * mouthRadii.y * peak * width;
    float lower = 1.0 - smoothstep(lowerLipBottom.y + .003, chinBottom.y, uv.y);
    if (gap < .00005 || uv.y < bite - .0007) return base;
    float below = smoothstep(bite - .0007, bite + .0011, uv.y);
    float lipY = max(bite + .0022, uv.y - gap * lower);
    vec3 lip = texture2D(uPortrait, vec2(uv.x, lipY)).rgb;
    float surface = smoothstep(bite + gap - .0006, bite + gap + .0013, uv.y);
    vec3 tissue = texture2D(uPortrait, vec2(uv.x, bite + .005)).rgb * vec3(.63, .42, .44);
    vec3 cavity = mix(texture2D(uPortrait, vec2(.529, .361)).rgb, tissue * .52, .68);
    vec3 warm = mix(cavity, tissue, .82 * smoothstep(.08, 1.0, (uv.y - bite) / max(.0001, gap)));
    return mix(base, mix(warm, lip, surface), below * smoothstep(0.0, .0013, gap));
  }

  void main() {
    float depth = texture2D(uDepth, vUV).r;
    float subject = smoothstep(.13, .65, depth);
    vec3 color = texture2D(uPortrait, vUV).rgb;
    if (uFace.x > .001) color = lips(color, vUV, uFace.x);
    if (uFace.y > .001) {
      color = eyelid(color, vUV, leftEye, uFace.y);
      color = eyelid(color, vUV, rightEye, uFace.y);
    }
    vec2 e = 2.0 * uDepthTexel;
    float dx = texture2D(uDepth, vUV + vec2(e.x, 0.0)).r - texture2D(uDepth, vUV - vec2(e.x, 0.0)).r;
    float dy = texture2D(uDepth, vUV + vec2(0.0, e.y)).r - texture2D(uDepth, vUV - vec2(0.0, e.y)).r;
    vec2 slope = vec2(-dx, dy) * relief / (4.0 * e * vec2(aspect, 1.0));
    vec3 n = normalize(vec3(slope * border(vUV), 1.0));
    vec3 light = normalize(vec3(.72, .39, .62));
    float baked = dot(light, n);
    n.xz = turn(uAngles.x - uPose.x * vHead) * n.xz;
    n.yz = turn(uAngles.y + uPose.y * vHead) * n.yz;
    float daylight = dot(light, n);
    color *= 1.0 + .19 * (daylight - baked) + .028 * (baked - light.z);
    float rim = pow(1.0 - max(n.z, 0.0), 2.0) * max(daylight, .0) * subject;
    color += vec3(.069, .047, .025) * rim;
    gl_FragColor = vec4(color, 1.0);
  }
`;

const DUST_VERTEX = `
  precision highp float;
  attribute vec4 aMote;
  uniform mat4 uCamera;
  uniform float uTime, uDpr;
  varying float vAlpha;
  ${SURFACE_GLSL}
  void main() {
    float phase = aMote.w * 6.283185;
    vec3 p = onRay(aMote.xy, aMote.z);
    p.x += .048 * sin(uTime * .21 + phase);
    p.y += .040 * sin(uTime * .16 + phase * 2.1);
    p.z += .024 * sin(uTime * .23 + phase);
    gl_Position = uCamera * vec4(p, 1.0);
    gl_PointSize = uDpr * (1.4 + 2.5 * aMote.z) * cameraDistance / gl_Position.w;
    vAlpha = (.20 + .16 * aMote.z) * (.79 + .21 * sin(uTime * .52 + phase));
  }
`;

const DUST_FRAGMENT = `
  precision mediump float;
  varying float vAlpha;
  void main() {
    vec2 q = gl_PointCoord * 2.0 - 1.0;
    float weight = 1.0 - smoothstep(.08, 1.0, dot(q, q));
    gl_FragColor = vec4(.98, .88, .66, vAlpha * weight);
  }
`;

type FrameState = {
  t: number;
  yaw: number;
  pitch: number;
  breath: number;
  blink: number;
  jaw: number;
  nod: number;
  dpr: number;
};

type SpringAxis = { value: number; velocity: number; target: number };

function stepSpring(axis: SpringAxis, dt: number): void {
  const k = 12;
  const dx = axis.value - axis.target;
  const impulse = axis.velocity + k * dx;
  const decay = Math.exp(-k * dt);
  axis.value = axis.target + (dx + impulse * dt) * decay;
  axis.velocity = (axis.velocity - k * impulse * dt) * decay;
}

function buildPerspectiveMatrix(
  yaw: number,
  pitch: number,
  ratio: number,
  out: Float32Array,
): Float32Array {
  const sy = Math.sin(yaw);
  const cy = Math.cos(yaw);
  const sp = Math.sin(pitch);
  const cp = Math.cos(pitch);
  const focus = 0.4;
  const radius = DISTANCE - focus;
  const safeRatio = Math.max(0.4, ratio);
  const scaleY = DISTANCE * Math.max(1, safeRatio / ASPECT);
  const scaleX = scaleY / safeRatio;
  const shiftX = -0.04 * ((scaleX * ASPECT * 1.12) / DISTANCE - 1);
  let shiftY = -0.74 * ((scaleY * 1.12) / DISTANCE - 1);
  const tx = sy * focus;
  const ty = cy * sp * focus;
  const tz = -radius - cy * cp * focus;

  const borderX = [-ASPECT, ASPECT, ASPECT, -ASPECT];
  const borderY = [-1, -1, 1, 1];
  const clipX = [0, 0, 0, 0];
  const clipY = [0, 0, 0, 0];
  for (let i = 0; i < 4; i++) {
    const x = borderX[i] ?? 0;
    const y = borderY[i] ?? 0;
    const w = -(sy * cp * x + sp * y + tz);
    clipX[i] = ((cy * x + tx) * scaleX) / w;
    clipY[i] = ((-sy * sp * x + cp * y + ty) * scaleY) / w;
  }
  const fit = (offsetY: number, anchorY: number) => {
    let zoom = 1.14;
    for (let i = 0; i < 4; i++) {
      const next = (i + 1) % 4;
      const dx = (clipX[next] ?? 0) - (clipX[i] ?? 0);
      const dy = (clipY[next] ?? 0) - (clipY[i] ?? 0);
      const inward = dy * (clipX[i] ?? 0) - dx * (clipY[i] ?? 0) + dx * anchorY;
      if (Math.abs(inward) > 1e-5) {
        zoom = Math.max(
          zoom,
          (1.008 * (Math.abs(dx) + Math.abs(dy)) + dx * offsetY - dy * shiftX) /
            inward,
        );
      }
    }
    return zoom;
  };
  let zoom = fit(shiftY, 0);
  const crownZ = 0.11;
  const ray = 1 - crownZ / DISTANCE;
  const cx = 0.12 * ASPECT * ray;
  const cyVal = 0.8 * ray;
  const crownY =
    (scaleY * (-sy * sp * cx + cp * cyVal - cy * sp * crownZ + ty)) /
    -(sy * cp * cx + sp * cyVal + cy * cp * crownZ + tz);
  if (zoom * crownY + shiftY > 0.92) {
    zoom = fit(0.92, crownY);
    shiftY = 0.92 - zoom * crownY;
  }
  const sx = scaleX * zoom;
  const syScreen = scaleY * zoom;
  const near = 0.2;
  const far = 14;
  const az = -(far + near) / (far - near);
  const bz = (-2 * far * near) / (far - near);
  const col = (
    idx: number,
    x: number,
    y: number,
    z: number,
    translate: boolean,
  ) => {
    out[idx] = sx * x - shiftX * z;
    out[idx + 1] = syScreen * y - shiftY * z;
    out[idx + 2] = az * z + (translate ? bz : 0);
    out[idx + 3] = -z;
  };
  col(0, cy, -sy * sp, sy * cp, false);
  col(4, 0, cp, sp, false);
  col(8, -sy, -cy * sp, cy * cp, false);
  col(12, tx, ty, tz, true);
  return out;
}

function sampleDepthImage(
  image: HTMLImageElement,
): (u: number, v: number) => number {
  const c = document.createElement("canvas");
  c.width = image.naturalWidth || image.width || 1;
  c.height = image.naturalHeight || image.height || 1;
  const ctx = c.getContext("2d", { willReadFrequently: true });
  if (!ctx) return () => 0.5;
  ctx.drawImage(image, 0, 0);
  const data = ctx.getImageData(0, 0, c.width, c.height).data;
  const val = (x: number, y: number) =>
    (data[4 * (y * c.width + x)] ?? 128) / 255;
  return (u: number, v: number) => {
    const x = clamp(u * c.width - 0.5, 0, c.width - 1);
    const y = clamp(v * c.height - 0.5, 0, c.height - 1);
    const x0 = Math.floor(x);
    const y0 = Math.floor(y);
    const x1 = Math.min(c.width - 1, x0 + 1);
    const y1 = Math.min(c.height - 1, y0 + 1);
    const fx = x - x0;
    const fy = y - y0;
    return (
      (1 - fy) * ((1 - fx) * val(x0, y0) + fx * val(x1, y0)) +
      fy * ((1 - fx) * val(x0, y1) + fx * val(x1, y1))
    );
  };
}

function loadImage(url: string): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.crossOrigin = "anonymous";
    img.onload = () => resolve(img);
    img.onerror = () => reject(new Error(`Failed loading ${url}`));
    img.src = url;
  });
}

function compileProgram(
  gl: WebGLRenderingContext,
  vertexSrc: string,
  fragmentSrc: string,
  uniformNames: string[],
) {
  const program = gl.createProgram();
  if (!program) throw new Error("Unable to create WebGL program");
  for (const [kind, source] of [
    [gl.VERTEX_SHADER, vertexSrc],
    [gl.FRAGMENT_SHADER, fragmentSrc],
  ] as const) {
    const shader = gl.createShader(kind);
    if (!shader) throw new Error("Unable to create WebGL shader");
    gl.shaderSource(shader, source);
    gl.compileShader(shader);
    if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) {
      const log = gl.getShaderInfoLog(shader) ?? "shader error";
      gl.deleteShader(shader);
      throw new Error(log);
    }
    gl.attachShader(program, shader);
    gl.deleteShader(shader);
  }
  gl.linkProgram(program);
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
    throw new Error(gl.getProgramInfoLog(program) ?? "link error");
  }
  const locations: Record<string, WebGLUniformLocation | null> = {};
  for (const name of uniformNames) {
    locations[name] = gl.getUniformLocation(program, name);
  }
  return { program, locations };
}

export type MayaLivingAvatarProps = {
  speaking: boolean;
  audioLevel: number;
  turnState?: "idle" | "listening" | "thinking" | "speaking";
  lipSyncDriver?: LipSyncDriver | null;
  getAudioTime?: () => number | null;
  variant?: "stage" | "mini";
  className?: string;
};

/**
 * Always-on, living, breathing photorealistic human Account Manager (Maya).
 *
 * Plays Maya's upright HD breathing/blinking video (`maya-idle-loop.mp4`) and
 * composites Google AI Studio photorealistic 15-viseme mouth patches at 60 FPS
 * with a GPU optical-flow morph shader and per-frame lighting normalization
 * locked directly to the live Web Audio playback clock (`LipSyncDriver`).
 * Falls back cleanly to a 2D canvas compositor or the 3D depth WebGL mesh /
 * portrait when WebGL or video is unavailable.
 */
export function MayaLivingAvatar({
  speaking,
  audioLevel,
  turnState,
  lipSyncDriver = null,
  getAudioTime,
  variant = "stage",
  className,
}: MayaLivingAvatarProps) {
  const stageRef = useRef<HTMLDivElement | null>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const lipCanvasRef = useRef<HTMLCanvasElement | null>(null);
  const idleVideoRef = useRef<HTMLVideoElement | null>(null);
  const speakingRef = useRef(speaking);
  const audioLevelRef = useRef(audioLevel);
  const lipSyncDriverRef = useRef<LipSyncDriver | null>(lipSyncDriver);
  const getAudioTimeRef = useRef(getAudioTime);
  const variantRef = useRef(variant);
  const [videoFailed, setVideoFailed] = useState(false);
  const [renderMode, setRenderMode] = useState<"video" | "poster" | "webgl">(
    "video",
  );

  useEffect(() => {
    speakingRef.current = speaking;
  }, [speaking]);

  useEffect(() => {
    audioLevelRef.current = Number.isFinite(audioLevel)
      ? clamp(audioLevel, 0, 1)
      : 0;
  }, [audioLevel]);

  useEffect(() => {
    lipSyncDriverRef.current = lipSyncDriver;
  }, [lipSyncDriver]);

  useEffect(() => {
    getAudioTimeRef.current = getAudioTime;
  }, [getAudioTime]);

  useEffect(() => {
    variantRef.current = variant;
  }, [variant]);

  const isActivelyTalking = speaking || audioLevel > 0.045;
  const resolvedTurnState =
    turnState ?? (isActivelyTalking ? "speaking" : "idle");

  // Sync DOM speaking/viseme attributes immediately on stop or barge-in (<1 ms)
  // rather than waiting for the next requestAnimationFrame paint cycle.
  useEffect(() => {
    const stageEl = stageRef.current;
    if (!stageEl) return;
    if (!isActivelyTalking) {
      stageEl.dataset.speaking = "false";
      stageEl.dataset.viseme = "SIL";
    }
  }, [isActivelyTalking]);

  useEffect(() => {
    if (videoFailed) return;
    const idleEl = idleVideoRef.current;
    if (idleEl) {
      idleEl.muted = true;
      void idleEl.play?.().catch(() => undefined);
    }
  }, [videoFailed]);

  // 60 FPS GPU optical-flow morph + lighting-matched viseme compositor (2D fallback)
  useEffect(() => {
    if (videoFailed || typeof window === "undefined") return;
    const stageEl = stageRef.current;
    const overlayCanvas = lipCanvasRef.current;
    if (!stageEl || !overlayCanvas) return;

    type GlLipRenderer = {
      gl: WebGLRenderingContext;
      program: WebGLProgram | null;
      locations: Record<string, WebGLUniformLocation | null>;
      quadAttr: number;
      quadBuf: WebGLBuffer | null;
      spriteTex: WebGLTexture | null;
      flowTex: WebGLTexture | null;
      hasFlow: boolean;
      contextLost: boolean;
    };

    let glRenderer: GlLipRenderer | null = null;
    let ctx2d: CanvasRenderingContext2D | null = null;

    const initGlResources = (
      gl: WebGLRenderingContext,
    ): Omit<GlLipRenderer, "spriteTex" | "flowTex" | "hasFlow" | "contextLost"> | null => {
      const compiled = compileProgram(gl, LIP_FLOW_VERTEX, LIP_FLOW_FRAGMENT, [
        "uStageSize",
        "uOrigin",
        "uCoverScale",
        "uPivot",
        "uFaceScale",
        "uFaceAngle",
        "uOffset",
        "uDrawSize",
        "uSprite",
        "uFlow",
        "uHasFlow",
        "uGrid",
        "uPatchSize",
        "uFlowMaxPx",
        "uPrimaryCell",
        "uSecondaryCell",
        "uBlend",
        "uOverlayAlpha",
        "uColorGain",
      ]);
      const quadBuf = gl.createBuffer();
      const quadAttr = gl.getAttribLocation(compiled.program, "aQuad");
      if (!quadBuf || quadAttr < 0) {
        gl.deleteProgram(compiled.program);
        if (quadBuf) gl.deleteBuffer(quadBuf);
        return null;
      }
      gl.bindBuffer(gl.ARRAY_BUFFER, quadBuf);
      gl.bufferData(
        gl.ARRAY_BUFFER,
        new Float32Array([0, 0, 1, 0, 0, 1, 1, 0, 1, 1, 0, 1]),
        gl.STATIC_DRAW,
      );
      gl.disable(gl.DEPTH_TEST);
      gl.disable(gl.BLEND);
      gl.clearColor(0, 0, 0, 0);
      return {
        gl,
        program: compiled.program,
        locations: compiled.locations,
        quadAttr,
        quadBuf,
      };
    };

    try {
      const gl = overlayCanvas.getContext("webgl", {
        alpha: true,
        premultipliedAlpha: true,
        antialias: true,
        depth: false,
        powerPreference: "low-power",
      });
      if (gl && !gl.isContextLost()) {
        const core = initGlResources(gl);
        if (core) {
          glRenderer = {
            ...core,
            spriteTex: null,
            flowTex: null,
            hasFlow: false,
            contextLost: false,
          };
        }
      }
    } catch {
      glRenderer = null;
    }

    if (!glRenderer) {
      try {
        ctx2d = overlayCanvas.getContext("2d");
      } catch {
        ctx2d = null;
      }
    }
    if (!glRenderer && !ctx2d) return;

    const uploadGlTexture = (
      gl: WebGLRenderingContext,
      unit: number,
      img: HTMLImageElement,
      format: number,
    ): WebGLTexture | null => {
      if (gl.isContextLost() || !img.complete || img.naturalWidth === 0) {
        return null;
      }
      const tex = gl.createTexture();
      if (!tex) return null;
      gl.activeTexture(gl.TEXTURE0 + unit);
      gl.bindTexture(gl.TEXTURE_2D, tex);
      gl.pixelStorei(gl.UNPACK_ALIGNMENT, 1);
      gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, 0);
      gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, 0);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
      gl.texImage2D(gl.TEXTURE_2D, 0, format, format, gl.UNSIGNED_BYTE, img);
      return tex;
    };

    const uploadDummyFlowTex = (gl: WebGLRenderingContext): WebGLTexture | null => {
      const tex = gl.createTexture();
      if (!tex) return null;
      gl.activeTexture(gl.TEXTURE1);
      gl.bindTexture(gl.TEXTURE_2D, tex);
      gl.pixelStorei(gl.UNPACK_ALIGNMENT, 1);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.NEAREST);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
      gl.texImage2D(
        gl.TEXTURE_2D,
        0,
        gl.RGBA,
        1,
        1,
        0,
        gl.RGBA,
        gl.UNSIGNED_BYTE,
        new Uint8Array([128, 128, 128, 255]),
      );
      return tex;
    };

    const onContextLost = (ev: Event) => {
      ev.preventDefault();
      if (glRenderer) {
        glRenderer.contextLost = true;
        glRenderer.program = null;
        glRenderer.quadBuf = null;
        glRenderer.spriteTex = null;
        glRenderer.flowTex = null;
        glRenderer.hasFlow = false;
      }
    };
    const onContextRestored = () => {
      if (!glRenderer) return;
      try {
        const core = initGlResources(glRenderer.gl);
        if (!core) return;
        glRenderer.program = core.program;
        glRenderer.locations = core.locations;
        glRenderer.quadAttr = core.quadAttr;
        glRenderer.quadBuf = core.quadBuf;
        glRenderer.contextLost = false;
        if (assets) {
          glRenderer.spriteTex = uploadGlTexture(
            glRenderer.gl,
            0,
            assets.sprite,
            glRenderer.gl.RGBA,
          );
          glRenderer.flowTex = assets.flow
            ? uploadGlTexture(glRenderer.gl, 1, assets.flow, glRenderer.gl.RGB)
            : uploadDummyFlowTex(glRenderer.gl);
          glRenderer.hasFlow = Boolean(assets.flow && glRenderer.flowTex);
          stageEl.dataset.lipsyncMode = "studio-flow-viseme";
          stageEl.dataset.lipsyncRenderer = glRenderer.hasFlow
            ? "webgl-flow"
            : "webgl-blend";
        }
      } catch {
        glRenderer.contextLost = true;
      }
    };
    if (glRenderer) {
      overlayCanvas.addEventListener("webglcontextlost", onContextLost);
      overlayCanvas.addEventListener("webglcontextrestored", onContextRestored);
    }

    let cancelled = false;
    let rafId = 0;
    let rvfcId: number | null = null;
    let presentedMediaTime: number | null = null;
    let assets: LipSyncAssets | null = null;
    let scratch: HTMLCanvasElement | null = null;
    let scratchCtx: CanvasRenderingContext2D | null = null;
    let resizeObserver: ResizeObserver | null = null;
    let cssW = 0;
    let cssH = 0;
    let dpr = 1;
    let lastNow: number | null = null;
    let fallbackPhase = 0;
    let fallbackOverlay = 0;
    let lastVisemeAttr = "SIL";
    let lastSpeakingAttr = "false";

    // Track the exact composited video frame timestamp via requestVideoFrameCallback
    // so Maya's lip-sync patch stays locked to the presented frame without 1-2 frame drift.
    type VideoWithRVFC = HTMLVideoElement & {
      requestVideoFrameCallback?: (
        cb: (now: number, metadata: { mediaTime: number }) => void,
      ) => number;
      cancelVideoFrameCallback?: (id: number) => void;
    };
    const idleElForRvfc = idleVideoRef.current as VideoWithRVFC | null;
    const onVideoFrame = (_now: number, meta: { mediaTime: number }) => {
      if (cancelled) return;
      presentedMediaTime = meta.mediaTime;
      if (idleElForRvfc?.requestVideoFrameCallback) {
        rvfcId = idleElForRvfc.requestVideoFrameCallback(onVideoFrame);
      }
    };
    if (idleElForRvfc?.requestVideoFrameCallback) {
      rvfcId = idleElForRvfc.requestVideoFrameCallback(onVideoFrame);
    }

    const syncSize = () => {
      const rect = stageEl.getBoundingClientRect();
      if (!rect.width || !rect.height) return;
      cssW = rect.width;
      cssH = rect.height;
      dpr = Math.min(window.devicePixelRatio || 1, 2);
      const pw = Math.max(1, Math.round(cssW * dpr));
      const ph = Math.max(1, Math.round(cssH * dpr));
      if (overlayCanvas.width !== pw || overlayCanvas.height !== ph) {
        overlayCanvas.width = pw;
        overlayCanvas.height = ph;
      }
    };

    syncSize();
    if (typeof ResizeObserver !== "undefined") {
      resizeObserver = new ResizeObserver(syncSize);
      resizeObserver.observe(stageEl);
    }

    void loadLipSyncAssets()
      .then((loaded) => {
        if (cancelled) return;
        assets = loaded;
        if (glRenderer) {
          if (!glRenderer.contextLost && !glRenderer.gl.isContextLost()) {
            glRenderer.spriteTex = uploadGlTexture(
              glRenderer.gl,
              0,
              loaded.sprite,
              glRenderer.gl.RGBA,
            );
            glRenderer.flowTex = loaded.flow
              ? uploadGlTexture(glRenderer.gl, 1, loaded.flow, glRenderer.gl.RGB)
              : uploadDummyFlowTex(glRenderer.gl);
            glRenderer.hasFlow = Boolean(loaded.flow && glRenderer.flowTex);
            stageEl.dataset.lipsyncMode = "studio-flow-viseme";
            stageEl.dataset.lipsyncRenderer = glRenderer.hasFlow
              ? "webgl-flow"
              : "webgl-blend";
          }
        } else {
          scratch = document.createElement("canvas");
          scratch.width = loaded.track.patch.w;
          scratch.height = loaded.track.patch.h;
          scratchCtx = scratch.getContext("2d");
          stageEl.dataset.lipsyncMode = "studio-flow-viseme";
          stageEl.dataset.lipsyncRenderer = "canvas-2d";
        }
      })
      .catch(() => {
        if (!cancelled) {
          stageEl.dataset.lipsyncMode = "fallback";
        }
      });

    const fallbackCycle = [
      VISEME_INDEX_BY_ID.AA,
      VISEME_INDEX_BY_ID.EH,
      VISEME_INDEX_BY_ID.PP,
      VISEME_INDEX_BY_ID.OH,
      VISEME_INDEX_BY_ID.EE,
      VISEME_INDEX_BY_ID.DD,
      VISEME_INDEX_BY_ID.OU,
    ];

    const renderFrame = (now: number) => {
      if (cancelled) return;
      const dt =
        lastNow === null ? 0.016 : clamp((now - lastNow) / 1000, 0.004, 0.08);
      lastNow = now;

      if (cssW <= 0 || cssH <= 0) {
        syncSize();
      }
      if (cssW <= 0 || cssH <= 0) {
        rafId = window.requestAnimationFrame(renderFrame);
        return;
      }

      // Always clear unconditionally at the top of each frame so a video stall
      // or readyState drop never leaves a frozen mouth patch painted on screen.
      const glReady = Boolean(
        glRenderer && !glRenderer.contextLost && !glRenderer.gl.isContextLost(),
      );
      if (glReady && glRenderer) {
        const { gl } = glRenderer;
        gl.viewport(0, 0, overlayCanvas.width, overlayCanvas.height);
        gl.clear(gl.COLOR_BUFFER_BIT);
      } else if (!glRenderer && ctx2d) {
        ctx2d.setTransform(dpr, 0, 0, dpr, 0, 0);
        ctx2d.clearRect(0, 0, cssW, cssH);
      }

      const driver = lipSyncDriverRef.current;
      const audioTime = getAudioTimeRef.current?.() ?? null;
      let primary = VISEME_INDEX_BY_ID.SIL;
      let secondary = VISEME_INDEX_BY_ID.SIL;
      let blend = 0;
      let overlayAlpha = 0;
      let energy = 0;
      let talkingNow = false;

      if (driver && audioTime !== null) {
        const sample = driver.sampleAt(audioTime, dt);
        primary = sample.primary;
        secondary = sample.secondary;
        blend = sample.blend;
        overlayAlpha = sample.overlayAlpha;
        energy = sample.level;
        talkingNow = sample.speaking;
      } else if (driver) {
        // Suspended or idle AudioContext: keep lips closed cleanly instead of
        // running a synthetic speaking cycle.
        primary = VISEME_INDEX_BY_ID.SIL;
        secondary = VISEME_INDEX_BY_ID.SIL;
        blend = 0;
        overlayAlpha = 0;
        energy = 0;
        talkingNow = false;
      } else {
        const lvl = audioLevelRef.current;
        talkingNow = speakingRef.current || lvl > 0.045;
        energy = talkingNow ? Math.max(lvl, 0.25) : 0;
        const alphaTarget = talkingNow ? 1 : 0;
        fallbackOverlay +=
          (alphaTarget - fallbackOverlay) *
          (1 - Math.exp(-dt * (talkingNow ? 26 : 28)));
        overlayAlpha = fallbackOverlay;
        if (talkingNow) {
          fallbackPhase += dt * (7.5 + energy * 4.5);
          const idx0 = Math.floor(fallbackPhase) % fallbackCycle.length;
          const idx1 = (idx0 + 1) % fallbackCycle.length;
          primary = fallbackCycle[idx0]!;
          secondary = fallbackCycle[idx1]!;
          blend = fallbackPhase - Math.floor(fallbackPhase);
        } else {
          primary = VISEME_INDEX_BY_ID.SIL;
          secondary = VISEME_INDEX_BY_ID.SIL;
          blend = 0;
        }
      }

      const visName = VISEME_IDS[primary] ?? "SIL";
      if (visName !== lastVisemeAttr) {
        lastVisemeAttr = visName;
        stageEl.dataset.viseme = visName;
      }
      const speakingAttr = talkingNow ? "true" : "false";
      if (speakingAttr !== lastSpeakingAttr) {
        lastSpeakingAttr = speakingAttr;
        stageEl.dataset.speaking = speakingAttr;
      }

      // Composite tracked Google AI Studio mouth/jaw patch directly onto Maya's live video
      const idleEl = idleVideoRef.current;
      if (
        assets &&
        overlayAlpha > 0.005 &&
        idleEl &&
        idleEl.readyState >= 2 &&
        assets.track.frames.length > 0
      ) {
        const { sprite, track } = assets;
        const { w: pw, h: ph, cols, rows, offsetX, offsetY, drawW, drawH } =
          track.patch;
        const fCount = track.frames.length;
        const mediaTime =
          presentedMediaTime !== null && Number.isFinite(presentedMediaTime)
            ? presentedMediaTime
            : Number.isFinite(idleEl.currentTime)
              ? idleEl.currentTime
              : 0;
        const rawFrame = mediaTime * track.fps;
        const fWrapped = ((rawFrame % fCount) + fCount) % fCount;
        const f0 = Math.floor(fWrapped);
        const f1 = (f0 + 1) % fCount;
        const frac = fWrapped - f0;
        const t0 = track.frames[f0]!;
        const t1 = track.frames[f1]!;
        const cx = (t0[0] ?? 0) + ((t1[0] ?? 0) - (t0[0] ?? 0)) * frac;
        const cy = (t0[1] ?? 0) + ((t1[1] ?? 0) - (t0[1] ?? 0)) * frac;
        const faceScale = (t0[2] ?? 1) + ((t1[2] ?? 1) - (t0[2] ?? 1)) * frac;
        const faceAngle = (t0[3] ?? 0) + ((t1[3] ?? 0) - (t0[3] ?? 0)) * frac;
        const rGain = clamp(
          (t0[4] ?? 1) + ((t1[4] ?? 1) - (t0[4] ?? 1)) * frac,
          0.9,
          1.1,
        );
        const gGain = clamp(
          (t0[5] ?? 1) + ((t1[5] ?? 1) - (t0[5] ?? 1)) * frac,
          0.9,
          1.1,
        );
        const bGain = clamp(
          (t0[6] ?? 1) + ((t1[6] ?? 1) - (t0[6] ?? 1)) * frac,
          0.9,
          1.1,
        );

        // Exact CSS `object-cover object-top` projection from 1280x720 video -> stage box
        const coverScale = Math.max(
          cssW / track.videoWidth,
          cssH / track.videoHeight,
        );
        const originX = (cssW - track.videoWidth * coverScale) * 0.5;
        const originY = 0;

        const pCol = primary % cols;
        const pRow = Math.floor(primary / cols);
        const sCol = secondary % cols;
        const sRow = Math.floor(secondary / cols);
        const activeBlend = secondary !== primary ? clamp(blend, 0, 1) : 0;

        if (
          glReady &&
          glRenderer?.program &&
          glRenderer.quadBuf &&
          glRenderer.spriteTex
        ) {
          const { gl, program, locations, quadAttr, quadBuf, spriteTex, flowTex, hasFlow } =
            glRenderer;
          gl.useProgram(program);
          gl.activeTexture(gl.TEXTURE0);
          gl.bindTexture(gl.TEXTURE_2D, spriteTex);
          gl.uniform1i(locations.uSprite ?? null, 0);
          if (flowTex) {
            gl.activeTexture(gl.TEXTURE1);
            gl.bindTexture(gl.TEXTURE_2D, flowTex);
            gl.uniform1i(locations.uFlow ?? null, 1);
          }
          gl.uniform1f(locations.uHasFlow ?? null, hasFlow ? 1.0 : 0.0);
          gl.uniform2f(locations.uStageSize ?? null, cssW, cssH);
          gl.uniform2f(locations.uOrigin ?? null, originX, originY);
          gl.uniform1f(locations.uCoverScale ?? null, coverScale);
          gl.uniform2f(locations.uPivot ?? null, cx, cy);
          gl.uniform1f(locations.uFaceScale ?? null, faceScale);
          gl.uniform1f(locations.uFaceAngle ?? null, faceAngle);
          gl.uniform2f(locations.uOffset ?? null, offsetX, offsetY);
          gl.uniform2f(locations.uDrawSize ?? null, drawW, drawH);
          gl.uniform2f(locations.uGrid ?? null, cols, rows);
          gl.uniform2f(locations.uPatchSize ?? null, pw, ph);
          gl.uniform1f(locations.uFlowMaxPx ?? null, track.flowMaxPx ?? 14.0);
          gl.uniform2f(locations.uPrimaryCell ?? null, pCol, pRow);
          gl.uniform2f(locations.uSecondaryCell ?? null, sCol, sRow);
          gl.uniform1f(locations.uBlend ?? null, activeBlend);
          gl.uniform1f(locations.uOverlayAlpha ?? null, overlayAlpha);
          gl.uniform3f(locations.uColorGain ?? null, rGain, gGain, bGain);

          gl.bindBuffer(gl.ARRAY_BUFFER, quadBuf);
          gl.enableVertexAttribArray(quadAttr);
          gl.vertexAttribPointer(quadAttr, 2, gl.FLOAT, false, 0, 0);
          gl.drawArrays(gl.TRIANGLES, 0, 6);
          gl.disableVertexAttribArray(quadAttr);
        } else if (ctx2d && scratch && scratchCtx) {
          scratchCtx.clearRect(0, 0, pw, ph);
          scratchCtx.globalCompositeOperation = "source-over";
          scratchCtx.globalAlpha = 1;
          scratchCtx.drawImage(
            sprite,
            pCol * pw,
            pRow * ph,
            pw,
            ph,
            0,
            0,
            pw,
            ph,
          );
          if (activeBlend > 0.015) {
            scratchCtx.globalCompositeOperation = "source-atop";
            scratchCtx.globalAlpha = activeBlend;
            scratchCtx.drawImage(
              sprite,
              sCol * pw,
              sRow * ph,
              pw,
              ph,
              0,
              0,
              pw,
              ph,
            );
            scratchCtx.globalCompositeOperation = "source-over";
            scratchCtx.globalAlpha = 1;
          }

          ctx2d.save();
          ctx2d.globalAlpha = overlayAlpha;
          ctx2d.translate(originX + cx * coverScale, originY + cy * coverScale);
          ctx2d.rotate(faceAngle);
          const s = coverScale * faceScale;
          ctx2d.drawImage(
            scratch,
            offsetX * s,
            offsetY * s,
            drawW * s,
            drawH * s,
          );
          ctx2d.restore();
        }
      }

      rafId = window.requestAnimationFrame(renderFrame);
    };

    rafId = window.requestAnimationFrame(renderFrame);

    return () => {
      cancelled = true;
      if (rafId) window.cancelAnimationFrame(rafId);
      if (rvfcId !== null && idleElForRvfc?.cancelVideoFrameCallback) {
        idleElForRvfc.cancelVideoFrameCallback(rvfcId);
      }
      if (glRenderer) {
        overlayCanvas.removeEventListener("webglcontextlost", onContextLost);
        overlayCanvas.removeEventListener(
          "webglcontextrestored",
          onContextRestored,
        );
        try {
          const { gl, program, quadBuf, spriteTex, flowTex } = glRenderer;
          if (!glRenderer.contextLost && !gl.isContextLost()) {
            gl.clear(gl.COLOR_BUFFER_BIT);
            if (spriteTex) gl.deleteTexture(spriteTex);
            if (flowTex) gl.deleteTexture(flowTex);
            if (quadBuf) gl.deleteBuffer(quadBuf);
            if (program) gl.deleteProgram(program);
          }
        } catch {
          // Ignore teardown errors on already-lost contexts.
        }
      } else if (ctx2d) {
        ctx2d.clearRect(0, 0, overlayCanvas.width, overlayCanvas.height);
      }
      resizeObserver?.disconnect();
    };
  }, [videoFailed]);

  useEffect(() => {
    if (!videoFailed) return;
    const stageEl = stageRef.current;
    const canvasEl = canvasRef.current;
    if (!stageEl || !canvasEl || typeof window === "undefined") return;

    let cancelled = false;
    let rafId = 0;
    let gl: WebGLRenderingContext | null = null;
    let resizeObserver: ResizeObserver | null = null;
    const horizontal: SpringAxis = { value: 0, velocity: 0, target: 0 };
    const vertical: SpringAxis = { value: 0, velocity: 0, target: 0 };

    const onPointerMove = (e: PointerEvent) => {
      const rect = stageEl.getBoundingClientRect();
      if (!rect.width || !rect.height) return;
      const nx = ((e.clientX - rect.left) / rect.width - 0.5) * 2;
      const ny = ((e.clientY - rect.top) / rect.height - 0.5) * 2;
      horizontal.target = clamp(nx * 0.42, -0.55, 0.55);
      vertical.target = clamp(-ny * 0.3, -0.4, 0.4);
    };
    const onPointerLeave = () => {
      horizontal.target = 0;
      vertical.target = 0;
    };

    stageEl.addEventListener("pointermove", onPointerMove);
    stageEl.addEventListener("pointerleave", onPointerLeave);

    async function init() {
      const [photo, depth] = await Promise.all([
        loadImage(PORTRAIT_URL),
        loadImage(DEPTH_URL),
      ]);
      if (cancelled || !canvasEl || !stageEl) return;

      try {
        gl = canvasEl.getContext("webgl", {
          alpha: false,
          antialias: true,
          depth: true,
          powerPreference: "low-power",
        });
      } catch {
        gl = null;
      }
      if (!gl) return;

      const field = sampleDepthImage(depth);
      const vertices: number[] = [];
      const faces: number[] = [];
      for (let y = 0; y <= ROWS; y++) {
        for (let x = 0; x <= COLS; x++) {
          const u = x / COLS;
          const v = y / ROWS;
          const i = y * (COLS + 1) + x;
          const below = i + COLS + 1;
          vertices.push(u, v, field(u, v));
          if (x < COLS && y < ROWS) {
            faces.push(i, below, i + 1, i + 1, below, below + 1);
          }
        }
      }

      const glMesh = compileProgram(gl, MESH_VERTEX, MESH_FRAGMENT, [
        "uCamera",
        "uPivotZ",
        "uPose",
        "uFace",
        "uPortrait",
        "uDepth",
        "uBite",
        "uDepthTexel",
        "uAngles",
      ]);
      const glDust = compileProgram(gl, DUST_VERTEX, DUST_FRAGMENT, [
        "uCamera",
        "uTime",
        "uDpr",
      ]);
      const surfaceAttr = gl.getAttribLocation(glMesh.program, "aSurface");
      const moteAttr = gl.getAttribLocation(glDust.program, "aMote");

      const makeBuffer = (target: number, data: ArrayBufferView) => {
        const b = gl!.createBuffer();
        gl!.bindBuffer(target, b);
        gl!.bufferData(target, data, gl!.STATIC_DRAW);
        return b;
      };
      const bindTexture = (
        unit: number,
        source: HTMLImageElement | Uint8Array,
      ) => {
        gl!.activeTexture(gl!.TEXTURE0 + unit);
        gl!.bindTexture(gl!.TEXTURE_2D, gl!.createTexture());
        gl!.texParameteri(gl!.TEXTURE_2D, gl!.TEXTURE_MIN_FILTER, gl!.LINEAR);
        gl!.texParameteri(gl!.TEXTURE_2D, gl!.TEXTURE_MAG_FILTER, gl!.LINEAR);
        gl!.texParameteri(
          gl!.TEXTURE_2D,
          gl!.TEXTURE_WRAP_S,
          gl!.CLAMP_TO_EDGE,
        );
        gl!.texParameteri(
          gl!.TEXTURE_2D,
          gl!.TEXTURE_WRAP_T,
          gl!.CLAMP_TO_EDGE,
        );
        if (source instanceof Uint8Array) {
          gl!.texImage2D(
            gl!.TEXTURE_2D,
            0,
            gl!.LUMINANCE,
            source.length,
            1,
            0,
            gl!.LUMINANCE,
            gl!.UNSIGNED_BYTE,
            source,
          );
        } else {
          gl!.texImage2D(
            gl!.TEXTURE_2D,
            0,
            gl!.RGBA,
            gl!.RGBA,
            gl!.UNSIGNED_BYTE,
            source,
          );
        }
      };

      const surfaceBuf = makeBuffer(
        gl.ARRAY_BUFFER,
        new Float32Array(vertices),
      );
      const facesBuf = makeBuffer(
        gl.ELEMENT_ARRAY_BUFFER,
        new Uint16Array(faces),
      );

      const motes: number[] = [];
      let seed = 2401;
      const rand = () => {
        seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
        return seed / 4294967296;
      };
      for (let i = 0; i < 40; i++) {
        let x = rand();
        const y = rand();
        if (x > 0.45 && x < 0.65 && y > 0.18 && y < 0.45) x += 0.25;
        motes.push(x, y, 0.055 + rand() * (i % 4 === 0 ? 0.92 : 0.3), rand());
      }
      const motesBuf = makeBuffer(gl.ARRAY_BUFFER, new Float32Array(motes));

      bindTexture(0, photo);
      bindTexture(1, depth);
      bindTexture(
        2,
        Uint8Array.from(TOOTH_EDGE, (yVal) => Math.round((yVal - 316) * 8)),
      );

      gl.useProgram(glMesh.program);
      gl.uniform1i(glMesh.locations.uPortrait ?? null, 0);
      gl.uniform1i(glMesh.locations.uDepth ?? null, 1);
      gl.uniform1i(glMesh.locations.uBite ?? null, 2);
      gl.uniform2f(
        glMesh.locations.uDepthTexel ?? null,
        1 / Math.max(1, depth.naturalWidth || depth.width),
        1 / Math.max(1, depth.naturalHeight || depth.height),
      );
      gl.uniform1f(
        glMesh.locations.uPivotZ ?? null,
        (field(0.56, 0.285) * 0.43 + 0.76 * 0.57) * RELIEF,
      );
      gl.enable(gl.DEPTH_TEST);
      gl.depthFunc(gl.LEQUAL);
      gl.clearColor(0.055, 0.078, 0.09, 1);
      gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);

      const cameraMat = new Float32Array(16);
      const frame: FrameState = {
        t: 0,
        yaw: 0,
        pitch: 0,
        breath: 0,
        blink: 0,
        jaw: 0,
        nod: 0,
        dpr: 1,
      };
      let lastNow: number | null = null;
      let nextBlink = 2.6;
      let blinkStart = -Infinity;
      let smoothedJaw = 0;

      const syncSize = () => {
        if (!stageEl || !canvasEl) return;
        const rect = stageEl.getBoundingClientRect();
        if (!rect.width || !rect.height) return;
        const dpr = Math.min(window.devicePixelRatio || 1, 2);
        const w = Math.max(1, Math.round(rect.width * dpr));
        const h = Math.max(1, Math.round(rect.height * dpr));
        if (canvasEl.width !== w || canvasEl.height !== h) {
          canvasEl.width = w;
          canvasEl.height = h;
          frame.dpr = dpr;
        }
      };

      syncSize();
      if (typeof ResizeObserver !== "undefined") {
        resizeObserver = new ResizeObserver(syncSize);
        resizeObserver.observe(stageEl);
      }

      const draw = (now: number) => {
        if (cancelled || !gl || !canvasEl) return;
        const dt =
          lastNow === null ? 0.016 : clamp((now - lastNow) / 1000, 0, 0.08);
        lastNow = now;
        frame.t += dt;
        const t = frame.t;

        stepSpring(horizontal, dt);
        stepSpring(vertical, dt);
        const sway = (t * TAU) / 6.8;
        frame.yaw =
          (4.4 * Math.sin(sway) * (1 - Math.abs(horizontal.value)) +
            14 * horizontal.value) *
          DEG;
        frame.pitch =
          (2.0 * Math.sin(2 * sway) * (1 - Math.abs(vertical.value)) +
            9 * vertical.value) *
          DEG;
        frame.breath = Math.sin(TAU * 0.24 * t);

        if (t >= nextBlink) {
          blinkStart = t;
          nextBlink = t + 2.7 + 1.9 * Math.random();
        }
        const blinkElapsed = t - blinkStart;
        frame.blink =
          smooth(0, 0.085, blinkElapsed) *
          (1 - smooth(0.105, 0.24, blinkElapsed));

        const isSpeaking = speakingRef.current;
        const liveAudio = audioLevelRef.current;
        const syllable =
          0.5 +
          0.3 * Math.sin(2.72 * t * TAU) +
          0.16 * Math.sin(4.63 * t * TAU + 0.6);
        const targetJaw = isSpeaking
          ? clamp(
              Math.max(liveAudio * 1.15, 0.28) * (0.62 + 0.38 * syllable),
              0,
              1,
            )
          : 0;
        const jawRate = isSpeaking ? 20 : 30;
        smoothedJaw += (targetJaw - smoothedJaw) * Math.min(1, dt * jawRate);
        frame.jaw = smoothedJaw;
        frame.nod = isSpeaking
          ? smoothedJaw *
            (0.02 * Math.sin(1.05 * t * TAU) + 0.008 * Math.sin(2.1 * t * TAU))
          : 0;

        const matrix = buildPerspectiveMatrix(
          frame.yaw,
          frame.pitch,
          canvasEl.width / Math.max(1, canvasEl.height),
          cameraMat,
        );
        gl.viewport(0, 0, gl.drawingBufferWidth, gl.drawingBufferHeight);
        gl.depthMask(true);
        gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
        gl.disable(gl.BLEND);
        gl.useProgram(glMesh.program);
        gl.uniformMatrix4fv(glMesh.locations.uCamera ?? null, false, matrix);
        gl.uniform2f(glMesh.locations.uAngles ?? null, frame.yaw, frame.pitch);
        gl.uniform4f(
          glMesh.locations.uPose ?? null,
          0.032 * Math.sin(0.86 * t + 0.3) - 0.11 * frame.yaw,
          0.018 * Math.sin(1.03 * t + 0.7) + frame.nod,
          0.016 * Math.sin(0.72 * t) - 0.034 * frame.yaw,
          frame.breath,
        );
        gl.uniform2f(glMesh.locations.uFace ?? null, frame.jaw, frame.blink);
        gl.bindBuffer(gl.ARRAY_BUFFER, surfaceBuf);
        gl.enableVertexAttribArray(surfaceAttr);
        gl.vertexAttribPointer(surfaceAttr, 3, gl.FLOAT, false, 0, 0);
        gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, facesBuf);
        gl.drawElements(gl.TRIANGLES, faces.length, gl.UNSIGNED_SHORT, 0);
        gl.disableVertexAttribArray(surfaceAttr);

        gl.enable(gl.BLEND);
        gl.depthMask(false);
        gl.useProgram(glDust.program);
        gl.uniformMatrix4fv(glDust.locations.uCamera ?? null, false, matrix);
        gl.uniform1f(glDust.locations.uTime ?? null, t);
        gl.uniform1f(glDust.locations.uDpr ?? null, frame.dpr);
        gl.bindBuffer(gl.ARRAY_BUFFER, motesBuf);
        gl.enableVertexAttribArray(moteAttr);
        gl.vertexAttribPointer(moteAttr, 4, gl.FLOAT, false, 0, 0);
        gl.drawArrays(gl.POINTS, 0, motes.length / 4);
        gl.disableVertexAttribArray(moteAttr);
        gl.depthMask(true);

        rafId = window.requestAnimationFrame(draw);
      };

      if (!cancelled) {
        setRenderMode("webgl");
        rafId = window.requestAnimationFrame(draw);
      }
    }

    void init().catch(() => {
      // Fallback poster portrait remains visible cleanly if WebGL or asset load is unavailable.
    });

    return () => {
      cancelled = true;
      if (rafId) window.cancelAnimationFrame(rafId);
      resizeObserver?.disconnect();
      stageEl.removeEventListener("pointermove", onPointerMove);
      stageEl.removeEventListener("pointerleave", onPointerLeave);
      if (gl) {
        try {
          gl.getExtension("WEBGL_lose_context")?.loseContext();
        } catch {
          // Ignore teardown errors on already-lost contexts.
        }
      }
    };
  }, [videoFailed]);

  return (
    <div
      ref={stageRef}
      data-testid="maya-living-avatar"
      data-render-mode={videoFailed ? renderMode : "video"}
      data-lipsync-mode={videoFailed ? "fallback" : "studio-flow-viseme"}
      data-viseme="SIL"
      data-speaking={isActivelyTalking ? "true" : "false"}
      data-turn-state={resolvedTurnState}
      className={cn(
        "relative overflow-hidden bg-[#0E1417] select-none transition-shadow duration-75",
        isActivelyTalking
          ? "ring-2 ring-[#E27113]/75 ring-inset"
          : resolvedTurnState === "thinking"
            ? "ring-2 ring-[#3897CC]/75 ring-inset"
            : "ring-1 ring-[#3897CC]/30 ring-inset",
        variant === "mini"
          ? "h-full w-full rounded-xl"
          : "aspect-[4/3] w-full rounded-lg",
        className,
      )}
    >
      <img
        src={PORTRAIT_URL}
        alt="Maya, your Momentum Digital AI Account Manager"
        className={cn(
          "h-full w-full object-cover object-top transition-opacity duration-300",
          !videoFailed || renderMode === "webgl" ? "opacity-0" : "opacity-100",
        )}
      />

      {!videoFailed && (
        <>
          <video
            ref={idleVideoRef}
            data-testid="maya-video-idle"
            src={IDLE_VIDEO_URL}
            poster={PORTRAIT_URL}
            autoPlay
            loop
            muted
            playsInline
            preload="auto"
            onError={() => {
              setVideoFailed(true);
              setRenderMode("poster");
            }}
            className="pointer-events-none absolute inset-0 h-full w-full object-cover object-top"
          />
          <canvas
            ref={lipCanvasRef}
            data-testid="maya-lipsync-canvas"
            aria-hidden="true"
            className="pointer-events-none absolute inset-0 h-full w-full"
          />
        </>
      )}

      {videoFailed && (
        <canvas
          ref={canvasRef}
          aria-hidden="true"
          className={cn(
            "pointer-events-none absolute inset-0 h-full w-full transition-opacity duration-300",
            renderMode === "webgl" ? "opacity-100" : "opacity-0",
          )}
        />
      )}
    </div>
  );
}
