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
  ad_change: "Ad change",
  buffer_post: "Buffer social post",
  gbp_post: "Google Business Profile post",
  gbp_review_reply: "GBP review reply",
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
  { value: "executed", label: STATUS_LABEL.executed },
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
  if (
    (approval.action_type === "buffer_post" ||
      approval.action_type === "gbp_review_reply" ||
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
    default:
      return null;
  }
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
    case "site_preview_deploy":
      return "Cloudflare Pages project slug";
    case "wordpress_draft":
      return "WordPress site URL";
    default:
      return "Target";
  }
}
