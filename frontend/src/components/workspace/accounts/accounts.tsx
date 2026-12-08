"use client";

import Link from "next/link";
import { useMemo, useState } from "react";

import { Button } from "@/components/ui/button";
import {
  EmptyState,
  ErrorState,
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
  useClientAgents,
  useClientEngagements,
  useClientReportSummaries,
  useMyClients,
  useWeeklyUpdatePreview,
  type ClientReportSummary,
  type EngagementSnapshot,
  type Probe,
} from "@/core/accounts";
import { useAuth } from "@/core/auth/AuthProvider";
import type { Client } from "@/core/clients/types";
import { cn } from "@/lib/utils";

import {
  chatPathForClient,
  currentPlanWeek,
  engagementStatus,
  localIsoDate,
  nextCallLabel,
  reportFreshness,
  sortClients,
} from "./accounts-data";
import { ReportSummaryView } from "./client-report";
import { NewClientWizard } from "./new-client-wizard";

import styles from "./accounts.module.css";

export function Accounts() {
  return (
    <WorkspaceContainer>
      <WorkspaceHeader />
      <WorkspaceBody className={pageStyles.page}>
        <AccountsBody />
      </WorkspaceBody>
    </WorkspaceContainer>
  );
}

type Row = {
  client: Client;
  summary: ClientReportSummary | undefined;
  summaryError: boolean;
  engagement: Probe<EngagementSnapshot> | undefined;
};

function AccountsBody() {
  const { user } = useAuth();
  const isAdmin = user?.system_role === "admin";
  const clients = useMyClients();
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [wizardOpen, setWizardOpen] = useState(false);
  const now = new Date();

  const sorted = useMemo(() => sortClients(clients.data ?? []), [clients.data]);
  const ids = useMemo(() => sorted.map((client) => client.id), [sorted]);
  const summaries = useClientReportSummaries(ids);
  const engagements = useClientEngagements(ids);
  const rows: Row[] = sorted.map((client, index) => ({
    client,
    summary: summaries[index]?.data,
    summaryError: Boolean(summaries[index]?.error),
    engagement: engagements[index]?.data,
  }));
  const selected =
    rows.find((row) => row.client.id === selectedId) ?? rows[0] ?? null;

  let list;
  if (clients.isLoading) {
    list = <WorkingState label="Loading your clients" />;
  } else if (clients.error) {
    list = <ErrorState message="Your clients could not load right now." />;
  } else if (rows.length === 0) {
    list = (
      <EmptyState momo="lead" title="No clients here yet">
        Active clients appear here once they are created or assigned to you.
      </EmptyState>
    );
  } else {
    list = (
      <div className={styles.split}>
        <section className={styles.sheet} aria-label="My clients">
          <ul className={styles.clientList}>
            {rows.map((row) => (
              <ClientListRow
                key={row.client.id}
                row={row}
                now={now}
                current={row.client.id === selected?.client.id}
                onSelect={() => setSelectedId(row.client.id)}
              />
            ))}
          </ul>
        </section>
        {selected ? (
          <ClientDetail key={selected.client.id} row={selected} now={now} />
        ) : null}
      </div>
    );
  }

  return (
    <div className={styles.frame}>
      <div className={styles.headerRow}>
        <div>
          <p className={pageStyles.eyebrow}>Accounts</p>
          <h1 className="mt-1">My clients</h1>
          <p className={cn(pageStyles.lede, "mt-1")}>
            The clients you manage: how fresh each report is, how the engagement
            is going and when the next call is.
          </p>
        </div>
        {isAdmin && !wizardOpen ? (
          <Button onClick={() => setWizardOpen(true)}>New client</Button>
        ) : null}
      </div>
      {wizardOpen ? (
        <NewClientWizard onClose={() => setWizardOpen(false)} />
      ) : null}
      {list}
    </div>
  );
}

function ClientListRow({
  row,
  now,
  current,
  onSelect,
}: {
  row: Row;
  now: Date;
  current: boolean;
  onSelect: () => void;
}) {
  const freshness = row.summaryError
    ? { label: "Report unavailable", tone: "danger" as const }
    : reportFreshness(row.summary, now);
  const engagement = engagementStatus(row.engagement);
  return (
    <li>
      <button
        type="button"
        className={styles.clientRow}
        aria-current={current}
        onClick={onSelect}
      >
        <span className={styles.clientName}>{row.client.display_name}</span>
        <span className={styles.clientMeta}>
          <StatusTag tone={freshness.tone}>Report: {freshness.label}</StatusTag>
          <StatusTag tone={engagement.tone}>
            Engagement: {engagement.label}
          </StatusTag>
          <span>Next call: {nextCallLabel(row.engagement, now)}</span>
        </span>
      </button>
    </li>
  );
}

function ClientDetail({ row, now }: { row: Row; now: Date }) {
  const agents = useClientAgents(row.client.id);
  const [showPreview, setShowPreview] = useState(false);
  const snapshot =
    row.engagement?.state === "ready" ? row.engagement.data : undefined;
  const week = currentPlanWeek(snapshot, localIsoDate(now));
  const preview = useWeeklyUpdatePreview(row.client.id, week, {
    enabled: showPreview,
  });

  return (
    <section
      className={cn(styles.sheet, styles.panel)}
      aria-labelledby="client-detail-title"
    >
      <div className={styles.panelHead}>
        <h2 id="client-detail-title" className="text-lg font-semibold">
          {row.client.display_name}
        </h2>
        <span className={styles.note}>Last 30 days</span>
      </div>

      {row.summary ? (
        <ReportSummaryView summary={row.summary} now={now} />
      ) : row.summaryError ? (
        <p className={styles.note}>The report summary could not load.</p>
      ) : (
        <WorkingState label="Loading the report" />
      )}

      <div className={styles.actions}>
        <Button asChild>
          <Link href={chatPathForClient(agents.data)}>
            Chat with this client&apos;s agent
          </Link>
        </Button>
        {snapshot && week !== null ? (
          <Button
            variant="outline"
            aria-expanded={showPreview}
            onClick={() => setShowPreview((open) => !open)}
          >
            {showPreview ? "Hide" : "Preview"} week {week} update
          </Button>
        ) : null}
      </div>

      {!snapshot ? (
        <p className={styles.note}>
          Weekly update preview: not set up yet. It needs an engagement record
          with a week plan.
        </p>
      ) : week === null ? (
        <p className={styles.note}>
          Weekly update preview: the week plan has not started yet.
        </p>
      ) : null}

      {showPreview ? <WeeklyPreview query={preview} /> : null}
    </section>
  );
}

function WeeklyPreview({
  query,
}: {
  query: ReturnType<typeof useWeeklyUpdatePreview>;
}) {
  if (query.isLoading) return <WorkingState label="Loading the preview" />;
  if (query.error) {
    return <p className={styles.note}>The weekly preview could not load.</p>;
  }
  if (!query.data || query.data.state === "not_set_up") {
    return <p className={styles.note}>Weekly updates are not set up yet.</p>;
  }
  const draft = query.data.data;
  return (
    <div className={styles.preview} aria-label="Weekly update preview">
      <span className={pageStyles.eyebrow}>Draft preview</span>
      <strong>{draft.subject}</strong>
      <p>{draft.status_line}</p>
      {draft.bullets.length > 0 ? (
        <ul className={styles.highlights}>
          {draft.bullets.map((line) => (
            <li key={line}>{line}</li>
          ))}
        </ul>
      ) : null}
      {draft.next_call_line ? <p>{draft.next_call_line}</p> : null}
      <p className={styles.note}>
        {draft.can_submit
          ? "Draft only. Nothing is sent from this page."
          : "Draft only and on hold until the promise check passes. Nothing is sent from this page."}
      </p>
    </div>
  );
}
