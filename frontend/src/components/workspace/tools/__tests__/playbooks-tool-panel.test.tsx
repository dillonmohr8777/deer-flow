import { afterEach, beforeEach, describe, expect, it, rs } from "@rstest/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";

import { PlaybooksToolPanel } from "@/components/workspace/tools/playbooks-tool-panel";
import type { PlaybooksStudioState } from "@/core/tools/types";

const navMocks = rs.hoisted(() => ({
  search: "",
}));

const apiMocks = rs.hoisted(() => ({
  getPlaybooksState: rs.fn(),
  createWhaleBrief: rs.fn(),
  deleteWhaleBrief: rs.fn(),
  evaluateGrillMe: rs.fn(),
  createFastQuote: rs.fn(),
  runShowrunnerPreflight: rs.fn(),
  setSandboxIsolation: rs.fn(),
  createTeardownSow: rs.fn(),
  upsertOpsAccount: rs.fn(),
  deleteOpsAccount: rs.fn(),
  runShipGate: rs.fn(),
  recordShipGateSignoff: rs.fn(),
  generatePartnerPulse: rs.fn(),
}));

rs.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(navMocks.search),
}));

rs.mock("@/core/clipboard", () => ({
  writeTextToClipboard: rs.fn().mockResolvedValue(true),
}));

rs.mock("@/core/tools/api", () => apiMocks);

const SAMPLE_STATE: PlaybooksStudioState = {
  metrics: {
    total_runs: 3,
    whale_briefs_count: 1,
    grill_sessions_count: 1,
    quotes_count: 0,
    showrunner_preflights_count: 1,
    showrunner_pass_rate_pct: 100,
    sandbox_isolation_locked: true,
    ops_accounts_count: 1,
    ops_red_count: 1,
    ops_yellow_count: 0,
    ship_gate_runs_count: 1,
    ship_gate_catches_count: 2,
  },
  tracks: [
    {
      id: "doj_wcag_2027",
      label: "DOJ ADA Title II WCAG 2.1 AA Compliance",
      clock: "28 CFR 35.200 (as extended April 20, 2026)",
      acv_range: "$25,000 - $150,000",
      proof_angle: "Live axe-core audit",
      research_tracks: ["Run axe-core scan"],
      talk_tracks: ["Opener line"],
      objections: [{ objection: "Overlay", counter: "Fails DOJ rules" }],
    },
  ],
  quote_tiers: [
    {
      id: "growth_ai_ops",
      label: "Growth AI Operations",
      min_monthly_usd: 1500,
      default_monthly_usd: 1500,
      min_setup_usd: 2500,
      default_setup_usd: 2500,
      min_seats: 1,
      deliverables: ["Omnichannel intake"],
    },
  ],
  grill_questions: {
    deal: [
      {
        id: "champion_authority",
        prompt: "Who holds final signature authority?",
        why: "Deals stall without EB.",
        options: [
          {
            id: "verified_eb",
            label: "Economic buyer confirmed",
            recommended: true,
            score: 20,
            gap: null,
          },
        ],
      },
    ],
    sop: [
      {
        id: "sow_parity",
        prompt: "Does kickoff match signed SOW?",
        why: "Prevents onboarding churn.",
        options: [
          {
            id: "matched",
            label: "Matched line by line",
            recommended: true,
            score: 20,
            gap: null,
          },
        ],
      },
    ],
  },
  golden_demos: [
    {
      id: "demo_front_desk",
      hotkey: "Alt+1",
      title: "Demo 1: Local Service AI Front Desk",
      duration_label: "90 seconds",
      sandbox_prompt: "/whale-brief Synthetic demo prompt",
      cached_replay: {
        summary: "Cached replay output ready in under 1 second.",
        highlights: ["Zero live API lag"],
      },
    },
  ],
  whale_briefs: [],
  grill_sessions: [],
  quotes: [],
  showrunner: {
    sandbox_isolation_locked: true,
    preflight_runs: 1,
    preflight_passes: 1,
    last_preflight: null,
  },
  teardowns: [],
  account_pulse: {
    accounts: [
      {
        id: "acc_1",
        name: "Example Heating Demo",
        owner: "Sam",
        monthly_retainer_usd: 3500,
        slack_response_hours: 52,
        overdue_tasks: 3,
        revision_loops: 3,
        renewal_days: 20,
        onboarding_complete: false,
        kpi_report_sent: false,
        required_cc: "ops@example.com",
        notes: "",
        updated_at: "2026-12-19T12:00:00Z",
        risk_points: 100,
        status: "RED",
        risk_reasons: ["Communication latency (52h >= 48h)"],
        missing_fields: [],
        intervention_48h: "Schedule executive save call within 48h.",
      },
    ],
    counts: { red: 1, yellow: 0, data_missing: 0, green: 0 },
    total_accounts: 1,
    total_mrr_usd: 3500,
    revenue_at_risk_usd: 3500,
    generated_at: "2026-12-19T12:00:00Z",
  },
  ship_gate_runs: [],
  partner_pulses: [],
};

function renderPanel() {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const onNotify = rs.fn();
  const onOpenTab = rs.fn();
  const view = render(
    <QueryClientProvider client={qc}>
      <PlaybooksToolPanel onNotify={onNotify} onOpenTab={onOpenTab} />
    </QueryClientProvider>,
  );
  return { ...view, onNotify, onOpenTab };
}

describe("PlaybooksToolPanel", () => {
  beforeEach(() => {
    navMocks.search = "";
    rs.clearAllMocks();
    apiMocks.getPlaybooksState.mockResolvedValue(SAMPLE_STATE);
  });

  afterEach(() => {
    cleanup();
  });

  it("generates a Whale Brief, rejects non-numeric Fast Quote input, and opens Showrunner Cached Replay", async () => {
    apiMocks.createWhaleBrief.mockResolvedValue({
      id: "wb_01",
      target_name: "River County DMO",
      website_url: "https://rivercounty.example",
      contact_name: "",
      contact_role: "",
      track_id: "doj_wcag_2027",
      track_label: "DOJ ADA Title II WCAG 2.1 AA Compliance",
      clock: "28 CFR 35.200 (as extended April 20, 2026)",
      acv_range: "$25,000 - $150,000",
      proof_angle: "Live axe-core audit",
      summary: "River County DMO mapped to DOJ WCAG 2.1 AA.",
      research_tracks: ["Run axe-core scan"],
      talk_tracks: ["Opener line"],
      objections: [],
      pass2_upgrades: ["Upgraded draft"],
      unverified_gaps: ["UNVERIFIED / NOT FOUND: Buyer name"],
      observed_notes: "",
      holds_preflight: "CHECK_HOLDS_BEFORE_SEND",
      export_html: "<html><body>Battlecard</body></html>",
      created_at: "2026-12-19T12:00:00Z",
    });

    const { onNotify, onOpenTab } = renderPanel();
    await waitFor(() => {
      expect(screen.getByText(/Playbook Studio \(Easy Mode\)/)).toBeTruthy();
    });

    fireEvent.change(screen.getByLabelText(/Organization \/ Prospect Name/), {
      target: { value: "River County DMO" },
    });
    fireEvent.click(
      screen.getByRole("button", { name: /Generate 1-Page Whale Brief/ }),
    );

    await waitFor(() => {
      expect(screen.getByText(/Battlecard: River County DMO/)).toBeTruthy();
    });
    expect(onNotify).toHaveBeenCalled();

    // Strict finite decimal validation blocks non-decimal (hex/exponent) and non-numeric Fast Quote input
    fireEvent.change(screen.getByLabelText(/^Prospect Name \*$/), {
      target: { value: "Bad Quote Co" },
    });
    fireEvent.change(screen.getByLabelText(/Monthly \(\$\)/), {
      target: { value: "0x10" },
    });
    fireEvent.click(
      screen.getByRole("button", { name: /Draft Locked Fast Quote/ }),
    );
    expect(screen.getByText(/Monthly \(\$\) must be a plain decimal number/i)).toBeTruthy();
    expect(apiMocks.createFastQuote).not.toHaveBeenCalled();

    // Switch to Showrunner tab, verify sandbox lock button is enabled after state loads, and open cached replay
    fireEvent.click(screen.getByRole("tab", { name: /Showrunner: Max Sandbox/ }));
    await waitFor(() => {
      expect(screen.getByText(/Demo 1: Local Service AI Front Desk/)).toBeTruthy();
    });
    const lockBtn = screen.getByRole("button", { name: "Sandbox Isolation Lock" });
    expect(lockBtn.getAttribute("aria-pressed")).toBe("true");
    fireEvent.click(screen.getByRole("button", { name: /Cached Replay/ }));
    expect(
      screen.getByText(/Cached replay output ready in under 1 second/),
    ).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: /Open RFP Builder/ }));
    expect(onOpenTab).toHaveBeenCalledWith("rfp");
  });

  it("keeps Sandbox Isolation Lock disabled on load or error and updates cache immediately on toggle", async () => {
    navMocks.search = "role=showrunner";
    apiMocks.getPlaybooksState.mockRejectedValueOnce(new Error("Gateway down"));
    renderPanel();

    await waitFor(() => {
      expect(screen.getByText(/Could not load Playbook Studio state/i)).toBeTruthy();
    });
    const lockBtn = screen.getByRole<HTMLButtonElement>("button", {
      name: "Sandbox Isolation Lock",
    });
    expect(lockBtn.disabled).toBe(true);
    expect(screen.getByText("LOADING")).toBeTruthy();
    cleanup();

    // Toggling updates cache immediately so badge reflects UNLOCKED right away
    apiMocks.getPlaybooksState.mockResolvedValue({
      ...SAMPLE_STATE,
      showrunner: { ...SAMPLE_STATE.showrunner, sandbox_isolation_locked: true },
    });
    apiMocks.setSandboxIsolation.mockResolvedValue({
      ...SAMPLE_STATE.showrunner,
      sandbox_isolation_locked: false,
    });
    renderPanel();
    await waitFor(() => {
      expect(screen.getByText("LOCKED")).toBeTruthy();
    });
    fireEvent.click(
      screen.getByRole("button", { name: "Sandbox Isolation Lock" }),
    );
    await waitFor(() => {
      expect(apiMocks.setSandboxIsolation).toHaveBeenCalledWith(false);
    });
  });

  it("persists Ship Gate human sign-off server-side and refuses clearing BLOCKED reports", async () => {
    navMocks.search = "role=ops";
    apiMocks.runShipGate.mockResolvedValueOnce({
      id: "sg_01",
      target_client: "Example Heating Demo",
      deliverable_title: "Monthly Recap",
      verdict: "FIX_REQUIRED",
      catches: 1,
      human_signoff_required: 1,
      signed_off_rows: [],
      signed_off_at: null,
      rows: [
        {
          id: "client_firewall",
          gate: "1. Client & Lane Firewall",
          status: "PASS",
          detail: "0 foreign clients detected.",
          requires_human_tick: false,
        },
        {
          id: "outcome_roi",
          gate: "5. Outcome & ROI Framing",
          status: "WARN",
          detail: "Add concrete conversion metrics.",
          requires_human_tick: true,
        },
      ],
      checked_at: "2026-12-19T12:00:00Z",
    });
    apiMocks.recordShipGateSignoff.mockResolvedValueOnce({
      id: "sg_01",
      target_client: "Example Heating Demo",
      deliverable_title: "Monthly Recap",
      verdict: "FIX_REQUIRED",
      catches: 1,
      human_signoff_required: 1,
      signed_off_rows: ["outcome_roi"],
      signed_off_at: "2026-12-19T12:05:00Z",
      rows: [
        {
          id: "client_firewall",
          gate: "1. Client & Lane Firewall",
          status: "PASS",
          detail: "0 foreign clients detected.",
          requires_human_tick: false,
        },
        {
          id: "outcome_roi",
          gate: "5. Outcome & ROI Framing",
          status: "WARN",
          detail: "Add concrete conversion metrics.",
          requires_human_tick: true,
        },
      ],
      checked_at: "2026-12-19T12:00:00Z",
    });

    renderPanel();
    await waitFor(() => {
      expect(screen.getByText("Example Heating Demo")).toBeTruthy();
    });

    fireEvent.change(screen.getByLabelText(/Target Client \*/), {
      target: { value: "Example Heating Demo" },
    });
    fireEvent.change(screen.getByLabelText(/Paste Client Copy/), {
      target: { value: "Quick status update with no metrics yet." },
    });
    fireEvent.click(
      screen.getByRole("button", { name: /Run 6-Gate Preflight Inspection/ }),
    );

    await waitFor(() => {
      expect(screen.getByText(/1 Human Check-Offs Remaining/)).toBeTruthy();
    });

    fireEvent.click(screen.getByLabelText(/Reviewed: 5\. Outcome & ROI Framing/));
    const saveBtn = screen.getByRole("button", { name: "Save Human Sign-Off" });
    fireEvent.click(saveBtn);

    await waitFor(() => {
      expect(apiMocks.recordShipGateSignoff).toHaveBeenCalledWith("sg_01", [
        "outcome_roi",
      ]);
      expect(screen.getByText(/Cleared \(Signed Off\)/)).toBeTruthy();
    });

    // BLOCKED run must never show Cleared or allow sign-off
    apiMocks.runShipGate.mockResolvedValueOnce({
      id: "sg_02",
      target_client: "Example Heating Demo",
      deliverable_title: "Leaked Draft",
      verdict: "BLOCKED",
      catches: 1,
      human_signoff_required: 1,
      signed_off_rows: [],
      signed_off_at: null,
      rows: [
        {
          id: "client_firewall",
          gate: "1. Client & Lane Firewall",
          status: "FAIL",
          detail: "Cross-client leak detected.",
          requires_human_tick: true,
        },
      ],
      checked_at: "2026-12-19T12:10:00Z",
    });
    fireEvent.click(
      screen.getByRole("button", { name: /Run 6-Gate Preflight Inspection/ }),
    );
    await waitFor(() => {
      expect(screen.getByText(/BLOCKED: Fix FAIL Rows and Re-Run/)).toBeTruthy();
    });
    expect(screen.queryByRole("button", { name: "Save Human Sign-Off" })).toBeNull();
  });
});
