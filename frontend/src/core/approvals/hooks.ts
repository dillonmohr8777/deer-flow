import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { isStaticWebsiteOnly } from "../static-mode";

import {
  APPROVALS_QUERY_KEY,
  approveApproval,
  checkBufferPost,
  editApproval,
  getApproval,
  listApprovals,
  rejectApproval,
} from "./api";
import type { Approval, ApprovalEdit, ApprovalStatus } from "./types";

export function useApprovals(status?: ApprovalStatus) {
  return useQuery<Approval[]>({
    queryKey: [...APPROVALS_QUERY_KEY, status ?? null],
    queryFn: () => listApprovals(status),
    enabled: !isStaticWebsiteOnly(),
  });
}

function useApprovalMutation<V extends { id: string }>(
  run: (variables: V) => Promise<Approval>,
) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: run,
    onSuccess: () =>
      queryClient.invalidateQueries({ queryKey: APPROVALS_QUERY_KEY }),
    // A refusal usually means the action is not what the screen shows. Update it in place, so it
    // stays open with the reason even when it no longer belongs in the current tab.
    onError: async (_error, { id }) => {
      const now = await getApproval(id).catch(() => null);
      if (!now) return;
      queryClient.setQueriesData<Approval[]>(
        { queryKey: APPROVALS_QUERY_KEY },
        (rows) => rows?.map((row) => (row.id === id ? now : row)),
      );
    },
  });
}

export function useEditApproval() {
  return useApprovalMutation(
    ({ id, edit }: { id: string; edit: ApprovalEdit }) =>
      editApproval(id, edit),
  );
}

export function useApproveApproval() {
  return useApprovalMutation(
    ({ id, version }: { id: string; version: string | undefined }) =>
      approveApproval(id, version),
  );
}

export function useCheckBufferPost() {
  return useApprovalMutation(({ id }: { id: string }) => checkBufferPost(id));
}

export function useRejectApproval() {
  return useApprovalMutation(({ id }: { id: string }) => rejectApproval(id));
}
