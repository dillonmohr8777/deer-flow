import type { StatusTone } from "@/components/workspace/page-body";
import type {
  Approval,
  ApprovalActionType,
  ApprovalStatus,
} from "@/core/approvals";

export const STATUS_LABEL: Record<ApprovalStatus, string> = {
  pending: "Needs review",
  approved: "Approved",
  rejected: "Rejected",
  executed: "Sent",
  failed: "Failed",
};

export const TYPE_LABEL: Record<ApprovalActionType, string> = {
  slack_message: "Slack message",
  email: "Email",
  ad_change: "Google Ads change",
  meta_ad_change: "Meta Ads change",
  buffer_post: "Buffer social post",
  gbp_post: "Google Business Profile post",
  gbp_review_reply: "GBP review reply",
  gbp_photo: "GBP photo upload",
  gbp_qa_answer: "GBP Q&A answer",
  gbp_hours_update: "GBP hours update",
  site_preview_deploy: "Site preview deploy",
  wordpress_draft: "WordPress draft",
  deploy_report: "Report deploy",
  portal_publish: "Portal reply",
  other: "Other",
};

export const STATUS_FILTERS: ReadonlyArray<{
  value: ApprovalStatus | "all";
  label: string;
}> = [
  { value: "pending", label: STATUS_LABEL.pending },
  // Not "Sent": this tab also holds Buffer posts that are only queued, drafted or unconfirmed.
  { value: "executed", label: "Handled" },
  { value: "approved", label: STATUS_LABEL.approved },
  { value: "failed", label: STATUS_LABEL.failed },
  { value: "rejected", label: STATUS_LABEL.rejected },
  { value: "all", label: "All" },
];

export function statusTone(status: ApprovalStatus): StatusTone {
  switch (status) {
    case "pending":
      return "attention";
    case "approved":
      return "active";
    case "executed":
      return "ok";
    case "failed":
      return "danger";
    case "rejected":
      return "idle";
  }
}

/** An approved row an adapter stubbed: reviewed, but nothing was sent. */
export function isReadyToSend(approval: Approval): boolean {
  return (
    approval.status === "approved" &&
    approval.execution_result?.state === "ready_to_send"
  );
}

/** An approved publishing row validated in dry-run mode (no live post sent). */
export function isDryRunReceipt(approval: Approval): boolean {
  return (
    approval.status === "approved" &&
    approval.execution_result?.state === "dry_run"
  );
}

/** Buffer accepts a post before the network does, so only ``published`` may say Published. */
const BUFFER_STATE_LABEL: Record<string, string> = {
  published: "Published",
  sending: "Sending from Buffer",
  scheduled: "Queued in Buffer",
  draft_saved: "Draft in Buffer",
  needs_approval: "Waiting in Buffer",
};

/** What Buffer has confirmed about a post it was asked to create; ``unknown`` until a read says otherwise. */
function bufferState(approval: Approval): string | null {
  if (approval.action_type !== "buffer_post") return null;
  const state = approval.execution_result?.state;
  if (approval.status === "executed") {
    // Older rows said draft_saved even when Buffer had not answered (`shown_state` on the server has the same rule).
    if (
      state === "draft_saved" &&
      approval.execution_result?.status_source !== "buffer"
    ) {
      return "unknown";
    }
    return typeof state === "string" && Object.hasOwn(BUFFER_STATE_LABEL, state)
      ? state
      : "unknown";
  }
  return approval.status === "approved" && state === "outcome_unknown"
    ? "unknown"
    : null;
}

/** Badge colour. Green is for a confirmed result, so a Buffer post earns it only once Buffer says it went out. */
export function approvalTone(approval: Approval): StatusTone {
  const state = bufferState(approval);
  if (state === null) return statusTone(approval.status);
  if (state === "unknown") return "unknown";
  return state === "published" ? "ok" : "active";
}

/** A settled Buffer post whose real outcome can still be read back from Buffer. */
export function canCheckBuffer(approval: Approval): boolean {
  return (
    approval.action_type === "buffer_post" &&
    (approval.status === "executed" || approval.status === "failed") &&
    typeof approval.execution_result?.post_id === "string" &&
    approval.execution_result.state !== "published"
  );
}

/** Human-readable status badge label accounting for publishing provider receipts. */
export function approvalStatusLabel(approval: Approval): string {
  if (isReadyToSend(approval)) {
    return "Ready to send";
  }
  if (isDryRunReceipt(approval)) {
    return "Dry run verified";
  }
  if (approval.action_type === "gbp_post") {
    const execState =
      typeof approval.execution_result?.state === "string"
        ? approval.execution_result.state.toLowerCase()
        : "";
    const rawProviderState =
      typeof approval.execution_result?.google_state === "string"
        ? approval.execution_result.google_state
        : typeof approval.execution_result?.post_state === "string"
          ? approval.execution_result.post_state
          : "";
    const postState = rawProviderState.toUpperCase();
    if (execState === "rejected" || postState === "REJECTED") {
      return "Rejected by Google";
    }
    if (
      execState === "processing" ||
      execState === "submitted" ||
      postState === "PROCESSING"
    ) {
      return "Processing on Google";
    }
    if (approval.status === "executed") {
      return postState === "LIVE" || execState === "published"
        ? "Published"
        : "Submitted";
    }
  }
  if (
    approval.action_type === "portal_publish" &&
    approval.status === "executed"
  ) {
    return "Published in portal";
  }
  const buffer = bufferState(approval);
  if (buffer !== null) {
    return BUFFER_STATE_LABEL[buffer] ?? "Status unknown";
  }
  if (
    (approval.action_type === "gbp_review_reply" ||
      approval.action_type === "gbp_photo" ||
      approval.action_type === "gbp_qa_answer" ||
      approval.action_type === "gbp_hours_update" ||
      approval.action_type === "site_preview_deploy") &&
    approval.status === "executed"
  ) {
    return "Published";
  }
  if (
    approval.action_type === "wordpress_draft" &&
    approval.status === "executed"
  ) {
    return "Draft created";
  }
  return STATUS_LABEL[approval.status];
}

export type PayloadField = {
  key: string;
  label: string;
  multiline: boolean;
  aliases?: readonly string[];
};

/** Which payload keys get their own input; anything else edits as JSON. */
export function fieldsFor(type: ApprovalActionType): PayloadField[] | null {
  switch (type) {
    case "slack_message":
      return [{ key: "text", label: "Message", multiline: true }];
    case "email":
      return [
        { key: "subject", label: "Subject", multiline: false },
        { key: "body", label: "Body", multiline: true },
      ];
    case "buffer_post":
      return [
        { key: "service", label: "Platform", multiline: false },
        { key: "text", label: "Post text", multiline: true },
        { key: "mode", label: "Schedule mode", multiline: false },
        {
          key: "due_at",
          label: "Scheduled time (UTC ISO)",
          multiline: false,
          aliases: ["dueAt"],
        },
        {
          key: "scheduling_type",
          label: "Scheduling type",
          multiline: false,
          aliases: ["schedulingType"],
        },
      ];
    case "gbp_post":
      return [
        {
          key: "summary",
          label: "GBP post text (no phone numbers, emails, or URLs)",
          multiline: true,
          aliases: ["text"],
        },
        {
          key: "topic_type",
          label: "Post type",
          multiline: false,
          aliases: ["topicType"],
        },
        {
          key: "language_code",
          label: "Language",
          multiline: false,
          aliases: ["languageCode"],
        },
        {
          key: "cta_action",
          label: "Button action",
          multiline: false,
          aliases: ["ctaAction"],
        },
        {
          key: "cta_url",
          label: "Button URL",
          multiline: false,
          aliases: ["ctaUrl"],
        },
        {
          key: "media_url",
          label: "Media image URL",
          multiline: false,
          aliases: ["mediaUrl"],
        },
        {
          key: "event_title",
          label: "Event / offer title",
          multiline: false,
          aliases: ["eventTitle"],
        },
        {
          key: "event_start_date",
          label: "Start date (YYYY-MM-DD)",
          multiline: false,
          aliases: ["eventStartDate"],
        },
        {
          key: "event_end_date",
          label: "End date (YYYY-MM-DD)",
          multiline: false,
          aliases: ["eventEndDate"],
        },
        {
          key: "offer_coupon_code",
          label: "Offer coupon code",
          multiline: false,
          aliases: ["offerCouponCode"],
        },
        {
          key: "offer_redeem_url",
          label: "Offer redeem URL",
          multiline: false,
          aliases: ["offerRedeemUrl"],
        },
        {
          key: "offer_terms",
          label: "Offer terms",
          multiline: true,
          aliases: ["offerTerms"],
        },
      ];
    case "gbp_review_reply":
      return [
        {
          key: "comment",
          label: "Owner review reply",
          multiline: true,
          aliases: ["text"],
        },
      ];
    case "gbp_photo":
      return [
        {
          key: "media_url",
          label: "Photo URL (HTTPS)",
          multiline: false,
          aliases: ["mediaUrl"],
        },
        { key: "category", label: "Photo category", multiline: false },
        { key: "description", label: "Caption", multiline: true },
      ];
    case "gbp_qa_answer":
      return [
        {
          key: "answer",
          label: "Public Q&A answer",
          multiline: true,
          aliases: ["text"],
        },
      ];
    case "gbp_hours_update":
      return [{ key: "note", label: "Hours change note", multiline: true }];
    case "meta_ad_change":
      return [
        { key: "operation", label: "Operation", multiline: false },
        { key: "campaign_name", label: "Campaign name", multiline: false },
        {
          key: "audience_name",
          label: "Audience / retargeting",
          multiline: false,
        },
      ];
    default:
      return null;
  }
}

/**
 * Return true when an external publishing payload contains publishable fields
 * not represented as strings by the structured form (for example Buffer assets,
 * metadata, save_to_draft, channel_id, or dry_run flags), so the reviewer sees
 * and edits the complete JSON payload instead of hiding outbound content.
 */
export function hasUnmappedPublishablePayloadKeys(
  type: ApprovalActionType,
  payload: Record<string, unknown>,
  fields: PayloadField[] | null,
): boolean {
  if (
    !fields ||
    (type !== "buffer_post" &&
      type !== "gbp_post" &&
      type !== "gbp_review_reply")
  ) {
    return false;
  }
  const allowed = new Set<string>(["loop"]);
  for (const field of fields) {
    allowed.add(field.key);
    for (const alias of field.aliases ?? []) {
      allowed.add(alias);
    }
  }
  for (const [key, value] of Object.entries(payload)) {
    if (!allowed.has(key)) {
      return true;
    }
    if (
      key !== "loop" &&
      value !== null &&
      value !== undefined &&
      typeof value !== "string"
    ) {
      return true;
    }
  }
  return false;
}

export function targetLabel(type: ApprovalActionType): string {
  switch (type) {
    case "slack_message":
      return "Slack channel id";
    case "email":
      return "To";
    case "buffer_post":
      return "Buffer channel id";
    case "gbp_post":
      return "GBP location resource";
    case "gbp_review_reply":
      return "GBP review resource";
    case "gbp_photo":
    case "gbp_hours_update":
      return "GBP location resource";
    case "gbp_qa_answer":
      return "GBP question resource";
    case "meta_ad_change":
      return "Meta Ad Account ID";
    case "site_preview_deploy":
      return "Cloudflare Pages project slug";
    case "wordpress_draft":
      return "WordPress site URL";
    default:
      return "Target";
  }
}
