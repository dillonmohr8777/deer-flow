import { fetch } from "@/core/api/fetcher";
import { getBackendBaseURL } from "@/core/config";

import type {
  FastQuotePayload,
  FastQuoteRecord,
  GhlConfigUpdate,
  GhlContact,
  GhlContactUpsertPayload,
  GhlConversation,
  GhlCustomField,
  GhlOpportunity,
  GhlOpportunityPayload,
  GhlPipeline,
  GhlPullToLinkedInPayload,
  GhlPullToLinkedInResult,
  GhlPushLinkedInPayload,
  GhlPushLinkedInResult,
  GhlStatus,
  GhlTestResult,
  GhlWorkflow,
  GhlWorkflowTriggerPayload,
  GhlWorkflowTriggerResult,
  GrillMePayload,
  GrillSessionRecord,
  LinkedInCampaign,
  LinkedInCampaignPayload,
  LinkedInConfigUpdate,
  LinkedInIntent,
  LinkedInIntentOutcome,
  LinkedInOAuthStartResponse,
  LinkedInPostPayload,
  LinkedInPostResponse,
  LinkedInProspect,
  LinkedInProspectImportPayload,
  LinkedInProspectImportResult,
  LinkedInRenderPreviewPayload,
  LinkedInRenderPreviewResponse,
  LinkedInStageResult,
  LinkedInStatus,
  LinkedInVerifyResponse,
  OpsAccountPayload,
  OpsAccountRecord,
  PartnerPulsePayload,
  PartnerPulseRecord,
  PlaybooksStudioState,
  RfpCreatePayload,
  RfpDocument,
  RfpDraftSectionPayload,
  RfpDraftSectionResponse,
  RfpPushGhlPayload,
  RfpPushGhlResponse,
  RfpUpdatePayload,
  ShipGatePayload,
  ShipGateReport,
  ShowrunnerPreflightReport,
  ShowrunnerState,
  TeardownSowPayload,
  TeardownSowRecord,
  ToolsOverview,
  UpworkGig,
  UpworkGigImportPayload,
  UpworkGigImportResult,
  UpworkGigListResponse,
  UpworkGigUpdatePayload,
  UpworkProfile,
  UpworkProfileUpdatePayload,
  UpworkPromoteRfpResponse,
  UpworkProposalPayload,
  UpworkProposalResponse,
  UpworkPushGhlPayload,
  UpworkPushGhlResponse,
  WhaleBriefPayload,
  WhaleBriefRecord,
} from "./types";

export class ToolsApiError extends Error {
  constructor(
    public readonly code: string,
    message: string,
    public readonly status: number,
  ) {
    super(message);
    this.name = "ToolsApiError";
  }
}

function buildToolsUrl(path: string): string {
  return `${getBackendBaseURL()}/api/tools${path}`;
}

async function parseError(response: Response): Promise<ToolsApiError> {
  const body = (await response.json().catch(() => null)) as
    | {
        detail?: unknown;
        code?: unknown;
        message?: unknown;
        error?: unknown;
      }
    | null;

  let code = `http_${response.status}`;
  let message = `Request failed with status ${response.status}`;

  if (body) {
    if (typeof body.detail === "string" && body.detail.trim()) {
      message = body.detail;
      code = typeof body.code === "string" ? body.code : body.detail;
    } else if (
      typeof body.detail === "object" &&
      body.detail !== null &&
      !Array.isArray(body.detail)
    ) {
      const detailObj = body.detail as Record<string, unknown>;
      if (typeof detailObj.code === "string") code = detailObj.code;
      if (typeof detailObj.message === "string") message = detailObj.message;
      else if (typeof detailObj.detail === "string") message = detailObj.detail;
    } else if (Array.isArray(body.detail) && body.detail.length > 0) {
      const first = body.detail[0] as { msg?: unknown; loc?: unknown };
      if (typeof first?.msg === "string") {
        message = first.msg;
      }
      code = "validation_error";
    } else if (typeof body.message === "string" && body.message.trim()) {
      message = body.message;
      if (typeof body.code === "string") code = body.code;
    } else if (typeof body.error === "string" && body.error.trim()) {
      message = body.error;
    }
  }

  return new ToolsApiError(code, message, response.status);
}

async function toolsJson<T>(
  path: string,
  init?: RequestInit,
): Promise<T> {
  const hasJsonBody = typeof init?.body === "string";
  const mergedHeaders = new Headers(init?.headers);
  if (hasJsonBody && !mergedHeaders.has("Content-Type")) {
    mergedHeaders.set("Content-Type", "application/json");
  }
  const response = await fetch(buildToolsUrl(path), {
    ...init,
    headers: mergedHeaders,
    cache: "no-store",
  });
  if (!response.ok) {
    throw await parseError(response);
  }
  return (await response.json()) as T;
}

function unwrapArray<T>(data: T[] | Record<string, unknown>, key: string): T[] {
  if (Array.isArray(data)) return data;
  const nested = data[key];
  return Array.isArray(nested) ? (nested as T[]) : [];
}

/* -------------------------------------------------------------------------- */
/* Overview                                                                   */
/* -------------------------------------------------------------------------- */

export function getToolsOverview(signal?: AbortSignal): Promise<ToolsOverview> {
  return toolsJson<ToolsOverview>("/overview", { signal });
}

/* -------------------------------------------------------------------------- */
/* LinkedIn Dev & Outreach                                                    */
/* -------------------------------------------------------------------------- */

export function getLinkedInStatus(
  signal?: AbortSignal,
): Promise<LinkedInStatus> {
  return toolsJson<LinkedInStatus>("/linkedin/status", { signal });
}

export function updateLinkedInConfig(
  payload: LinkedInConfigUpdate,
): Promise<LinkedInStatus> {
  return toolsJson<LinkedInStatus>("/linkedin/config", {
    method: "PUT",
    body: JSON.stringify(payload),
  });
}

export function startLinkedInOAuth(): Promise<LinkedInOAuthStartResponse> {
  return toolsJson<LinkedInOAuthStartResponse>("/linkedin/oauth/start", {
    method: "POST",
  });
}

export function verifyLinkedInConnection(): Promise<LinkedInVerifyResponse> {
  return toolsJson<LinkedInVerifyResponse>("/linkedin/verify", {
    method: "POST",
  });
}

export function disconnectLinkedIn(): Promise<{
  disconnected: boolean;
  status?: LinkedInStatus;
}> {
  return toolsJson("/linkedin/disconnect", {
    method: "DELETE",
  });
}

export function publishLinkedInPost(
  payload: LinkedInPostPayload,
): Promise<LinkedInPostResponse> {
  return toolsJson<LinkedInPostResponse>("/linkedin/posts", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function renderLinkedInPreview(
  payload: LinkedInRenderPreviewPayload,
): Promise<LinkedInRenderPreviewResponse> {
  return toolsJson<LinkedInRenderPreviewResponse>("/linkedin/render-preview", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function listLinkedInCampaigns(
  signal?: AbortSignal,
): Promise<LinkedInCampaign[]> {
  const data = await toolsJson<
    LinkedInCampaign[] | { campaigns: LinkedInCampaign[] }
  >("/linkedin/campaigns", { signal });
  return unwrapArray<LinkedInCampaign>(data, "campaigns");
}

export function createLinkedInCampaign(
  payload: LinkedInCampaignPayload,
): Promise<LinkedInCampaign> {
  return toolsJson<LinkedInCampaign>("/linkedin/campaigns", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function updateLinkedInCampaign(
  campaignId: string,
  payload: Partial<LinkedInCampaignPayload>,
): Promise<LinkedInCampaign> {
  return toolsJson<LinkedInCampaign>(
    `/linkedin/campaigns/${encodeURIComponent(campaignId)}`,
    {
      method: "PATCH",
      body: JSON.stringify(payload),
    },
  );
}

export function deleteLinkedInCampaign(
  campaignId: string,
): Promise<{ deleted: boolean; campaign_id?: string }> {
  return toolsJson(`/linkedin/campaigns/${encodeURIComponent(campaignId)}`, {
    method: "DELETE",
  });
}

export async function listLinkedInProspects(
  campaignId: string,
  signal?: AbortSignal,
): Promise<LinkedInProspect[]> {
  const data = await toolsJson<
    LinkedInProspect[] | { prospects: LinkedInProspect[] }
  >(`/linkedin/campaigns/${encodeURIComponent(campaignId)}/prospects`, {
    signal,
  });
  return unwrapArray<LinkedInProspect>(data, "prospects");
}

export function importLinkedInProspects(
  campaignId: string,
  payload: LinkedInProspectImportPayload,
): Promise<LinkedInProspectImportResult> {
  return toolsJson<LinkedInProspectImportResult>(
    `/linkedin/campaigns/${encodeURIComponent(campaignId)}/prospects/import`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
  );
}

export function stageLinkedInCampaign(
  campaignId: string,
  stepOrder?: number | null,
): Promise<LinkedInStageResult> {
  return toolsJson<LinkedInStageResult>(
    `/linkedin/campaigns/${encodeURIComponent(campaignId)}/stage`,
    {
      method: "POST",
      body: JSON.stringify(
        stepOrder === undefined ? {} : { step_order: stepOrder },
      ),
    },
  );
}

export async function listLinkedInIntents(
  params?: { campaign_id?: string; status?: string },
  signal?: AbortSignal,
): Promise<LinkedInIntent[]> {
  const search = new URLSearchParams();
  if (params?.campaign_id) search.set("campaign_id", params.campaign_id);
  if (params?.status) search.set("status", params.status);
  const qs = search.toString();
  const data = await toolsJson<
    LinkedInIntent[] | { intents: LinkedInIntent[] }
  >(`/linkedin/intents${qs ? `?${qs}` : ""}`, { signal });
  return unwrapArray<LinkedInIntent>(data, "intents");
}

export function recordLinkedInIntentOutcome(
  intentId: string,
  outcome: LinkedInIntentOutcome,
  evidence = "",
): Promise<LinkedInIntent> {
  return toolsJson<LinkedInIntent>(
    `/linkedin/intents/${encodeURIComponent(intentId)}/outcome`,
    {
      method: "POST",
      body: JSON.stringify({ outcome, evidence }),
    },
  );
}

/* -------------------------------------------------------------------------- */
/* GoHighLevel API v2                                                         */
/* -------------------------------------------------------------------------- */

export function getGhlStatus(signal?: AbortSignal): Promise<GhlStatus> {
  return toolsJson<GhlStatus>("/ghl/status", { signal });
}

export function updateGhlConfig(payload: GhlConfigUpdate): Promise<GhlStatus> {
  return toolsJson<GhlStatus>("/ghl/config", {
    method: "PUT",
    body: JSON.stringify(payload),
  });
}

export function testGhlConnection(): Promise<GhlTestResult> {
  return toolsJson<GhlTestResult>("/ghl/test", {
    method: "POST",
  });
}

export function disconnectGhl(): Promise<{ disconnected: boolean }> {
  return toolsJson("/ghl/disconnect", {
    method: "DELETE",
  });
}

export async function listGhlContacts(
  params?: { query?: string; limit?: number },
  signal?: AbortSignal,
): Promise<{ contacts: GhlContact[]; total?: number }> {
  const search = new URLSearchParams();
  if (params?.query) search.set("query", params.query);
  if (params?.limit !== undefined) search.set("limit", String(params.limit));
  const qs = search.toString();
  const data = await toolsJson<
    GhlContact[] | { contacts?: GhlContact[]; total?: number }
  >(`/ghl/contacts${qs ? `?${qs}` : ""}`, { signal });
  if (Array.isArray(data)) {
    return { contacts: data, total: data.length };
  }
  const contacts = Array.isArray(data.contacts) ? data.contacts : [];
  return { contacts, total: data.total ?? contacts.length };
}

export function upsertGhlContact(
  payload: GhlContactUpsertPayload,
): Promise<{ contact?: GhlContact } & Partial<GhlContact>> {
  return toolsJson("/ghl/contacts/upsert", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function listGhlPipelines(
  signal?: AbortSignal,
): Promise<GhlPipeline[]> {
  const data = await toolsJson<
    GhlPipeline[] | { pipelines: GhlPipeline[] }
  >("/ghl/pipelines", { signal });
  return unwrapArray<GhlPipeline>(data, "pipelines");
}

export function createGhlOpportunity(
  payload: GhlOpportunityPayload,
): Promise<{ opportunity?: GhlOpportunity } & Partial<GhlOpportunity>> {
  return toolsJson("/ghl/opportunities", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function listGhlWorkflows(
  signal?: AbortSignal,
): Promise<GhlWorkflow[]> {
  const data = await toolsJson<
    GhlWorkflow[] | { workflows: GhlWorkflow[] }
  >("/ghl/workflows", { signal });
  return unwrapArray<GhlWorkflow>(data, "workflows");
}

export function triggerGhlWorkflow(
  payload: GhlWorkflowTriggerPayload,
): Promise<GhlWorkflowTriggerResult> {
  return toolsJson<GhlWorkflowTriggerResult>("/ghl/workflows/trigger", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function listGhlConversations(
  params?: { query?: string; limit?: number },
  signal?: AbortSignal,
): Promise<GhlConversation[]> {
  const search = new URLSearchParams();
  if (params?.query) search.set("query", params.query);
  if (params?.limit !== undefined) search.set("limit", String(params.limit));
  const qs = search.toString();
  const data = await toolsJson<
    GhlConversation[] | { conversations: GhlConversation[] }
  >(`/ghl/conversations${qs ? `?${qs}` : ""}`, { signal });
  return unwrapArray<GhlConversation>(data, "conversations");
}

export async function listGhlCustomFields(
  signal?: AbortSignal,
): Promise<GhlCustomField[]> {
  const data = await toolsJson<
    GhlCustomField[] | { customFields?: GhlCustomField[]; custom_fields?: GhlCustomField[] }
  >("/ghl/custom-fields", { signal });
  if (Array.isArray(data)) return data;
  if (Array.isArray(data.custom_fields)) return data.custom_fields;
  if (Array.isArray(data.customFields)) return data.customFields;
  return [];
}

export function pullGhlContactsToLinkedIn(
  payload: GhlPullToLinkedInPayload,
): Promise<GhlPullToLinkedInResult> {
  return toolsJson<GhlPullToLinkedInResult>("/ghl/sync/pull-to-linkedin", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function pushLinkedInProspectToGhl(
  payload: GhlPushLinkedInPayload,
): Promise<GhlPushLinkedInResult> {
  return toolsJson<GhlPushLinkedInResult>(
    "/ghl/sync/push-linkedin-prospect",
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
  );
}

/* -------------------------------------------------------------------------- */
/* RFP & Proposal Builder                                                     */
/* -------------------------------------------------------------------------- */

export async function listRfps(signal?: AbortSignal): Promise<RfpDocument[]> {
  const data = await toolsJson<RfpDocument[] | { rfps: RfpDocument[] }>(
    "/rfps",
    { signal },
  );
  return unwrapArray<RfpDocument>(data, "rfps");
}

export function getRfp(
  rfpId: string,
  signal?: AbortSignal,
): Promise<RfpDocument> {
  return toolsJson<RfpDocument>(`/rfps/${encodeURIComponent(rfpId)}`, {
    signal,
  });
}

export function createRfp(payload: RfpCreatePayload): Promise<RfpDocument> {
  return toolsJson<RfpDocument>("/rfps", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function updateRfp(
  rfpId: string,
  payload: RfpUpdatePayload,
): Promise<RfpDocument> {
  return toolsJson<RfpDocument>(`/rfps/${encodeURIComponent(rfpId)}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export function deleteRfp(
  rfpId: string,
): Promise<{ deleted: boolean; id?: string }> {
  return toolsJson(`/rfps/${encodeURIComponent(rfpId)}`, {
    method: "DELETE",
  });
}

export function analyzeRfp(
  rfpId: string,
  rawRfpText?: string,
): Promise<RfpDocument> {
  return toolsJson<RfpDocument>(`/rfps/${encodeURIComponent(rfpId)}/analyze`, {
    method: "POST",
    body: JSON.stringify(
      rawRfpText !== undefined ? { raw_rfp_text: rawRfpText } : {},
    ),
  });
}

export function draftRfpSection(
  rfpId: string,
  payload: RfpDraftSectionPayload,
): Promise<RfpDraftSectionResponse> {
  return toolsJson<RfpDraftSectionResponse>(
    `/rfps/${encodeURIComponent(rfpId)}/draft-section`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
  );
}

export function getRfpExportUrl(
  rfpId: string,
  format: "html" | "markdown" | "json" = "html",
): string {
  return buildToolsUrl(
    `/rfps/${encodeURIComponent(rfpId)}/export?format=${encodeURIComponent(format)}`,
  );
}

export async function exportRfp(
  rfpId: string,
  format: "html" | "markdown" | "json" = "html",
): Promise<{ content: string; contentType: string; filename: string }> {
  const response = await fetch(getRfpExportUrl(rfpId, format), {
    cache: "no-store",
  });
  if (!response.ok) {
    throw await parseError(response);
  }
  const content = await response.text();
  const contentType = response.headers.get("content-type") ?? "text/plain";
  const disposition = response.headers.get("content-disposition") ?? "";
  const match = /filename="?([^";]+)"?/i.exec(disposition);
  const ext = format === "markdown" ? "md" : format;
  const filename = match?.[1] ?? `rfp-${rfpId}.${ext}`;
  return { content, contentType, filename };
}

export function pushRfpToGhl(
  rfpId: string,
  payload: RfpPushGhlPayload = {},
): Promise<RfpPushGhlResponse> {
  return toolsJson<RfpPushGhlResponse>(
    `/rfps/${encodeURIComponent(rfpId)}/push-ghl`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
  );
}

/* -------------------------------------------------------------------------- */
/* Upwork MRR Engine + Momentum AI AMA Profile                                */
/* -------------------------------------------------------------------------- */

export function getUpworkProfile(signal?: AbortSignal): Promise<UpworkProfile> {
  return toolsJson<UpworkProfile>("/upwork/profile", { signal });
}

export function updateUpworkProfile(
  payload: UpworkProfileUpdatePayload,
): Promise<UpworkProfile> {
  return toolsJson<UpworkProfile>("/upwork/profile", {
    method: "PUT",
    body: JSON.stringify(payload),
  });
}

export function listUpworkGigs(
  params?: { stage?: string; qualified_only?: boolean },
  signal?: AbortSignal,
): Promise<UpworkGigListResponse> {
  const search = new URLSearchParams();
  if (params?.stage) search.set("stage", params.stage);
  if (params?.qualified_only !== undefined) {
    search.set("qualified_only", String(params.qualified_only));
  }
  const qs = search.toString();
  return toolsJson<UpworkGigListResponse>(
    `/upwork/gigs${qs ? `?${qs}` : ""}`,
    { signal },
  );
}

export function importUpworkGigs(
  payload: UpworkGigImportPayload,
): Promise<UpworkGigImportResult> {
  return toolsJson<UpworkGigImportResult>("/upwork/gigs/import", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function updateUpworkGig(
  gigId: string,
  payload: UpworkGigUpdatePayload,
): Promise<UpworkGig> {
  return toolsJson<UpworkGig>(`/upwork/gigs/${encodeURIComponent(gigId)}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export function deleteUpworkGig(
  gigId: string,
): Promise<{ deleted: boolean; id?: string }> {
  return toolsJson(`/upwork/gigs/${encodeURIComponent(gigId)}`, {
    method: "DELETE",
  });
}

export function generateUpworkProposal(
  gigId: string,
  payload: UpworkProposalPayload = {},
): Promise<UpworkProposalResponse> {
  return toolsJson<UpworkProposalResponse>(
    `/upwork/gigs/${encodeURIComponent(gigId)}/proposal`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
  );
}

export function promoteUpworkGigToRfp(
  gigId: string,
): Promise<UpworkPromoteRfpResponse> {
  return toolsJson<UpworkPromoteRfpResponse>(
    `/upwork/gigs/${encodeURIComponent(gigId)}/promote-rfp`,
    {
      method: "POST",
    },
  );
}

export function pushUpworkGigToGhl(
  gigId: string,
  payload: UpworkPushGhlPayload = {},
): Promise<UpworkPushGhlResponse> {
  return toolsJson<UpworkPushGhlResponse>(
    `/upwork/gigs/${encodeURIComponent(gigId)}/push-ghl`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
  );
}

/* -------------------------------------------------------------------------- */
/* Playbook Studio                                                            */
/* -------------------------------------------------------------------------- */

export function getPlaybooksState(
  signal?: AbortSignal,
): Promise<PlaybooksStudioState> {
  return toolsJson<PlaybooksStudioState>("/playbooks/state", {
    method: "GET",
    signal,
  });
}

export function createWhaleBrief(
  payload: WhaleBriefPayload,
): Promise<WhaleBriefRecord> {
  return toolsJson<WhaleBriefRecord>("/playbooks/whale-brief", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function deleteWhaleBrief(
  briefId: string,
): Promise<{ deleted: boolean; id: string }> {
  return toolsJson(`/playbooks/whale-brief/${encodeURIComponent(briefId)}`, {
    method: "DELETE",
  });
}

export function evaluateGrillMe(
  payload: GrillMePayload,
): Promise<GrillSessionRecord> {
  return toolsJson<GrillSessionRecord>("/playbooks/grill-me", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function createFastQuote(
  payload: FastQuotePayload,
): Promise<FastQuoteRecord> {
  return toolsJson<FastQuoteRecord>("/playbooks/fast-quote", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function runShowrunnerPreflight(payload?: {
  session_name?: string;
}): Promise<ShowrunnerPreflightReport> {
  return toolsJson<ShowrunnerPreflightReport>(
    "/playbooks/showrunner/preflight",
    {
      method: "POST",
      body: JSON.stringify(payload ?? {}),
    },
  );
}

export function setSandboxIsolation(locked: boolean): Promise<ShowrunnerState> {
  return toolsJson<ShowrunnerState>("/playbooks/showrunner/sandbox-lock", {
    method: "PUT",
    body: JSON.stringify({ locked }),
  });
}

export function createTeardownSow(
  payload: TeardownSowPayload,
): Promise<TeardownSowRecord> {
  return toolsJson<TeardownSowRecord>("/playbooks/teardown-sow", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function upsertOpsAccount(
  payload: OpsAccountPayload,
): Promise<OpsAccountRecord> {
  return toolsJson<OpsAccountRecord>("/playbooks/ops/accounts", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function deleteOpsAccount(
  accountId: string,
): Promise<{ deleted: boolean; id: string }> {
  return toolsJson(`/playbooks/ops/accounts/${encodeURIComponent(accountId)}`, {
    method: "DELETE",
  });
}

export function runShipGate(payload: ShipGatePayload): Promise<ShipGateReport> {
  return toolsJson<ShipGateReport>("/playbooks/ops/ship-gate", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function recordShipGateSignoff(
  runId: string,
  checkedRowIds: string[],
): Promise<ShipGateReport> {
  return toolsJson<ShipGateReport>(
    `/playbooks/ops/ship-gate/${encodeURIComponent(runId)}/signoff`,
    {
      method: "POST",
      body: JSON.stringify({ checked_row_ids: checkedRowIds }),
    },
  );
}

export function generatePartnerPulse(
  payload: PartnerPulsePayload = {},
): Promise<PartnerPulseRecord> {
  return toolsJson<PartnerPulseRecord>("/playbooks/ops/partner-pulse", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}
