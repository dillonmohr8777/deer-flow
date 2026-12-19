import { afterEach, beforeEach, describe, expect, it, rs } from "@rstest/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import type { ReactNode } from "react";

import { SidebarProvider } from "@/components/ui/sidebar";
import { GhlToolPanel } from "@/components/workspace/tools/ghl-tool-panel";
import { LinkedInToolPanel } from "@/components/workspace/tools/linkedin-tool-panel";
import { ToolsHub } from "@/components/workspace/tools/tools-hub";
import { WorkspaceNavChatList } from "@/components/workspace/workspace-nav-chat-list";
import { AuthProvider } from "@/core/auth/AuthProvider";
import type { User } from "@/core/auth/types";
import { DEFAULT_LOCALE } from "@/core/i18n";
import { I18nProvider } from "@/core/i18n/context";
import type {
  GhlContact,
  GhlCustomField,
  GhlPipeline,
  GhlStatus,
  GhlWorkflow,
  LinkedInCampaign,
  LinkedInIntent,
  LinkedInStatus,
  ToolsOverview,
} from "@/core/tools/types";

const BANNED_BRAND_TOKEN = ["IMMO", "HRTAL"].join("");

const navMocks = rs.hoisted(() => ({
  pathname: "/workspace/tools",
  search: "",
  replace: rs.fn(),
  push: rs.fn(),
}));

const apiMocks = rs.hoisted(() => ({
  getToolsOverview: rs.fn(),
  getLinkedInStatus: rs.fn(),
  updateLinkedInConfig: rs.fn(),
  startLinkedInOAuth: rs.fn(),
  verifyLinkedInConnection: rs.fn(),
  disconnectLinkedIn: rs.fn(),
  publishLinkedInPost: rs.fn(),
  renderLinkedInPreview: rs.fn(),
  listLinkedInCampaigns: rs.fn(),
  createLinkedInCampaign: rs.fn(),
  updateLinkedInCampaign: rs.fn(),
  deleteLinkedInCampaign: rs.fn(),
  listLinkedInProspects: rs.fn(),
  importLinkedInProspects: rs.fn(),
  stageLinkedInCampaign: rs.fn(),
  listLinkedInIntents: rs.fn(),
  recordLinkedInIntentOutcome: rs.fn(),
  getGhlStatus: rs.fn(),
  updateGhlConfig: rs.fn(),
  testGhlConnection: rs.fn(),
  disconnectGhl: rs.fn(),
  listGhlContacts: rs.fn(),
  upsertGhlContact: rs.fn(),
  listGhlPipelines: rs.fn(),
  createGhlOpportunity: rs.fn(),
  listGhlWorkflows: rs.fn(),
  triggerGhlWorkflow: rs.fn(),
  listGhlConversations: rs.fn(),
  listGhlCustomFields: rs.fn(),
  pullGhlContactsToLinkedIn: rs.fn(),
  pushLinkedInProspectToGhl: rs.fn(),
}));

const clipboardMock = rs.hoisted(() => ({
  writeTextToClipboard: rs.fn().mockResolvedValue(true),
}));

rs.mock("next/navigation", () => ({
  usePathname: () => navMocks.pathname,
  useRouter: () => ({
    push: navMocks.push,
    replace: navMocks.replace,
    refresh: rs.fn(),
  }),
  useSearchParams: () => new URLSearchParams(navMocks.search),
  useParams: () => ({}),
}));

rs.mock("next/link", () => ({
  default: ({
    href,
    children,
    ...rest
  }: {
    href: string;
    children: ReactNode;
  }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));

rs.mock("@/core/clipboard", () => ({
  writeTextToClipboard: clipboardMock.writeTextToClipboard,
}));

rs.mock("@/core/features", () => ({
  useDeskEnabled: () => ({ enabled: false, isLoading: false }),
  useMomentumInternalEnabled: () => ({ enabled: false, isLoading: false }),
  useOpenAIAgentsConfigured: () => ({ configured: false, isLoading: false }),
  useCrmEnabled: () => ({ enabled: false, isLoading: false }),
}));

rs.mock("@/core/agents", () => ({
  useAgentsApiEnabled: () => ({ enabled: false, isLoading: false }),
  useAgents: () => ({ agents: [], isLoading: false }),
}));

rs.mock("@/core/board", () => ({
  useBoardThreads: () => ({ data: [] }),
}));

rs.mock("@/components/workspace/workspace-selector", () => ({
  WorkspaceSelector: () => null,
}));

rs.mock("@/core/momobot-brand", () => ({
  useBrandKit: () => ({ data: undefined }),
}));

rs.mock("@/components/workspace/tools/rfp-tool-panel", () => ({
  RfpToolPanel: ({
    onNotify,
    onOpenTab,
  }: {
    onNotify?: (msg: string) => void;
    onOpenTab?: (tab: "linkedin" | "ghl" | "rfp" | "upwork") => void;
  }) => (
    <div data-testid="rfp-panel-stub">
      <span>RFP Builder Panel</span>
      <button type="button" onClick={() => onNotify?.("RFP saved")}>
        Trigger RFP Notify
      </button>
      <button type="button" onClick={() => onOpenTab?.("upwork")}>
        Jump To Upwork
      </button>
    </div>
  ),
}));

rs.mock("@/components/workspace/tools/upwork-tool-panel", () => ({
  UpworkToolPanel: ({
    onOpenTab,
  }: {
    onOpenTab?: (tab: "linkedin" | "ghl" | "rfp" | "upwork" | "playbooks") => void;
  }) => (
    <div data-testid="upwork-panel-stub">
      <span>Upwork MRR Panel</span>
      <button type="button" onClick={() => onOpenTab?.("rfp")}>
        Promote To RFP Tab
      </button>
    </div>
  ),
}));

rs.mock("@/components/workspace/tools/playbooks-tool-panel", () => ({
  PlaybooksToolPanel: ({
    onOpenTab,
  }: {
    onOpenTab?: (tab: "linkedin" | "ghl" | "rfp" | "upwork" | "playbooks") => void;
  }) => (
    <div data-testid="playbooks-panel-stub">
      <span>Playbook Studio Panel</span>
      <button type="button" onClick={() => onOpenTab?.("rfp")}>
        Open RFP From Playbooks
      </button>
    </div>
  ),
}));

rs.mock("@/core/tools/api", () => apiMocks);

const SAMPLE_OVERVIEW: ToolsOverview = {
  linkedin: {
    connected: true,
    configured: true,
    seats_replaced: 3,
    we_connect_monthly_savings_usd: 237,
    campaigns_count: 2,
    prospects_count: 40,
    staged_intents_count: 8,
    replied_count: 5,
    suppressed_prospects_count: 6,
  },
  ghl: {
    connected: true,
    configured: true,
    location_id: "loc_philly_01",
    location_name: "Momentum Digital HQ",
  },
  rfp: {
    total_rfps: 4,
    pipeline_value_usd: 48000,
    projected_monthly_mrr_usd: 6500,
  },
  upwork: {
    min_hourly_rate_usd: 50,
    total_gigs: 14,
    qualified_gigs: 9,
    below_floor_filtered: 5,
    projected_monthly_mrr_usd: 12500,
    won_monthly_mrr_usd: 5000,
    connects_spent: 42,
  },
  connected_apis_count: 2,
  total_apis_count: 2,
  we_connect_monthly_savings_usd: 237,
  rfp_pipeline_value_usd: 48000,
  projected_upwork_mrr_usd: 12500,
  upwork_min_hourly_rate_usd: 50,
};

const SAMPLE_LI_STATUS: LinkedInStatus = {
  configured: true,
  connected: true,
  client_id: "demo_id",
  has_client_secret: true,
  client_secret_masked: "••••8899",
  has_access_token: true,
  access_token_masked: "••••1122",
  redirect_uri: "https://momobot.needmomentum.com/api/tools/linkedin/callback",
  scopes: ["openid", "profile", "email", "w_member_social"],
  daily_cap: 25,
  quiet_hours_start: 20,
  quiet_hours_end: 8,
  timezone: "America/New_York",
  seats_replaced: 3,
  we_connect_monthly_savings_usd: 237,
  profile: {
    sub: "abc123",
    person_urn: "urn:li:person:abc123",
    name: "Dillon Mohr",
    email: "dillon@needmomentum.com",
  },
};

const SAMPLE_CAMPAIGNS: LinkedInCampaign[] = [
  {
    id: "cmp_001",
    name: "Philly HVAC Owners",
    description: "Warm LinkedIn sequence",
    status: "active",
    revision: 2,
    daily_cap: 20,
    prospect_count: 2,
    steps: [
      {
        step_order: 1,
        action_type: "connection_request",
        delay_days: 0,
        template: "Hi {first_name|there}, saw {company} growing fast.",
      },
    ],
    created_at: "2026-12-19T12:00:00Z",
    updated_at: "2026-12-19T12:00:00Z",
  },
];

const SAMPLE_INTENTS: LinkedInIntent[] = [
  {
    id: "int_staged_1",
    campaign_id: "cmp_001",
    campaign_revision: 2,
    prospect_id: "prs_01",
    step_order: 1,
    action_type: "connection_request",
    rendered_text: "Hi Maya, saw Liberty Dental growing fast.",
    char_count: 41,
    review_hash: "a1b2c3d4e5f67890abcdef1234567890",
    status: "staged",
    created_at: "2026-12-19T12:10:00Z",
    prospect: {
      id: "prs_01",
      full_name: "Maya Chen",
      first_name: "Maya",
      company: "Liberty Dental",
      title: "Managing Partner",
      email: "maya@libertydental.example",
      linkedin_url: "https://www.linkedin.com/in/mayachen",
      status: "new",
      suppressed: false,
      suppression_reason: "",
    },
  },
  {
    id: "int_replied_2",
    campaign_id: "cmp_001",
    campaign_revision: 2,
    prospect_id: "prs_02",
    step_order: 1,
    action_type: "connection_request",
    rendered_text: "Hi Sam, love the work at Harbor Legal.",
    char_count: 38,
    review_hash: "ff00112233445566778899aabbccddee",
    status: "replied",
    created_at: "2026-12-19T11:10:00Z",
    prospect: {
      id: "prs_02",
      full_name: "Sam Patel",
      first_name: "Sam",
      company: "Harbor Legal",
      title: "Founder",
      email: "sam@harborlegal.example",
      linkedin_url: "https://www.linkedin.com/in/sampatel",
      status: "replied",
      suppressed: true,
      suppression_reason: "replied",
    },
  },
];

const SAMPLE_GHL_STATUS: GhlStatus = {
  configured: true,
  connected: true,
  has_token: true,
  api_token_masked: "••••9999",
  location_id: "loc_philly_01",
  location_name: "Momentum Digital HQ",
  auth_mode: "pit",
  api_base: "https://services.leadconnectorhq.com",
  api_version: "2021-07-28",
  last_verified_at: "2026-12-19T12:00:00Z",
};

const SAMPLE_GHL_CONTACTS: GhlContact[] = [
  {
    id: "cnt_101",
    first_name: "Jordan",
    last_name: "Taylor",
    name: "Jordan Taylor",
    email: "jordan@keystonehvac.example",
    phone: "+1 215-555-0101",
    company_name: "Keystone HVAC",
    tags: ["philly", "warm"],
  },
];

const SAMPLE_GHL_PIPELINES: GhlPipeline[] = [
  {
    id: "pipe_01",
    name: "AI Managed Agents Sales",
    stages: [
      { id: "stg_01", name: "Discovery" },
      { id: "stg_02", name: "Proposal Sent" },
    ],
  },
];

const SAMPLE_GHL_WORKFLOWS: GhlWorkflow[] = [
  {
    id: "wf_01",
    name: "Speed To Lead Followup",
    status: "published",
  },
];

const SAMPLE_GHL_CUSTOM_FIELDS: GhlCustomField[] = [
  {
    id: "cf_01",
    name: "LinkedIn Profile URL",
    field_key: "contact.linkedin_profile_url",
    data_type: "TEXT",
    model: "contact",
  },
];

function renderWithProviders(
  ui: ReactNode,
  role: User["system_role"] = "client",
) {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
      mutations: { retry: false },
    },
  });
  const user = {
    id: "u-1",
    email: "member@example.test",
    system_role: role,
  } as User;

  return render(
    <QueryClientProvider client={queryClient}>
      <I18nProvider initialLocale={DEFAULT_LOCALE}>
        <AuthProvider initialUser={user}>
          <SidebarProvider>{ui}</SidebarProvider>
        </AuthProvider>
      </I18nProvider>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  navMocks.pathname = "/workspace/tools";
  navMocks.search = "";
  navMocks.replace.mockReset();
  navMocks.push.mockReset();
  clipboardMock.writeTextToClipboard.mockReset().mockResolvedValue(true);

  apiMocks.getToolsOverview.mockResolvedValue(SAMPLE_OVERVIEW);
  apiMocks.getLinkedInStatus.mockResolvedValue(SAMPLE_LI_STATUS);
  apiMocks.updateLinkedInConfig.mockResolvedValue(SAMPLE_LI_STATUS);
  apiMocks.startLinkedInOAuth.mockResolvedValue({
    authorization_url: "https://www.linkedin.com/oauth/v2/authorization?state=abc",
    state: "abc",
    redirect_uri: SAMPLE_LI_STATUS.redirect_uri,
  });
  apiMocks.verifyLinkedInConnection.mockResolvedValue({
    verified: true,
    profile: SAMPLE_LI_STATUS.profile,
    status: SAMPLE_LI_STATUS,
  });
  apiMocks.disconnectLinkedIn.mockResolvedValue({ disconnected: true });
  apiMocks.publishLinkedInPost.mockResolvedValue({
    dry_run: true,
    published: false,
    char_count: 25,
    max_chars: 3000,
    visibility: "PUBLIC",
  });
  apiMocks.renderLinkedInPreview.mockResolvedValue({
    rendered_text: "Hi Jordan, saw Keystone HVAC growing fast.",
    char_count: 42,
    max_chars: 300,
    valid: true,
    over_limit: false,
    reason: null,
  });
  apiMocks.listLinkedInCampaigns.mockResolvedValue(SAMPLE_CAMPAIGNS);
  apiMocks.createLinkedInCampaign.mockResolvedValue(SAMPLE_CAMPAIGNS[0]);
  apiMocks.updateLinkedInCampaign.mockResolvedValue({
    ...SAMPLE_CAMPAIGNS[0],
    revision: 3,
    superseded_intents: 1,
  });
  apiMocks.deleteLinkedInCampaign.mockResolvedValue({ deleted: true });
  apiMocks.listLinkedInProspects.mockResolvedValue([]);
  apiMocks.importLinkedInProspects.mockResolvedValue({
    imported: 1,
    duplicates_skipped: 0,
  });
  apiMocks.stageLinkedInCampaign.mockResolvedValue({
    campaign_id: "cmp_001",
    staged_count: 2,
    held_count: 0,
    skipped_count: 1,
    staged: SAMPLE_INTENTS,
    held: [],
    skipped: [],
  });
  apiMocks.listLinkedInIntents.mockResolvedValue(SAMPLE_INTENTS);
  apiMocks.recordLinkedInIntentOutcome.mockResolvedValue({
    ...SAMPLE_INTENTS[0],
    status: "replied",
  });

  apiMocks.getGhlStatus.mockResolvedValue(SAMPLE_GHL_STATUS);
  apiMocks.updateGhlConfig.mockResolvedValue(SAMPLE_GHL_STATUS);
  apiMocks.testGhlConnection.mockResolvedValue({
    ok: true,
    connected: true,
    location_id: "loc_philly_01",
    location_name: "Momentum Digital HQ",
  });
  apiMocks.disconnectGhl.mockResolvedValue({ disconnected: true });
  apiMocks.listGhlContacts.mockResolvedValue({
    contacts: SAMPLE_GHL_CONTACTS,
    total: 1,
  });
  apiMocks.upsertGhlContact.mockResolvedValue({
    contact: SAMPLE_GHL_CONTACTS[0],
  });
  apiMocks.listGhlPipelines.mockResolvedValue(SAMPLE_GHL_PIPELINES);
  apiMocks.createGhlOpportunity.mockResolvedValue({
    opportunity: { id: "opp_01", name: "AI Retainer" },
  });
  apiMocks.listGhlWorkflows.mockResolvedValue(SAMPLE_GHL_WORKFLOWS);
  apiMocks.triggerGhlWorkflow.mockResolvedValue({
    dry_run: true,
    triggered: false,
    contact_id: "cnt_101",
    workflow_id: "wf_01",
    endpoint:
      "https://services.leadconnectorhq.com/contacts/cnt_101/workflow/wf_01",
  });
  apiMocks.listGhlConversations.mockResolvedValue([]);
  apiMocks.listGhlCustomFields.mockResolvedValue(SAMPLE_GHL_CUSTOM_FIELDS);
  apiMocks.pullGhlContactsToLinkedIn.mockResolvedValue({
    campaign_id: "cmp_001",
    pulled_contacts: 1,
    import_result: { imported: 1 },
  });
  apiMocks.pushLinkedInProspectToGhl.mockResolvedValue({
    ok: true,
    contact_id: "cnt_101",
  });
});

afterEach(() => {
  cleanup();
});

describe("Sidebar universal Tools navigation (U1)", () => {
  it.each(["client", "user", "exec", "admin"] as const)(
    "renders the Tools link (/workspace/tools) for %s even when desk/internal flags are off",
    (role) => {
      renderWithProviders(<WorkspaceNavChatList />, role);
      const toolsLink = screen.getByRole("link", { name: "Tools" });
      expect(toolsLink.getAttribute("href")).toBe("/workspace/tools");
    },
  );
});

describe("ToolsHub shell, KPIs, and URL tab sync", () => {
  it("renders AMA brand logo, overview KPIs with $50/hr floor badge, and syncs ?tab= URL queries", async () => {
    navMocks.search = "tab=ghl";
    const { container } = renderWithProviders(<ToolsHub />, "client");

    // Official AMA logo present
    const logos = container.querySelectorAll("img[alt='Momentum AI']");
    expect(logos.length).toBeGreaterThanOrEqual(1);
    expect(logos[0]?.getAttribute("src")).toBe(
      "/tools/brand/momentum-ai-logo-horizontal.svg",
    );

    // Overview KPI strip populates from API
    await waitFor(() => {
      expect(screen.getByText("$237")).toBeDefined();
      expect(screen.getByText("$48,000")).toBeDefined();
      expect(screen.getByText("$12,500")).toBeDefined();
    });
    expect(screen.getByText("$50/hr floor")).toBeDefined();

    // Respects initial ?tab=ghl query parameter
    const ghlTab = screen.getByRole("tab", { name: "GHL APIs" });
    expect(ghlTab.getAttribute("aria-selected")).toBe("true");

    // Switching tabs updates URL query and mounts target panel
    fireEvent.click(screen.getByRole("tab", { name: "RFP Builder" }));
    expect(navMocks.replace).toHaveBeenCalledWith("/workspace/tools?tab=rfp", {
      scroll: false,
    });
    expect(screen.getByTestId("rfp-panel-stub")).toBeDefined();

    // Child onOpenTab switches tabs cleanly
    fireEvent.click(screen.getByRole("button", { name: "Jump To Upwork" }));
    expect(navMocks.replace).toHaveBeenCalledWith(
      "/workspace/tools?tab=upwork",
      { scroll: false },
    );
    expect(screen.getByTestId("upwork-panel-stub")).toBeDefined();

    // Client role must NOT see Playbook Studio tab even if ?tab=playbooks is in URL
    expect(screen.queryByRole("tab", { name: "Playbook Studio" })).toBeNull();

    // Brand and punctuation hygiene: zero banned brand token, zero em dashes
    expect(container.textContent).not.toContain(BANNED_BRAND_TOKEN);
    expect(container.textContent).not.toContain("\u2014");
  });

  it("blocks ?tab=playbooks for client role and exposes Playbook Studio for internal staff", async () => {
    navMocks.search = "tab=playbooks";
    renderWithProviders(<ToolsHub />, "client");
    expect(screen.queryByRole("tab", { name: "Playbook Studio" })).toBeNull();
    expect(screen.queryByTestId("playbooks-panel-stub")).toBeNull();
    cleanup();

    navMocks.search = "tab=playbooks";
    renderWithProviders(<ToolsHub />, "admin");
    const playbooksTab = screen.getByRole("tab", { name: "Playbook Studio" });
    expect(playbooksTab.getAttribute("aria-selected")).toBe("true");
    expect(screen.getByTestId("playbooks-panel-stub")).toBeDefined();
  });
});

describe("LinkedInToolPanel (We-Connect replacement + LinkedIn Dev API v2)", () => {
  it("supports Setup Wizard, Live Post dry-run, 300-char connection warning, and Action Desk outcomes", async () => {
    const onNotify = rs.fn();
    const { container } = renderWithProviders(
      <LinkedInToolPanel onNotify={onNotify} />,
    );

    // Setup wizard displays exact redirect URI and masked secret (never plaintext)
    await waitFor(() => {
      expect(screen.getByText("(••••8899)")).toBeDefined();
    });
    const redirectInput = screen.getByLabelText<HTMLInputElement>(
      "Exact OAuth 2.0 Redirect URI",
    );
    expect(redirectInput.value).toBe(
      "https://momobot.needmomentum.com/api/tools/linkedin/callback",
    );

    // Copy Redirect URI works via clipboard utility
    fireEvent.click(
      screen.getByRole("button", { name: "Copy LinkedIn OAuth redirect URI" }),
    );
    await waitFor(() => {
      expect(clipboardMock.writeTextToClipboard).toHaveBeenCalledWith(
        "https://momobot.needmomentum.com/api/tools/linkedin/callback",
      );
    });

    // Live Post Publisher dry run
    fireEvent.change(screen.getByLabelText("Post Commentary"), {
      target: { value: "Launching MomoBot Tools Hub today." },
    });
    fireEvent.click(screen.getByRole("button", { name: "Dry Run" }));
    await waitFor(() => {
      expect(apiMocks.publishLinkedInPost).toHaveBeenCalledWith({
        commentary: "Launching MomoBot Tools Hub today.",
        visibility: "PUBLIC",
        dry_run: true,
      });
    });

    // Switch to Sequence Builder and verify 300-char connection request warning (U5)
    fireEvent.click(
      screen.getByRole("button", { name: "Sequences & Prospects" }),
    );
    const tplField = await screen.findByLabelText(
      /Message Template/i,
    );
    fireEvent.change(tplField, {
      target: { value: "A".repeat(315) },
    });
    expect(
      screen.getByText(/exceeds hard 300-character limit/i),
    ).toBeDefined();

    // Switch to Action Desk and verify review hash, suppression badge, and outcome action
    fireEvent.click(screen.getByRole("button", { name: /^Action Desk/i }));
    await waitFor(() => {
      expect(screen.getByText("Maya Chen")).toBeDefined();
      expect(screen.getByText("hash:a1b2c3d4e5f6")).toBeDefined();
      expect(screen.getByText("Permanently Suppressed")).toBeDefined();
    });

    // Stage Campaign button calls backend
    fireEvent.click(screen.getByRole("button", { name: "Stage Campaign" }));
    await waitFor(() => {
      expect(apiMocks.stageLinkedInCampaign).toHaveBeenCalledWith(
        "cmp_001",
        undefined,
      );
    });

    // Record Replied outcome inside Maya Chen's outcome button group
    const mayaOutcomes = screen.getByRole("group", {
      name: "Record outcome for Maya Chen",
    });
    fireEvent.click(within(mayaOutcomes).getByRole("button", { name: "Replied" }));
    await waitFor(() => {
      expect(apiMocks.recordLinkedInIntentOutcome).toHaveBeenCalledWith(
        "int_staged_1",
        "replied",
        undefined,
      );
    });

    // Push to GHL button works
    const pushButtons = screen.getAllByRole("button", { name: "Push to GHL" });
    fireEvent.click(pushButtons[0]!);
    await waitFor(() => {
      expect(apiMocks.pushLinkedInProspectToGhl).toHaveBeenCalledWith({
        prospect_id: "prs_01",
        tags: ["linkedin-outreach"],
      });
    });

    expect(container.textContent).not.toContain(BANNED_BRAND_TOKEN);
    expect(container.textContent).not.toContain("\u2014");
  });
});

describe("GhlToolPanel (GoHighLevel API v2 Hub)", () => {
  it("renders SSRF-pinned badge, masks token, blocks invalid location ID, syncs contact to LinkedIn, and dry-runs workflows", async () => {
    const onNotify = rs.fn();
    const { container } = renderWithProviders(
      <GhlToolPanel onNotify={onNotify} />,
    );

    // Status badge and masked PIT preview
    await waitFor(() => {
      expect(
        screen.getByText("services.leadconnectorhq.com · Version: 2021-07-28"),
      ).toBeDefined();
      expect(screen.getByText("(Stored: ••••9999)")).toBeDefined();
    });

    // Client-side guard blocks path-injection location ID
    const locationInput = screen.getByLabelText("Location ID");
    fireEvent.change(locationInput, { target: { value: "../evil-loc" } });
    fireEvent.click(screen.getByRole("button", { name: "Save GHL Vault" }));
    expect(
      screen.getByText(/Location ID must be 1 to 128 letters/i),
    ).toBeDefined();
    expect(apiMocks.updateGhlConfig).not.toHaveBeenCalled();

    // Valid contacts list + 1-click Send to LinkedIn Campaign
    await waitFor(() => {
      expect(screen.getByText("Jordan Taylor")).toBeDefined();
    });
    fireEvent.click(
      screen.getByRole("button", { name: "Send to LinkedIn Campaign" }),
    );
    await waitFor(() => {
      expect(apiMocks.importLinkedInProspects).toHaveBeenCalledWith("cmp_001", {
        prospects: [
          expect.objectContaining({
            full_name: "Jordan Taylor",
            email: "jordan@keystonehvac.example",
            ghl_contact_id: "cnt_101",
          }),
        ],
      });
    });

    // Workflows section defaults to dry-run enabled and calls triggerGhlWorkflow
    fireEvent.click(screen.getByRole("button", { name: "Workflows" }));
    await waitFor(() => {
      expect(screen.getByText("Speed To Lead Followup")).toBeDefined();
    });
    fireEvent.change(screen.getByLabelText("Contact ID"), {
      target: { value: "cnt_101" },
    });
    fireEvent.click(
      screen.getByRole("button", { name: "Run Workflow Dry-Run" }),
    );
    await waitFor(() => {
      expect(apiMocks.triggerGhlWorkflow).toHaveBeenCalledWith({
        workflow_id: "wf_01",
        contact_id: "cnt_101",
        dry_run: true,
      });
    });

    // Custom fields inspector renders semantic table
    fireEvent.click(screen.getByRole("button", { name: "Custom Fields" }));
    await waitFor(() => {
      expect(screen.getByText("LinkedIn Profile URL")).toBeDefined();
      expect(screen.getByText("contact.linkedin_profile_url")).toBeDefined();
    });

    expect(container.textContent).not.toContain(BANNED_BRAND_TOKEN);
    expect(container.textContent).not.toContain("\u2014");
  });
});
