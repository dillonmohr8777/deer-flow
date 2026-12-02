"use client";

import { Pause, Play } from "lucide-react";
import { type CSSProperties } from "react";

import { type IntroMotion, LANDING_SCRIM_ALPHA } from "./intro-motion";

import styles from "./momobot.module.css";

/**
 * The scrapbook collage behind the cream sign-in sheet and the landing hero:
 * a single still collage image (public/momentum/films/momo-collage.webp) under
 * the tone scrim. Momo's own films sit in front of it and remain controlled by
 * the pause toggle and prefers-reduced-motion.
 */
export function ScrapbookBackdrop({
  motion,
  tone,
}: {
  motion: IntroMotion;
  tone: "royal" | "cream";
}) {
  return (
    <>
      <div
        className={styles.backdrop}
        data-tone={tone}
        data-live={motion.live}
        aria-hidden="true"
      >
        <img
          src="/momentum/films/momo-collage.webp"
          alt=""
          className={styles.collage}
          decoding="async"
        />
        <div
          className={styles.scrim}
          style={{ "--scrim-alpha": LANDING_SCRIM_ALPHA } as CSSProperties}
        />
      </div>
      {motion.motionOk && (
        <button
          type="button"
          className={styles.motionToggle}
          onClick={() => motion.setPaused(!motion.paused)}
        >
          {motion.paused ? (
            <Play size={14} aria-hidden="true" />
          ) : (
            <Pause size={14} aria-hidden="true" />
          )}
          <span>{motion.paused ? "Play motion" : "Pause motion"}</span>
        </button>
      )}
    </>
  );
}
