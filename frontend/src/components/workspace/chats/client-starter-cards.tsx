"use client";

import { LifeBuoyIcon, SparklesIcon } from "lucide-react";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { escalateToManager } from "@/core/autonomy/api";

export type StarterCardItem = {
  id: string;
  title: string;
  subtitle: string;
  prompt: string;
};

export const CLIENT_STARTER_CARDS: readonly StarterCardItem[] = [
  {
    id: "connect-all",
    title: "Connect all my profiles",
    subtitle: "Wire Google, GBP, Meta, LinkedIn & Ads in one guided pass",
    prompt:
      "Connect all my enabled business profiles in one guided flow with Maya and show me what is already linked vs ready for one click.",
  },
  {
    id: "holiday-hours",
    title: "Update holiday hours",
    subtitle: "Draft customer update + GBP special hours for approval",
    prompt:
      "Draft a short holiday hours customer update and a Google Business Profile special-hours change. Save both as drafts for my approval.",
  },
  {
    id: "review-reply",
    title: "Reply to Google reviews",
    subtitle: "Draft polite, specific responses queued in Approvals",
    prompt:
      "Check our newest Google Business Profile reviews and draft specific owner replies ready for my approval.",
  },
  {
    id: "seo-aeo-audit",
    title: "Check Google & AI visibility",
    subtitle: "Audit SEO, schema, and ChatGPT / Gemini / Claude / Perplexity",
    prompt:
      "Run our 24-hour SEO and AEO visibility audit across Google, ChatGPT, Gemini, Claude, and Perplexity, and list the top 3 fixes.",
  },
  {
    id: "weekly-social",
    title: "Build this week's posts",
    subtitle: "Fresh GBP + social drafts on one approval calendar",
    prompt:
      "Create this week's Google Business Profile post and social media drafts for our enabled channels, and queue them in Approvals.",
  },
];

export function ClientStarterCards({
  onSelectPrompt,
  threadId,
  showEscalate = true,
}: {
  onSelectPrompt: (prompt: string) => void;
  threadId?: string | null;
  showEscalate?: boolean;
}) {
  const [escalating, setEscalating] = useState(false);
  const [escalatedTitle, setEscalatedTitle] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function handleEscalate() {
    setEscalating(true);
    setError(null);
    try {
      const res = await escalateToManager({
        topic: "Account manager help requested from workspace",
        reason: "User clicked 'Escalate to Momentum Manager' from the simple Client View starter deck.",
        thread_id: threadId ?? null,
      });
      setEscalatedTitle(res.title);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not escalate right now.");
    } finally {
      setEscalating(false);
    }
  }

  return (
    <div className="mx-auto w-full max-w-3xl space-y-3" data-testid="client-starter-cards">
      <div className="grid gap-2.5 sm:grid-cols-2 lg:grid-cols-3">
        {CLIENT_STARTER_CARDS.map((card) => (
          <button
            key={card.id}
            type="button"
            data-testid={`starter-card-${card.id}`}
            onClick={() => onSelectPrompt(card.prompt)}
            className="border-border bg-background hover:border-primary/60 hover:bg-muted/40 flex flex-col gap-1 rounded-xl border p-3 text-left transition-colors"
          >
            <div className="flex items-center gap-1.5 text-sm font-semibold">
              <SparklesIcon className="text-primary size-3.5 shrink-0" />
              <span>{card.title}</span>
            </div>
            <p className="text-muted-foreground text-xs">{card.subtitle}</p>
          </button>
        ))}
      </div>

      {showEscalate && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border px-3 py-2 text-xs">
          <span className="text-muted-foreground">
            {escalatedTitle
              ? `Sent to your Momentum Manager (${escalatedTitle}).`
              : "Want a human Momentum Account Manager to review or take over?"}
          </span>
          <Button
            type="button"
            size="sm"
            variant="outline"
            disabled={escalating || Boolean(escalatedTitle)}
            data-testid="escalate-to-manager-btn"
            onClick={() => void handleEscalate()}
            className="h-7 gap-1.5 text-xs"
          >
            <LifeBuoyIcon className="size-3.5" />
            {escalatedTitle
              ? "Escalated"
              : escalating
                ? "Sending..."
                : "Escalate to Momentum Manager"}
          </Button>
          {error && <span className="text-destructive w-full">{error}</span>}
        </div>
      )}
    </div>
  );
}
