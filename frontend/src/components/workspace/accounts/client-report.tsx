"use client";

import { useState } from "react";

import {
  EmptyState,
  ErrorState,
  FilterGroup,
  pageStyles,
  StatusTag,
  WorkingState,
} from "@/components/workspace/page-body";
import { PERIOD_OPTIONS } from "@/components/workspace/reports/reports-data";
import {
  WorkspaceBody,
  WorkspaceContainer,
  WorkspaceHeader,
} from "@/components/workspace/workspace-container";
import {
  useOwnClientReport,
  type ClientReportSummary,
  type ReportingPeriod,
} from "@/core/accounts";
import { cn } from "@/lib/utils";

import { formatAge, formatCount, reportStateMeta } from "./accounts-data";

import styles from "./accounts.module.css";

/**
 * One client's consolidated numbers and plain highlights. Shared by the
 * client's own report page and the account manager's detail panel, so both
 * read exactly what the client sees.
 */
export function ReportSummaryView({
  summary,
  now,
}: {
  summary: ClientReportSummary;
  now: Date;
}) {
  const state = reportStateMeta(summary.report_state);
  const totals = summary.totals;
  const tiles = [
    { label: "Total leads", value: totals.total_leads },
    { label: "Form fills", value: totals.forms },
    { label: "Calls", value: totals.calls },
    {
      label: totals.appointment_label || "Appointments",
      value: totals.appointments,
    },
  ];
  return (
    <div
      className="flex flex-col gap-4"
      data-report-state={summary.report_state}
    >
      <div className={styles.panelHead}>
        <StatusTag tone={state.tone}>{state.label}</StatusTag>
        <span className={styles.note}>
          {summary.last_updated_at
            ? `Last updated ${formatAge(summary.last_updated_at, now).toLowerCase()}`
            : "No data synced yet"}
        </span>
      </div>
      {summary.report_state === "not_set_up" ? null : (
        <div className={styles.totals}>
          {tiles.map((tile) => {
            const text = formatCount(tile.value);
            const missing = typeof tile.value !== "number";
            return (
              <div className={styles.total} key={tile.label}>
                <span className={pageStyles.eyebrow}>{tile.label}</span>
                <span
                  className={missing ? styles.totalMissing : styles.totalValue}
                >
                  {text}
                </span>
              </div>
            );
          })}
        </div>
      )}
      <ul className={styles.highlights} aria-label="Highlights">
        {summary.highlights.map((line) => (
          <li key={line}>{line}</li>
        ))}
      </ul>
      {summary.sources.length > 0 ? (
        <div className={styles.sources} aria-label="Sources">
          {summary.sources.map((source) => (
            <span key={source.name}>
              {source.name}:{" "}
              {source.last_synced_at
                ? `synced ${formatAge(source.last_synced_at, now).toLowerCase()}`
                : "not synced yet"}
            </span>
          ))}
        </div>
      ) : null}
    </div>
  );
}

export function ClientReport() {
  return (
    <WorkspaceContainer>
      <WorkspaceHeader />
      <WorkspaceBody className={pageStyles.page}>
        <ClientReportBody />
      </WorkspaceBody>
    </WorkspaceContainer>
  );
}

function ClientReportBody() {
  const [period, setPeriod] = useState<ReportingPeriod>("last_30d");
  const { account, report, clientId } = useOwnClientReport(period);
  const now = new Date();

  let body;
  if (account.isLoading || (clientId && report.isLoading)) {
    body = <WorkingState label="Loading your report" />;
  } else if (account.error) {
    body = <ErrorState message="Your report could not load right now." />;
  } else if (!clientId) {
    body = (
      <EmptyState momo="analytics" title="No report yet">
        Your account manager sets up reporting for your account first.
      </EmptyState>
    );
  } else if (report.error || !report.data) {
    body = (
      <EmptyState momo="analytics" title="Report not ready">
        Your report is not available yet. It appears here once your accounts are
        connected and data arrives.
      </EmptyState>
    );
  } else {
    body = (
      <section className={cn(styles.sheet, styles.panel)}>
        <ReportSummaryView summary={report.data} now={now} />
      </section>
    );
  }

  return (
    <div className={styles.frame}>
      <div className={styles.headerRow}>
        <div>
          <p className={pageStyles.eyebrow}>My report</p>
          <h1 className="mt-1">{report.data?.client_name ?? "Your results"}</h1>
          <p className={cn(pageStyles.lede, "mt-1")}>
            Verified leads from your connected ad and lead tracking accounts.
            Numbers that have not arrived yet are marked, never shown as zero.
          </p>
        </div>
        <FilterGroup
          label="Reporting period"
          showLabel
          value={period}
          options={PERIOD_OPTIONS}
          onChange={setPeriod}
        />
      </div>
      {body}
    </div>
  );
}
