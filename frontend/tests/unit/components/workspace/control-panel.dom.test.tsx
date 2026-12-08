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

import { ControlPanelBody } from "@/components/workspace/control-panel/control-panel";
import {
  buildChatPromptHref,
  consumeOneTimeDraftPrompt,
  CREATE_SOMETHING_CARDS,
  parsePrefillPrompt,
} from "@/components/workspace/control-panel/control-panel-data";
import { AuthProvider } from "@/core/auth/AuthProvider";
import type { User } from "@/core/auth/types";

const workspaceState = rs.hoisted(() => ({
  active_workspace_id: "ws-amp",
  isLoading: false,
  workspaces: [
    { id: "ws-amp", name: "AI Marketing Philly", role: "owner" },
    { id: "ws-1", name: "Sandbox Workspace", role: "member" },
  ],
}));

const mockRouterPush = rs.hoisted(() => rs.fn());

rs.mock("next/navigation", () => ({
  useRouter: () => ({ push: mockRouterPush, replace: rs.fn(), refresh: rs.fn() }),
  usePathname: () => "/workspace/control-panel",
  useSearchParams: () => new URLSearchParams(),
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

rs.mock("@/core/agents/hooks", () => ({
  useAgents: () => ({
    agents: [{ name: "sandbox-agent", builtin: false }],
    isLoading: false,
  }),
}));

rs.mock("@/core/workspaces/hooks", () => ({
  useWorkspaceSelection: () => ({
    data: workspaceState.isLoading
      ? undefined
      : {
          active_workspace_id: workspaceState.active_workspace_id,
          workspaces: workspaceState.workspaces,
        },
    isLoading: workspaceState.isLoading,
    busy: false,
    error: null,
    selectWorkspace: rs.fn(),
  }),
}));

type MockFetchResponse = {
  ok: boolean;
  status: number;
  json: () => Promise<unknown>;
};

const mockApiFetch = rs.hoisted(() =>
  rs.fn(
    async (url: string, _init?: RequestInit): Promise<MockFetchResponse> => {
      if (url.includes("/api/client-portal/clients")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            workspace_id: workspaceState.active_workspace_id,
            clients: [],
          }),
        };
      }
      return {
        ok: true,
        status: 200,
        json: async () => ({ threads: [], has_more: false }),
      };
    },
  ),
);

rs.mock("@/core/api/fetcher", () => ({
  fetch: mockApiFetch,
  redirectOnUnauthorized: rs.fn(),
  setLoggingOut: rs.fn(),
}));

function renderControlPanel(role: User["system_role"] = "client") {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <AuthProvider
        initialUser={
          { id: "u-cp", email: "fixture-owner", system_role: role } as User
        }
      >
        <ControlPanelBody />
      </AuthProvider>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  workspaceState.active_workspace_id = "ws-amp";
  workspaceState.isLoading = false;
  window.localStorage.clear();
  mockApiFetch.mockClear();
  mockApiFetch.mockImplementation(async (url: string) => {
    if (url.includes("/api/client-portal/clients")) {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          workspace_id: workspaceState.active_workspace_id,
          clients: [],
        }),
      };
    }
    return {
      ok: true,
      status: 200,
      json: async () => ({ threads: [], has_more: false }),
    };
  });
});

afterEach(cleanup);

describe("Client Control Panel", () => {
  it("renders the AI Marketing Philly workspace header, summary strip, Start Here shortcut, and all 7 Create Something cards", () => {
    renderControlPanel("client");

    expect(screen.getByRole("heading", { name: "Control Panel" })).toBeTruthy();
    expect(screen.getByText("AI Marketing Philly")).toBeTruthy();

    const summary = screen.getByTestId("control-panel-summary");
    expect(within(summary).getByText("0 / 5")).toBeTruthy();
    expect(within(summary).getByText("0 / 5 lessons")).toBeTruthy();
    expect(within(summary).getByText("Status unknown")).toBeTruthy();
    expect(within(summary).queryByText(/channels ready/i)).toBeNull();
    expect(within(summary).queryByText(/0 \/ 6 connected/i)).toBeNull();
    const academyLink = within(summary).getByRole("link", {
      name: /Open Start Here \/ Academy/i,
    });
    expect(academyLink.getAttribute("href")).toBe("/workspace/start-here");

    const createGrid = screen.getByTestId("create-something-grid");
    for (const card of CREATE_SOMETHING_CARDS) {
      expect(within(createGrid).getByText(card.title)).toBeTruthy();
    }

    const startLinks = screen.getAllByRole("link", { name: /Start in Chat/i });
    expect(startLinks.length).toBe(7);
    expect(startLinks[0]?.getAttribute("href")).toContain(
      "/workspace/agents/sandbox-agent/chats/new?prompt=",
    );
  });

  it("renders all 4 portal tabs, updates the progress ring, and shows honest empty/readiness states", () => {
    renderControlPanel("client");

    expect(
      screen.getByRole("tab", { name: /Kickoff & Roadmap/i }),
    ).toBeTruthy();
    expect(
      screen.getByRole("tab", { name: /Weekly Plan & Approvals/i }),
    ).toBeTruthy();
    expect(
      screen.getByRole("tab", { name: /Meetings & Action Plans/i }),
    ).toBeTruthy();
    expect(
      screen.getByRole("tab", { name: /Results & Reporting/i }),
    ).toBeTruthy();

    // Check off Day-1 item and verify both checklist counter and ring update
    const firstCheck = screen.getByRole("checkbox", {
      name: "Complete your Business Profile",
    });
    expect(firstCheck.getAttribute("aria-checked")).toBe("false");
    fireEvent.click(firstCheck);
    expect(firstCheck.getAttribute("aria-checked")).toBe("true");
    expect(screen.getByText("1 of 5 done")).toBeTruthy();
    expect(screen.getByText("20%")).toBeTruthy();

    // Switch to Meetings & Action Plans
    const meetingsTab = screen.getByRole("tab", {
      name: /Meetings & Action Plans/i,
    });
    fireEvent.mouseDown(meetingsTab);
    fireEvent.click(meetingsTab);
    expect(
      screen.getByText("Connect Fireflies or upload call notes"),
    ).toBeTruthy();

    // Switch to Results & Reporting (clients get Client Inbox, never staff-only /workspace/reports)
    const reportingTab = screen.getByRole("tab", {
      name: /Results & Reporting/i,
    });
    fireEvent.mouseDown(reportingTab);
    fireEvent.click(reportingTab);
    const reportingPanel = screen.getByRole("tabpanel");
    const clientInboxLink = within(reportingPanel).getByRole("link", {
      name: /Open Client Inbox/i,
    });
    expect(clientInboxLink.getAttribute("href")).toBe("/workspace/inbox");
    expect(
      within(reportingPanel).queryByRole("link", {
        name: /Open Reports & Leads/i,
      }),
    ).toBeNull();

    for (const channel of [
      "Google Ads",
      "GA4",
      "Search Console",
      "Meta Ads",
      "WhatConverts",
      "Google Business Profile",
      "Buffer",
    ]) {
      expect(screen.getByText(channel)).toBeTruthy();
    }
  });

  it("hydrates live Buffer and Google Business Profile status for workspace members", async () => {
    mockApiFetch.mockImplementation(async (url: string) => {
      if (url.includes("/api/publishing/status")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            workspace_id: "ws-amp",
            buffer: {
              configured: true,
              reachable: true,
              dry_run: true,
              workspace_bound: true,
              bound_channel_ids: ["ch-1"],
              channels: [
                {
                  id: "ch-1",
                  service: "linkedin",
                  name: "acme-co",
                  display_name: "Acme Co",
                  is_queue_paused: false,
                },
              ],
            },
            gbp: {
              configured: true,
              reachable: true,
              dry_run: false,
              workspace_bound: true,
              bound_location_names: ["accounts/100001/locations/200001"],
              locations: [
                {
                  name: "accounts/100001/locations/200001",
                  location_id: "200001",
                  title: "Acme Services",
                },
              ],
            },
          }),
        };
      }
      if (url.includes("/api/client-portal/clients")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({ workspace_id: "ws-amp", clients: [] }),
        };
      }
      return {
        ok: true,
        status: 200,
        json: async () => ({ threads: [], has_more: false }),
      };
    });

    renderControlPanel("user");

    const summary = screen.getByTestId("control-panel-summary");
    await waitFor(() => {
      expect(
        within(summary).getByText("1 publishing live · 1 dry-run ready"),
      ).toBeTruthy();
    });

    const reportingTab = screen.getByRole("tab", {
      name: /Results & Reporting/i,
    });
    fireEvent.mouseDown(reportingTab);
    fireEvent.click(reportingTab);

    expect(screen.getByText("Connected (Dry run)")).toBeTruthy();
    expect(screen.getByText("Connected")).toBeTruthy();
    expect(screen.getByText(/Bound channels: linkedin: Acme Co/)).toBeTruthy();
    expect(screen.getByText(/Bound location: Acme Services/)).toBeTruthy();
  });

  it("exposes /workspace/reports shortcut to staff users on Results & Reporting tab", () => {
    renderControlPanel("admin");
    const reportingTab = screen.getByRole("tab", {
      name: /Results & Reporting/i,
    });
    fireEvent.mouseDown(reportingTab);
    fireEvent.click(reportingTab);
    const reportsLink = screen.getByRole("link", {
      name: /Open Reports & Leads/i,
    });
    expect(reportsLink.getAttribute("href")).toBe("/workspace/reports");
  });

  it("builds bounded chat prompt URLs cleanly for clients and staff", () => {
    expect(
      buildChatPromptHref({
        isClient: false,
        agents: [],
        prompt: "Build my page",
      }),
    ).toBe("/workspace/chats/new?prompt=Build%20my%20page");
    expect(
      buildChatPromptHref({
        isClient: true,
        agents: [{ name: "my-agent", builtin: false }],
        prompt: "Hello",
      }),
    ).toBe("/workspace/agents/my-agent/chats/new?prompt=Hello");
    expect(
      buildChatPromptHref({
        isClient: true,
        agents: [],
        agentsLoading: true,
        prompt: "Hello",
      }),
    ).toBe("/workspace/chats/new?prompt=Hello");
    expect(parsePrefillPrompt("   ")).toBeUndefined();
    expect(parsePrefillPrompt("Draft an article")).toBe("Draft an article");
  });

  it("counts and displays running deliverables scoped to the selected workspace header", async () => {
    mockApiFetch.mockImplementation(async (url: string, init?: RequestInit) => {
      const headers = (init?.headers ?? {}) as Record<string, string>;
      expect(headers["X-Portal-Workspace"]).toBe("ws-amp");
      if (url.includes("/api/client-portal/clients")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({ workspace_id: "ws-amp", clients: [] }),
        };
      }
      if (url.includes("state=pending")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            threads: [
              { id: "t-run", subject: "Homepage refresh", state: "running" },
            ],
            has_more: false,
          }),
        };
      }
      return {
        ok: true,
        status: 200,
        json: async () => ({
          threads: [
            { id: "t-app", subject: "Weekly GBP pack", state: "needs_approval" },
          ],
          has_more: false,
        }),
      };
    });

    renderControlPanel("client");

    const summary = screen.getByTestId("control-panel-summary");
    await waitFor(() => {
      expect(within(summary).getByText("2 active")).toBeTruthy();
    });

    const weeklyTab = screen.getByRole("tab", {
      name: /Weekly Plan & Approvals/i,
    });
    fireEvent.mouseDown(weeklyTab);
    fireEvent.click(weeklyTab);

    expect(screen.getByText("Homepage refresh")).toBeTruthy();
    expect(screen.getByText("Momo is working")).toBeTruthy();
    expect(screen.getByText("Weekly GBP pack")).toBeTruthy();
    expect(screen.getByText("Needs approval")).toBeTruthy();
  });

  it("shows an unavailable error state with Retry instead of None queued when portal requests fail", async () => {
    let fail = true;
    mockApiFetch.mockImplementation(async (url: string) => {
      if (fail) {
        return { ok: false, status: 503, json: async () => ({}) };
      }
      if (url.includes("/api/client-portal/clients")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({ workspace_id: "ws-amp", clients: [] }),
        };
      }
      return {
        ok: true,
        status: 200,
        json: async () => ({ threads: [], has_more: false }),
      };
    });

    renderControlPanel("client");

    const summary = screen.getByTestId("control-panel-summary");
    await waitFor(() => {
      expect(within(summary).getByText("Unavailable")).toBeTruthy();
    });
    expect(within(summary).queryByText("None queued")).toBeNull();

    const weeklyTab = screen.getByRole("tab", {
      name: /Weekly Plan & Approvals/i,
    });
    fireEvent.mouseDown(weeklyTab);
    fireEvent.click(weeklyTab);
    expect(screen.getByTestId("deliverables-error-state")).toBeTruthy();
    expect(
      screen.getByText("Unable to load active deliverables"),
    ).toBeTruthy();

    fail = false;
    fireEvent.click(screen.getByRole("button", { name: /^Retry$/i }));
    await waitFor(() => {
      expect(within(summary).getByText("None queued")).toBeTruthy();
    });
  });

  it("keeps checklist and action-item controls disabled until workspace scope resolves", () => {
    workspaceState.isLoading = true;
    renderControlPanel("client");

    const firstCheck = screen.getByRole("checkbox", {
      name: "Complete your Business Profile",
    });
    expect(firstCheck.hasAttribute("disabled")).toBe(true);
    fireEvent.click(firstCheck);
    expect(window.localStorage.length).toBe(0);
  });

  it("distinguishes dry-run publishing readiness from live publishing in summary tile", async () => {
    mockApiFetch.mockImplementation(async (url: string) => {
      if (url.includes("/api/publishing/status")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            workspace_id: "ws-amp",
            buffer: {
              configured: true,
              reachable: true,
              dry_run: true,
              workspace_bound: true,
              bound_channel_ids: ["ch-1"],
              channels: [
                {
                  id: "ch-1",
                  service: "linkedin",
                  name: "Demo",
                  display_name: "Demo Co",
                  is_queue_paused: false,
                },
              ],
              missing_bound_channel_ids: [],
              account_channel_count: 1,
              error: null,
            },
            gbp: {
              configured: true,
              reachable: true,
              dry_run: true,
              workspace_bound: true,
              bound_location_names: ["accounts/1/locations/2"],
              locations: [
                {
                  name: "accounts/1/locations/2",
                  title: "Demo Co",
                  store_code: null,
                  website_uri: null,
                  primary_category: null,
                  address: null,
                },
              ],
              missing_bound_location_names: [],
              account_location_count: 1,
              error: null,
            },
          }),
        };
      }
      if (url.includes("/api/client-portal/clients")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({ workspace_id: "ws-amp", clients: [] }),
        };
      }
      return {
        ok: true,
        status: 200,
        json: async () => ({ threads: [], has_more: false }),
      };
    });

    renderControlPanel("admin");
    const summary = screen.getByTestId("control-panel-summary");
    await waitFor(() => {
      expect(within(summary).getByText("2 / 2 dry-run ready")).toBeTruthy();
    });
    expect(within(summary).queryByText("2 / 2 publishing live")).toBeNull();
  });

  it("hydrates Fireflies synced calls and imports extracted action items in one click", async () => {
    mockApiFetch.mockImplementation(async (url: string) => {
      if (url.includes("/api/meetings/fireflies")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            workspace_id: "ws-amp",
            configured: true,
            reachable: true,
            workspace_bound: true,
            keywords: ["Demo Co"],
            meetings: [
              {
                id: "ff-demo-1",
                title: "Demo Co Weekly Sync",
                date_iso: "2026-11-24T19:00:00Z",
                duration_minutes: 34,
                transcript_url: "https://app.fireflies.ai/view/ff-demo-1",
                participants: ["owner@example.com"],
                short_summary: "Aligned on weekly GBP post cadence.",
                action_items: ["Publish weekly GBP post", "Review spring offer"],
                keywords: ["GBP"],
              },
            ],
            error: null,
          }),
        };
      }
      if (url.includes("/api/client-portal/clients")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({ workspace_id: "ws-amp", clients: [] }),
        };
      }
      return {
        ok: true,
        status: 200,
        json: async () => ({ threads: [], has_more: false }),
      };
    });

    renderControlPanel("user");

    const meetingsTab = screen.getByRole("tab", {
      name: /Meetings & Action Plans/i,
    });
    fireEvent.mouseDown(meetingsTab);
    fireEvent.click(meetingsTab);

    await waitFor(() => {
      expect(screen.getByText("Fireflies (1 synced)")).toBeTruthy();
    });
    expect(screen.getByText("Demo Co Weekly Sync")).toBeTruthy();
    expect(screen.getByText("Aligned on weekly GBP post cadence.")).toBeTruthy();

    fireEvent.click(
      screen.getByRole("button", { name: "Import action items" }),
    );
    expect(screen.getByText("Publish weekly GBP post")).toBeTruthy();
    expect(screen.getByText("Review spring offer")).toBeTruthy();
  });

  it("shows unavailable state and error when bound Fireflies sync is unreachable", async () => {
    mockApiFetch.mockImplementation(async (url: string) => {
      if (url.includes("/api/meetings/fireflies")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            workspace_id: "ws-amp",
            configured: true,
            reachable: false,
            workspace_bound: true,
            meetings: [],
            error: "Fireflies API returned HTTP 503",
          }),
        };
      }
      if (url.includes("/api/client-portal/clients")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({ workspace_id: "ws-amp", clients: [] }),
        };
      }
      return {
        ok: true,
        status: 200,
        json: async () => ({ threads: [], has_more: false }),
      };
    });

    renderControlPanel("user");

    const meetingsTab = screen.getByRole("tab", {
      name: /Meetings & Action Plans/i,
    });
    fireEvent.mouseDown(meetingsTab);
    fireEvent.click(meetingsTab);

    await waitFor(() => {
      expect(screen.getByText("Fireflies unavailable")).toBeTruthy();
    });
    expect(screen.getByText("Fireflies sync unavailable")).toBeTruthy();
    expect(screen.getByText("Fireflies API returned HTTP 503")).toBeTruthy();
    expect(screen.queryByText(/bind workspace/i)).toBeNull();
  });

  it("shows GBP as connected via Buffer when Buffer holds a googlebusiness channel and direct GBP is not configured", async () => {
    mockApiFetch.mockImplementation(async (url: string) => {
      if (url.includes("/api/publishing/status")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            workspace_id: "ws-amp",
            gbp_effective_mode: "buffer_drafts_ready",
            gbp_owner_summary:
              "Google Business Profile (Example Home Services) is connected via Buffer for approval-gated drafts.",
            browser_control_available: true,
            buffer: {
              configured: true,
              reachable: true,
              dry_run: false,
              workspace_bound: true,
              bound_channel_ids: ["ch-gbp"],
              channels: [
                {
                  id: "ch-gbp",
                  service: "googlebusiness",
                  name: "Example Home Services",
                  display_name: "Example Home Services",
                  is_queue_paused: false,
                },
              ],
              missing_bound_channel_ids: [],
              account_channel_count: 1,
              error: null,
            },
            gbp: {
              configured: false,
              reachable: false,
              dry_run: true,
              workspace_bound: false,
              bound_location_names: [],
              locations: [],
              account_count: null,
              error: null,
            },
          }),
        };
      }
      if (url.includes("/api/client-portal/clients")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({ workspace_id: "ws-amp", clients: [] }),
        };
      }
      return {
        ok: true,
        status: 200,
        json: async () => ({ threads: [], has_more: false }),
      };
    });

    renderControlPanel("admin");
    const reportingTab = screen.getByRole("tab", {
      name: /Results & Reporting/i,
    });
    fireEvent.mouseDown(reportingTab);
    fireEvent.click(reportingTab);

    await waitFor(() => {
      expect(
        screen.getByText("Connected via Buffer (Drafts ready)"),
      ).toBeTruthy();
    });
    expect(screen.queryByText("Not configured")).toBeNull();
  });

  it("still shows GBP as connected via Buffer when direct GBP is configured but unreachable or in dry-run", async () => {
    for (const gbpState of [
      {
        configured: true,
        reachable: false,
        dry_run: false,
        workspace_bound: true,
        bound_location_names: ["accounts/100001/locations/200002"],
        locations: [],
        account_count: 1,
        error: "Google API returned HTTP 503",
      },
      {
        configured: true,
        reachable: true,
        dry_run: true,
        workspace_bound: true,
        bound_location_names: ["accounts/100001/locations/200002"],
        locations: [{ name: "accounts/100001/locations/200002", location_id: "200002", title: "Example Home Services" }],
        account_count: 1,
        error: null,
      },
    ]) {
      mockApiFetch.mockImplementation(async (url: string) => {
        if (url.includes("/api/publishing/status")) {
          return {
            ok: true,
            status: 200,
            json: async () => ({
              workspace_id: "ws-amp",
              gbp_effective_mode: "buffer_drafts_ready",
              gbp_owner_summary:
                "Google Business Profile (Example Home Services) is connected via Buffer for approval-gated drafts.",
              browser_control_available: false,
              buffer: {
                configured: true,
                reachable: true,
                dry_run: false,
                workspace_bound: true,
                bound_channel_ids: ["ch-gbp"],
                channels: [
                  {
                    id: "ch-gbp",
                    service: "googlebusiness",
                    name: "Example Home Services",
                    display_name: "Example Home Services",
                    is_queue_paused: false,
                  },
                ],
                missing_bound_channel_ids: [],
                account_channel_count: 1,
                error: null,
              },
              gbp: gbpState,
            }),
          };
        }
        if (url.includes("/api/client-portal/clients")) {
          return {
            ok: true,
            status: 200,
            json: async () => ({ workspace_id: "ws-amp", clients: [] }),
          };
        }
        return {
          ok: true,
          status: 200,
          json: async () => ({ threads: [], has_more: false }),
        };
      });

      const view = renderControlPanel("admin");
      const reportingTab = screen.getByRole("tab", {
        name: /Results & Reporting/i,
      });
      fireEvent.mouseDown(reportingTab);
      fireEvent.click(reportingTab);

      await waitFor(() => {
        expect(
          screen.getByText("Connected via Buffer (Drafts ready)"),
        ).toBeTruthy();
      });
      expect(screen.queryByText("Unavailable")).toBeNull();
      view.unmount();
    }
  });

  it("opens Guided Account Manager intake and passes context via one-time sessionStorage draft without leaking it into the URL", async () => {
    mockRouterPush.mockClear();
    window.sessionStorage.clear();
    renderControlPanel("admin");

    fireEvent.click(
      screen.getByRole("button", { name: /Guided Account Manager/i }),
    );
    const panel = screen.getByTestId("guided-am-intake-panel");
    expect(panel).toBeTruthy();

    fireEvent.click(within(panel).getByRole("button", { name: "Domain Name" }));
    fireEvent.click(
      within(panel).getByRole("button", {
        name: /Sprint 2: Website & Domain Launch/i,
      }),
    );

    fireEvent.click(
      within(panel).getByRole("button", {
        name: /Start Focused Sprint in Chat/i,
      }),
    );

    expect(mockRouterPush).toHaveBeenCalledTimes(1);
    const pushedUrl = String(mockRouterPush.mock.calls[0]?.[0] ?? "");
    const decodedUrl = decodeURIComponent(pushedUrl);
    expect(decodedUrl).not.toContain("AI Marketing Philly");
    expect(decodedUrl).not.toContain("Domain Name");
    expect(pushedUrl).toMatch(/\?draft=[a-z0-9-]{8,64}$/);

    const draftKey = new URLSearchParams(pushedUrl.split("?")[1] ?? "").get(
      "draft",
    );
    const consumed = consumeOneTimeDraftPrompt(draftKey);
    expect(consumed).toContain("Domain Name");
    expect(consumed).toContain("Sprint 2: Website & Domain Launch");
    expect(consumed).toContain(
      "Do not jump ahead to GA4, Google Tag Manager, Search Console, or Google Ads yet.",
    );
    // One-time read: second read must return undefined
    expect(consumeOneTimeDraftPrompt(draftKey)).toBeUndefined();
  });

  it("stops navigation and shows an error when sessionStorage fails during guided intake handoff", () => {
    mockRouterPush.mockClear();
    const setItemSpy = rs
      .spyOn(window.sessionStorage, "setItem")
      .mockImplementation(() => {
        throw new DOMException("Quota exceeded", "QuotaExceededError");
      });
    try {
      renderControlPanel("admin");
      fireEvent.click(
        screen.getByRole("button", { name: /Guided Account Manager/i }),
      );
      const panel = screen.getByTestId("guided-am-intake-panel");
      fireEvent.click(
        within(panel).getByRole("button", {
          name: /Start Focused Sprint in Chat/i,
        }),
      );
      expect(mockRouterPush).not.toHaveBeenCalled();
      expect(screen.getByTestId("guided-intake-storage-error")).toBeTruthy();
    } finally {
      setItemSpy.mockRestore();
    }
  });

  it("does not report an unbound Buffer GBP channel as connected when backend says not_connected", async () => {
    mockApiFetch.mockImplementation(async (url: string) => {
      if (url.includes("/api/publishing/status")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            workspace_id: "ws-amp",
            gbp_effective_mode: "not_connected",
            gbp_owner_summary: "Google Business Profile is not connected yet.",
            browser_control_available: false,
            buffer: {
              configured: true,
              reachable: true,
              dry_run: false,
              workspace_bound: true,
              bound_channel_ids: ["ch-facebook"],
              channels: [
                {
                  id: "ch-gbp",
                  service: "googlebusiness",
                  name: "Unbound Brand",
                  display_name: "Unbound Brand",
                  is_queue_paused: false,
                },
              ],
              missing_bound_channel_ids: [],
              account_channel_count: 2,
              error: null,
            },
            gbp: {
              configured: false,
              reachable: false,
              dry_run: true,
              workspace_bound: false,
              bound_location_names: [],
              locations: [],
              account_count: null,
              error: null,
            },
          }),
        };
      }
      if (url.includes("/api/client-portal/clients")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({ workspace_id: "ws-amp", clients: [] }),
        };
      }
      return {
        ok: true,
        status: 200,
        json: async () => ({ threads: [], has_more: false }),
      };
    });

    renderControlPanel("admin");
    const reportingTab = screen.getByRole("tab", {
      name: /Results & Reporting/i,
    });
    fireEvent.mouseDown(reportingTab);
    fireEvent.click(reportingTab);

    await waitFor(() => {
      expect(screen.getByText("Not configured")).toBeTruthy();
    });
    expect(screen.queryByText(/Connected via Buffer/i)).toBeNull();
  });
});
