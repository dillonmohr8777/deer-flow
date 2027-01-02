"use client";

import Link from "next/link";
import { useEffect, useMemo, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import {
  EmptyState,
  ErrorState,
  FilterGroup,
  pageStyles,
  StatusTag,
  WorkingState,
} from "@/components/workspace/page-body";
import {
  WorkspaceBody,
  WorkspaceContainer,
  WorkspaceHeader,
} from "@/components/workspace/workspace-container";
import {
  useApproveApproval,
  useApprovals,
  useCheckBufferPost,
  useEditApproval,
  useRejectApproval,
  type Approval,
  type ApprovalStatus,
} from "@/core/approvals";
import { cn } from "@/lib/utils";

import boardStyles from "../board/board.module.css";

import {
  STATUS_FILTERS,
  TYPE_LABEL,
  approvalStatusLabel,
  canCheckBuffer,
  fieldsFor,
  hasUnmappedPublishablePayloadKeys,
  approvalTone,
  socialPostLink,
  targetLabel,
  type PayloadField,
} from "./approvals-data";

import styles from "./approvals.module.css";

/** Agents propose outbound actions; nothing runs until you approve it here. */
export function Approvals() {
  useEffect(() => {
    document.title = "Approvals | MomoBot";
  }, []);
  return (
    <WorkspaceContainer>
      <WorkspaceHeader />
      <WorkspaceBody className={pageStyles.page}>
        <ApprovalsBody />
      </WorkspaceBody>
    </WorkspaceContainer>
  );
}

function isCompactLayout() {
  return window.matchMedia?.("(max-width: 63.999rem)").matches ?? false;
}

function captureListScroll(list: HTMLElement | null) {
  let element = list;
  while (element) {
    const overflowY = window.getComputedStyle(element).overflowY;
    if (overflowY === "auto" || overflowY === "scroll") {
      return { element, top: element.scrollTop };
    }
    element = element.parentElement;
  }
  return {
    element: document.scrollingElement,
    top: document.scrollingElement?.scrollTop ?? 0,
  };
}

export function ApprovalsBody() {
  const [statusFilter, setStatusFilter] = useState<ApprovalStatus | "all">(
    "pending",
  );
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [mobileView, setMobileView] = useState<"list" | "detail">("list");
  const listRef = useRef<HTMLDivElement>(null);
  const detailRef = useRef<HTMLDivElement>(null);
  const listScrollRef = useRef<ReturnType<typeof captureListScroll>>({
    element: null,
    top: 0,
  });
  const restoreListFocusRef = useRef(false);
  const approvals = useApprovals(
    statusFilter === "all" ? undefined : statusFilter,
  );
  const rows = useMemo(() => approvals.data ?? [], [approvals.data]);
  const selected = rows.find((row) => row.id === selectedId) ?? null;
  const selectedApprovalId = selected?.id;
  const visibleMobileView = selected ? mobileView : "list";

  useEffect(() => {
    if (selectedId && !selected) setSelectedId(null);
  }, [selectedId, selected]);

  useEffect(() => {
    if (mobileView !== "detail" || !selectedApprovalId || !isCompactLayout())
      return;
    detailRef.current?.focus();
  }, [mobileView, selectedApprovalId]);

  useEffect(() => {
    if (mobileView !== "list" || !restoreListFocusRef.current) return;
    restoreListFocusRef.current = false;
    listRef.current
      ?.querySelector<HTMLButtonElement>('[aria-current="true"]')
      ?.focus({ preventScroll: true });
    if (listScrollRef.current.element) {
      listScrollRef.current.element.scrollTop = listScrollRef.current.top;
    }
  }, [mobileView]);

  const selectApproval = (id: string) => {
    if (isCompactLayout()) {
      listScrollRef.current = captureListScroll(listRef.current);
      setMobileView("detail");
    }
    setSelectedId(id);
  };

  const backToList = () => {
    restoreListFocusRef.current = true;
    setMobileView("list");
  };

  return (
    <div className={boardStyles.frame} data-testid="approvals">
      <header>
        <p className={pageStyles.eyebrow}>Approvals</p>
        <h1 className="mt-1">Approvals inbox</h1>
        <p className={cn(pageStyles.lede, "mt-1")}>
          Messages, emails and ad changes your agents want to send. Edit them,
          then approve. Nothing goes out until you do.
        </p>
      </header>
      <FilterGroup
        label="Status"
        showLabel
        value={statusFilter}
        onChange={setStatusFilter}
        options={STATUS_FILTERS}
      />
      <div className={boardStyles.layout} data-mobile-view={visibleMobileView}>
        <div
          ref={listRef}
          className={boardStyles.list}
          aria-label="Proposed actions"
        >
          {approvals.isError ? (
            <ErrorState
              message="Couldn't load approvals."
              detail={approvals.error.message}
              action={
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => void approvals.refetch()}
                >
                  Try again
                </Button>
              }
            />
          ) : approvals.isLoading ? (
            <WorkingState label="Loading approvals" />
          ) : rows.length === 0 ? (
            <EmptyState momo="lead" title="Nothing here">
              {statusFilter === "pending"
                ? "Nothing is waiting on you. Proposed actions show up here."
                : "No actions with this status."}
            </EmptyState>
          ) : (
            <ul className={boardStyles.threadList}>
              {rows.map((row) => (
                <li key={row.id}>
                  <button
                    type="button"
                    className={boardStyles.threadRow}
                    aria-current={row.id === selectedId}
                    onClick={() => selectApproval(row.id)}
                  >
                    <span className={boardStyles.threadSubject}>
                      {row.title || TYPE_LABEL[row.action_type]}
                    </span>
                    <span className={boardStyles.threadMeta}>
                      <span>{TYPE_LABEL[row.action_type]}</span>
                      <span>{row.agent_name ?? "Agent"}</span>
                    </span>
                    <StatusTag tone={approvalTone(row)}>
                      {approvalStatusLabel(row)}
                    </StatusTag>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
        <div
          ref={detailRef}
          className={boardStyles.detail}
          role="region"
          aria-label="Approval detail"
          tabIndex={-1}
        >
          {selected ? (
            <>
              <Button
                variant="ghost"
                size="sm"
                className={boardStyles.mobileBack}
                onClick={backToList}
              >
                Back to proposed actions
              </Button>
              <ApprovalDetail key={selected.id} approval={selected} />
            </>
          ) : (
            <EmptyState momo="qa" title="Pick an action">
              Select an item to read, edit and approve or reject it.
            </EmptyState>
          )}
        </div>
      </div>
    </div>
  );
}

function asText(value: unknown): string {
  return typeof value === "string" ? value : "";
}

function formValues(
  fields: PayloadField[] | null,
  payload: Record<string, unknown>,
): Record<string, string> {
  return Object.fromEntries(
    (fields ?? []).map((f) => {
      const key = [f.key, ...(f.aliases ?? [])].find((k) => k in payload);
      return [f.key, key ? asText(payload[key]) : ""];
    }),
  );
}

function ApprovalDetail({ approval }: { approval: Approval }) {
  const fields = fieldsFor(approval.action_type);
  const social = approval.action_type === "social_post";
  const socialLink = socialPostLink(approval);
  const isPublishingAction =
    approval.action_type === "buffer_post" ||
    approval.action_type === "gbp_post" ||
    approval.action_type === "gbp_review_reply";
  const requiresFullJson = hasUnmappedPublishablePayloadKeys(
    approval.action_type,
    approval.payload,
    fields,
  );
  const editMutation = useEditApproval();
  const approveMutation = useApproveApproval();
  const rejectMutation = useRejectApproval();
  const checkMutation = useCheckBufferPost();

  // The version the form below was filled from. Approve sends this one, so it may only change with the form.
  const [shown, setShown] = useState(approval);
  const [changed, setChanged] = useState(false);
  const [rawJsonMode, setRawJsonMode] = useState(requiresFullJson);
  const [formBasePayload, setFormBasePayload] = useState<
    Record<string, unknown>
  >(() => approval.payload);
  const [target, setTarget] = useState(approval.target);
  const [values, setValues] = useState(() =>
    formValues(fields, approval.payload),
  );
  const [json, setJson] = useState(() =>
    JSON.stringify(approval.payload, null, 2),
  );

  const pending = approval.status === "pending";
  const useStructuredForm = Boolean(fields) && !rawJsonMode;
  let parsed: Record<string, unknown> | null = null;
  let parseError: string | null = null;
  if (useStructuredForm && fields) {
    // Keep keys the form doesn't show (e.g. thread_ts, loop) so an edit never drops them,
    // preserve edits made in JSON mode via formBasePayload,
    // resolve accepted alias keys cleanly when saving so validators never see conflicting aliases,
    // and avoid injecting empty optional keys that weren't present on the base payload.
    const nextPayload: Record<string, unknown> = { ...formBasePayload };
    for (const field of fields) {
      const val = values[field.key] ?? "";
      const allKeys = [field.key, ...(field.aliases ?? [])];
      const presentKey = allKeys.find((k) => k in formBasePayload);
      if (presentKey) {
        if (
          val === "" &&
          (approval.action_type === "buffer_post" ||
            approval.action_type === "gbp_post")
        ) {
          for (const k of allKeys) {
            delete nextPayload[k];
          }
        } else if (val !== asText(formBasePayload[presentKey])) {
          for (const alias of field.aliases ?? []) {
            delete nextPayload[alias];
          }
          nextPayload[field.key] = val;
        }
      } else if (val.trim() !== "") {
        for (const alias of field.aliases ?? []) {
          delete nextPayload[alias];
        }
        nextPayload[field.key] = val;
      }
    }
    parsed = nextPayload;
  } else {
    try {
      const value: unknown = JSON.parse(json);
      if (value && typeof value === "object" && !Array.isArray(value)) {
        parsed = value as Record<string, unknown>;
      } else {
        parseError = "Payload must be a JSON object.";
      }
    } catch {
      parseError = "Payload is not valid JSON.";
    }
  }
  const differsFrom = (row: Approval) =>
    target !== row.target ||
    JSON.stringify(parsed) !== JSON.stringify(row.payload);
  const dirty = differsFrom(approval);
  if (approval.version !== shown.version) {
    if (!dirty && approval.title === shown.title) {
      setShown(approval); // our own save: the form already shows exactly this
    } else if (!differsFrom(shown)) {
      // Someone else changed it. Show theirs, and keep Approve off until the reviewer says they read it.
      setShown(approval);
      setChanged(true);
      setTarget(approval.target);
      setFormBasePayload(approval.payload);
      setValues(formValues(fields, approval.payload));
      setJson(JSON.stringify(approval.payload, null, 2));
      setRawJsonMode(requiresFullJson);
    }
  }
  const unread = pending && changed;
  const noticeRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    // Approve sits under the text, so on a long post the notice could be off screen.
    if (unread) noticeRef.current?.scrollIntoView?.({ block: "nearest" });
  }, [unread]);
  const busy =
    editMutation.isPending ||
    approveMutation.isPending ||
    rejectMutation.isPending;
  const error =
    editMutation.error ??
    approveMutation.error ??
    rejectMutation.error ??
    checkMutation.error;
  // Older servers omit capabilities; keep their previous all-allowed behavior.
  const can = approval.capabilities ?? {
    approve: true,
    reject: true,
    edit: true,
    reason: null,
  };

  return (
    <div className={boardStyles.threadDetail} data-testid="approval-detail">
      <header className={boardStyles.threadHead}>
        <div className="min-w-0">
          <h2>{approval.title || TYPE_LABEL[approval.action_type]}</h2>
          <p className={boardStyles.muted}>
            {TYPE_LABEL[approval.action_type]} &middot;{" "}
            {approval.proposer?.display_name ?? approval.agent_name ?? "Agent"}
            {approval.workspace ? (
              <> &middot; {approval.workspace.name}</>
            ) : null}{" "}
            &middot; {new Date(approval.created_at).toLocaleString()}
          </p>
          {approval.thread_id ? (
            <Link
              className="text-sm underline"
              href={`/workspace/chats/${approval.thread_id}`}
            >
              See the conversation that proposed this
              {approval.run_id ? ` (run ${approval.run_id.slice(0, 8)})` : ""}
            </Link>
          ) : null}
        </div>
        <StatusTag tone={approvalTone(approval)}>
          {approvalStatusLabel(approval)}
        </StatusTag>
      </header>

      {unread ? (
        <div role="alert" className={styles.changed} ref={noticeRef}>
          <p>
            <strong>This was changed after you opened it.</strong> Nothing has
            been sent. The new version is below. Read it before you approve.
          </p>
          <Button
            variant="outline"
            size="sm"
            onClick={() => {
              setChanged(false);
              approveMutation.reset();
            }}
          >
            I have read the new version
          </Button>
        </div>
      ) : null}

      {social ? (
        <div className={styles.field} data-testid="social-post-destination">
          <p className={pageStyles.eyebrow}>
            {targetLabel(approval.action_type)}
          </p>
          <p>
            Your MomoBot page only. Nothing is posted to Google, Facebook,
            Instagram or LinkedIn.
          </p>
          {socialLink ? (
            <a
              className="text-sm underline"
              href={socialLink}
              target="_blank"
              rel="noopener noreferrer"
            >
              {approval.status === "executed"
                ? "See it live on your MomoBot page"
                : "Open your MomoBot page"}
            </a>
          ) : null}
        </div>
      ) : (
        <div className={styles.field}>
          <label htmlFor="approval-target" className={pageStyles.eyebrow}>
            {targetLabel(approval.action_type)}
          </label>
          <Input
            id="approval-target"
            value={target}
            disabled={!pending || !can.edit}
            onChange={(event) => setTarget(event.target.value)}
          />
        </div>
      )}

      {isPublishingAction && fields ? (
        <div className={styles.field}>
          {requiresFullJson && rawJsonMode ? (
            <p className={boardStyles.muted}>
              Showing the full outbound JSON payload so every field (such as
              media assets, metadata, or dry-run flags) can be reviewed and
              edited before approving.
            </p>
          ) : null}
          <div>
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => {
                if (useStructuredForm) {
                  setJson(JSON.stringify(parsed ?? approval.payload, null, 2));
                  setRawJsonMode(true);
                } else if (
                  parsed &&
                  !hasUnmappedPublishablePayloadKeys(
                    approval.action_type,
                    parsed,
                    fields,
                  )
                ) {
                  setFormBasePayload(parsed);
                  setValues(formValues(fields, parsed));
                  setRawJsonMode(false);
                }
              }}
              disabled={
                !useStructuredForm &&
                (!parsed ||
                  hasUnmappedPublishablePayloadKeys(
                    approval.action_type,
                    parsed,
                    fields,
                  ))
              }
            >
              {useStructuredForm ? "Edit full JSON" : "Switch to form fields"}
            </Button>
          </div>
        </div>
      ) : null}

      {useStructuredForm && fields ? (
        fields.map((field) => (
          <div className={styles.field} key={field.key}>
            <label
              htmlFor={`approval-${field.key}`}
              className={pageStyles.eyebrow}
            >
              {field.label}
            </label>
            {field.multiline ? (
              <Textarea
                id={`approval-${field.key}`}
                rows={6}
                value={values[field.key] ?? ""}
                disabled={!pending || !can.edit}
                onChange={(event) =>
                  setValues((prev) => ({
                    ...prev,
                    [field.key]: event.target.value,
                  }))
                }
              />
            ) : (
              <Input
                id={`approval-${field.key}`}
                value={values[field.key] ?? ""}
                disabled={!pending || !can.edit}
                onChange={(event) =>
                  setValues((prev) => ({
                    ...prev,
                    [field.key]: event.target.value,
                  }))
                }
              />
            )}
          </div>
        ))
      ) : (
        <div className={styles.field}>
          <label htmlFor="approval-json" className={pageStyles.eyebrow}>
            Details (JSON)
          </label>
          <Textarea
            id="approval-json"
            className={styles.mono}
            rows={8}
            value={json}
            disabled={!pending || !can.edit}
            onChange={(event) => setJson(event.target.value)}
          />
          {parseError ? (
            <p className={boardStyles.errorText}>{parseError}</p>
          ) : null}
        </div>
      )}

      {approval.fact_check?.claims.length ? (
        <section aria-label="Fact check" className={styles.field}>
          <p className={pageStyles.eyebrow}>
            Fact check
            {approval.fact_check.gate === "pass" ? " (all claims sourced)" : ""}
          </p>
          <ul>
            {approval.fact_check.claims.map((claim) => (
              <li key={claim.id}>
                <StatusTag
                  tone={claim.verdict === "supported" ? "ok" : "attention"}
                >
                  {claim.verdict === "supported"
                    ? "Sourced"
                    : claim.verdict === "unverifiable"
                      ? "Couldn't verify"
                      : "Unsourced"}
                </StatusTag>{" "}
                {claim.text}
                <span className={boardStyles.muted}>
                  {claim.evidence
                    ? ` Source: ${claim.evidence}`
                    : claim.reason
                      ? ` ${claim.reason}`
                      : ""}
                </span>
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      {approval.execution_result?.note ? (
        <p className={styles.note}>{asText(approval.execution_result.note)}</p>
      ) : null}
      {approval.error ? (
        <p className={boardStyles.errorText}>{approval.error}</p>
      ) : null}
      {error && !unread ? (
        <p className={boardStyles.errorText}>{error.message}</p>
      ) : null}

      {pending ? (
        <div className={styles.actions} aria-label="Review actions">
          <Button
            variant="outline"
            disabled={!can.edit || !dirty || !parsed || busy}
            onClick={() =>
              parsed &&
              editMutation.mutate({
                id: approval.id,
                edit: { target, payload: parsed },
              })
            }
          >
            {editMutation.isPending ? "Saving..." : "Save edits"}
          </Button>
          <Button
            disabled={!can.approve || dirty || unread || busy}
            title={dirty ? "Save your edits first" : undefined}
            onClick={() =>
              approveMutation.mutate({
                id: approval.id,
                version: shown.version,
              })
            }
          >
            {approveMutation.isPending
              ? "Approving..."
              : social
                ? "Approve and publish"
                : "Approve and send"}
          </Button>
          <Button
            variant="outline"
            disabled={!can.reject || busy}
            onClick={() => rejectMutation.mutate({ id: approval.id })}
          >
            {rejectMutation.isPending ? "Rejecting..." : "Reject"}
          </Button>
          {!can.approve && can.reason ? (
            <p className={boardStyles.muted} role="note">
              {can.reason}
            </p>
          ) : unread ? (
            <p className={boardStyles.muted}>
              This was changed. Read the new version above first.
            </p>
          ) : dirty ? (
            <p className={boardStyles.muted}>
              Save your edits before approving.
            </p>
          ) : null}
        </div>
      ) : approval.decided_at ? (
        <p className={boardStyles.muted}>
          {approval.action_type === "buffer_post" &&
          approval.status !== "rejected"
            ? "Approved" // this is the time of the decision, not of anything Buffer did
            : approvalStatusLabel(approval)}{" "}
          {new Date(approval.decided_at).toLocaleString()}
        </p>
      ) : null}

      {canCheckBuffer(approval) ? (
        <div className={styles.actions}>
          <Button
            variant="outline"
            disabled={checkMutation.isPending}
            onClick={() => checkMutation.mutate({ id: approval.id })}
          >
            {checkMutation.isPending ? "Checking..." : "Check Buffer"}
          </Button>
        </div>
      ) : null}
    </div>
  );
}
