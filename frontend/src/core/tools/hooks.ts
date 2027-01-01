"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import {
  analyzeRfp,
  createFastQuote,
  createGhlOpportunity,
  createLinkedInCampaign,
  createRfp,
  createTeardownSow,
  createWhaleBrief,
  deleteLinkedInCampaign,
  deleteOpsAccount,
  deleteRfp,
  deleteUpworkGig,
  deleteWhaleBrief,
  disconnectGhl,
  disconnectLinkedIn,
  draftRfpSection,
  evaluateGrillMe,
  generatePartnerPulse,
  generateUpworkProposal,
  getGhlStatus,
  getLinkedInStatus,
  getPlaybooksState,
  getRfp,
  getToolsOverview,
  getUpworkProfile,
  importLinkedInProspects,
  importUpworkGigs,
  listGhlContacts,
  listGhlConversations,
  listGhlCustomFields,
  listGhlPipelines,
  listGhlWorkflows,
  listLinkedInCampaigns,
  listLinkedInIntents,
  listLinkedInProspects,
  listRfps,
  listUpworkGigs,
  promoteUpworkGigToRfp,
  publishLinkedInPost,
  pullGhlContactsToLinkedIn,
  pushLinkedInProspectToGhl,
  pushRfpToGhl,
  pushUpworkGigToGhl,
  recordLinkedInIntentOutcome,
  recordShipGateSignoff,
  renderLinkedInPreview,
  runShipGate,
  runShowrunnerPreflight,
  setSandboxIsolation,
  stageLinkedInCampaign,
  startLinkedInOAuth,
  testGhlConnection,
  triggerGhlWorkflow,
  updateGhlConfig,
  updateLinkedInCampaign,
  updateLinkedInConfig,
  updateRfp,
  updateUpworkGig,
  updateUpworkProfile,
  upsertGhlContact,
  upsertOpsAccount,
  verifyLinkedInConnection,
} from "./api";
import type {
  FastQuotePayload,
  GhlConfigUpdate,
  GhlContactUpsertPayload,
  GhlOpportunityPayload,
  GhlPullToLinkedInPayload,
  GhlPushLinkedInPayload,
  GhlWorkflowTriggerPayload,
  GrillMePayload,
  LinkedInCampaignPayload,
  LinkedInConfigUpdate,
  LinkedInIntentOutcome,
  LinkedInPostPayload,
  LinkedInProspectImportPayload,
  LinkedInRenderPreviewPayload,
  OpsAccountPayload,
  PartnerPulsePayload,
  PlaybooksStudioState,
  RfpCreatePayload,
  RfpDraftSectionPayload,
  RfpPushGhlPayload,
  RfpUpdatePayload,
  ShipGatePayload,
  TeardownSowPayload,
  UpworkGigImportPayload,
  UpworkGigUpdatePayload,
  UpworkProfileUpdatePayload,
  UpworkProposalPayload,
  UpworkPushGhlPayload,
  WhaleBriefPayload,
} from "./types";

export const toolsQueryKeys = {
  all: ["tools"] as const,
  overview: () => ["tools", "overview"] as const,
  linkedinStatus: () => ["tools", "linkedin", "status"] as const,
  linkedinCampaigns: () => ["tools", "linkedin", "campaigns"] as const,
  linkedinProspects: (campaignId: string) =>
    ["tools", "linkedin", "prospects", campaignId] as const,
  linkedinIntents: (campaignId?: string, status?: string) =>
    ["tools", "linkedin", "intents", campaignId ?? "all", status ?? "all"] as const,
  ghlStatus: () => ["tools", "ghl", "status"] as const,
  ghlContacts: (query = "", limit = 25) =>
    ["tools", "ghl", "contacts", query, limit] as const,
  ghlPipelines: () => ["tools", "ghl", "pipelines"] as const,
  ghlWorkflows: () => ["tools", "ghl", "workflows"] as const,
  ghlConversations: (query = "", limit = 20) =>
    ["tools", "ghl", "conversations", query, limit] as const,
  ghlCustomFields: () => ["tools", "ghl", "custom-fields"] as const,
  rfps: () => ["tools", "rfps"] as const,
  rfp: (rfpId: string) => ["tools", "rfps", rfpId] as const,
  upworkProfile: () => ["tools", "upwork", "profile"] as const,
  upworkGigs: (stage?: string, qualifiedOnly?: boolean) =>
    [
      "tools",
      "upwork",
      "gigs",
      stage ?? "all",
      qualifiedOnly ? "qualified" : "all",
    ] as const,
  playbooksState: () => ["tools", "playbooks", "state"] as const,
};

/* -------------------------------------------------------------------------- */
/* Overview                                                                   */
/* -------------------------------------------------------------------------- */

export function useToolsOverview(enabled = true) {
  return useQuery({
    queryKey: toolsQueryKeys.overview(),
    queryFn: ({ signal }) => getToolsOverview(signal),
    enabled,
    retry: false,
  });
}

/* -------------------------------------------------------------------------- */
/* LinkedIn Hooks                                                             */
/* -------------------------------------------------------------------------- */

export function useLinkedInStatus(enabled = true) {
  return useQuery({
    queryKey: toolsQueryKeys.linkedinStatus(),
    queryFn: ({ signal }) => getLinkedInStatus(signal),
    enabled,
    retry: false,
  });
}

export function useLinkedInCampaigns(enabled = true) {
  return useQuery({
    queryKey: toolsQueryKeys.linkedinCampaigns(),
    queryFn: ({ signal }) => listLinkedInCampaigns(signal),
    enabled,
    retry: false,
  });
}

export function useLinkedInProspects(campaignId: string | null) {
  return useQuery({
    queryKey: toolsQueryKeys.linkedinProspects(campaignId ?? ""),
    queryFn: ({ signal }) => listLinkedInProspects(campaignId!, signal),
    enabled: Boolean(campaignId),
    retry: false,
  });
}

export function useLinkedInIntents(params?: {
  campaign_id?: string;
  status?: string;
  enabled?: boolean;
}) {
  return useQuery({
    queryKey: toolsQueryKeys.linkedinIntents(
      params?.campaign_id,
      params?.status,
    ),
    queryFn: ({ signal }) =>
      listLinkedInIntents(
        { campaign_id: params?.campaign_id, status: params?.status },
        signal,
      ),
    enabled: params?.enabled ?? true,
    retry: false,
  });
}

export function useUpdateLinkedInConfig() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (payload: LinkedInConfigUpdate) =>
      updateLinkedInConfig(payload),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.linkedinStatus() });
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.overview() });
    },
  });
}

export function useStartLinkedInOAuth() {
  return useMutation({
    mutationFn: () => startLinkedInOAuth(),
  });
}

export function useVerifyLinkedInConnection() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => verifyLinkedInConnection(),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.linkedinStatus() });
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.overview() });
    },
  });
}

export function useDisconnectLinkedIn() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => disconnectLinkedIn(),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.linkedinStatus() });
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.overview() });
    },
  });
}

export function usePublishLinkedInPost() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (payload: LinkedInPostPayload) => publishLinkedInPost(payload),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.overview() });
    },
  });
}

export function useRenderLinkedInPreview() {
  return useMutation({
    mutationFn: (payload: LinkedInRenderPreviewPayload) =>
      renderLinkedInPreview(payload),
  });
}

export function useCreateLinkedInCampaign() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (payload: LinkedInCampaignPayload) =>
      createLinkedInCampaign(payload),
    onSuccess: () => {
      void qc.invalidateQueries({
        queryKey: toolsQueryKeys.linkedinCampaigns(),
      });
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.overview() });
    },
  });
}

export function useUpdateLinkedInCampaign() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({
      campaignId,
      payload,
    }: {
      campaignId: string;
      payload: Partial<LinkedInCampaignPayload>;
    }) => updateLinkedInCampaign(campaignId, payload),
    onSuccess: () => {
      void qc.invalidateQueries({
        queryKey: toolsQueryKeys.linkedinCampaigns(),
      });
      void qc.invalidateQueries({ queryKey: ["tools", "linkedin", "intents"] });
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.overview() });
    },
  });
}

export function useDeleteLinkedInCampaign() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (campaignId: string) => deleteLinkedInCampaign(campaignId),
    onSuccess: () => {
      void qc.invalidateQueries({
        queryKey: toolsQueryKeys.linkedinCampaigns(),
      });
      void qc.invalidateQueries({ queryKey: ["tools", "linkedin", "intents"] });
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.overview() });
    },
  });
}

export function useImportLinkedInProspects() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({
      campaignId,
      payload,
    }: {
      campaignId: string;
      payload: LinkedInProspectImportPayload;
    }) => importLinkedInProspects(campaignId, payload),
    onSuccess: (_data, variables) => {
      void qc.invalidateQueries({
        queryKey: toolsQueryKeys.linkedinProspects(variables.campaignId),
      });
      void qc.invalidateQueries({
        queryKey: toolsQueryKeys.linkedinCampaigns(),
      });
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.overview() });
    },
  });
}

export function useStageLinkedInCampaign() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({
      campaignId,
      stepOrder,
    }: {
      campaignId: string;
      stepOrder?: number | null;
    }) => stageLinkedInCampaign(campaignId, stepOrder),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["tools", "linkedin", "intents"] });
      void qc.invalidateQueries({
        queryKey: toolsQueryKeys.linkedinCampaigns(),
      });
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.overview() });
    },
  });
}

export function useRecordLinkedInIntentOutcome() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({
      intentId,
      outcome,
      evidence,
    }: {
      intentId: string;
      outcome: LinkedInIntentOutcome;
      evidence?: string;
    }) => recordLinkedInIntentOutcome(intentId, outcome, evidence),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["tools", "linkedin", "intents"] });
      void qc.invalidateQueries({
        queryKey: ["tools", "linkedin", "prospects"],
      });
      void qc.invalidateQueries({
        queryKey: toolsQueryKeys.linkedinCampaigns(),
      });
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.overview() });
    },
  });
}

/* -------------------------------------------------------------------------- */
/* GHL Hooks                                                                  */
/* -------------------------------------------------------------------------- */

export function useGhlStatus(enabled = true) {
  return useQuery({
    queryKey: toolsQueryKeys.ghlStatus(),
    queryFn: ({ signal }) => getGhlStatus(signal),
    enabled,
    retry: false,
  });
}

export function useUpdateGhlConfig() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (payload: GhlConfigUpdate) => updateGhlConfig(payload),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.ghlStatus() });
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.overview() });
    },
  });
}

export function useTestGhlConnection() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => testGhlConnection(),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.ghlStatus() });
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.overview() });
    },
  });
}

export function useDisconnectGhl() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => disconnectGhl(),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["tools", "ghl"] });
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.overview() });
    },
  });
}

export function useGhlContacts(params?: {
  query?: string;
  limit?: number;
  enabled?: boolean;
}) {
  return useQuery({
    queryKey: toolsQueryKeys.ghlContacts(params?.query, params?.limit),
    queryFn: ({ signal }) =>
      listGhlContacts(
        { query: params?.query, limit: params?.limit },
        signal,
      ),
    enabled: params?.enabled ?? false,
    retry: false,
  });
}

export function useUpsertGhlContact() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (payload: GhlContactUpsertPayload) => upsertGhlContact(payload),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["tools", "ghl", "contacts"] });
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.overview() });
    },
  });
}

export function useGhlPipelines(enabled = false) {
  return useQuery({
    queryKey: toolsQueryKeys.ghlPipelines(),
    queryFn: ({ signal }) => listGhlPipelines(signal),
    enabled,
    retry: false,
  });
}

export function useCreateGhlOpportunity() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (payload: GhlOpportunityPayload) =>
      createGhlOpportunity(payload),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.overview() });
    },
  });
}

export function useGhlWorkflows(enabled = false) {
  return useQuery({
    queryKey: toolsQueryKeys.ghlWorkflows(),
    queryFn: ({ signal }) => listGhlWorkflows(signal),
    enabled,
    retry: false,
  });
}

export function useTriggerGhlWorkflow() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (payload: GhlWorkflowTriggerPayload) =>
      triggerGhlWorkflow(payload),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.overview() });
    },
  });
}

export function useGhlConversations(params?: {
  query?: string;
  limit?: number;
  enabled?: boolean;
}) {
  return useQuery({
    queryKey: toolsQueryKeys.ghlConversations(params?.query, params?.limit),
    queryFn: ({ signal }) =>
      listGhlConversations(
        { query: params?.query, limit: params?.limit },
        signal,
      ),
    enabled: params?.enabled ?? false,
    retry: false,
  });
}

export function useGhlCustomFields(enabled = false) {
  return useQuery({
    queryKey: toolsQueryKeys.ghlCustomFields(),
    queryFn: ({ signal }) => listGhlCustomFields(signal),
    enabled,
    retry: false,
  });
}

export function usePullGhlContactsToLinkedIn() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (payload: GhlPullToLinkedInPayload) =>
      pullGhlContactsToLinkedIn(payload),
    onSuccess: (_data, variables) => {
      void qc.invalidateQueries({
        queryKey: toolsQueryKeys.linkedinProspects(variables.campaign_id),
      });
      void qc.invalidateQueries({
        queryKey: toolsQueryKeys.linkedinCampaigns(),
      });
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.overview() });
    },
  });
}

export function usePushLinkedInProspectToGhl() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (payload: GhlPushLinkedInPayload) =>
      pushLinkedInProspectToGhl(payload),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["tools", "ghl"] });
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.overview() });
    },
  });
}

/* -------------------------------------------------------------------------- */
/* RFP Hooks                                                                  */
/* -------------------------------------------------------------------------- */

export function useRfps(enabled = true) {
  return useQuery({
    queryKey: toolsQueryKeys.rfps(),
    queryFn: ({ signal }) => listRfps(signal),
    enabled,
    retry: false,
  });
}

export function useRfp(rfpId: string | null) {
  return useQuery({
    queryKey: toolsQueryKeys.rfp(rfpId ?? ""),
    queryFn: ({ signal }) => getRfp(rfpId!, signal),
    enabled: Boolean(rfpId),
    retry: false,
  });
}

export function useCreateRfp() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (payload: RfpCreatePayload) => createRfp(payload),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.rfps() });
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.overview() });
    },
  });
}

export function useUpdateRfp() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({
      rfpId,
      payload,
    }: {
      rfpId: string;
      payload: RfpUpdatePayload;
    }) => updateRfp(rfpId, payload),
    onSuccess: (updated) => {
      qc.setQueryData(toolsQueryKeys.rfp(updated.id), updated);
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.rfps() });
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.overview() });
    },
  });
}

export function useDeleteRfp() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (rfpId: string) => deleteRfp(rfpId),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.rfps() });
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.overview() });
    },
  });
}

export function useAnalyzeRfp() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({
      rfpId,
      rawRfpText,
    }: {
      rfpId: string;
      rawRfpText?: string;
    }) => analyzeRfp(rfpId, rawRfpText),
    onSuccess: (updated) => {
      qc.setQueryData(toolsQueryKeys.rfp(updated.id), updated);
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.rfps() });
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.overview() });
    },
  });
}

export function useDraftRfpSection() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({
      rfpId,
      payload,
    }: {
      rfpId: string;
      payload: RfpDraftSectionPayload;
    }) => draftRfpSection(rfpId, payload),
    onSuccess: (res, variables) => {
      if (res.rfp) {
        qc.setQueryData(toolsQueryKeys.rfp(res.rfp.id), res.rfp);
      } else {
        void qc.invalidateQueries({
          queryKey: toolsQueryKeys.rfp(variables.rfpId),
        });
      }
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.rfps() });
    },
  });
}

export function usePushRfpToGhl() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({
      rfpId,
      payload,
    }: {
      rfpId: string;
      payload?: RfpPushGhlPayload;
    }) => pushRfpToGhl(rfpId, payload),
    onSuccess: (_res, variables) => {
      void qc.invalidateQueries({
        queryKey: toolsQueryKeys.rfp(variables.rfpId),
      });
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.rfps() });
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.overview() });
    },
  });
}

/* -------------------------------------------------------------------------- */
/* Upwork Hooks                                                               */
/* -------------------------------------------------------------------------- */

export function useUpworkProfile(enabled = true) {
  return useQuery({
    queryKey: toolsQueryKeys.upworkProfile(),
    queryFn: ({ signal }) => getUpworkProfile(signal),
    enabled,
    retry: false,
  });
}

export function useUpdateUpworkProfile() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (payload: UpworkProfileUpdatePayload) =>
      updateUpworkProfile(payload),
    onSuccess: (profile) => {
      qc.setQueryData(toolsQueryKeys.upworkProfile(), profile);
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.overview() });
    },
  });
}

export function useUpworkGigs(params?: {
  stage?: string;
  qualified_only?: boolean;
  enabled?: boolean;
}) {
  return useQuery({
    queryKey: toolsQueryKeys.upworkGigs(params?.stage, params?.qualified_only),
    queryFn: ({ signal }) =>
      listUpworkGigs(
        { stage: params?.stage, qualified_only: params?.qualified_only },
        signal,
      ),
    enabled: params?.enabled ?? true,
    retry: false,
  });
}

export function useImportUpworkGigs() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (payload: UpworkGigImportPayload) => importUpworkGigs(payload),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["tools", "upwork", "gigs"] });
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.overview() });
    },
  });
}

export function useUpdateUpworkGig() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({
      gigId,
      payload,
    }: {
      gigId: string;
      payload: UpworkGigUpdatePayload;
    }) => updateUpworkGig(gigId, payload),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["tools", "upwork", "gigs"] });
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.overview() });
    },
  });
}

export function useDeleteUpworkGig() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (gigId: string) => deleteUpworkGig(gigId),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["tools", "upwork", "gigs"] });
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.overview() });
    },
  });
}

export function useGenerateUpworkProposal() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({
      gigId,
      payload,
    }: {
      gigId: string;
      payload?: UpworkProposalPayload;
    }) => generateUpworkProposal(gigId, payload),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["tools", "upwork", "gigs"] });
    },
  });
}

export function usePromoteUpworkGigToRfp() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (gigId: string) => promoteUpworkGigToRfp(gigId),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["tools", "upwork", "gigs"] });
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.rfps() });
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.overview() });
    },
  });
}

export function usePushUpworkGigToGhl() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({
      gigId,
      payload,
    }: {
      gigId: string;
      payload?: UpworkPushGhlPayload;
    }) => pushUpworkGigToGhl(gigId, payload),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["tools", "upwork", "gigs"] });
      void qc.invalidateQueries({ queryKey: ["tools", "ghl"] });
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.overview() });
    },
  });
}

/* -------------------------------------------------------------------------- */
/* Playbook Studio                                                            */
/* -------------------------------------------------------------------------- */

export function usePlaybooksState(enabled = true) {
  return useQuery({
    queryKey: toolsQueryKeys.playbooksState(),
    queryFn: ({ signal }) => getPlaybooksState(signal),
    enabled,
    retry: false,
  });
}

export function useCreateWhaleBrief() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (payload: WhaleBriefPayload) => createWhaleBrief(payload),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.playbooksState() });
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.overview() });
    },
  });
}

export function useDeleteWhaleBrief() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (briefId: string) => deleteWhaleBrief(briefId),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.playbooksState() });
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.overview() });
    },
  });
}

export function useEvaluateGrillMe() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (payload: GrillMePayload) => evaluateGrillMe(payload),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.playbooksState() });
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.overview() });
    },
  });
}

export function useCreateFastQuote() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (payload: FastQuotePayload) => createFastQuote(payload),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.playbooksState() });
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.overview() });
    },
  });
}

export function useRunShowrunnerPreflight() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (payload?: { session_name?: string }) =>
      runShowrunnerPreflight(payload),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.playbooksState() });
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.overview() });
    },
  });
}

export function useSetSandboxIsolation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (locked: boolean) => setSandboxIsolation(locked),
    onSuccess: (updated) => {
      qc.setQueryData<PlaybooksStudioState>(
        toolsQueryKeys.playbooksState(),
        (prev) =>
          prev
            ? {
                ...prev,
                showrunner: updated,
                metrics: {
                  ...prev.metrics,
                  sandbox_isolation_locked: updated.sandbox_isolation_locked,
                },
              }
            : prev,
      );
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.playbooksState() });
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.overview() });
    },
  });
}

export function useCreateTeardownSow() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (payload: TeardownSowPayload) => createTeardownSow(payload),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.playbooksState() });
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.overview() });
    },
  });
}

export function useUpsertOpsAccount() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (payload: OpsAccountPayload) => upsertOpsAccount(payload),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.playbooksState() });
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.overview() });
    },
  });
}

export function useDeleteOpsAccount() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (accountId: string) => deleteOpsAccount(accountId),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.playbooksState() });
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.overview() });
    },
  });
}

export function useRunShipGate() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (payload: ShipGatePayload) => runShipGate(payload),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.playbooksState() });
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.overview() });
    },
  });
}

export function useRecordShipGateSignoff() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({
      runId,
      checkedRowIds,
    }: {
      runId: string;
      checkedRowIds: string[];
    }) => recordShipGateSignoff(runId, checkedRowIds),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.playbooksState() });
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.overview() });
    },
  });
}

export function useGeneratePartnerPulse() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (payload?: PartnerPulsePayload) =>
      generatePartnerPulse(payload),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.playbooksState() });
      void qc.invalidateQueries({ queryKey: toolsQueryKeys.overview() });
    },
  });
}
