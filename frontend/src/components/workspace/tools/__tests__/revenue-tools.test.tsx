import {
  afterEach,
  beforeEach,
  describe,
  expect,
  it,
  rs,
} from "@rstest/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import type { PropsWithChildren } from "react";

rs.mock("@/core/tools/api", () => ({
  analyzeRfp: rs.fn(),
  createRfp: rs.fn(),
  deleteRfp: rs.fn(),
  deleteUpworkGig: rs.fn(),
  draftRfpSection: rs.fn(),
  exportRfp: rs.fn(),
  generateUpworkProposal: rs.fn(),
  getGhlStatus: rs.fn(),
  getRfp: rs.fn(),
  getRfpExportUrl: rs.fn(
    (id: string, fmt = "html") => `/api/tools/rfps/${id}/export?format=${fmt}`,
  ),
  getUpworkProfile: rs.fn(),
  importUpworkGigs: rs.fn(),
  listGhlPipelines: rs.fn(),
  listRfps: rs.fn(),
  listUpworkGigs: rs.fn(),
  promoteUpworkGigToRfp: rs.fn(),
  pushRfpToGhl: rs.fn(),
  pushUpworkGigToGhl: rs.fn(),
  updateRfp: rs.fn(),
  updateUpworkGig: rs.fn(),
  updateUpworkProfile: rs.fn(),
}));

import {
  analyzeRfp,
  createRfp,
  draftRfpSection,
  exportRfp,
  generateUpworkProposal,
  getGhlStatus,
  getRfp,
  getUpworkProfile,
  importUpworkGigs,
  listGhlPipelines,
  listRfps,
  listUpworkGigs,
  promoteUpworkGigToRfp,
  pushRfpToGhl,
  pushUpworkGigToGhl,
  updateRfp,
  updateUpworkGig,
  updateUpworkProfile,
} from "@/core/tools/api";
import type {
  RfpDocument,
  UpworkGig,
  UpworkGigListResponse,
  UpworkProfile,
} from "@/core/tools/types";

import { RfpToolPanel } from "../rfp-tool-panel";
import { UpworkToolPanel } from "../upwork-tool-panel";

const mockedListRfps = rs.mocked(listRfps);
const mockedGetRfp = rs.mocked(getRfp);
const mockedCreateRfp = rs.mocked(createRfp);
const mockedUpdateRfp = rs.mocked(updateRfp);
const mockedAnalyzeRfp = rs.mocked(analyzeRfp);
const mockedDraftRfpSection = rs.mocked(draftRfpSection);
const mockedExportRfp = rs.mocked(exportRfp);
const mockedPushRfpToGhl = rs.mocked(pushRfpToGhl);
const mockedGetGhlStatus = rs.mocked(getGhlStatus);
const mockedListGhlPipelines = rs.mocked(listGhlPipelines);

const mockedListUpworkGigs = rs.mocked(listUpworkGigs);
const mockedGetUpworkProfile = rs.mocked(getUpworkProfile);
const mockedImportUpworkGigs = rs.mocked(importUpworkGigs);
const mockedUpdateUpworkGig = rs.mocked(updateUpworkGig);
const mockedGenerateUpworkProposal = rs.mocked(generateUpworkProposal);
const mockedPromoteUpworkGigToRfp = rs.mocked(promoteUpworkGigToRfp);
const mockedPushUpworkGigToGhl = rs.mocked(pushUpworkGigToGhl);
const mockedUpdateUpworkProfile = rs.mocked(updateUpworkProfile);

function createWrapper() {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
      mutations: { retry: false },
    },
  });
  return function Wrapper({ children }: PropsWithChildren) {
    return (
      <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
    );
  };
}

const SAMPLE_RFP: RfpDocument = {
  id: "rfp-1",
  title: "Managed AI Agent & CRM Automation RFP",
  client_name: "Jordan Taylor",
  client_company: "Keystone HVAC Group",
  client_email: "jordan@keystonehvac.com",
  due_date: "2026-12-30",
  budget_hint_usd: 75000,
  status: "in_review",
  go_no_go_score: 86,
  recommendation: "go",
  total_value_usd: 70000,
  monthly_mrr_usd: 5000,
  one_time_total_usd: 10000,
  raw_rfp_text:
    "Must integrate GoHighLevel API v2 and deploy 24/7 AI lead intake by Dec 30.",
  analysis: {
    go_no_go_score: 86,
    recommendation: "go",
    breakdown: {
      scope_alignment: 28,
      budget_viability: 22,
      timeline_feasibility: 17,
      mrr_expansion_potential: 22,
      risk_penalty: 3,
    },
    deadlines: ["Submission due 2026-12-30 at 5:00 PM ET"],
    deliverables: [
      "GoHighLevel API v2 pipeline integration",
      "Managed AI voice and chat intake agent",
    ],
    evaluation_criteria: ["Technical architecture (40%)", "Pricing (30%)"],
    budget_signals: ["Target annual envelope $75,000"],
    risk_flags: ["Tight 14-day holiday review window"],
  },
  sections: {
    executive_summary:
      "Momentum AI will deploy a production lead-intake agent and GoHighLevel RevOps pipeline in 14 days.",
    understanding_and_scope: "Core scope covers GHL v2 sync and routing.",
    technical_architecture: "",
    delivery_timeline: "Week 1 discovery, Week 2 launch.",
    proof_and_case_studies: "Multi-location HVAC client lifted booking speed.",
    terms_and_risk_mitigation: "Clear SLA and phased milestone billing.",
  },
  compliance_matrix: [
    {
      req_id: "REQ-01",
      requirement: "Integrate with GoHighLevel API v2 using scoped PIT token.",
      priority: "mandatory",
      status: "tbd",
      response: "",
      evidence: "",
    },
  ],
  milestones: [
    {
      id: "m1",
      phase: "Phase 1",
      deliverable: "GHL Sync & Intake Agent",
      timeline: "Weeks 1-2",
    },
  ],
  pricing_items: [
    {
      id: "p1",
      name: "Architecture & Deployment Sprint",
      billing_type: "one_time",
      quantity: 1,
      unit_price_usd: 10000,
    },
    {
      id: "p2",
      name: "Managed Agent Services Retainer",
      billing_type: "monthly_mrr",
      quantity: 1,
      unit_price_usd: 5000,
    },
  ],
  created_at: "2026-12-19T12:00:00Z",
  updated_at: "2026-12-19T12:00:00Z",
};

const QUALIFIED_GIG: UpworkGig = {
  id: "gig-qual-1",
  title: "Senior AI Agent & GoHighLevel Automation Partner (Long-Term)",
  url: "https://www.upwork.com/jobs/~01qualified123",
  description:
    "Looking for an ongoing partner to build AI agents and GHL API v2 workflows on a monthly retainer.",
  contract_type: "hourly",
  hourly_min_usd: 85,
  hourly_max_usd: 140,
  client_spend_usd: 120000,
  client_rating: 4.95,
  payment_verified: true,
  connects_required: 16,
  skills: ["AI Agents", "GoHighLevel", "Python"],
  stage: "shortlisted",
  mrr_score: 91,
  score_breakdown: {
    retainer_fit: 19,
    rate_quality: 20,
    client_quality: 18,
    connects_roi: 14,
    stack_match: 20,
  },
  below_rate_floor: false,
  effective_hourly_usd: 112,
  recommended_bid_hourly_usd: 125,
  proposed_rate_usd: 125,
  estimated_monthly_mrr_usd: 5000,
  recommendation: "apply_now",
  connects_spent: 16,
  created_at: "2026-12-19T12:00:00Z",
  updated_at: "2026-12-19T12:00:00Z",
};

const BELOW_FLOOR_GIG: UpworkGig = {
  id: "gig-low-2",
  title: "Cheap Chatbot Tweaks Needed Fast",
  url: "https://www.upwork.com/jobs/~01lowrate999",
  description: "Need someone at $25-$35/hr to tweak a basic widget.",
  contract_type: "hourly",
  hourly_min_usd: 25,
  hourly_max_usd: 35,
  client_spend_usd: 400,
  payment_verified: false,
  connects_required: 12,
  skills: ["Chatbot"],
  stage: "skipped",
  mrr_score: 0,
  score_breakdown: {
    retainer_fit: 0,
    rate_quality: 0,
    client_quality: 0,
    connects_roi: 0,
    stack_match: 0,
  },
  below_rate_floor: true,
  rejection_reason: "Below $50/hr minimum rate floor",
  effective_hourly_usd: 35,
  recommended_bid_hourly_usd: null,
  estimated_monthly_mrr_usd: 0,
  recommendation: "skip_below_floor",
  connects_spent: 0,
  created_at: "2026-12-19T12:05:00Z",
  updated_at: "2026-12-19T12:05:00Z",
};

const SAMPLE_GIGS_RESPONSE: UpworkGigListResponse = {
  gigs: [BELOW_FLOOR_GIG, QUALIFIED_GIG],
  min_hourly_rate_usd: 50,
  metrics: {
    min_hourly_rate_usd: 50,
    total_gigs: 2,
    qualified_gigs: 1,
    skipped_below_floor: 1,
    apply_now_count: 1,
    applied_count: 0,
    interviewing_count: 0,
    won_mrr_count: 0,
    projected_monthly_mrr_usd: 5000,
    won_monthly_mrr_usd: 0,
    connects_spent: 16,
  },
};

const SAMPLE_PROFILE: UpworkProfile = {
  agency_name: "Momentum AI",
  headline: "Managed AI Agents, GoHighLevel API v2 & Revenue Automation",
  overview:
    "Momentum AI builds production AI agents and CRM automation systems with clear Phase 1 wins and Phase 2 monthly retainers.",
  min_hourly_rate_usd: 50,
  target_hourly_rate_usd: 125,
  retainer_floor_usd: 2500,
  brand_assets: {
    logo_horizontal_svg: "/tools/brand/momentum-ai-logo-horizontal.svg",
    logo_square_png: "/tools/brand/momentum-ai-logo-512.png",
    mark_dark_png: "/tools/brand/ama-mark-dark.png",
    wordmark_svg: "/tools/brand/ama-wordmark.svg",
  },
  retainer_tiers: [
    {
      name: "Growth Retainer",
      monthly_usd: 2500,
      summary: "Core automation monitoring and GHL updates.",
      deliverables: ["GHL pipeline ops", "Weekly QA"],
    },
    {
      name: "Managed Agent Services",
      monthly_usd: 5000,
      summary: "Dedicated production AI agent operations.",
      deliverables: ["Voice & chat agents", "Outbound automation"],
    },
    {
      name: "Enterprise AI Partner",
      monthly_usd: 8500,
      summary: "Full-stack AI engineering and priority SLA.",
      deliverables: ["Custom API engineering", "Executive reporting"],
    },
  ],
  specialized_profiles: [
    {
      slug: "ai-agents-automation",
      title: "AI Agents & Automation",
      headline: "Production AI Agents & Voice Receptionists",
      hourly_rate_usd: 125,
      overview: "We deploy and operate revenue-focused AI agents.",
      skills: ["AI Agents", "Python", "FastAPI"],
    },
    {
      slug: "ghl-crm-revops",
      title: "GoHighLevel CRM & Revenue Ops",
      headline: "GoHighLevel API v2 Pipelines & Workflows",
      hourly_rate_usd: 110,
      overview: "Clean GoHighLevel CRM engineering and attribution.",
      skills: ["GoHighLevel", "Webhooks", "RevOps"],
    },
    {
      slug: "linkedin-outbound-growth",
      title: "LinkedIn & Outbound Growth",
      headline: "B2B Outbound Sequencing & CRM Sync",
      hourly_rate_usd: 95,
      overview: "Compliant B2B outbound pipelines synced to CRM.",
      skills: ["LinkedIn API", "Outbound Sales"],
    },
    {
      slug: "fullstack-web-seo",
      title: "Full-Stack Web & SEO",
      headline: "Next.js Conversion Websites & Technical SEO",
      hourly_rate_usd: 100,
      overview: "Fast Next.js sites engineered to convert leads.",
      skills: ["Next.js", "TypeScript", "SEO"],
    },
  ],
  skills: ["AI Agents", "GoHighLevel", "Next.js", "Python"],
  portfolio_cases: [
    {
      title: "24/7 HVAC AI Dispatch & GHL Sync",
      client_type: "Multi-location Home Services",
      outcome: "Cut lead response time under 45 seconds and lifted bookings 32%.",
      stack: ["GoHighLevel", "Voice AI", "FastAPI"],
    },
  ],
  api_configured: true,
  api_key_masked: "••••9876",
  api_secret_masked: "••••4321",
};

beforeEach(() => {
  rs.clearAllMocks();
  mockedGetGhlStatus.mockResolvedValue({
    configured: true,
    connected: true,
    location_id: "loc_123",
    location_name: "Momentum HQ",
    api_token_masked: "••••1111",
    last_tested_at: "2026-12-19T12:00:00Z",
  });
  mockedListGhlPipelines.mockResolvedValue([
    {
      id: "pipe_1",
      name: "AI Services Sales",
      stages: [{ id: "stage_1", name: "Proposal Sent" }],
    },
  ]);
  mockedListRfps.mockResolvedValue([SAMPLE_RFP]);
  mockedGetRfp.mockResolvedValue(SAMPLE_RFP);
  mockedListUpworkGigs.mockResolvedValue(SAMPLE_GIGS_RESPONSE);
  mockedGetUpworkProfile.mockResolvedValue(SAMPLE_PROFILE);
});

afterEach(() => {
  cleanup();
});

describe("RfpToolPanel", () => {
  it("renders AMA brand logo, Go/No-Go fit breakdown, and live MRR pricing totals", async () => {
    render(<RfpToolPanel />, { wrapper: createWrapper() });

    await waitFor(() =>
      expect(
        screen.getByRole("heading", {
          name: "Managed AI Agent & CRM Automation RFP",
        }),
      ).toBeTruthy(),
    );

    const logo = screen.getByAltText("Momentum AI, Managed Agent Services");
    expect(logo.getAttribute("src")).toBe(
      "/tools/brand/momentum-ai-logo-horizontal.svg",
    );

    expect(screen.getAllByText(/GO \(86\/100\)/i).length).toBeGreaterThan(0);
    expect(screen.getByText("Scope Alignment")).toBeTruthy();
    expect(
      screen.getByText("Submission due 2026-12-30 at 5:00 PM ET"),
    ).toBeTruthy();
    expect(screen.getByText("Tight 14-day holiday review window")).toBeTruthy();

    expect(screen.getByTestId("rfp-onetime-total").textContent).toBe("$10,000");
    expect(screen.getByTestId("rfp-mrr-total").textContent).toBe("$5,000/mo");
    expect(screen.getByTestId("rfp-12mo-total").textContent).toBe("$70,000");

    // Add a monthly MRR tier and verify live recalculation ($5,000 + $3,500 = $8,500/mo -> $112,000)
    fireEvent.click(
      screen.getByRole("button", { name: /Add Monthly MRR Tier/i }),
    );
    expect(screen.getByTestId("rfp-mrr-total").textContent).toBe("$8,500/mo");
    expect(screen.getByTestId("rfp-12mo-total").textContent).toBe("$112,000");
  });

  it("drafts sections with Momentum voice, updates compliance matrix, and creates new RFPs", async () => {
    const onNotify = rs.fn();
    mockedDraftRfpSection.mockResolvedValue({
      section_key: "technical_architecture",
      content:
        "FastAPI gateway, Fernet-encrypted token vault, and GoHighLevel API v2 webhooks.",
    });
    mockedUpdateRfp.mockResolvedValue({
      ...SAMPLE_RFP,
      compliance_matrix: [
        {
          ...SAMPLE_RFP.compliance_matrix[0]!,
          status: "compliant",
          response: "Fully supported via GoHighLevel API v2.",
        },
      ],
    });
    mockedAnalyzeRfp.mockResolvedValue({
      ...SAMPLE_RFP,
      go_no_go_score: 90,
    });
    mockedCreateRfp.mockResolvedValue({
      ...SAMPLE_RFP,
      id: "rfp-new-2",
      title: "Dental Group Voice AI RFP",
    });

    render(<RfpToolPanel onNotify={onNotify} />, { wrapper: createWrapper() });

    await waitFor(() =>
      expect(
        screen.getByRole("tab", { name: "Technical Architecture" }),
      ).toBeTruthy(),
    );

    // Switch section tab and click Draft with Momentum Voice
    fireEvent.click(
      screen.getByRole("tab", { name: "Technical Architecture" }),
    );
    fireEvent.click(
      screen.getByRole("button", { name: /Draft with Momentum Voice/i }),
    );

    await waitFor(() =>
      expect(mockedDraftRfpSection).toHaveBeenCalledWith("rfp-1", {
        section_key: "technical_architecture",
        instructions: undefined,
      }),
    );

    await waitFor(() => {
      const editor = screen.getByLabelText("Technical Architecture Content");
      expect((editor as HTMLTextAreaElement).value).toContain("FastAPI gateway");
    });

    // Update compliance row status and save
    const statusSelect = screen.getByLabelText("Compliance status for REQ-01");
    fireEvent.change(statusSelect, { target: { value: "compliant" } });
    fireEvent.click(screen.getByRole("button", { name: /Save Matrix/i }));

    await waitFor(() => expect(mockedUpdateRfp).toHaveBeenCalled());

    // Re-analyze RFP
    fireEvent.click(screen.getByRole("button", { name: /Re-Analyze RFP/i }));
    await waitFor(() => expect(mockedAnalyzeRfp).toHaveBeenCalled());

    // Open New RFP modal and create
    fireEvent.click(screen.getByRole("button", { name: /New RFP/i }));
    const titleInput = screen.getByLabelText(/RFP Title/i);
    fireEvent.change(titleInput, {
      target: { value: "Dental Group Voice AI RFP" },
    });
    fireEvent.click(
      screen.getByRole("button", { name: /Create RFP & Run Fit Score/i }),
    );

    await waitFor(() =>
      expect(mockedCreateRfp).toHaveBeenCalledWith(
        expect.objectContaining({ title: "Dental Group Voice AI RFP" }),
      ),
    );
    expect(onNotify).toHaveBeenCalled();
  });

  it("exports HTML/Markdown/JSON and pushes deal to GHL", async () => {
    mockedExportRfp.mockResolvedValue({
      content: "<html><body>Export</body></html>",
      contentType: "text/html",
      filename: "proposal.html",
    });
    mockedPushRfpToGhl.mockResolvedValue({
      ok: true,
      opportunity_id: "opp_777",
    });

    const createUrlSpy = rs
      .spyOn(URL, "createObjectURL")
      .mockImplementation(() => "blob:rfp-export");
    const revokeUrlSpy = rs
      .spyOn(URL, "revokeObjectURL")
      .mockImplementation(() => undefined);
    const openSpy = rs
      .spyOn(window, "open")
      .mockImplementation(() => ({}) as Window);

    try {
      render(<RfpToolPanel />, { wrapper: createWrapper() });

      await waitFor(() =>
        expect(
          screen.getByRole("button", { name: /Print \/ PDF Preview/i }),
        ).toBeTruthy(),
      );

      fireEvent.click(
        screen.getByRole("button", { name: /Print \/ PDF Preview/i }),
      );
      await waitFor(() =>
        expect(mockedExportRfp).toHaveBeenCalledWith("rfp-1", "html"),
      );

      fireEvent.click(
        screen.getByRole("button", { name: /Download Markdown/i }),
      );
      await waitFor(() =>
        expect(mockedExportRfp).toHaveBeenCalledWith("rfp-1", "markdown"),
      );

      fireEvent.click(screen.getByRole("button", { name: /Download JSON/i }));
      await waitFor(() =>
        expect(mockedExportRfp).toHaveBeenCalledWith("rfp-1", "json"),
      );

      fireEvent.click(
        screen.getByRole("button", { name: /Push Deal to GHL/i }),
      );
      fireEvent.click(
        screen.getByRole("button", { name: /Confirm Push to GHL/i }),
      );
      await waitFor(() => expect(mockedPushRfpToGhl).toHaveBeenCalled());
    } finally {
      createUrlSpy.mockRestore();
      revokeUrlSpy.mockRestore();
      openSpy.mockRestore();
    }
  });
});

describe("UpworkToolPanel", () => {
  it("enforces the hard $50/hr floor on intake, blocks proposals on below-floor gigs, and promotes qualified gigs to RFP", async () => {
    const onOpenTab = rs.fn();
    const onNotify = rs.fn();

    mockedImportUpworkGigs.mockResolvedValue({
      imported: 1,
      qualified: 0,
      skipped_below_floor: 1,
      gigs: [BELOW_FLOOR_GIG],
    });
    mockedGenerateUpworkProposal.mockResolvedValue({
      proposal_text:
        "Phase 1: Ship your GoHighLevel AI intake sprint in 14 days. Phase 2: Transition into a $5,000/mo Managed Agent Services retainer.",
      recommended_bid_hourly_usd: 125,
      estimated_monthly_mrr_usd: 5000,
      screening_answers: [
        {
          question: "Have you built GoHighLevel API v2 integrations?",
          answer:
            "Yes, we build production GHL v2 pipelines and webhook orchestration.",
        },
      ],
      loom_outline: [
        "0-15s: Show live GHL pipeline routing demo",
        "15-45s: Walk through Phase 1 quick win architecture",
        "45-60s: Outline Phase 2 monthly retainer SLA",
      ],
    });
    mockedPromoteUpworkGigToRfp.mockResolvedValue({ rfp: SAMPLE_RFP });
    mockedPushUpworkGigToGhl.mockResolvedValue({
      ok: true,
      opportunity_id: "opp_upwork_1",
    });
    mockedUpdateUpworkGig.mockResolvedValue({
      ...QUALIFIED_GIG,
      stage: "applied",
      connects_spent: 20,
    });

    render(<UpworkToolPanel onOpenTab={onOpenTab} onNotify={onNotify} />, {
      wrapper: createWrapper(),
    });

    // Top MRR Pipeline Strip
    await waitFor(() =>
      expect(screen.getByTestId("upwork-kpi-qualified").textContent).toBe("1"),
    );
    expect(screen.getByText("Min $50/hr Enforced")).toBeTruthy();
    expect(screen.getByTestId("upwork-kpi-filtered").textContent).toBe("1");
    expect(screen.getByTestId("upwork-kpi-projected-mrr").textContent).toBe(
      "$5,000",
    );

    // Highest mrr_score gig (91) is auto-selected first over 0-score below-floor gig
    expect(
      screen.getByRole("heading", {
        name: "Senior AI Agent & GoHighLevel Automation Partner (Long-Term)",
      }),
    ).toBeTruthy();

    // Verify all 5 MRR score breakdown progressbars use the 0..20 engine scale
    const progressbars = screen.getAllByRole("progressbar");
    expect(progressbars.length).toBe(5);
    for (const bar of progressbars) {
      expect(bar.getAttribute("aria-valuemax")).toBe("20");
      const now = Number(bar.getAttribute("aria-valuenow"));
      expect(now).toBeGreaterThanOrEqual(0);
      expect(now).toBeLessThanOrEqual(20);
    }

    // Live $50/hr floor warning when pasting a $35/hr job
    const rawInput = screen.getByLabelText("Raw Upwork Job Listing");
    fireEvent.change(rawInput, {
      target: {
        value: "Need automation freelancer at $25-$35/hr for quick task",
      },
    });
    expect(
      screen.getByText(/Detected \$25-\$35\/hr \(below \$50\/hr floor\)/i),
    ).toBeTruthy();

    // Submit the raw listing import and verify importUpworkGigs is invoked
    fireEvent.click(
      screen.getByRole("button", { name: /Import & Enforce \$50\/hr Floor/i }),
    );
    await waitFor(() =>
      expect(mockedImportUpworkGigs).toHaveBeenCalledWith({
        raw_text: "Need automation freelancer at $25-$35/hr for quick task",
      }),
    );

    // Re-select qualified gig after import selected the below-floor result
    fireEvent.click(
      screen.getByRole("button", {
        name: /Senior AI Agent & GoHighLevel Automation Partner \(Long-Term\)/i,
      }),
    );

    // Generate MRR proposal for qualified gig
    const generateBtn = screen.getByRole("button", {
      name: /Generate MRR Proposal/i,
    });
    expect((generateBtn as HTMLButtonElement).disabled).toBe(false);
    fireEvent.click(generateBtn);

    await waitFor(() =>
      expect(mockedGenerateUpworkProposal).toHaveBeenCalledWith(
        "gig-qual-1",
        expect.objectContaining({ retainer_hook: true }),
      ),
    );
    await waitFor(() => {
      const coverBox = screen.getByLabelText(/Cover Letter/i);
      expect((coverBox as HTMLTextAreaElement).value).toContain("Phase 1");
    });
    expect(
      screen.getByText(/0-15s: Show live GHL pipeline routing demo/i),
    ).toBeTruthy();

    // Promote to Full RFP switches to RFP tab
    fireEvent.click(
      screen.getByRole("button", { name: /Promote to Full RFP/i }),
    );
    await waitFor(() =>
      expect(mockedPromoteUpworkGigToRfp).toHaveBeenCalledWith("gig-qual-1"),
    );
    expect(onOpenTab).toHaveBeenCalledWith("rfp");

    // Push to GHL
    fireEvent.click(screen.getByRole("button", { name: /^Push to GHL$/i }));
    fireEvent.click(
      screen.getByRole("button", { name: /Confirm Push to GHL/i }),
    );
    await waitFor(() => expect(mockedPushUpworkGigToGhl).toHaveBeenCalled());

    // Filter to Skipped < $50/hr and verify proposal generation is disabled
    fireEvent.click(screen.getByRole("button", { name: "Skipped < $50/hr" }));
    await waitFor(() =>
      expect(
        screen.getByRole("heading", { name: "Cheap Chatbot Tweaks Needed Fast" }),
      ).toBeTruthy(),
    );
    const disabledGenerateBtn = screen.getByRole("button", {
      name: /Generate MRR Proposal/i,
    });
    expect((disabledGenerateBtn as HTMLButtonElement).disabled).toBe(true);
    expect(
      screen.getByText(
        /Generate MRR Proposal is disabled: this gig falls below the mandatory \$50\/hr floor/i,
      ),
    ).toBeTruthy();

    // Saving notes/connects on a below-floor gig omits proposal & rate fields so PATCH never triggers 422
    mockedUpdateUpworkGig.mockClear();
    fireEvent.change(screen.getByLabelText("Internal Deal Notes"), {
      target: { value: "Logged below-floor audit note" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Save Gig Updates/i }));
    await waitFor(() =>
      expect(mockedUpdateUpworkGig).toHaveBeenCalledWith("gig-low-2", {
        stage: "skipped",
        connects_spent: 0,
        notes: "Logged below-floor audit note",
      }),
    );
    const savedPayload = mockedUpdateUpworkGig.mock.calls[0]?.[1];
    expect(savedPayload).not.toHaveProperty("proposed_rate_usd");
    expect(savedPayload).not.toHaveProperty("proposal_text");
    expect(savedPayload).not.toHaveProperty("screening_answers");
    expect(savedPayload).not.toHaveProperty("loom_outline");
  });

  it("renders AMA brand assets with downloads, 4 specialized profiles, and enforces min $50/hr on profile edit", async () => {
    mockedUpdateUpworkProfile.mockResolvedValue({
      ...SAMPLE_PROFILE,
      target_hourly_rate_usd: 135,
    });

    const { container } = render(<UpworkToolPanel />, {
      wrapper: createWrapper(),
    });

    fireEvent.click(
      screen.getByRole("tab", {
        name: /Momentum AI Profile Kit \(AMA Branded\)/i,
      }),
    );

    await waitFor(() =>
      expect(
        screen.getByText("Official Momentum AI (AMA) Brand Assets for Upwork"),
      ).toBeTruthy(),
    );

    // Verify all 4 official AMA logo assets are rendered with download links
    const expectedAssets = [
      "/tools/brand/momentum-ai-logo-512.png",
      "/tools/brand/momentum-ai-logo-horizontal.svg",
      "/tools/brand/ama-mark-dark.png",
      "/tools/brand/ama-wordmark.svg",
    ];
    for (const assetSrc of expectedAssets) {
      const img = container.querySelector(`img[src="${assetSrc}"]`);
      const link = container.querySelector(`a[href="${assetSrc}"][download]`);
      expect(img).toBeTruthy();
      expect(link).toBeTruthy();
    }

    // Verify 4 specialized profiles exist with 1-click Copy buttons
    expect(
      screen.getByRole("button", { name: /Copy AI Agents & Automation/i }),
    ).toBeTruthy();
    expect(
      screen.getByRole("button", {
        name: /Copy GoHighLevel CRM & Revenue Ops/i,
      }),
    ).toBeTruthy();
    expect(
      screen.getByRole("button", { name: /Copy LinkedIn & Outbound Growth/i }),
    ).toBeTruthy();
    expect(
      screen.getByRole("button", { name: /Copy Full-Stack Web & SEO/i }),
    ).toBeTruthy();

    // Verify masked Upwork API credentials are shown (never plaintext)
    await waitFor(() => expect(screen.getByText("••••9876")).toBeTruthy());
    expect(screen.getByText("••••4321")).toBeTruthy();

    // Enforce < $50/hr rejection on Target Hourly Rate
    const targetRateInput = screen.getByLabelText(
      /Target Hourly Rate \(USD\/hr\)/i,
    );
    expect(targetRateInput.getAttribute("min")).toBe("50");

    fireEvent.change(targetRateInput, { target: { value: "40" } });
    fireEvent.click(
      screen.getByRole("button", { name: /Save Momentum AI Profile/i }),
    );
    expect(
      screen.getByText(/Target hourly rate must be at least \$50\/hr/i),
    ).toBeTruthy();
    expect(mockedUpdateUpworkProfile).not.toHaveBeenCalled();

    // Valid rate >= $50/hr succeeds
    fireEvent.change(targetRateInput, { target: { value: "135" } });
    fireEvent.click(
      screen.getByRole("button", { name: /Save Momentum AI Profile/i }),
    );
    await waitFor(() =>
      expect(mockedUpdateUpworkProfile).toHaveBeenCalledWith(
        expect.objectContaining({
          min_hourly_rate_usd: 50,
          target_hourly_rate_usd: 135,
        }),
      ),
    );
  });

  it("enforces brand hygiene: zero banned brand terms and zero em dashes in rendered UI", async () => {
    const bannedBrandPattern = new RegExp(["immo", "hrtal"].join(""), "i");
    const { container: rfpContainer } = render(<RfpToolPanel />, {
      wrapper: createWrapper(),
    });
    await waitFor(() =>
      expect(
        within(rfpContainer).getByText("Go/No-Go Fit Score"),
      ).toBeTruthy(),
    );
    const rfpText = rfpContainer.textContent ?? "";
    expect(rfpText).not.toMatch(bannedBrandPattern);
    expect(rfpText).not.toContain("\u2014");

    cleanup();

    const { container: upworkContainer } = render(<UpworkToolPanel />, {
      wrapper: createWrapper(),
    });
    await waitFor(() =>
      expect(
        within(upworkContainer).getByText("Min $50/hr Enforced"),
      ).toBeTruthy(),
    );
    const upworkText = upworkContainer.textContent ?? "";
    expect(upworkText).not.toMatch(bannedBrandPattern);
    expect(upworkText).not.toContain("\u2014");
  });
});
