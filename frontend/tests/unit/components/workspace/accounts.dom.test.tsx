import { afterEach, beforeEach, describe, expect, it, rs } from "@rstest/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import type { ReactNode } from "react";

import { Accounts } from "@/components/workspace/accounts/accounts";
import { ClientReport } from "@/components/workspace/accounts/client-report";

const mocks = rs.hoisted(() => ({
  fetch: rs.fn(),
  user: { id: "synthetic-am", system_role: "user" },
}));
rs.mock("@/core/api/fetcher", () => ({ fetch: mocks.fetch }));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: mocks.user }),
}));
rs.mock("@/core/workspaces/hooks", () => ({
  useWorkspaceSelection: () => ({ data: { active_workspace_id: "ws-agency" } }),
}));
rs.mock("@/core/config", () => ({ getBackendBaseURL: () => "" }));
rs.mock("@/core/static-mode", () => ({ isStaticWebsiteOnly: () => false }));
rs.mock("@/components/workspace/command-center/appearance-provider", () => ({
  useWorkspaceAppearance: () => ({ motionOn: false }),
}));
rs.mock("@/components/workspace/workspace-container", () => ({
  WorkspaceContainer: ({ children }: { children: ReactNode }) => (
    <div>{children}</div>
  ),
  WorkspaceBody: ({ children }: { children: ReactNode }) => (
    <div>{children}</div>
  ),
  WorkspaceHeader: () => null,
}));

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });

const clientRow = (id: string, name: string) => ({
  id,
  display_name: name,
  aliases: [],
  status: "active",
  email_domains: [],
  slack_channel_ids: [],
  registry_id: null,
  notes: "",
  created_at: "2026-12-01T00:00:00Z",
  updated_at: "2026-12-01T00:00:00Z",
  assignments: [],
  project_count: 0,
});

const summaryA = {
  client_id: "client-a",
  client_name: "Synthetic Alpha",
  period: "last_30d",
  window_start: null,
  window_end: null,
  report_state: "partial",
  totals: {
    total_leads: 3,
    forms: 1,
    calls: null,
    appointments: null,
    appointment_label: "Appointments",
  },
  sources: [{ name: "Google Ads", status: "connected", last_synced_at: null }],
  last_updated_at: new Date().toISOString(),
  highlights: ["3 verified leads in the last 30 days: 1 form fill."],
  generated_at: new Date().toISOString(),
};

const notSetUp = {
  ...summaryA,
  client_id: "client-c",
  client_name: "Synthetic Gamma",
  report_state: "not_set_up",
  totals: {
    total_leads: null,
    forms: null,
    calls: null,
    appointments: null,
    appointment_label: "Appointments",
  },
  sources: [],
  last_updated_at: null,
  highlights: ["Reporting is not set up yet for this account."],
};

function route(path: string, init?: RequestInit): Response {
  const method = init?.method ?? "GET";
  if (method === "GET" && path === "/api/clients?status=active") {
    return json({
      clients: [
        clientRow("client-c", "Synthetic Gamma"),
        clientRow("client-a", "Synthetic Alpha"),
      ],
    });
  }
  if (path.startsWith("/api/client-reports/client-a/summary")) {
    return json(summaryA);
  }
  if (path.startsWith("/api/client-reports/client-c/summary")) {
    return json(notSetUp);
  }
  if (path.startsWith("/api/engagements/")) return json({ detail: "x" }, 404);
  if (path === "/api/clients/client-a/agents") {
    return json({
      agents: [
        {
          client_id: "client-a",
          agent_name: "synthetic-alpha-max",
          display_name: null,
        },
      ],
    });
  }
  if (path.endsWith("/agents")) return json({ agents: [] });
  if (path === "/api/team/members") return json({ detail: "x" }, 404);
  if (method === "POST" && path === "/api/clients") {
    return json(clientRow("client-new", "Synthetic New"), 201);
  }
  if (method === "POST" && path === "/api/clients/client-new/assignments") {
    return json({ user_id: mocks.user.id, role: "account_manager" }, 201);
  }
  if (
    method === "POST" &&
    path === "/api/client-portal/customer-workspaces/invitations"
  ) {
    return json(
      {
        id: "inv-1",
        workspace_id: "ws-new",
        client_id: "client-new",
        token: "synthetic-token",
        expires_at: "2026-12-12T00:00:00Z",
        email: "owner@example.test",
        workspace_name: "Synthetic New",
      },
      201,
    );
  }
  if (path === "/api/client-portal/clients") {
    return json({
      workspace_id: "ws-a",
      clients: [{ id: "client-a", name: "Synthetic Alpha" }],
    });
  }
  return json({ detail: "unexpected" }, 500);
}

function renderWithQuery(node: ReactNode) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>{node}</QueryClientProvider>,
  );
}

type FetchCall = [string, RequestInit | undefined];
const fetchCalls = () => mocks.fetch.mock.calls as FetchCall[];
const calls = () =>
  fetchCalls().map(([url, init]) => `${init?.method ?? "GET"} ${url}`);

beforeEach(() => {
  mocks.user = { id: "synthetic-am", system_role: "user" };
  mocks.fetch.mockImplementation((url: string, init?: RequestInit) =>
    Promise.resolve(route(url, init)),
  );
});

afterEach(() => {
  cleanup();
  mocks.fetch.mockReset();
});

describe("account manager dashboard", () => {
  it("lists assigned clients with freshness, engagement and the detail panel", async () => {
    renderWithQuery(<Accounts />);
    const alpha = await screen.findByRole("button", {
      name: /Synthetic Alpha/,
    });
    expect(alpha.textContent).toContain("Engagement: Not set up yet");
    expect(alpha.textContent).toContain("Next call: Not set up yet");
    const gamma = screen.getByRole("button", { name: /Synthetic Gamma/ });
    await waitFor(() =>
      expect(gamma.textContent).toContain("Report: Not set up yet"),
    );
    // Sorted by name; the first client opens in the detail panel.
    expect(alpha.getAttribute("aria-current")).toBe("true");
    expect(
      await screen.findByText(
        "3 verified leads in the last 30 days: 1 form fill.",
      ),
    ).toBeTruthy();
    // Missing numbers read "Not available", never 0.
    expect(screen.getAllByText("Not available").length).toBe(2);
    const chat = await screen.findByRole("link", {
      name: "Chat with this client's agent",
    });
    await waitFor(() =>
      expect(chat.getAttribute("href")).toBe(
        "/workspace/agents/synthetic-alpha-max/chats/new",
      ),
    );
    expect(
      screen.getByText(/Weekly update preview: not set up yet/),
    ).toBeTruthy();
    // Account managers do not create clients; only admins see the wizard.
    expect(screen.queryByRole("button", { name: "New client" })).toBeNull();
    // Uses the role-aware active roster route, never the staff reports API.
    expect(calls()).toContain("GET /api/clients?status=active");
    expect(calls().some((call) => call.includes("/api/clients/mine"))).toBe(
      false,
    );
    expect(calls().some((call) => call.includes("/api/reports/"))).toBe(false);
  });

  it("resets the weekly update preview when switching between clients", async () => {
    const engagementA = {
      client_id: "client-a",
      signed_scope: { deliverables: [], signed: true },
      kickoff: { questions: [] },
      promises: [{ id: "p-1", status: "open" }],
      week_plan: [{ week: 1, starts_on: "2026-01-01", items: [] }],
      work_log: [],
      next_call: null,
      dashboard_url: null,
    };
    const engagementC = {
      ...engagementA,
      client_id: "client-c",
    };
    mocks.fetch.mockImplementation((url: string, init?: RequestInit) => {
      if (url === "/api/engagements/client-a") {
        return Promise.resolve(json(engagementA));
      }
      if (url === "/api/engagements/client-c") {
        return Promise.resolve(json(engagementC));
      }
      if (url.startsWith("/api/weekly-updates/client-a/preview")) {
        return Promise.resolve(
          json({
            subject: "Week 1 update for Synthetic Alpha",
            status_line: "Everything is on track.",
            bullets: ["Shipped week 1 milestone."],
            held: false,
            hold_reasons: [],
          }),
        );
      }
      return Promise.resolve(route(url, init));
    });

    renderWithQuery(<Accounts />);
    fireEvent.click(
      await screen.findByRole("button", { name: "Preview week 1 update" }),
    );
    expect(
      await screen.findByText("Week 1 update for Synthetic Alpha"),
    ).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: /Synthetic Gamma/ }));
    expect(
      screen.queryByLabelText("Weekly update preview"),
    ).toBeNull();
    expect(
      await screen.findByRole("button", { name: "Preview week 1 update" }),
    ).toBeTruthy();
    expect(
      calls().some((call) =>
        call.includes("/api/weekly-updates/client-c/preview"),
      ),
    ).toBe(false);
  });

  it("chains create, assign, connect and invite, and shows the link without emailing", async () => {
    mocks.user = { id: "synthetic-admin", system_role: "admin" };
    renderWithQuery(<Accounts />);
    fireEvent.click(await screen.findByRole("button", { name: "New client" }));
    fireEvent.click(screen.getByRole("button", { name: "Create client" }));
    expect(screen.getByText("Enter the client's name.")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Client name"), {
      target: { value: "Synthetic New" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Create client" }));
    fireEvent.click(await screen.findByRole("button", { name: "Assign me" }));
    // Connect links into the existing Composio and report connector flows.
    const apps = await screen.findByRole("link", {
      name: "Open connected apps",
    });
    expect(apps.getAttribute("href")).toBe("/workspace/capabilities");
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    fireEvent.change(screen.getByLabelText("Client contact email"), {
      target: { value: "owner@example.test" },
    });
    fireEvent.click(
      screen.getByRole("button", { name: "Create private link" }),
    );
    expect(await screen.findByText(/Nothing was emailed/)).toBeTruthy();
    expect(screen.getByText(/#token=synthetic-token$/)).toBeTruthy();

    const posts = fetchCalls().filter(([, init]) => init?.method === "POST");
    expect(posts.map(([url]) => url)).toEqual([
      "/api/clients",
      "/api/clients/client-new/assignments",
      "/api/client-portal/customer-workspaces/invitations",
    ]);
    expect(JSON.parse(posts[1]![1]!.body as string)).toEqual({
      user_id: "synthetic-admin",
      role: "account_manager",
    });
    expect(JSON.parse(posts[2]![1]!.body as string)).toEqual({
      client_id: "client-new",
      email: "owner@example.test",
      name: "Synthetic New",
    });
  });
});

describe("client report view", () => {
  it("reads only the client's own account and its summary", async () => {
    mocks.user = { id: "synthetic-contact", system_role: "client" };
    renderWithQuery(<ClientReport />);
    expect(
      await screen.findByRole("heading", { name: "Synthetic Alpha" }),
    ).toBeTruthy();
    expect(
      screen.getByText("3 verified leads in the last 30 days: 1 form fill."),
    ).toBeTruthy();
    expect(screen.getByText("Partial")).toBeTruthy();
    expect(calls()).toEqual([
      "GET /api/client-portal/clients",
      "GET /api/client-reports/client-a/summary?period=last_30d",
    ]);
  });
});
