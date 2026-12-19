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
      label: "DOJ WCAG 2.1 AA Cliff (April 26, 2027)",
      clock: "April 26, 2027 statutory deadline",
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
        name: "Alpha Heating",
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

  it("generates a Whale Brief on Sales tab and switches to Showrunner with Cached Replay", async () => {
    apiMocks.createWhaleBrief.mockResolvedValue({
      id: "wb_01",
      target_name: "River County DMO",
      website_url: "https://rivercounty.gov",
      contact_name: "",
      contact_role: "",
      track_id: "doj_wcag_2027",
      track_label: "DOJ WCAG 2.1 AA Cliff (April 26, 2027)",
      clock: "April 26, 2027",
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

    // Switch to Showrunner tab and open cached replay fallback
    fireEvent.click(screen.getByRole("tab", { name: /Showrunner: Max Sandbox/ }));
    await waitFor(() => {
      expect(screen.getByText(/Demo 1: Local Service AI Front Desk/)).toBeTruthy();
    });
    fireEvent.click(screen.getByRole("button", { name: /Cached Replay/ }));
    expect(
      screen.getByText(/Cached replay output ready in under 1 second/),
    ).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: /Open RFP Builder/ }));
    expect(onOpenTab).toHaveBeenCalledWith("rfp");
  });

  it("renders Ops Desk Account Pulse and enforces blunt Ship Gate human check-offs", async () => {
    navMocks.search = "role=ops";
    apiMocks.runShipGate.mockResolvedValue({
      id: "sg_01",
      target_client: "Alpha Heating",
      deliverable_title: "Monthly Recap",
      verdict: "FIX_REQUIRED",
      catches: 1,
      human_signoff_required: 1,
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
      expect(screen.getByText("Alpha Heating")).toBeTruthy();
    });

    fireEvent.change(screen.getByLabelText(/Target Client \*/), {
      target: { value: "Alpha Heating" },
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

    fireEvent.click(screen.getByLabelText("Reviewed"));
    await waitFor(() => {
      expect(screen.getByText(/Human Sign-Off Complete/)).toBeTruthy();
    });
  });
});
