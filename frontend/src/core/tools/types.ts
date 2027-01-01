export type ToolTab = "linkedin" | "ghl" | "rfp" | "upwork" | "playbooks";

export const TOOL_TABS: readonly {
  id: ToolTab;
  label: string;
  shortLabel: string;
  description: string;
}[] = [
  {
    id: "linkedin",
    label: "LinkedIn Dev",
    shortLabel: "LinkedIn",
    description:
      "We-Connect replacement with LinkedIn Developer API v2 OAuth, UGC posting, sequences, and strict reply suppression.",
  },
  {
    id: "ghl",
    label: "GHL APIs",
    shortLabel: "GHL",
    description:
      "GoHighLevel API v2 hub for contacts, pipelines, opportunities, workflows, conversations, and LinkedIn sync.",
  },
  {
    id: "rfp",
    label: "RFP Builder",
    shortLabel: "RFP",
    description:
      "Go/No-Go fit scoring, compliance matrix, Momentum AI section drafting, MRR pricing tiers, and print-ready exports.",
  },
  {
    id: "upwork",
    label: "Upwork MRR",
    shortLabel: "Upwork",
    description:
      "Hard $50/hr rate floor gig engine, land-and-expand MRR proposals, and AMA-branded Momentum AI profile kit.",
  },
  {
    id: "playbooks",
    label: "Playbook Studio",
    shortLabel: "Playbooks",
    description:
      "Push-button Whale Briefs, Deal & SOP Grill Me wizards, Max Showrunner preflight, Account Pulse, and blunt Ship Gate QA.",
  },
];

export function isToolTab(value: string | null | undefined): value is ToolTab {
  return (
    value === "linkedin" ||
    value === "ghl" ||
    value === "rfp" ||
    value === "upwork" ||
    value === "playbooks"
  );
}

export interface ToolPanelProps {
  onNotify?: (msg: string) => void;
  onOpenTab?: (tab: ToolTab) => void;
}

/* -------------------------------------------------------------------------- */
/* Overview                                                                   */
/* -------------------------------------------------------------------------- */

export interface LinkedInMetrics {
  connected: boolean;
  configured?: boolean;
  seats_replaced: number;
  monthly_savings_usd?: number;
  we_connect_monthly_savings_usd?: number;
  we_connect_annual_savings_usd?: number;
  campaigns_count: number;
  active_campaigns?: number;
  prospects_count: number;
  staged_intents?: number;
  staged_intents_count?: number;
  approved_intents?: number;
  sent_intents?: number;
  sent_intents_count?: number;
  replied_count: number;
  reply_rate_pct?: number;
  suppressed_count?: number;
  suppressed_prospects_count?: number;
  posts_published?: number;
  posts_published_count?: number;
  intents_by_status?: Record<string, number>;
}

export interface GhlMetrics {
  connected: boolean;
  configured?: boolean;
  location_id?: string | null;
  location_name?: string | null;
  contacts_synced?: number;
  opportunities_created?: number;
  workflows_triggered?: number;
}

export interface RfpMetrics {
  total_rfps: number;
  active_rfps?: number;
  go_count?: number;
  conditional_go_count?: number;
  no_go_count?: number;
  pipeline_value_usd: number;
  total_value_usd?: number;
  pipeline_monthly_mrr_usd?: number;
  projected_monthly_mrr_usd?: number;
  monthly_mrr_usd?: number;
  won_value_usd?: number;
  won_monthly_mrr_usd?: number;
  avg_go_no_go_score?: number;
}

export interface UpworkMetrics {
  min_hourly_rate_usd: number;
  hard_floor_hourly_usd?: number;
  total_gigs: number;
  qualified_gigs: number;
  skipped_below_floor?: number;
  below_floor_filtered?: number;
  apply_now_count?: number;
  applied_count?: number;
  interviewing_count?: number;
  won_mrr_count?: number;
  projected_monthly_mrr_usd: number;
  won_monthly_mrr_usd: number;
  connects_spent: number;
}

export interface PlaybooksMetrics {
  status?: string;
  total_runs: number;
  whale_briefs_count: number;
  grill_sessions_count: number;
  quotes_count: number;
  showrunner_preflights_count: number;
  showrunner_pass_rate_pct: number | null;
  sandbox_isolation_locked: boolean | null;
  ops_accounts_count: number;
  ops_red_count: number;
  ops_yellow_count: number;
  ship_gate_runs_count: number;
  ship_gate_catches_count: number;
}

export interface ToolsOverview {
  linkedin: LinkedInMetrics;
  ghl: GhlMetrics;
  rfp: RfpMetrics;
  upwork: UpworkMetrics;
  playbooks?: PlaybooksMetrics;
  connected_apis_count?: number;
  total_apis_count?: number;
  we_connect_monthly_savings_usd?: number;
  rfp_pipeline_value_usd?: number;
  projected_upwork_mrr_usd?: number;
  upwork_min_hourly_rate_usd?: number;
}

/* -------------------------------------------------------------------------- */
/* LinkedIn Developer API v2 + Outreach Sequences                             */
/* -------------------------------------------------------------------------- */

export type LinkedInStepActionType =
  | "connection_request"
  | "follow_up_dm"
  | "inmail"
  | "profile_visit"
  | "post_like"
  | "endorse"
  | "ghl_workflow";

export type LinkedInCampaignStatus =
  | "draft"
  | "active"
  | "paused"
  | "completed"
  | "archived";

export type LinkedInIntentStatus =
  | "staged"
  | "approved"
  | "sent"
  | "accepted"
  | "replied"
  | "opted_out"
  | "not_sent"
  | "delivery_unknown"
  | "superseded"
  | "held"
  | "suppressed"
  | "skipped";

export type LinkedInIntentOutcome =
  | "approved"
  | "sent"
  | "accepted"
  | "replied"
  | "opted_out"
  | "not_sent"
  | "delivery_unknown";

export interface LinkedInProfile {
  sub?: string;
  person_urn?: string;
  name?: string;
  email?: string;
  picture?: string;
  connected_at?: string;
  verified_at?: string;
}

export interface LinkedInStatus {
  configured: boolean;
  connected: boolean;
  client_id: string | null;
  has_client_secret?: boolean;
  client_secret_configured?: boolean;
  client_secret_masked: string | null;
  has_access_token?: boolean;
  has_refresh_token?: boolean;
  access_token_masked: string | null;
  redirect_uri: string;
  scopes: string[];
  daily_cap: number;
  quiet_hours_start: number;
  quiet_hours_end: number;
  timezone: string;
  seats_replaced: number;
  we_connect_seat_price_usd?: number;
  we_connect_monthly_savings_usd?: number;
  we_connect_annual_savings_usd?: number;
  monthly_savings_usd?: number;
  api_version?: string;
  profile?: LinkedInProfile | null;
  member_urn?: string | null;
  profile_name?: string | null;
  profile_email?: string | null;
  profile_picture?: string | null;
  token_expires_at?: string | null;
  last_verified_at?: string | null;
  metrics?: LinkedInMetrics;
}

export interface LinkedInVerifyResponse {
  verified: boolean;
  profile?: LinkedInProfile | null;
  status?: LinkedInStatus;
}

export interface LinkedInConfigUpdate {
  client_id?: string;
  client_secret?: string;
  scopes?: string[];
  daily_cap?: number;
  quiet_hours_start?: number;
  quiet_hours_end?: number;
  timezone?: string;
  seats_replaced?: number;
}

export interface LinkedInOAuthStartResponse {
  authorization_url: string;
  state: string;
  redirect_uri: string;
  scopes?: string[];
}

export interface LinkedInPostPayload {
  commentary: string;
  visibility: "PUBLIC" | "CONNECTIONS";
  dry_run?: boolean;
}

export interface LinkedInPostResponse {
  ok?: boolean;
  dry_run: boolean;
  published?: boolean;
  post_id?: string | null;
  post_urn?: string | null;
  id?: string | null;
  author?: string | null;
  commentary?: string;
  visibility?: "PUBLIC" | "CONNECTIONS";
  char_count?: number;
  max_chars?: number;
  character_count?: number;
  payload?: Record<string, unknown>;
  published_at?: string | null;
}

export interface LinkedInCampaignStep {
  step_order: number;
  action_type: LinkedInStepActionType;
  delay_days: number;
  template: string;
  subject?: string;
  ghl_workflow_id?: string;
  label?: string;
}

export interface LinkedInCampaign {
  id: string;
  name: string;
  description?: string;
  status: LinkedInCampaignStatus;
  revision: number;
  daily_cap: number;
  steps: LinkedInCampaignStep[];
  prospect_count?: number;
  suppressed_count?: number;
  staged_count?: number;
  approved_count?: number;
  sent_count?: number;
  accepted_count?: number;
  replied_count?: number;
  superseded_intents?: number;
  intent_counts?: Record<string, number>;
  created_at: string;
  updated_at: string;
}

export interface LinkedInCampaignPayload {
  name: string;
  description?: string;
  status?: LinkedInCampaignStatus;
  daily_cap?: number;
  steps: LinkedInCampaignStep[];
}

export interface LinkedInProspectInput {
  first_name?: string;
  last_name?: string;
  full_name?: string;
  email?: string;
  company?: string;
  title?: string;
  city?: string;
  state?: string;
  linkedin_url?: string;
  ghl_contact_id?: string;
  tags?: string[];
  notes?: string;
}

export interface LinkedInProspect extends LinkedInProspectInput {
  id: string;
  campaign_id: string;
  status: string;
  suppressed: boolean;
  suppression_reason?: string | null;
  suppressed_at?: string | null;
  created_at: string;
  updated_at?: string;
}

export interface LinkedInProspectImportPayload {
  prospects?: LinkedInProspectInput[];
  csv_text?: string;
}

export interface LinkedInProspectImportResult {
  imported: number;
  duplicates_skipped?: number;
  skipped?: number;
  total_prospects?: number;
  prospects?: LinkedInProspect[];
}

export interface LinkedInRenderPreviewPayload {
  action_type: LinkedInStepActionType;
  template: string;
  sample_prospect?: Partial<LinkedInProspectInput>;
}

export interface LinkedInRenderPreviewResponse {
  action_type?: LinkedInStepActionType;
  rendered_text?: string;
  rendered?: string;
  char_count: number;
  length?: number;
  char_limit?: number | null;
  max_chars: number | null;
  valid?: boolean;
  within_limit?: boolean;
  over_limit?: boolean;
  reason?: string | null;
  warnings?: string[];
}

export interface LinkedInIntentProspect {
  id: string;
  full_name: string;
  first_name?: string;
  company?: string;
  title?: string;
  email?: string;
  linkedin_url?: string;
  status: string;
  suppressed: boolean;
  suppression_reason?: string | null;
}

export interface LinkedInIntent {
  id: string;
  campaign_id: string;
  campaign_name?: string;
  campaign_revision?: number;
  prospect_id: string;
  prospect?: LinkedInIntentProspect | null;
  prospect_name?: string;
  prospect_first_name?: string;
  prospect_last_name?: string;
  prospect_company?: string;
  prospect_title?: string;
  prospect_email?: string;
  prospect_linkedin_url?: string;
  prospect_suppressed?: boolean;
  prospect_suppression_reason?: string | null;
  step_order: number;
  action_type: LinkedInStepActionType;
  rendered_text: string;
  char_count?: number;
  review_hash: string;
  status: LinkedInIntentStatus;
  hold_reason?: string | null;
  evidence?: string | null;
  ghl_workflow_id?: string | null;
  active?: boolean;
  created_at: string;
  updated_at?: string;
}

export interface LinkedInStageHeldItem {
  prospect_id: string;
  prospect_name?: string;
  step_order?: number;
  action_type?: string;
  char_count?: number;
  max_chars?: number;
  intent_id?: string;
  reason: string;
}

export interface LinkedInStageSkippedItem {
  prospect_id: string;
  prospect_name?: string;
  step_order?: number;
  intent_id?: string;
  status?: string;
  reason: string;
  suppression_reason?: string;
}

export interface LinkedInStageResult {
  campaign_id?: string;
  campaign_revision?: number;
  revision?: number;
  daily_cap?: number;
  staged_count?: number;
  held_count?: number;
  skipped_count?: number;
  staged?: LinkedInIntent[] | number;
  held?: LinkedInStageHeldItem[] | number;
  skipped?: LinkedInStageSkippedItem[] | number;
  suppressed?: number;
  intents?: LinkedInIntent[];
  held_items?: LinkedInStageHeldItem[];
}

/* -------------------------------------------------------------------------- */
/* GoHighLevel API v2                                                         */
/* -------------------------------------------------------------------------- */

export interface GhlStatus {
  configured: boolean;
  connected: boolean;
  has_token?: boolean;
  api_base?: string;
  api_version?: string;
  auth_mode?: "pit" | "oauth" | string;
  location_id: string | null;
  location_name: string | null;
  api_token_masked: string | null;
  token_masked?: string | null;
  default_pipeline_id?: string | null;
  default_stage_id?: string | null;
  default_workflow_id?: string | null;
  default_tags?: string[];
  last_verified_at?: string | null;
  last_tested_at?: string | null;
  last_error?: string | null;
  metrics?: GhlMetrics;
}

export interface GhlConfigUpdate {
  api_token?: string;
  location_id: string;
  location_name?: string;
  auth_mode?: "pit" | "oauth";
  default_pipeline_id?: string;
  default_stage_id?: string;
  default_workflow_id?: string;
  default_tags?: string[];
}

export interface GhlTestResult {
  ok: boolean;
  connected?: boolean;
  location_id?: string;
  location_name?: string | null;
  detail?: string;
  status?: GhlStatus;
}

export interface GhlContact {
  id: string;
  firstName?: string;
  lastName?: string;
  first_name?: string;
  last_name?: string;
  name?: string;
  contactName?: string;
  email?: string;
  phone?: string;
  companyName?: string;
  company_name?: string;
  city?: string;
  state?: string;
  source?: string;
  tags?: string[];
  linkedin_url?: string;
  customFields?: Array<{ id?: string; key?: string; value?: unknown }>;
  dateAdded?: string;
}

export interface GhlContactUpsertPayload {
  first_name?: string;
  last_name?: string;
  name?: string;
  email?: string;
  phone?: string;
  company_name?: string;
  city?: string;
  state?: string;
  source?: string;
  tags?: string[];
  custom_fields?: Array<{ id?: string; key?: string; field_value: string }>;
}

export interface GhlPipelineStage {
  id: string;
  name: string;
  position?: number;
}

export interface GhlPipeline {
  id: string;
  name: string;
  stages: GhlPipelineStage[];
}

export interface GhlOpportunityPayload {
  pipeline_id: string;
  stage_id: string;
  name: string;
  contact_id: string;
  monetary_value?: number;
  status?: "open" | "won" | "lost" | "abandoned";
}

export interface GhlOpportunity {
  id: string;
  name: string;
  pipelineId?: string;
  pipeline_id?: string;
  pipelineStageId?: string;
  stage_id?: string;
  contactId?: string;
  contact_id?: string;
  monetaryValue?: number;
  monetary_value?: number;
  status?: string;
}

export interface GhlWorkflow {
  id: string;
  name: string;
  status?: string;
  version?: number;
  createdAt?: string;
  updatedAt?: string;
}

export interface GhlWorkflowTriggerPayload {
  contact_id: string;
  workflow_id: string;
  dry_run?: boolean;
}

export interface GhlWorkflowTriggerResult {
  ok?: boolean;
  triggered?: boolean;
  dry_run: boolean;
  contact_id: string;
  workflow_id: string;
  location_id?: string;
  detail?: string;
  endpoint?: string;
  api_version?: string;
}

export interface GhlConversation {
  id: string;
  contactId?: string;
  contact_id?: string;
  contactName?: string;
  contact_name?: string;
  fullName?: string;
  email?: string;
  phone?: string;
  type?: string;
  lastMessageBody?: string;
  last_message_body?: string;
  lastMessageDate?: string | number;
  last_message_date?: string | number;
  unreadCount?: number;
  unread_count?: number;
}

export interface GhlCustomField {
  id: string;
  name: string;
  fieldKey?: string;
  field_key?: string;
  dataType?: string;
  data_type?: string;
  placeholder?: string;
  model?: string;
}

export interface GhlPullToLinkedInPayload {
  campaign_id: string;
  query?: string;
  tag?: string;
  limit?: number;
}

export interface GhlPullToLinkedInResult {
  imported?: number;
  pulled_contacts?: number;
  matched_contacts?: number;
  duplicates_skipped?: number;
  campaign_id: string;
  tag_filter?: string;
  import_result?: {
    imported: number;
    duplicates_skipped?: number;
    skipped_duplicates?: number;
  };
}

export interface GhlPushLinkedInPayload {
  prospect_id: string;
  tags?: string[];
  pipeline_id?: string;
  stage_id?: string;
  monetary_value?: number;
  workflow_id?: string;
}

export interface GhlPushLinkedInResult {
  ok?: boolean;
  prospect_id?: string;
  contact_id?: string;
  opportunity_id?: string | null;
  workflow_triggered?: boolean;
  detail?: string;
}

/* -------------------------------------------------------------------------- */
/* RFP & Proposal Builder                                                     */
/* -------------------------------------------------------------------------- */

export type RfpStatus =
  | "draft"
  | "in_review"
  | "submitted"
  | "won"
  | "lost"
  | "no_bid";

export type RfpRecommendation = "go" | "conditional_go" | "no_go";

export type RfpSectionKey =
  | "executive_summary"
  | "understanding_and_scope"
  | "technical_architecture"
  | "delivery_timeline"
  | "proof_and_case_studies"
  | "terms_and_risk_mitigation";

export const RFP_SECTION_META: readonly {
  key: RfpSectionKey;
  label: string;
}[] = [
  { key: "executive_summary", label: "Executive Summary" },
  { key: "understanding_and_scope", label: "Understanding & Scope" },
  { key: "technical_architecture", label: "Technical Architecture" },
  { key: "delivery_timeline", label: "Delivery Timeline" },
  { key: "proof_and_case_studies", label: "Proof & Case Studies" },
  { key: "terms_and_risk_mitigation", label: "Terms & Risk Mitigation" },
];

export type ComplianceStatus = "compliant" | "partial" | "gap" | "tbd";

export interface RfpComplianceRow {
  req_id: string;
  requirement: string;
  priority: "mandatory" | "high" | "medium" | "optional" | string;
  status: ComplianceStatus;
  response: string;
  evidence: string;
}

export interface RfpMilestone {
  id?: string;
  phase: string;
  deliverable: string;
  timeline: string;
  owner?: string;
}

export interface RfpPricingItem {
  id?: string;
  name: string;
  description?: string;
  billing_type: "one_time" | "monthly_mrr";
  quantity: number;
  unit_price_usd: number;
  subtotal_usd?: number;
}

export interface RfpFitBreakdown {
  scope_alignment: number;
  budget_viability: number;
  timeline_feasibility: number;
  mrr_expansion_potential: number;
  risk_penalty: number;
}

export interface RfpAnalysis {
  go_no_go_score: number;
  recommendation: RfpRecommendation;
  breakdown: RfpFitBreakdown;
  deadlines: string[];
  deliverables: string[];
  evaluation_criteria: string[];
  budget_signals: string[];
  risk_flags: string[];
  mandatory_requirements_count?: number;
}

export interface RfpPricingSummary {
  one_time_total_usd: number;
  monthly_mrr_usd: number;
  twelve_month_value_usd: number;
  total_value_usd: number;
}

export interface RfpDocument {
  id: string;
  title: string;
  client_name: string;
  client_company: string;
  client_email?: string | null;
  due_date?: string | null;
  budget_hint_usd?: number | null;
  status: RfpStatus;
  go_no_go_score: number;
  recommendation?: RfpRecommendation;
  total_value_usd: number;
  monthly_mrr_usd: number;
  one_time_total_usd?: number;
  raw_rfp_text?: string;
  analysis?: RfpAnalysis;
  sections: Record<RfpSectionKey, string>;
  compliance_matrix: RfpComplianceRow[];
  milestones: RfpMilestone[];
  pricing_items: RfpPricingItem[];
  pricing_summary?: RfpPricingSummary;
  ghl_opportunity_id?: string | null;
  source_upwork_gig_id?: string | null;
  created_at: string;
  updated_at: string;
}

export interface RfpCreatePayload {
  title: string;
  client_name?: string;
  client_company?: string;
  client_email?: string;
  due_date?: string;
  budget_hint_usd?: number | null;
  raw_rfp_text?: string;
  status?: RfpStatus;
}

export interface RfpUpdatePayload {
  title?: string;
  client_name?: string;
  client_company?: string;
  client_email?: string;
  due_date?: string;
  budget_hint_usd?: number | null;
  status?: RfpStatus;
  raw_rfp_text?: string;
  sections?: Partial<Record<RfpSectionKey, string>>;
  compliance_matrix?: RfpComplianceRow[];
  milestones?: RfpMilestone[];
  pricing_items?: RfpPricingItem[];
}

export interface RfpDraftSectionPayload {
  section_key: RfpSectionKey;
  instructions?: string;
}

export interface RfpDraftSectionResponse {
  rfp_id?: string;
  section_key: RfpSectionKey;
  content: string;
  rfp?: RfpDocument;
}

export interface RfpPushGhlPayload {
  pipeline_id?: string;
  stage_id?: string;
  contact_email?: string;
}

export interface RfpPushGhlResponse {
  ok: boolean;
  contact_id?: string;
  opportunity_id?: string;
  rfp?: RfpDocument;
  detail?: string;
}

/* -------------------------------------------------------------------------- */
/* Upwork MRR Engine + Momentum AI AMA Profile                                */
/* -------------------------------------------------------------------------- */

export const UPWORK_MIN_HOURLY_RATE_USD = 50;

export type UpworkGigStage =
  | "discovered"
  | "shortlisted"
  | "proposal_drafted"
  | "applied"
  | "interviewing"
  | "won_mrr"
  | "lost"
  | "skipped";

export type UpworkGigRecommendation =
  | "apply_now"
  | "strong_fit"
  | "review"
  | "skip"
  | "skip_below_floor";

export interface UpworkRetainerTier {
  name: string;
  monthly_usd: number;
  summary: string;
  deliverables: string[];
}

export interface UpworkSpecializedProfile {
  slug: string;
  title: string;
  headline: string;
  hourly_rate_usd: number;
  overview: string;
  skills: string[];
}

export interface UpworkPortfolioCase {
  title: string;
  client_type: string;
  outcome: string;
  stack: string[];
}

export interface UpworkBrandAssets {
  logo_horizontal_svg: string;
  logo_square_png: string;
  mark_dark_png: string;
  wordmark_svg: string;
}

export interface UpworkProfile {
  agency_name: string;
  headline: string;
  overview: string;
  min_hourly_rate_usd: number;
  target_hourly_rate_usd: number;
  retainer_floor_usd: number;
  brand_assets: UpworkBrandAssets;
  retainer_tiers: UpworkRetainerTier[];
  specialized_profiles: UpworkSpecializedProfile[];
  skills: string[];
  portfolio_cases: UpworkPortfolioCase[];
  api_configured?: boolean;
  api_key_masked?: string | null;
  api_secret_masked?: string | null;
  updated_at?: string;
}

export interface UpworkProfileUpdatePayload {
  agency_name?: string;
  headline?: string;
  overview?: string;
  min_hourly_rate_usd?: number;
  target_hourly_rate_usd?: number;
  retainer_floor_usd?: number;
  retainer_tiers?: UpworkRetainerTier[];
  specialized_profiles?: UpworkSpecializedProfile[];
  skills?: string[];
  portfolio_cases?: UpworkPortfolioCase[];
  api_key?: string;
  api_secret?: string;
}

export interface UpworkScoreBreakdown {
  retainer_fit: number;
  rate_quality: number;
  client_quality: number;
  connects_roi: number;
  stack_match: number;
}

export interface UpworkScreeningAnswer {
  question: string;
  answer: string;
}

export interface UpworkGigInput {
  external_id?: string;
  title: string;
  url?: string;
  description?: string;
  contract_type?: "hourly" | "fixed";
  hourly_min_usd?: number | null;
  hourly_max_usd?: number | null;
  fixed_budget_usd?: number | null;
  estimated_hours?: number | null;
  duration?: string;
  hours_per_week?: string;
  client_spend_usd?: number | null;
  client_rating?: number | null;
  payment_verified?: boolean;
  connects_required?: number;
  skills?: string[];
  screening_questions?: string[];
}

export interface UpworkGig extends UpworkGigInput {
  id: string;
  stage: UpworkGigStage;
  mrr_score: number;
  score_breakdown?: UpworkScoreBreakdown;
  below_rate_floor: boolean;
  rejection_reason?: string | null;
  effective_hourly_usd?: number | null;
  recommended_bid_hourly_usd?: number | null;
  proposed_rate_usd?: number | null;
  estimated_monthly_mrr_usd: number;
  recommendation: UpworkGigRecommendation;
  connects_spent: number;
  notes?: string;
  proposal_text?: string;
  screening_answers?: UpworkScreeningAnswer[];
  loom_outline?: string[];
  rfp_id?: string | null;
  ghl_opportunity_id?: string | null;
  created_at: string;
  updated_at: string;
}

export interface UpworkGigListResponse {
  gigs: UpworkGig[];
  metrics: UpworkMetrics;
  min_hourly_rate_usd: number;
}

export interface UpworkGigImportPayload {
  gigs?: UpworkGigInput[];
  raw_text?: string;
  csv_text?: string;
}

export interface UpworkGigImportResult {
  imported: number;
  qualified: number;
  skipped_below_floor: number;
  gigs: UpworkGig[];
}

export interface UpworkGigUpdatePayload {
  stage?: UpworkGigStage;
  proposed_rate_usd?: number;
  connects_spent?: number;
  notes?: string;
  proposal_text?: string;
  screening_answers?: UpworkScreeningAnswer[];
  loom_outline?: string[];
}

export interface UpworkProposalPayload {
  retainer_hook?: boolean;
  tone?: "direct" | "executive" | "technical";
  custom_angle?: string;
}

export interface UpworkProposalResponse {
  gig_id?: string;
  proposal_text: string;
  recommended_bid_hourly_usd: number;
  estimated_monthly_mrr_usd: number;
  screening_answers: UpworkScreeningAnswer[];
  loom_outline: string[];
  gig?: UpworkGig;
}

export interface UpworkPromoteRfpResponse {
  rfp: RfpDocument;
  gig?: UpworkGig;
}

export interface UpworkPushGhlPayload {
  pipeline_id?: string;
  stage_id?: string;
}

export interface UpworkPushGhlResponse {
  ok: boolean;
  contact_id?: string;
  opportunity_id?: string;
  gig?: UpworkGig;
  detail?: string;
}

/* -------------------------------------------------------------------------- */
/* Playbook Studio (Whale Brief, Max Showrunner, Ops Desk)                    */
/* -------------------------------------------------------------------------- */

export type PlaybookRoleTab = "sales" | "showrunner" | "ops";

export interface WhaleTrackMeta {
  id: string;
  label: string;
  clock: string;
  acv_range: string;
  proof_angle: string;
  research_tracks: string[];
  talk_tracks: string[];
  objections: { objection: string; counter: string }[];
}

export interface WhaleBriefRecord {
  id: string;
  target_name: string;
  website_url: string;
  contact_name: string;
  contact_role: string;
  track_id: string;
  track_label: string;
  clock: string;
  acv_range: string;
  proof_angle: string;
  summary: string;
  research_tracks: string[];
  talk_tracks: string[];
  objections: { objection: string; counter: string }[];
  pass2_upgrades: string[];
  unverified_gaps: string[];
  observed_notes: string;
  holds_preflight: string;
  export_html: string;
  created_at: string;
}

export interface WhaleBriefPayload {
  target_name: string;
  website_url?: string;
  track_id?: string;
  contact_name?: string;
  contact_role?: string;
  observed_notes?: string;
}

export interface GrillQuestionOption {
  id: string;
  label: string;
  recommended: boolean;
  score: number;
  gap: string | null;
}

export interface GrillQuestion {
  id: string;
  prompt: string;
  why: string;
  options: GrillQuestionOption[];
}

export interface GrillSessionRecord {
  id: string;
  mode: "deal" | "sop";
  subject: string;
  score: number;
  verdict: "READY" | "FIX_GAPS" | "HOLD";
  locked_decisions: {
    question_id: string;
    prompt: string;
    choice_id: string | null;
    choice_label: string;
    score: number;
  }[];
  missing_answers: string[];
  next_actions: string[];
  custom_notes: string;
  created_at: string;
}

export interface GrillMePayload {
  mode: "deal" | "sop";
  subject: string;
  answers: Record<string, string>;
  custom_notes?: string;
}

export interface QuoteTierMeta {
  id: string;
  label: string;
  min_monthly_usd: number;
  default_monthly_usd: number;
  min_setup_usd: number;
  default_setup_usd: number;
  min_seats: number;
  deliverables: string[];
}

export interface FastQuoteRecord {
  id: string;
  prospect_name: string;
  tier_id: string;
  tier_label: string;
  seats: number;
  term_months: number;
  unit_monthly_usd?: number;
  total_monthly_usd?: number;
  monthly_usd: number;
  setup_usd: number;
  total_contract_value_usd: number;
  core_trigger: string;
  custom_scope: string;
  approval_status: "ON_SHEET_READY" | "NEEDS_LEADERSHIP_APPROVAL";
  escalation_reasons: string[];
  deliverables: string[];
  ama_liability_gate_required: boolean;
  never_hold_client_money: boolean;
  export_html: string;
  created_at: string;
}

export interface FastQuotePayload {
  prospect_name: string;
  tier_id: string;
  seats?: number;
  term_months?: number;
  monthly_usd?: number;
  setup_usd?: number;
  core_trigger?: string;
  custom_scope?: string;
}

export interface GoldenDemoItem {
  id: string;
  hotkey: string;
  title: string;
  duration_label: string;
  sandbox_prompt: string;
  cached_replay: {
    summary: string;
    highlights: string[];
  };
}

export interface ShowrunnerCheckRow {
  id: string;
  label: string;
  status: "PASS" | "FAIL" | "MANUAL_CHECK";
  detail: string;
}

export interface ShowrunnerPreflightReport {
  id: string;
  session_name: string;
  verdict: "GREEN_READY_TO_PRESENT" | "RED_FIX_BEFORE_SHOW";
  sandbox_isolation_locked: boolean;
  checks: ShowrunnerCheckRow[];
  checked_at: string;
}

export interface ShowrunnerState {
  sandbox_isolation_locked: boolean;
  preflight_runs: number;
  preflight_passes: number;
  last_preflight: ShowrunnerPreflightReport | null;
}

export interface TeardownSowRecord {
  id: string;
  prospect_name: string;
  website_url: string;
  workflow_summary: string;
  sprint_fee_usd: number;
  teardown_checks: string[];
  sow_deliverables: string[];
  prerequisites: string[];
  scope_flags: { trigger: string; risk: string; impact: string }[];
  requires_engineering_signoff: boolean;
  export_html: string;
  created_at: string;
}

export interface TeardownSowPayload {
  prospect_name: string;
  website_url?: string;
  workflow_summary: string;
  sprint_fee_usd?: number;
}

export interface OpsAccountRecord {
  id: string;
  name: string;
  owner: string;
  monthly_retainer_usd: number | null;
  slack_response_hours: number | null;
  overdue_tasks: number | null;
  revision_loops: number | null;
  renewal_days: number | null;
  onboarding_complete: boolean | null;
  kpi_report_sent: boolean | null;
  required_cc: string;
  notes: string;
  updated_at: string;
  risk_points: number;
  status: "RED" | "YELLOW" | "DATA_MISSING" | "GREEN";
  risk_reasons: string[];
  missing_fields: string[];
  intervention_48h: string;
}

export interface OpsAccountPayload {
  id?: string;
  name: string;
  owner?: string;
  monthly_retainer_usd?: number | null;
  slack_response_hours?: number | null;
  overdue_tasks?: number | null;
  revision_loops?: number | null;
  renewal_days?: number | null;
  onboarding_complete?: boolean | null;
  kpi_report_sent?: boolean | null;
  required_cc?: string;
  notes?: string;
}

export interface AccountPulseReport {
  accounts: OpsAccountRecord[];
  counts: { red: number; yellow: number; data_missing: number; green: number };
  total_accounts: number;
  total_mrr_usd: number;
  revenue_at_risk_usd: number;
  generated_at: string;
}

export interface ShipGateRow {
  id: string;
  gate: string;
  status: "PASS" | "WARN" | "FAIL";
  detail: string;
  requires_human_tick: boolean;
}

export interface ShipGateReport {
  id: string;
  target_client: string;
  deliverable_title: string;
  verdict: "PASS" | "FIX_REQUIRED" | "BLOCKED";
  catches: number;
  human_signoff_required: number;
  signed_off_rows?: string[];
  signed_off_at?: string | null;
  rows: ShipGateRow[];
  checked_at: string;
}

export interface ShipGatePayload {
  target_client: string;
  deliverable_title?: string;
  draft_text: string;
  cc_list?: string;
  other_client_names?: string[];
}

export interface PartnerPulseRecord {
  id: string;
  week_label: string;
  summary_lines: string[];
  revenue_at_risk_usd: number;
  counts: { red: number; yellow: number; data_missing: number; green: number };
  missing_data_accounts: string[];
  export_html: string;
  created_at: string;
}

export interface PartnerPulsePayload {
  week_label?: string;
  decisions_needed?: string;
  capacity_note?: string;
}

export interface PlaybooksStudioState {
  metrics: PlaybooksMetrics;
  tracks: WhaleTrackMeta[];
  quote_tiers: QuoteTierMeta[];
  grill_questions: { deal: GrillQuestion[]; sop: GrillQuestion[] };
  golden_demos: GoldenDemoItem[];
  whale_briefs: WhaleBriefRecord[];
  grill_sessions: GrillSessionRecord[];
  quotes: FastQuoteRecord[];
  showrunner: ShowrunnerState;
  teardowns: TeardownSowRecord[];
  account_pulse: AccountPulseReport;
  ship_gate_runs: ShipGateReport[];
  partner_pulses: PartnerPulseRecord[];
}
