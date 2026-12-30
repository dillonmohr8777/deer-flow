"use client";

import {
  AlertTriangle,
  ArrowDown,
  ArrowUp,
  Ban,
  Check,
  CheckCircle2,
  Copy,
  ExternalLink,
  Eye,
  EyeOff,
  KeyRound,
  Layers,
  Linkedin,
  Play,
  Plus,
  Send,
  ShieldAlert,
  ShieldCheck,
  Trash2,
  Upload,
  Users,
  Webhook,
} from "lucide-react";
import { useEffect, useId, useMemo, useState, type FormEvent } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { writeTextToClipboard } from "@/core/clipboard";
import {
  useCreateLinkedInCampaign,
  useDeleteLinkedInCampaign,
  useDisconnectLinkedIn,
  useImportLinkedInProspects,
  useLinkedInCampaigns,
  useLinkedInIntents,
  useLinkedInProspects,
  useLinkedInStatus,
  usePublishLinkedInPost,
  usePullGhlContactsToLinkedIn,
  usePushLinkedInProspectToGhl,
  useRecordLinkedInIntentOutcome,
  useRenderLinkedInPreview,
  useStageLinkedInCampaign,
  useStartLinkedInOAuth,
  useUpdateLinkedInCampaign,
  useUpdateLinkedInConfig,
  useVerifyLinkedInConnection,
} from "@/core/tools/hooks";
import type {
  LinkedInCampaign,
  LinkedInCampaignStatus,
  LinkedInCampaignStep,
  LinkedInIntent,
  LinkedInIntentOutcome,
  LinkedInStepActionType,
  ToolPanelProps,
} from "@/core/tools/types";
import { cn } from "@/lib/utils";

type LinkedInSubView = "setup" | "sequences" | "desk";

const CONNECTION_REQUEST_MAX_CHARS = 300;
const POST_MAX_CHARS = 3000;
const WE_CONNECT_SEAT_PRICE_USD = 79;

const ACTION_TYPE_OPTIONS: readonly {
  value: LinkedInStepActionType;
  label: string;
}[] = [
  { value: "connection_request", label: "Connection Request" },
  { value: "follow_up_dm", label: "Follow-up DM" },
  { value: "inmail", label: "InMail" },
  { value: "profile_visit", label: "Profile Visit" },
  { value: "post_like", label: "Post Like" },
  { value: "endorse", label: "Endorse" },
  { value: "ghl_workflow", label: "GHL Workflow" },
];

const INTENT_STATUS_FILTERS: readonly { value: string; label: string }[] = [
  { value: "", label: "All" },
  { value: "staged", label: "Staged" },
  { value: "approved", label: "Approved" },
  { value: "sent", label: "Sent" },
  { value: "accepted", label: "Accepted" },
  { value: "replied", label: "Replied" },
  { value: "opted_out", label: "Opted Out" },
  { value: "delivery_unknown", label: "Delivery Unknown" },
  { value: "superseded", label: "Superseded" },
];

const SAMPLE_PROSPECT = {
  first_name: "Jordan",
  last_name: "Taylor",
  full_name: "Jordan Taylor",
  company: "Keystone HVAC",
  title: "Operations Director",
  city: "Philadelphia",
  state: "PA",
};

const DEFAULT_STEPS: LinkedInCampaignStep[] = [
  {
    step_order: 1,
    action_type: "connection_request",
    delay_days: 0,
    template:
      "{{Hi|Hey}} {first_name|there}, saw your work at {company}. Would love to connect and swap notes on AI growth ops in {city|your market}.",
  },
  {
    step_order: 2,
    action_type: "follow_up_dm",
    delay_days: 3,
    template:
      "Thanks for connecting, {first_name|there}. Quick question: how is {company} handling lead follow-up right now?",
  },
];

function renderLocalTemplatePreview(template: string): string {
  const withSpintax = template.replace(/\{\{([^{}]+)\}\}/g, (_m, group: string) => {
    const first = group.split("|")[0];
    return first ?? "";
  });
  const values: Record<string, string> = SAMPLE_PROSPECT;
  return withSpintax
    .replace(
      /\{([a-zA-Z0-9_]+)(?:\|([^{}]*))?\}/g,
      (_m, key: string, fallback?: string) => {
        const val = values[key];
        return val && val.length > 0 ? val : (fallback ?? "");
      },
    )
    .replace(/[ \t]{2,}/g, " ")
    .trim();
}

function actionTypeLabel(actionType: LinkedInStepActionType): string {
  return (
    ACTION_TYPE_OPTIONS.find((item) => item.value === actionType)?.label ??
    actionType.replace(/_/g, " ")
  );
}

function errorMessage(error: unknown): string {
  if (error instanceof Error && error.message) return error.message;
  return "Request failed. Check your connection and try again.";
}

function firstText(...values: Array<string | null | undefined>): string {
  for (const val of values) {
    if (typeof val === "string" && val.trim().length > 0) {
      return val;
    }
  }
  return "";
}

function intentProspectName(intent: LinkedInIntent): string {
  return firstText(
    intent.prospect?.full_name,
    intent.prospect_name,
    [intent.prospect_first_name, intent.prospect_last_name]
      .filter(Boolean)
      .join(" "),
    intent.prospect_id,
  );
}

function intentProspectCompany(intent: LinkedInIntent): string {
  return firstText(intent.prospect?.company, intent.prospect_company);
}

function intentProspectTitle(intent: LinkedInIntent): string {
  return firstText(intent.prospect?.title, intent.prospect_title);
}

function intentProspectUrl(intent: LinkedInIntent): string {
  return firstText(intent.prospect?.linkedin_url, intent.prospect_linkedin_url);
}

function isIntentSuppressed(intent: LinkedInIntent): boolean {
  return (
    intent.status === "replied" ||
    intent.status === "opted_out" ||
    intent.prospect?.suppressed === true ||
    intent.prospect_suppressed === true
  );
}

export function LinkedInToolPanel({ onNotify, onOpenTab }: ToolPanelProps) {
  const baseId = useId();
  const [subView, setSubView] = useState<LinkedInSubView>("setup");

  /* ---- API Status & Config State ---- */
  const statusQuery = useLinkedInStatus();
  const status = statusQuery.data;
  const updateConfig = useUpdateLinkedInConfig();
  const startOAuth = useStartLinkedInOAuth();
  const verifyConnection = useVerifyLinkedInConnection();
  const disconnectLinkedIn = useDisconnectLinkedIn();
  const publishPost = usePublishLinkedInPost();

  const [clientId, setClientId] = useState("");
  const [clientSecret, setClientSecret] = useState("");
  const [showSecret, setShowSecret] = useState(false);
  const [dailyCap, setDailyCap] = useState(20);
  const [quietStart, setQuietStart] = useState(20);
  const [quietEnd, setQuietEnd] = useState(8);
  const [timezone, setTimezone] = useState("America/New_York");
  const [seatsReplaced, setSeatsReplaced] = useState(2);
  const [redirectCopied, setRedirectCopied] = useState<"idle" | "copied" | "failed">("idle");
  const [oauthUrlPreview, setOauthUrlPreview] = useState<string | null>(null);

  useEffect(() => {
    if (!status) return;
    setClientId(status.client_id ?? "");
    setDailyCap(status.daily_cap ?? 20);
    setQuietStart(status.quiet_hours_start ?? 20);
    setQuietEnd(status.quiet_hours_end ?? 8);
    setTimezone(status.timezone || "America/New_York");
    setSeatsReplaced(Math.max(1, status.seats_replaced ?? 1));
  }, [status]);

  /* ---- Post Publisher State ---- */
  const [postText, setPostText] = useState("");
  const [postVisibility, setPostVisibility] = useState<"PUBLIC" | "CONNECTIONS">("PUBLIC");
  const [postResult, setPostResult] = useState<string | null>(null);

  /* ---- Campaigns & Sequence Builder State ---- */
  const campaignsQuery = useLinkedInCampaigns();
  const campaigns = useMemo(() => campaignsQuery.data ?? [], [campaignsQuery.data]);
  const [selectedCampaignId, setSelectedCampaignId] = useState<string | null>(null);

  useEffect(() => {
    if (!selectedCampaignId && campaigns.length > 0 && campaigns[0]) {
      setSelectedCampaignId(campaigns[0].id);
    }
  }, [campaigns, selectedCampaignId]);

  const selectedCampaign: LinkedInCampaign | null = useMemo(
    () => campaigns.find((c) => c.id === selectedCampaignId) ?? null,
    [campaigns, selectedCampaignId],
  );

  const [draftName, setDraftName] = useState("Q1 Decision Maker Outreach");
  const [draftDescription, setDraftDescription] = useState(
    "Multi-step LinkedIn sequence with strict 300-char connection limits and permanent reply suppression.",
  );
  const [draftStatus, setDraftStatus] = useState<LinkedInCampaignStatus>("draft");
  const [draftDailyCap, setDraftDailyCap] = useState(20);
  const [draftSteps, setDraftSteps] = useState<LinkedInCampaignStep[]>(DEFAULT_STEPS);
  const [isCreatingNew, setIsCreatingNew] = useState(false);

  useEffect(() => {
    if (!selectedCampaign || isCreatingNew) return;
    setDraftName(selectedCampaign.name);
    setDraftDescription(selectedCampaign.description ?? "");
    setDraftStatus(selectedCampaign.status);
    setDraftDailyCap(selectedCampaign.daily_cap);
    setDraftSteps(
      selectedCampaign.steps.length > 0
        ? selectedCampaign.steps.map((s, idx) => ({
            ...s,
            step_order: idx + 1,
          }))
        : DEFAULT_STEPS,
    );
  }, [selectedCampaign, isCreatingNew]);

  const createCampaign = useCreateLinkedInCampaign();
  const updateCampaign = useUpdateLinkedInCampaign();
  const deleteCampaign = useDeleteLinkedInCampaign();
  const renderPreview = useRenderLinkedInPreview();

  const [previewStepIndex, setPreviewStepIndex] = useState<number>(0);
  const [serverPreviewText, setServerPreviewText] = useState<string | null>(null);
  const [serverPreviewOverLimit, setServerPreviewOverLimit] = useState<boolean>(false);

  /* ---- Prospects & GHL Pull State ---- */
  const prospectsQuery = useLinkedInProspects(selectedCampaignId);
  const prospects = prospectsQuery.data ?? [];
  const importProspects = useImportLinkedInProspects();
  const pullFromGhl = usePullGhlContactsToLinkedIn();

  const [csvText, setCsvText] = useState("");
  const [ghlPullQuery, setGhlPullQuery] = useState("");
  const [ghlPullTag, setGhlPullTag] = useState("");

  /* ---- Action Desk / Intents State ---- */
  const [intentFilterStatus, setIntentFilterStatus] = useState("");
  const intentsQuery = useLinkedInIntents({
    campaign_id: selectedCampaignId ?? undefined,
    status: intentFilterStatus || undefined,
  });
  const intents = intentsQuery.data ?? [];
  const stageCampaign = useStageLinkedInCampaign();
  const recordOutcome = useRecordLinkedInIntentOutcome();
  const pushToGhl = usePushLinkedInProspectToGhl();

  const [stageSummary, setStageSummary] = useState<string | null>(null);
  const [copiedIntentId, setCopiedIntentId] = useState<string | null>(null);
  const [copyStatusText, setCopyStatusText] = useState("");
  const [panelError, setPanelError] = useState<string | null>(null);

  const activePreviewStep = draftSteps[previewStepIndex] ?? draftSteps[0];
  const localPreview = useMemo(() => {
    if (!activePreviewStep) return "";
    return renderLocalTemplatePreview(activePreviewStep.template);
  }, [activePreviewStep]);

  const displayedPreview = serverPreviewText ?? localPreview;
  const previewIsConnectionRequest =
    activePreviewStep?.action_type === "connection_request";
  const previewCharCount = displayedPreview.length;
  const previewOverLimit =
    serverPreviewOverLimit ||
    (previewIsConnectionRequest && previewCharCount > CONNECTION_REQUEST_MAX_CHARS);

  const monthlySavings = Math.max(1, seatsReplaced) * WE_CONNECT_SEAT_PRICE_USD;
  const annualSavings = monthlySavings * 12;

  const notify = (msg: string) => {
    setPanelError(null);
    onNotify?.(msg);
  };

  /* ---- Handlers ---- */

  async function handleCopyRedirectUri() {
    const uri = status?.redirect_uri ?? "";
    if (!uri) return;
    const ok = await writeTextToClipboard(uri);
    setRedirectCopied(ok ? "copied" : "failed");
    setTimeout(() => setRedirectCopied("idle"), 2200);
  }

  async function handleSaveConfig(event: FormEvent) {
    event.preventDefault();
    setPanelError(null);
    try {
      await updateConfig.mutateAsync({
        client_id: clientId.trim() || undefined,
        client_secret: clientSecret.trim() || undefined,
        daily_cap: Math.min(50, Math.max(1, Number(dailyCap) || 20)),
        quiet_hours_start: Math.min(23, Math.max(0, Number(quietStart) || 0)),
        quiet_hours_end: Math.min(23, Math.max(0, Number(quietEnd) || 0)),
        timezone: timezone.trim() || "America/New_York",
        seats_replaced: Math.max(1, Number(seatsReplaced) || 1),
      });
      setClientSecret("");
      notify("Saved encrypted LinkedIn Developer config and outreach limits.");
    } catch (err) {
      setPanelError(errorMessage(err));
    }
  }

  async function handleStartOAuth() {
    setPanelError(null);
    try {
      const res = await startOAuth.mutateAsync();
      setOauthUrlPreview(res.authorization_url);
      if (typeof window !== "undefined" && res.authorization_url) {
        window.open(res.authorization_url, "_blank", "noopener,noreferrer");
      }
      notify("LinkedIn OAuth 2.0 authorization URL generated.");
    } catch (err) {
      setPanelError(errorMessage(err));
    }
  }

  async function handleVerifyConnection() {
    setPanelError(null);
    try {
      const res = await verifyConnection.mutateAsync();
      const who = firstText(
        res.profile?.name,
        res.profile?.email,
        "LinkedIn account",
      );
      notify(`Verified LinkedIn connection for ${who}.`);
    } catch (err) {
      setPanelError(errorMessage(err));
    }
  }

  async function handleDisconnect() {
    setPanelError(null);
    try {
      await disconnectLinkedIn.mutateAsync();
      setOauthUrlPreview(null);
      notify("Disconnected LinkedIn OAuth tokens from encrypted vault.");
    } catch (err) {
      setPanelError(errorMessage(err));
    }
  }

  async function handlePublishPost(dryRun: boolean) {
    setPanelError(null);
    setPostResult(null);
    if (!postText.trim()) {
      setPanelError("Enter post commentary before running a dry run or publishing.");
      return;
    }
    if (postText.length > POST_MAX_CHARS) {
      setPanelError(
        `Post exceeds LinkedIn's ${POST_MAX_CHARS}-character limit (${postText.length} chars).`,
      );
      return;
    }
    try {
      const res = await publishPost.mutateAsync({
        commentary: postText,
        visibility: postVisibility,
        dry_run: dryRun,
      });
      if (res.dry_run) {
        setPostResult(
          `Dry run passed (${res.char_count ?? postText.length} / ${POST_MAX_CHARS} chars, visibility ${res.visibility ?? postVisibility}). Ready to publish.`,
        );
        notify("LinkedIn post dry run validated.");
      } else if (res.published && res.post_id) {
        setPostResult(`Published live to LinkedIn (${res.post_id}).`);
        notify(`Published LinkedIn post (${res.post_id}).`);
      } else {
        const message =
          "Status unknown. LinkedIn took the post but returned no post id. Check LinkedIn before posting again.";
        setPostResult(message);
        notify(message);
      }
    } catch (err) {
      setPanelError(errorMessage(err));
    }
  }

  function handleAddStep() {
    setDraftSteps((prev) => [
      ...prev,
      {
        step_order: prev.length + 1,
        action_type: "follow_up_dm",
        delay_days: 3,
        template:
          "Checking back in, {first_name|there}. Happy to share a 2-minute walkthrough for {company}.",
      },
    ]);
  }

  function handleRemoveStep(index: number) {
    setDraftSteps((prev) =>
      prev
        .filter((_, idx) => idx !== index)
        .map((step, idx) => ({ ...step, step_order: idx + 1 })),
    );
    setServerPreviewText(null);
    setPreviewStepIndex((prev) => Math.max(0, Math.min(prev, draftSteps.length - 2)));
  }

  function handleMoveStep(index: number, direction: -1 | 1) {
    const target = index + direction;
    if (target < 0 || target >= draftSteps.length) return;
    setDraftSteps((prev) => {
      const copy = [...prev];
      const current = copy[index];
      const swap = copy[target];
      if (!current || !swap) return prev;
      copy[index] = swap;
      copy[target] = current;
      return copy.map((step, idx) => ({ ...step, step_order: idx + 1 }));
    });
    setPreviewStepIndex(target);
    setServerPreviewText(null);
  }

  function handleUpdateStep(
    index: number,
    patch: Partial<LinkedInCampaignStep>,
  ) {
    setDraftSteps((prev) =>
      prev.map((step, idx) => (idx === index ? { ...step, ...patch } : step)),
    );
    if (index === previewStepIndex) {
      setServerPreviewText(null);
      setServerPreviewOverLimit(false);
    }
  }

  async function handleServerPreview(index: number) {
    const step = draftSteps[index];
    if (!step) return;
    setPreviewStepIndex(index);
    setPanelError(null);
    try {
      const res = await renderPreview.mutateAsync({
        action_type: step.action_type,
        template: step.template,
        sample_prospect: SAMPLE_PROSPECT,
      });
      setServerPreviewText(res.rendered_text ?? res.rendered ?? "");
      setServerPreviewOverLimit(
        Boolean(
          res.over_limit ??
            (res.valid === false || res.within_limit === false),
        ),
      );
    } catch (err) {
      setPanelError(errorMessage(err));
    }
  }

  async function handleSaveCampaign(event: FormEvent) {
    event.preventDefault();
    setPanelError(null);
    if (!draftName.trim()) {
      setPanelError("Campaign name is required.");
      return;
    }
    const orderedSteps = draftSteps.map((s, idx) => ({
      ...s,
      step_order: idx + 1,
      delay_days: Math.min(90, Math.max(0, Math.round(Number(s.delay_days) || 0))),
    }));
    const payload = {
      name: draftName.trim(),
      description: draftDescription.trim(),
      status: draftStatus,
      daily_cap: Math.min(50, Math.max(1, Math.round(Number(draftDailyCap) || 20))),
      steps: orderedSteps,
    };
    try {
      if (isCreatingNew || !selectedCampaignId) {
        const created = await createCampaign.mutateAsync(payload);
        setSelectedCampaignId(created.id);
        setIsCreatingNew(false);
        notify(`Created LinkedIn campaign "${created.name}" (Rev ${created.revision}).`);
      } else {
        const updated = await updateCampaign.mutateAsync({
          campaignId: selectedCampaignId,
          payload,
        });
        const supersededNote =
          updated.superseded_intents && updated.superseded_intents > 0
            ? ` Superseded ${updated.superseded_intents} prior staged draft(s).`
            : "";
        notify(
          `Saved "${updated.name}" at Rev ${updated.revision}.${supersededNote}`,
        );
      }
    } catch (err) {
      setPanelError(errorMessage(err));
    }
  }

  async function handleDeleteCampaign(campaignId: string) {
    setPanelError(null);
    try {
      await deleteCampaign.mutateAsync(campaignId);
      setSelectedCampaignId(null);
      notify("Deleted LinkedIn campaign.");
    } catch (err) {
      setPanelError(errorMessage(err));
    }
  }

  async function handleImportCsv(event: FormEvent) {
    event.preventDefault();
    if (!selectedCampaignId) {
      setPanelError("Create or select a campaign before importing prospects.");
      return;
    }
    if (!csvText.trim()) {
      setPanelError("Paste CSV rows with headers (first_name,last_name,company,title,email,linkedin_url).");
      return;
    }
    setPanelError(null);
    try {
      const res = await importProspects.mutateAsync({
        campaignId: selectedCampaignId,
        payload: { csv_text: csvText },
      });
      setCsvText("");
      notify(
        `Imported ${res.imported} prospect(s) (${res.duplicates_skipped ?? 0} duplicates skipped).`,
      );
    } catch (err) {
      setPanelError(errorMessage(err));
    }
  }

  async function handlePullFromGhl() {
    if (!selectedCampaignId) {
      setPanelError("Select a LinkedIn campaign first before pulling GHL contacts.");
      return;
    }
    setPanelError(null);
    try {
      const res = await pullFromGhl.mutateAsync({
        campaign_id: selectedCampaignId,
        query: ghlPullQuery.trim() || undefined,
        tag: ghlPullTag.trim() || undefined,
        limit: 25,
      });
      const importedCount =
        res.import_result?.imported ?? res.imported ?? res.pulled_contacts ?? 0;
      notify(
        `Pulled ${importedCount} GHL contact(s) into this LinkedIn campaign.`,
      );
    } catch (err) {
      setPanelError(errorMessage(err));
    }
  }

  async function handleStageCampaign() {
    if (!selectedCampaignId) {
      setPanelError("Select a campaign to stage outreach intents.");
      return;
    }
    setPanelError(null);
    setStageSummary(null);
    try {
      const res = await stageCampaign.mutateAsync({
        campaignId: selectedCampaignId,
      });
      const stagedCount =
        res.staged_count ??
        (Array.isArray(res.staged) ? res.staged.length : (res.staged ?? 0));
      const heldCount =
        res.held_count ??
        (Array.isArray(res.held) ? res.held.length : (res.held ?? 0));
      const skippedCount =
        res.skipped_count ??
        (Array.isArray(res.skipped) ? res.skipped.length : (res.skipped ?? 0));
      const summary = `Staged ${stagedCount} intent(s) · Held ${heldCount} (over 300 chars or delivery unknown) · Skipped ${skippedCount} (suppressed, active, or capped).`;
      setStageSummary(summary);
      notify(summary);
    } catch (err) {
      setPanelError(errorMessage(err));
    }
  }

  async function handleCopyIntentNote(intent: LinkedInIntent) {
    const ok = await writeTextToClipboard(intent.rendered_text);
    setCopiedIntentId(intent.id);
    setCopyStatusText(ok ? "Copied note to clipboard" : "Copy failed");
    setTimeout(() => {
      setCopiedIntentId(null);
      setCopyStatusText("");
    }, 2200);
  }

  async function handleRecordOutcome(
    intent: LinkedInIntent,
    outcome: LinkedInIntentOutcome,
  ) {
    setPanelError(null);
    try {
      await recordOutcome.mutateAsync({
        intentId: intent.id,
        outcome,
      });
      if (outcome === "replied" || outcome === "opted_out") {
        notify(
          `Marked ${intentProspectName(intent)} as ${outcome.replace("_", " ")}. Prospect is now permanently suppressed from future staging.`,
        );
      } else {
        notify(
          `Updated ${intentProspectName(intent)} intent to ${outcome.replace("_", " ")}.`,
        );
      }
    } catch (err) {
      setPanelError(errorMessage(err));
    }
  }

  async function handlePushProspectToGhl(prospectId: string, name: string) {
    setPanelError(null);
    try {
      await pushToGhl.mutateAsync({
        prospect_id: prospectId,
        tags: ["linkedin-outreach"],
      });
      notify(`Pushed ${name} to GoHighLevel CRM.`);
    } catch (err) {
      setPanelError(errorMessage(err));
    }
  }

  const profileName = firstText(status?.profile?.name, status?.profile_name) || null;
  const profileEmail = firstText(status?.profile?.email, status?.profile_email) || null;
  const profileUrn = firstText(status?.profile?.person_urn, status?.member_urn) || null;

  return (
    <div className="space-y-5">
      {/* Compact LinkedIn Top Bar */}
      <div className="border-border bg-card flex flex-wrap items-center justify-between gap-3 rounded-xl border p-4 shadow-xs">
        <div className="flex flex-wrap items-center gap-3">
          <div className="bg-sky-500/10 text-sky-700 dark:text-sky-300 flex size-10 items-center justify-center rounded-lg">
            <Linkedin className="size-5" aria-hidden="true" />
          </div>
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-foreground text-base font-semibold">
                LinkedIn Developer API v2 and Outreach
              </h2>
              <Badge variant={status?.connected ? "default" : "outline"}>
                {status?.connected
                  ? "OAuth Connected"
                  : status?.configured
                    ? "App Configured"
                    : "Not Connected"}
              </Badge>
              <Badge
                variant="secondary"
                className="border-emerald-600/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300 border"
              >
                Saving ${monthlySavings.toLocaleString()}/mo vs We-Connect
              </Badge>
            </div>
            <p className="text-muted-foreground mt-0.5 text-xs">
              {profileName
                ? `Signed in as ${profileName}${profileEmail ? ` (${profileEmail})` : ""}`
                : "Official LinkedIn Developer API v2 OAuth + safe visual outreach sequences. Zero headless scraping."}
            </p>
          </div>
        </div>

        <div
          role="group"
          aria-label="LinkedIn workspace sections"
          className="flex flex-wrap items-center gap-1.5"
        >
          {(
            [
              { id: "setup", label: "API Setup & Post" },
              { id: "sequences", label: "Sequences & Prospects" },
              { id: "desk", label: `Action Desk (${intents.length})` },
            ] as const
          ).map((item) => (
            <Button
              key={item.id}
              type="button"
              size="sm"
              variant={subView === item.id ? "default" : "outline"}
              aria-pressed={subView === item.id}
              className="min-h-9"
              onClick={() => setSubView(item.id)}
            >
              {item.label}
            </Button>
          ))}
        </div>
      </div>

      {panelError && (
        <div
          role="alert"
          className="border-destructive/40 bg-destructive/10 text-foreground flex items-start gap-2.5 rounded-lg border px-4 py-3 text-sm"
        >
          <AlertTriangle
            className="text-destructive mt-0.5 size-4 shrink-0"
            aria-hidden="true"
          />
          <span className="min-w-0 break-words">{panelError}</span>
        </div>
      )}

      {/* SUBVIEW 1: API SETUP WIZARD & LIVE POST PUBLISHER */}
      {subView === "setup" && (
        <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
          {/* Setup Wizard */}
          <Card className="border-border bg-card shadow-xs">
            <CardHeader>
              <CardTitle className="flex items-center gap-2 text-base">
                <KeyRound className="size-4" aria-hidden="true" />
                LinkedIn Developer App Setup Wizard
              </CardTitle>
              <CardDescription>
                Register your app at developer.linkedin.com, copy the redirect
                URI below, and store your Client ID and Secret in the encrypted
                Fernet vault.
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              {/* Exact Redirect URI with accessible copy button */}
              <div className="space-y-1.5">
                <label
                  htmlFor={`${baseId}-redirect-uri`}
                  className="text-foreground block text-xs font-medium"
                >
                  Exact OAuth 2.0 Redirect URI
                </label>
                <div className="flex items-center gap-2">
                  <Input
                    id={`${baseId}-redirect-uri`}
                    readOnly
                    value={
                      status?.redirect_uri ??
                      "https://momobot.needmomentum.com/api/tools/linkedin/callback"
                    }
                    className="font-mono text-xs"
                  />
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    className="min-h-9 shrink-0 gap-1.5"
                    aria-label="Copy LinkedIn OAuth redirect URI"
                    onClick={handleCopyRedirectUri}
                  >
                    {redirectCopied === "copied" ? (
                      <Check className="size-4" aria-hidden="true" />
                    ) : (
                      <Copy className="size-4" aria-hidden="true" />
                    )}
                    <span>Copy URI</span>
                  </Button>
                </div>
                <span
                  role="status"
                  aria-live="polite"
                  className="text-muted-foreground block min-h-4 text-xs"
                >
                  {redirectCopied === "copied"
                    ? "Copied redirect URI to clipboard."
                    : redirectCopied === "failed"
                      ? "Copy failed. Select and copy manually."
                      : ""}
                </span>
              </div>

              <form
                onSubmit={handleSaveConfig}
                aria-label="LinkedIn Developer credentials and outreach guardrails"
                className="space-y-3.5"
              >
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                  <div className="space-y-1.5">
                    <label
                      htmlFor={`${baseId}-client-id`}
                      className="text-foreground block text-xs font-medium"
                    >
                      LinkedIn Client ID
                    </label>
                    <Input
                      id={`${baseId}-client-id`}
                      name="client_id"
                      value={clientId}
                      onChange={(e) => setClientId(e.target.value)}
                      placeholder="78xxxxxxxxxxxx"
                      autoComplete="off"
                      spellCheck={false}
                    />
                  </div>
                  <div className="space-y-1.5">
                    <label
                      htmlFor={`${baseId}-client-secret`}
                      className="text-foreground block text-xs font-medium"
                    >
                      LinkedIn Client Secret{" "}
                      {status?.client_secret_masked && (
                        <span className="text-muted-foreground font-mono font-normal">
                          ({status.client_secret_masked})
                        </span>
                      )}
                    </label>
                    <div className="flex items-center gap-1.5">
                      <Input
                        id={`${baseId}-client-secret`}
                        name="client_secret"
                        type={showSecret ? "text" : "password"}
                        value={clientSecret}
                        onChange={(e) => setClientSecret(e.target.value)}
                        placeholder={
                          status?.has_client_secret || status?.client_secret_masked
                            ? "Leave blank to keep stored secret"
                            : "Enter new Client Secret"
                        }
                        autoComplete="new-password"
                      />
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        className="min-h-9 min-w-9 shrink-0 px-2"
                        aria-pressed={showSecret}
                        aria-label={
                          showSecret ? "Hide client secret" : "Show client secret"
                        }
                        onClick={() => setShowSecret((v) => !v)}
                      >
                        {showSecret ? (
                          <EyeOff className="size-4" aria-hidden="true" />
                        ) : (
                          <Eye className="size-4" aria-hidden="true" />
                        )}
                      </Button>
                    </div>
                  </div>
                </div>

                {/* Daily Cap, Quiet Hours & Timezone */}
                <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                  <div className="space-y-1.5">
                    <label
                      htmlFor={`${baseId}-daily-cap`}
                      className="text-foreground block text-xs font-medium"
                    >
                      Daily Cap (1 to 50)
                    </label>
                    <Input
                      id={`${baseId}-daily-cap`}
                      type="number"
                      min={1}
                      max={50}
                      value={dailyCap}
                      onChange={(e) => setDailyCap(Number(e.target.value))}
                    />
                  </div>
                  <div className="space-y-1.5">
                    <label
                      htmlFor={`${baseId}-quiet-start`}
                      className="text-foreground block text-xs font-medium"
                    >
                      Quiet Start (hr)
                    </label>
                    <Input
                      id={`${baseId}-quiet-start`}
                      type="number"
                      min={0}
                      max={23}
                      value={quietStart}
                      onChange={(e) => setQuietStart(Number(e.target.value))}
                    />
                  </div>
                  <div className="space-y-1.5">
                    <label
                      htmlFor={`${baseId}-quiet-end`}
                      className="text-foreground block text-xs font-medium"
                    >
                      Quiet End (hr)
                    </label>
                    <Input
                      id={`${baseId}-quiet-end`}
                      type="number"
                      min={0}
                      max={23}
                      value={quietEnd}
                      onChange={(e) => setQuietEnd(Number(e.target.value))}
                    />
                  </div>
                  <div className="space-y-1.5">
                    <label
                      htmlFor={`${baseId}-timezone`}
                      className="text-foreground block text-xs font-medium"
                    >
                      Timezone
                    </label>
                    <Input
                      id={`${baseId}-timezone`}
                      value={timezone}
                      onChange={(e) => setTimezone(e.target.value)}
                      placeholder="America/New_York"
                    />
                  </div>
                </div>

                {/* We-Connect Seats Replaced Savings Calculator */}
                <div className="border-border bg-muted/40 space-y-2 rounded-lg border p-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <label
                      htmlFor={`${baseId}-seats-replaced`}
                      className="text-foreground text-xs font-semibold"
                    >
                      We-Connect Seats Replaced Calculator ($79/seat/mo)
                    </label>
                    <span className="text-emerald-700 dark:text-emerald-300 text-xs font-semibold tabular-nums">
                      ${monthlySavings.toLocaleString()}/mo · $
                      {annualSavings.toLocaleString()}/yr saved
                    </span>
                  </div>
                  <div className="flex items-center gap-3">
                    <Input
                      id={`${baseId}-seats-replaced`}
                      type="number"
                      min={1}
                      max={100}
                      className="w-24"
                      value={seatsReplaced}
                      onChange={(e) =>
                        setSeatsReplaced(Math.max(1, Number(e.target.value) || 1))
                      }
                    />
                    <p className="text-muted-foreground text-xs">
                      Replaces We-Connect Cloud ($79/seat/mo) with native
                      MomoBot LinkedIn Dev API + review-gated sequences.
                    </p>
                  </div>
                </div>

                <div className="flex flex-wrap items-center gap-2 pt-1">
                  <Button
                    type="submit"
                    size="sm"
                    disabled={updateConfig.isPending}
                    className="min-h-9"
                  >
                    {updateConfig.isPending ? "Saving..." : "Save Vault Config"}
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    variant="secondary"
                    disabled={startOAuth.isPending || !status?.configured}
                    className="min-h-9 gap-1.5"
                    onClick={handleStartOAuth}
                  >
                    <ExternalLink className="size-3.5" aria-hidden="true" />
                    <span>Connect LinkedIn OAuth</span>
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    disabled={verifyConnection.isPending || !status?.connected}
                    className="min-h-9 gap-1.5"
                    onClick={handleVerifyConnection}
                  >
                    <ShieldCheck className="size-3.5" aria-hidden="true" />
                    <span>Verify Connection</span>
                  </Button>
                  {status?.connected && (
                    <Button
                      type="button"
                      size="sm"
                      variant="destructive"
                      disabled={disconnectLinkedIn.isPending}
                      className="min-h-9"
                      onClick={handleDisconnect}
                    >
                      Disconnect
                    </Button>
                  )}
                </div>

                {oauthUrlPreview && (
                  <p className="text-muted-foreground text-xs break-all">
                    OAuth link:{" "}
                    <a
                      href={oauthUrlPreview}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="text-primary underline"
                    >
                      Open LinkedIn Authorization
                    </a>
                  </p>
                )}

                {profileUrn && (
                  <p className="text-muted-foreground font-mono text-xs">
                    Verified Member URN: {profileUrn}
                  </p>
                )}
              </form>
            </CardContent>
          </Card>

          {/* Live LinkedIn Post Publisher */}
          <Card className="border-border bg-card shadow-xs">
            <CardHeader>
              <CardTitle className="flex items-center gap-2 text-base">
                <Send className="size-4" aria-hidden="true" />
                Live LinkedIn Post Publisher (REST /rest/posts)
              </CardTitle>
              <CardDescription>
                Draft, dry-run validate, and publish official LinkedIn UGC posts
                using your connected OAuth token (Linkedin-Version 202601).
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              <div className="space-y-1.5">
                <div className="flex items-center justify-between gap-2">
                  <label
                    htmlFor={`${baseId}-post-commentary`}
                    className="text-foreground text-xs font-medium"
                  >
                    Post Commentary
                  </label>
                  <span
                    className={cn(
                      "text-xs tabular-nums",
                      postText.length > POST_MAX_CHARS
                        ? "text-destructive font-semibold"
                        : "text-muted-foreground",
                    )}
                  >
                    {postText.length} / {POST_MAX_CHARS} chars
                  </span>
                </div>
                <Textarea
                  id={`${baseId}-post-commentary`}
                  rows={8}
                  value={postText}
                  onChange={(e) => setPostText(e.target.value)}
                  placeholder="Write your LinkedIn post update..."
                  aria-invalid={postText.length > POST_MAX_CHARS}
                />
              </div>

              <div className="flex flex-wrap items-end justify-between gap-3">
                <div className="space-y-1.5">
                  <label
                    htmlFor={`${baseId}-post-visibility`}
                    className="text-foreground block text-xs font-medium"
                  >
                    Audience Visibility
                  </label>
                  <select
                    id={`${baseId}-post-visibility`}
                    value={postVisibility}
                    onChange={(e) =>
                      setPostVisibility(
                        e.target.value === "CONNECTIONS"
                          ? "CONNECTIONS"
                          : "PUBLIC",
                      )
                    }
                    className="border-input bg-background text-foreground focus-visible:ring-ring min-h-9 rounded-md border px-3 text-sm focus-visible:ring-2 focus-visible:outline-none"
                  >
                    <option value="PUBLIC">Public (Anyone on LinkedIn)</option>
                    <option value="CONNECTIONS">Connections Only</option>
                  </select>
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    disabled={publishPost.isPending}
                    className="min-h-9"
                    onClick={() => handlePublishPost(true)}
                  >
                    Dry Run
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    disabled={
                      publishPost.isPending ||
                      postText.length === 0 ||
                      postText.length > POST_MAX_CHARS
                    }
                    className="min-h-9 gap-1.5"
                    onClick={() => handlePublishPost(false)}
                  >
                    <Send className="size-3.5" aria-hidden="true" />
                    <span>Publish Post</span>
                  </Button>
                </div>
              </div>

              {postResult && (
                <div
                  role="status"
                  className="border-border bg-muted/50 text-foreground rounded-lg border px-3 py-2.5 text-xs"
                >
                  {postResult}
                </div>
              )}
            </CardContent>
          </Card>
        </div>
      )}

      {/* SUBVIEW 2: VISUAL MULTI-STEP SEQUENCE BUILDER & PROSPECT IMPORTER */}
      {subView === "sequences" && (
        <div className="grid grid-cols-1 gap-5 xl:grid-cols-12">
          {/* Sequence Builder (7 cols) */}
          <Card className="border-border bg-card shadow-xs xl:col-span-7">
            <CardHeader>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <CardTitle className="flex items-center gap-2 text-base">
                    <Layers className="size-4" aria-hidden="true" />
                    Visual Multi-Step Sequence Builder
                  </CardTitle>
                  <CardDescription>
                    Editing steps increments campaign revision and supersedes
                    stale staged drafts automatically.
                  </CardDescription>
                </div>
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  className="min-h-9 gap-1.5"
                  onClick={() => {
                    setIsCreatingNew(true);
                    setDraftName("New Outreach Sequence");
                    setDraftDescription("");
                    setDraftStatus("draft");
                    setDraftDailyCap(20);
                    setDraftSteps(DEFAULT_STEPS);
                    setServerPreviewText(null);
                  }}
                >
                  <Plus className="size-3.5" aria-hidden="true" />
                  <span>New Campaign</span>
                </Button>
              </div>
            </CardHeader>
            <CardContent className="space-y-4">
              {/* Campaign Picker */}
              {campaigns.length > 0 && (
                <div className="flex flex-wrap items-center gap-2">
                  <label
                    htmlFor={`${baseId}-campaign-picker`}
                    className="text-muted-foreground text-xs font-medium"
                  >
                    Active Campaign:
                  </label>
                  <select
                    id={`${baseId}-campaign-picker`}
                    value={isCreatingNew ? "__new__" : (selectedCampaignId ?? "")}
                    onChange={(e) => {
                      if (e.target.value === "__new__") {
                        setIsCreatingNew(true);
                      } else {
                        setIsCreatingNew(false);
                        setSelectedCampaignId(e.target.value);
                      }
                    }}
                    className="border-input bg-background text-foreground focus-visible:ring-ring min-h-9 min-w-52 rounded-md border px-3 text-sm focus-visible:ring-2 focus-visible:outline-none"
                  >
                    {campaigns.map((cmp) => (
                      <option key={cmp.id} value={cmp.id}>
                        {cmp.name} (Rev {cmp.revision} · {cmp.prospect_count ?? 0}{" "}
                        prospects)
                      </option>
                    ))}
                    {isCreatingNew && (
                      <option value="__new__">+ New Unsaved Campaign</option>
                    )}
                  </select>
                  {selectedCampaign && !isCreatingNew && (
                    <Button
                      type="button"
                      size="sm"
                      variant="ghost"
                      className="text-destructive hover:text-destructive min-h-9 gap-1"
                      onClick={() => handleDeleteCampaign(selectedCampaign.id)}
                    >
                      <Trash2 className="size-3.5" aria-hidden="true" />
                      <span>Delete</span>
                    </Button>
                  )}
                </div>
              )}

              <form onSubmit={handleSaveCampaign} className="space-y-4">
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                  <div className="space-y-1.5 sm:col-span-2">
                    <label
                      htmlFor={`${baseId}-cmp-name`}
                      className="text-foreground block text-xs font-medium"
                    >
                      Campaign Name
                    </label>
                    <Input
                      id={`${baseId}-cmp-name`}
                      required
                      value={draftName}
                      onChange={(e) => setDraftName(e.target.value)}
                      placeholder="Philly Agency Founders Q1"
                    />
                  </div>
                  <div className="space-y-1.5">
                    <label
                      htmlFor={`${baseId}-cmp-cap`}
                      className="text-foreground block text-xs font-medium"
                    >
                      Daily Cap (1 to 50)
                    </label>
                    <Input
                      id={`${baseId}-cmp-cap`}
                      type="number"
                      min={1}
                      max={50}
                      value={draftDailyCap}
                      onChange={(e) => setDraftDailyCap(Number(e.target.value))}
                    />
                  </div>
                </div>

                {/* Steps List */}
                <div className="space-y-3">
                  <div className="flex items-center justify-between">
                    <span className="text-foreground text-xs font-semibold uppercase tracking-wide">
                      Sequence Steps ({draftSteps.length})
                    </span>
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      className="min-h-8 gap-1"
                      onClick={handleAddStep}
                    >
                      <Plus className="size-3.5" aria-hidden="true" />
                      <span>Add Step</span>
                    </Button>
                  </div>

                  {draftSteps.map((step, idx) => {
                    const localRender = renderLocalTemplatePreview(step.template);
                    const isConnReq = step.action_type === "connection_request";
                    const stepOverLimit =
                      isConnReq &&
                      localRender.length > CONNECTION_REQUEST_MAX_CHARS;

                    return (
                      <div
                        key={`step-${idx}`}
                        className="border-border bg-muted/30 space-y-3 rounded-lg border p-3"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex items-center gap-2">
                            <Badge variant="secondary">Step {idx + 1}</Badge>
                            {isConnReq && (
                              <Badge
                                variant={
                                  stepOverLimit ? "destructive" : "outline"
                                }
                                className="text-[11px]"
                              >
                                {localRender.length} /{" "}
                                {CONNECTION_REQUEST_MAX_CHARS} chars
                              </Badge>
                            )}
                          </div>
                          <div className="flex items-center gap-1">
                            <Button
                              type="button"
                              variant="ghost"
                              size="sm"
                              disabled={idx === 0}
                              aria-label={`Move step ${idx + 1} up`}
                              onClick={() => handleMoveStep(idx, -1)}
                            >
                              <ArrowUp className="size-3.5" aria-hidden="true" />
                            </Button>
                            <Button
                              type="button"
                              variant="ghost"
                              size="sm"
                              disabled={idx === draftSteps.length - 1}
                              aria-label={`Move step ${idx + 1} down`}
                              onClick={() => handleMoveStep(idx, 1)}
                            >
                              <ArrowDown
                                className="size-3.5"
                                aria-hidden="true"
                              />
                            </Button>
                            <Button
                              type="button"
                              variant="ghost"
                              size="sm"
                              disabled={draftSteps.length <= 1}
                              aria-label={`Remove step ${idx + 1}`}
                              onClick={() => handleRemoveStep(idx)}
                            >
                              <Trash2 className="size-3.5" aria-hidden="true" />
                            </Button>
                          </div>
                        </div>

                        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                          <div className="space-y-1 sm:col-span-2">
                            <label
                              htmlFor={`${baseId}-step-action-${idx}`}
                              className="text-foreground block text-xs font-medium"
                            >
                              Action Type
                            </label>
                            <select
                              id={`${baseId}-step-action-${idx}`}
                              value={step.action_type}
                              onChange={(e) =>
                                handleUpdateStep(idx, {
                                  action_type: e.target
                                    .value as LinkedInStepActionType,
                                })
                              }
                              className="border-input bg-background text-foreground focus-visible:ring-ring min-h-9 w-full rounded-md border px-2.5 text-sm focus-visible:ring-2 focus-visible:outline-none"
                            >
                              {ACTION_TYPE_OPTIONS.map((opt) => (
                                <option key={opt.value} value={opt.value}>
                                  {opt.label}
                                </option>
                              ))}
                            </select>
                          </div>
                          <div className="space-y-1">
                            <label
                              htmlFor={`${baseId}-step-delay-${idx}`}
                              className="text-foreground block text-xs font-medium"
                            >
                              Delay Days (0 to 90)
                            </label>
                            <Input
                              id={`${baseId}-step-delay-${idx}`}
                              type="number"
                              min={0}
                              max={90}
                              value={step.delay_days}
                              onChange={(e) =>
                                handleUpdateStep(idx, {
                                  delay_days: Number(e.target.value),
                                })
                              }
                            />
                          </div>
                        </div>

                        {step.action_type === "ghl_workflow" && (
                          <div className="space-y-1">
                            <label
                              htmlFor={`${baseId}-step-wf-${idx}`}
                              className="text-foreground block text-xs font-medium"
                            >
                              GHL Workflow ID
                            </label>
                            <Input
                              id={`${baseId}-step-wf-${idx}`}
                              value={step.ghl_workflow_id ?? ""}
                              onChange={(e) =>
                                handleUpdateStep(idx, {
                                  ghl_workflow_id: e.target.value,
                                })
                              }
                              placeholder="wf_12345"
                            />
                          </div>
                        )}

                        <div className="space-y-1">
                          <div className="flex items-center justify-between gap-2">
                            <label
                              htmlFor={`${baseId}-step-tpl-${idx}`}
                              className="text-foreground text-xs font-medium"
                            >
                              Message Template (placeholders &amp; spintax)
                            </label>
                            <Button
                              type="button"
                              variant="ghost"
                              size="sm"
                              className="h-7 px-2 text-xs"
                              onClick={() => handleServerPreview(idx)}
                            >
                              Preview Render
                            </Button>
                          </div>
                          <Textarea
                            id={`${baseId}-step-tpl-${idx}`}
                            rows={3}
                            value={step.template}
                            onFocus={() => setPreviewStepIndex(idx)}
                            onChange={(e) =>
                              handleUpdateStep(idx, { template: e.target.value })
                            }
                            aria-invalid={stepOverLimit}
                            placeholder="{{Hi|Hey}} {first_name|there}, noticed {company}..."
                          />
                          {stepOverLimit && (
                            <p
                              role="alert"
                              className="text-destructive flex items-center gap-1.5 text-xs font-medium"
                            >
                              <ShieldAlert
                                className="size-3.5 shrink-0"
                                aria-hidden="true"
                              />
                              <span>
                                Connection request exceeds hard 300-character
                                limit ({localRender.length} chars). Overlong
                                renders are held as over_char_limit and never
                                silently truncated.
                              </span>
                            </p>
                          )}
                        </div>
                      </div>
                    );
                  })}
                </div>

                {/* Live Template + Spintax Preview Box */}
                <div className="border-border bg-muted/50 space-y-2 rounded-lg border p-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="text-foreground text-xs font-semibold">
                      Live Preview (Step {previewStepIndex + 1} · Sample:{" "}
                      {SAMPLE_PROSPECT.full_name}, {SAMPLE_PROSPECT.company})
                    </span>
                    <Badge
                      variant={previewOverLimit ? "destructive" : "secondary"}
                      className="text-[11px] tabular-nums"
                    >
                      {previewCharCount}
                      {previewIsConnectionRequest
                        ? ` / ${CONNECTION_REQUEST_MAX_CHARS}`
                        : ""}{" "}
                      chars
                    </Badge>
                  </div>
                  <p className="text-foreground text-sm whitespace-pre-wrap break-words">
                    {displayedPreview || "Enter template text to preview."}
                  </p>
                  {previewOverLimit && (
                    <p className="text-destructive text-xs font-medium">
                      Warning: Connection request notes over 300 characters will
                      be held automatically (over_char_limit) during staging.
                    </p>
                  )}
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  <Button
                    type="submit"
                    size="sm"
                    disabled={createCampaign.isPending || updateCampaign.isPending}
                    className="min-h-9"
                  >
                    {isCreatingNew || !selectedCampaignId
                      ? "Create Campaign"
                      : "Save Sequence Changes"}
                  </Button>
                  {selectedCampaignId && !isCreatingNew && (
                    <Button
                      type="button"
                      size="sm"
                      variant="secondary"
                      className="min-h-9 gap-1.5"
                      onClick={() => setSubView("desk")}
                    >
                      <Play className="size-3.5" aria-hidden="true" />
                      <span>Open Action Desk</span>
                    </Button>
                  )}
                </div>
              </form>
            </CardContent>
          </Card>

          {/* Prospect Importer + Pull from GHL (5 cols) */}
          <Card className="border-border bg-card shadow-xs xl:col-span-5">
            <CardHeader>
              <CardTitle className="flex items-center gap-2 text-base">
                <Users className="size-4" aria-hidden="true" />
                Prospect Importer &amp; GHL Pull
              </CardTitle>
              <CardDescription>
                Paste CSV prospects (deduped by LinkedIn URL and email) or pull
                contacts directly from GoHighLevel API v2.
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              {/* 1-click Pull from GHL */}
              <div className="border-border bg-muted/40 space-y-2.5 rounded-lg border p-3">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-foreground text-xs font-semibold">
                    1-Click Pull from GoHighLevel
                  </span>
                  <Button
                    type="button"
                    variant="link"
                    size="sm"
                    className="h-auto p-0 text-xs"
                    onClick={() => onOpenTab?.("ghl")}
                  >
                    Configure GHL
                  </Button>
                </div>
                <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                  <Input
                    aria-label="GHL contact search query"
                    value={ghlPullQuery}
                    onChange={(e) => setGhlPullQuery(e.target.value)}
                    placeholder="Optional query (e.g. Philly)"
                  />
                  <Input
                    aria-label="GHL contact tag filter"
                    value={ghlPullTag}
                    onChange={(e) => setGhlPullTag(e.target.value)}
                    placeholder="Optional tag (e.g. hot-lead)"
                  />
                </div>
                <Button
                  type="button"
                  size="sm"
                  variant="secondary"
                  disabled={pullFromGhl.isPending || !selectedCampaignId}
                  className="min-h-9 w-full gap-1.5"
                  onClick={handlePullFromGhl}
                >
                  <Webhook className="size-3.5" aria-hidden="true" />
                  <span>
                    {pullFromGhl.isPending ? "Pulling..." : "Pull from GHL"}
                  </span>
                </Button>
              </div>

              {/* CSV Paste Importer */}
              <form onSubmit={handleImportCsv} className="space-y-2.5">
                <label
                  htmlFor={`${baseId}-csv-import`}
                  className="text-foreground block text-xs font-medium"
                >
                  Paste Prospect CSV
                </label>
                <Textarea
                  id={`${baseId}-csv-import`}
                  rows={5}
                  value={csvText}
                  onChange={(e) => setCsvText(e.target.value)}
                  placeholder={
                    "first_name,last_name,company,title,email,linkedin_url\nAlex,Rivera,Acme Roofing,Owner,alex@acmeroofing.com,https://www.linkedin.com/in/alexrivera"
                  }
                  className="font-mono text-xs"
                />
                <Button
                  type="submit"
                  size="sm"
                  disabled={importProspects.isPending || !selectedCampaignId}
                  className="min-h-9 gap-1.5"
                >
                  <Upload className="size-3.5" aria-hidden="true" />
                  <span>
                    {importProspects.isPending
                      ? "Importing..."
                      : "Import CSV Prospects"}
                  </span>
                </Button>
              </form>

              {/* Current Prospects List */}
              <div className="space-y-2">
                <h3 className="text-foreground text-xs font-semibold uppercase tracking-wide">
                  Campaign Prospects ({prospects.length})
                </h3>
                {prospects.length === 0 ? (
                  <p className="text-muted-foreground text-xs">
                    No prospects imported yet for this campaign.
                  </p>
                ) : (
                  <ul className="border-border divide-border max-h-72 divide-y overflow-y-auto rounded-lg border">
                    {prospects.map((p) => (
                      <li
                        key={p.id}
                        className="flex items-center justify-between gap-2 px-3 py-2 text-xs"
                      >
                        <div className="min-w-0">
                          <p className="text-foreground truncate font-medium">
                            {firstText(p.full_name, p.first_name, p.email, p.id)}
                          </p>
                          <p className="text-muted-foreground truncate">
                            {firstText(
                              [p.title, p.company].filter(Boolean).join(" at "),
                              p.email,
                            )}
                          </p>
                        </div>
                        <div className="flex shrink-0 items-center gap-1.5">
                          {p.suppressed ? (
                            <Badge variant="destructive" className="gap-1 text-[11px]">
                              <Ban className="size-3" aria-hidden="true" />
                              Suppressed ({firstText(p.suppression_reason, p.status)})
                            </Badge>
                          ) : (
                            <Badge variant="outline" className="text-[11px]">
                              {p.status}
                            </Badge>
                          )}
                        </div>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            </CardContent>
          </Card>
        </div>
      )}

      {/* SUBVIEW 3: SMART ACTION DESK & INBOX */}
      {subView === "desk" && (
        <div className="space-y-4">
          <Card className="border-border bg-card shadow-xs">
            <CardContent className="flex flex-wrap items-center justify-between gap-3 pt-4">
              <div className="flex flex-wrap items-center gap-2">
                <label
                  htmlFor={`${baseId}-desk-campaign`}
                  className="text-muted-foreground text-xs font-medium"
                >
                  Campaign:
                </label>
                <select
                  id={`${baseId}-desk-campaign`}
                  value={selectedCampaignId ?? ""}
                  onChange={(e) => setSelectedCampaignId(e.target.value || null)}
                  className="border-input bg-background text-foreground focus-visible:ring-ring min-h-9 rounded-md border px-3 text-sm focus-visible:ring-2 focus-visible:outline-none"
                >
                  <option value="">All Campaigns</option>
                  {campaigns.map((cmp) => (
                    <option key={cmp.id} value={cmp.id}>
                      {cmp.name} (Rev {cmp.revision})
                    </option>
                  ))}
                </select>

                <Button
                  type="button"
                  size="sm"
                  disabled={stageCampaign.isPending || !selectedCampaignId}
                  className="min-h-9 gap-1.5"
                  onClick={handleStageCampaign}
                >
                  <Play className="size-3.5" aria-hidden="true" />
                  <span>
                    {stageCampaign.isPending ? "Staging..." : "Stage Campaign"}
                  </span>
                </Button>
              </div>

              <div
                role="group"
                aria-label="Filter intents by status"
                className="flex flex-wrap items-center gap-1"
              >
                {INTENT_STATUS_FILTERS.map((f) => (
                  <Button
                    key={f.value || "all"}
                    type="button"
                    size="sm"
                    variant={intentFilterStatus === f.value ? "default" : "outline"}
                    aria-pressed={intentFilterStatus === f.value}
                    className="h-8 px-2.5 text-xs"
                    onClick={() => setIntentFilterStatus(f.value)}
                  >
                    {f.label}
                  </Button>
                ))}
              </div>
            </CardContent>
          </Card>

          {stageSummary && (
            <div
              role="status"
              className="border-border bg-card text-foreground rounded-lg border px-4 py-3 text-sm"
            >
              {stageSummary}
            </div>
          )}

          {/* Live region for Copy Note actions */}
          <div role="status" aria-live="polite" className="sr-only">
            {copyStatusText}
          </div>

          {intents.length === 0 ? (
            <Card className="border-border bg-card shadow-xs">
              <CardContent className="py-10 text-center">
                <p className="text-foreground text-sm font-medium">
                  No outreach intents in this view yet.
                </p>
                <p className="text-muted-foreground mt-1 text-xs">
                  Select a campaign and click Stage Campaign to generate
                  review-gated drafts with immutable review hashes.
                </p>
              </CardContent>
            </Card>
          ) : (
            <div className="space-y-3">
              {intents.map((intent) => {
                const suppressed = isIntentSuppressed(intent);
                const prospectName = intentProspectName(intent);
                const prospectCompany = intentProspectCompany(intent);
                const prospectTitle = intentProspectTitle(intent);
                const profileUrl = intentProspectUrl(intent);
                const isCopied = copiedIntentId === intent.id;
                const canAccept =
                  intent.action_type === "connection_request" &&
                  intent.status === "sent";
                const isSuperseded = intent.status === "superseded";
                const isDeliveryUnknown = intent.status === "delivery_unknown";

                return (
                  <Card
                    key={intent.id}
                    className={cn(
                      "border-border bg-card shadow-xs",
                      suppressed && "border-destructive/40",
                    )}
                  >
                    <CardContent className="space-y-3 pt-4">
                      <div className="flex flex-wrap items-start justify-between gap-3">
                        <div className="min-w-0 space-y-1">
                          <div className="flex flex-wrap items-center gap-2">
                            <h3 className="text-foreground text-sm font-semibold">
                              {prospectName}
                            </h3>
                            <Badge variant="secondary" className="text-[11px]">
                              Step {intent.step_order} ·{" "}
                              {actionTypeLabel(intent.action_type)}
                            </Badge>
                            <Badge
                              variant={
                                suppressed
                                  ? "destructive"
                                  : intent.status === "sent" ||
                                      intent.status === "accepted"
                                    ? "default"
                                    : "outline"
                              }
                              className="text-[11px]"
                            >
                              {intent.status.replace(/_/g, " ")}
                            </Badge>
                            {suppressed && (
                              <Badge
                                variant="destructive"
                                className="gap-1 text-[11px]"
                              >
                                <Ban className="size-3" aria-hidden="true" />
                                Permanently Suppressed
                              </Badge>
                            )}
                          </div>
                          {(prospectTitle || prospectCompany) && (
                            <p className="text-muted-foreground text-xs">
                              {[prospectTitle, prospectCompany]
                                .filter(Boolean)
                                .join(" at ")}
                            </p>
                          )}
                        </div>

                        {/* Immutable Review Hash Badge */}
                        <div className="flex flex-wrap items-center gap-1.5">
                          <Badge
                            variant="outline"
                            className="font-mono text-[11px]"
                            title={`Immutable review hash: ${intent.review_hash}`}
                          >
                            hash:{intent.review_hash.slice(0, 12)}
                          </Badge>
                          {intent.campaign_revision !== undefined && (
                            <Badge variant="outline" className="text-[11px]">
                              rev {intent.campaign_revision}
                            </Badge>
                          )}
                        </div>
                      </div>

                      {isDeliveryUnknown && (
                        <div
                          role="alert"
                          className="border-amber-500/40 bg-amber-500/10 text-foreground rounded-md border px-3 py-2 text-xs"
                        >
                          Delivery outcome is unknown. Reconcile explicitly to
                          Mark Sent or Not Sent before staging retries.
                        </div>
                      )}

                      <div className="border-border bg-muted/40 rounded-lg border p-3">
                        <p className="text-foreground text-sm whitespace-pre-wrap break-words">
                          {intent.rendered_text}
                        </p>
                        <p className="text-muted-foreground mt-1.5 text-[11px] tabular-nums">
                          {intent.char_count ?? intent.rendered_text.length}{" "}
                          characters
                        </p>
                      </div>

                      {/* Utility & Outcome Actions */}
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <Button
                            type="button"
                            size="sm"
                            variant="outline"
                            className="min-h-9 gap-1.5"
                            onClick={() => handleCopyIntentNote(intent)}
                          >
                            {isCopied ? (
                              <Check className="size-3.5" aria-hidden="true" />
                            ) : (
                              <Copy className="size-3.5" aria-hidden="true" />
                            )}
                            <span>{isCopied ? "Copied" : "Copy Note"}</span>
                          </Button>

                          {profileUrl && (
                            <Button
                              asChild
                              size="sm"
                              variant="outline"
                              className="min-h-9 gap-1.5"
                            >
                              <a
                                href={profileUrl}
                                target="_blank"
                                rel="noopener noreferrer"
                              >
                                <ExternalLink
                                  className="size-3.5"
                                  aria-hidden="true"
                                />
                                <span>Open Profile</span>
                              </a>
                            </Button>
                          )}

                          <Button
                            type="button"
                            size="sm"
                            variant="secondary"
                            disabled={pushToGhl.isPending}
                            className="min-h-9 gap-1.5"
                            onClick={() =>
                              handlePushProspectToGhl(
                                intent.prospect_id,
                                prospectName,
                              )
                            }
                          >
                            <Webhook className="size-3.5" aria-hidden="true" />
                            <span>Push to GHL</span>
                          </Button>
                        </div>

                        {!isSuperseded && (
                          <div
                            role="group"
                            aria-label={`Record outcome for ${prospectName}`}
                            className="flex flex-wrap items-center gap-1.5"
                          >
                            {!isDeliveryUnknown && (
                              <Button
                                type="button"
                                size="sm"
                                variant="outline"
                                disabled={recordOutcome.isPending}
                                className="min-h-9"
                                onClick={() =>
                                  handleRecordOutcome(intent, "approved")
                                }
                              >
                                <CheckCircle2
                                  className="mr-1 size-3.5"
                                  aria-hidden="true"
                                />
                                Approve
                              </Button>
                            )}
                            <Button
                              type="button"
                              size="sm"
                              variant="default"
                              disabled={recordOutcome.isPending}
                              className="min-h-9"
                              onClick={() => handleRecordOutcome(intent, "sent")}
                            >
                              Mark Sent
                            </Button>
                            {!isDeliveryUnknown && (
                              <Button
                                type="button"
                                size="sm"
                                variant="outline"
                                disabled={recordOutcome.isPending || !canAccept}
                                title={
                                  canAccept
                                    ? "Mark connection request accepted"
                                    : "Requires a sent connection request first"
                                }
                                className="min-h-9"
                                onClick={() =>
                                  handleRecordOutcome(intent, "accepted")
                                }
                              >
                                Accepted
                              </Button>
                            )}
                            {!isDeliveryUnknown && (
                              <Button
                                type="button"
                                size="sm"
                                variant="secondary"
                                disabled={recordOutcome.isPending}
                                className="min-h-9"
                                onClick={() =>
                                  handleRecordOutcome(intent, "replied")
                                }
                              >
                                Replied
                              </Button>
                            )}
                            {!isDeliveryUnknown && (
                              <Button
                                type="button"
                                size="sm"
                                variant="destructive"
                                disabled={recordOutcome.isPending}
                                className="min-h-9"
                                onClick={() =>
                                  handleRecordOutcome(intent, "opted_out")
                                }
                              >
                                Opted Out
                              </Button>
                            )}
                            <Button
                              type="button"
                              size="sm"
                              variant="ghost"
                              disabled={recordOutcome.isPending}
                              className="min-h-9"
                              onClick={() =>
                                handleRecordOutcome(intent, "not_sent")
                              }
                            >
                              Not Sent
                            </Button>
                          </div>
                        )}
                      </div>
                    </CardContent>
                  </Card>
                );
              })}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
