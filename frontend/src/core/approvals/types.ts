export type ApprovalActionType =
  | "slack_message"
  | "email"
  | "ad_change"
  | "meta_ad_change"
  | "buffer_post"
  | "gbp_post"
  | "gbp_review_reply"
  | "gbp_photo"
  | "gbp_qa_answer"
  | "gbp_hours_update"
  | "site_preview_deploy"
  | "wordpress_draft"
  | "deploy_report"
  | "portal_publish"
  | "social_post"
  | "other";

export type ApprovalStatus =
  | "pending"
  | "approved"
  | "rejected"
  | "executed"
  | "failed";

export type FactCheckClaim = {
  id: number;
  text: string;
  raw: string;
  kind: string;
  verdict: "supported" | "contradicted" | "unsupported" | "unverifiable";
  reason: string;
  evidence: string | null;
  conflicting: string | null;
};

/** ``FactCheckReport.to_dict()`` (``deerflow/factcheck/core.py``). */
export type FactCheck = {
  gate: "block" | "flag" | "pass";
  counts: Record<string, number>;
  claims: FactCheckClaim[];
};

/** ``ApprovalResponse`` (``backend/app/gateway/routers/approvals.py``). */
export type Approval = {
  id: string;
  action_type: ApprovalActionType;
  title: string;
  target: string;
  payload: Record<string, unknown>;
  original_payload: Record<string, unknown>;
  status: ApprovalStatus;
  thread_id: string | null;
  run_id: string | null;
  agent_name: string | null;
  decided_by: string | null;
  decided_at: string | null;
  executed_at: string | null;
  execution_result: Record<string, unknown> | null;
  /** What the server says a Buffer post's receipt proves (`buffer_delivery`). Null when nothing was tried yet. */
  delivery?: string | null;
  fact_check?: FactCheck | null;
  /** What the signed-in viewer may do with this row; absent on older servers. */
  capabilities?: ApprovalCapabilities;
  proposer?: { user_id: string; display_name: string } | null;
  workspace?: { id: string; name: string } | null;
  /** Server-computed link to where the action appears (social posts: the workspace page). Never from the payload. */
  destination_url?: string | null;
  /** Social posts: when the published post was taken down; the live link is withheld then. */
  taken_down_at?: string | null;
  error: string | null;
  created_at: string;
  updated_at: string;
  /** Names the exact title, target and payload in this answer. Approve sends it back. Absent on older servers. */
  version?: string;
};

export type ApprovalCapabilities = {
  approve: boolean;
  reject: boolean;
  edit: boolean;
  reason: string | null;
};

export type ApprovalEdit = {
  title?: string;
  target?: string;
  payload?: Record<string, unknown>;
};
