import { afterEach, beforeEach, describe, expect, it, rs } from "@rstest/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import type { ReactNode } from "react";

import { SidebarProvider } from "@/components/ui/sidebar";
import { RoleRouteGuard } from "@/components/workspace/role-route-guard";
import { WorkspaceHeader } from "@/components/workspace/workspace-header";
import { WorkspaceNavChatList } from "@/components/workspace/workspace-nav-chat-list";
import { WorkspaceNavMenu } from "@/components/workspace/workspace-nav-menu";
import { AuthProvider } from "@/core/auth/AuthProvider";
import type { User } from "@/core/auth/types";
import { DEFAULT_LOCALE } from "@/core/i18n";
import { I18nProvider } from "@/core/i18n/context";

const mocks = rs.hoisted(() => ({
  pathname: "/workspace/chats",
  replace: rs.fn(),
  openSettings: rs.fn(),
  desk: false,
  internal: false,
  openai: false,
  crm: false,
  agents: true,
  brandKit: true,
  agentsLoading: false,
  agentName: "momobot-max",
}));

rs.mock("@/components/workspace/settings", () => ({
  useSettingsDialog: () => ({ openSettings: mocks.openSettings }),
}));

rs.mock("next/navigation", () => ({
  usePathname: () => mocks.pathname,
  useRouter: () => ({
    push: rs.fn(),
    replace: mocks.replace,
    refresh: rs.fn(),
  }),
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));
rs.mock("@/core/features", () => ({
  useDeskEnabled: () => ({ enabled: mocks.desk, isLoading: false }),
  useMomentumInternalEnabled: () => ({
    enabled: mocks.internal,
    isLoading: false,
  }),
  useOpenAIAgentsConfigured: () => ({
    configured: mocks.openai,
    isLoading: false,
  }),
  useCrmEnabled: () => ({ enabled: mocks.crm, isLoading: false }),
}));
// Mark every anchor next/link renders so a test can tell a client-routed link
// from a plain <a>.
rs.mock("next/link", () => ({
  default: ({
    href,
    children,
    ...rest
  }: {
    href: string;
    children: ReactNode;
  }) => (
    <a data-next-link="" href={href} {...rest}>
      {children}
    </a>
  ),
}));
rs.mock("@/core/agents/hooks", () => ({
  useAgentsApiEnabled: () => ({ enabled: mocks.agents, isLoading: false }),
  useAgents: () => ({
    agents: mocks.agentsLoading
      ? []
      : [{ name: mocks.agentName, builtin: false }],
    isLoading: mocks.agentsLoading,
  }),
}));
rs.mock("@/core/agents", () => ({
  useAgentsApiEnabled: () => ({ enabled: mocks.agents, isLoading: false }),
  useAgents: () => ({
    agents: mocks.agentsLoading
      ? []
      : [{ name: mocks.agentName, builtin: false }],
    isLoading: mocks.agentsLoading,
  }),
}));
rs.mock("@/core/board", () => ({ useBoardThreads: () => ({ data: [] }) }));
rs.mock("@/components/workspace/workspace-selector", () => ({
  WorkspaceSelector: () => null,
}));
rs.mock("@/core/momobot-brand", () => ({
  useBrandKit: () => ({ data: mocks.brandKit ? { agents: [] } : undefined }),
}));

function user(role: User["system_role"]): User {
  return { id: "u1", email: "u@example.test", system_role: role } as User;
}

function renderAs(role: User["system_role"], children: ReactNode) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <I18nProvider initialLocale={DEFAULT_LOCALE}>
        <AuthProvider initialUser={user(role)}>
          <SidebarProvider>{children}</SidebarProvider>
        </AuthProvider>
      </I18nProvider>
    </QueryClientProvider>,
  );
}

function hrefs(container: HTMLElement) {
  return [...container.querySelectorAll("a")].map((a) =>
    a.getAttribute("href"),
  );
}

beforeEach(() => {
  mocks.pathname = "/workspace/chats";
  mocks.replace.mockClear();
  mocks.openSettings.mockClear();
  mocks.desk = false;
  mocks.internal = false;
  mocks.openai = false;
  mocks.crm = false;
  mocks.agents = true;
  mocks.brandKit = true;
  mocks.agentsLoading = false;
  mocks.agentName = "momobot-max";
});
afterEach(cleanup);

describe("experience mode access", () => {
  it.each(["user", "admin", "exec"] as const)(
    "opens the existing mode settings directly for a %s",
    (role) => {
      renderAs(role, <WorkspaceNavMenu />);
      fireEvent.keyDown(
        screen.getByRole("button", { name: "Settings and more" }),
        {
          key: "Enter",
        },
      );
      fireEvent.click(
        screen.getByRole("menuitem", { name: "Easy / Medium / Hard" }),
      );
      expect(mocks.openSettings).toHaveBeenCalledWith("experience");
    },
  );

  it("keeps internal mode settings out of the client menu", () => {
    renderAs("client", <WorkspaceNavMenu />);
    fireEvent.keyDown(
      screen.getByRole("button", { name: "Settings and more" }),
      {
        key: "Enter",
      },
    );
    expect(
      screen.queryByRole("menuitem", { name: "Easy / Medium / Hard" }),
    ).toBeNull();
  });
});

describe("the client sidebar", () => {
  it("shows Control Panel, Client inbox, My report, Chats, Start Here, The Momo Daily, MomoBot Agents and About, and nothing internal", () => {
    // Even if the Gateway were to report every internal feature on.
    mocks.desk = true;
    mocks.internal = true;
    mocks.openai = true;
    const { container } = renderAs("client", <WorkspaceNavChatList />);
    expect(hrefs(container)).toEqual([
      "/workspace/control-panel",
      "/workspace/inbox",
      "/workspace/my-report",
      "/workspace/chats",
      "/workspace/tools",
      "/workspace/start-here",
      "/daily",
      "/workspace/lineup",
      "/workspace/about",
    ]);
    // The Momo Daily is part of the base subscription every client gets.
    expect(screen.getByText("The Momo Daily")).not.toBeNull();
    expect(screen.getByText("Control Panel")).not.toBeNull();
    expect(screen.getByText("Start Here / Academy")).not.toBeNull();
    for (const name of [
      "Approvals",
      "Reports & Leads",
      "Command Center",
      "OpenAI crew",
      "Workflows",
      "Browser research",
      "Agents",
      "Scheduled tasks",
      "Capability Center",
      "Board",
      "Team",
      "AI Academy",
    ]) {
      expect(screen.queryByText(name), name).toBeNull();
    }
  });

  it("drops the brand kit links when the server has none", () => {
    mocks.brandKit = false;
    const { container } = renderAs("client", <WorkspaceNavChatList />);
    expect(hrefs(container)).toEqual([
      "/workspace/control-panel",
      "/workspace/inbox",
      "/workspace/my-report",
      "/workspace/chats",
      "/workspace/tools",
      "/workspace/start-here",
      "/daily",
    ]);
  });

  it("keeps client entry neutral until agent discovery finishes", () => {
    mocks.agentsLoading = true;
    const { container, unmount } = renderAs("client", <WorkspaceHeader />);
    expect(hrefs(container)).toContain("/workspace/chats/new");
    expect(hrefs(container)).not.toContain(
      "/workspace/agents/momobot-max/chats/new",
    );
    unmount();
    mocks.agentsLoading = false;
    mocks.agentName = "dedicated-agent";
    const loaded = renderAs("client", <WorkspaceHeader />);
    expect(hrefs(loaded.container)).toContain(
      "/workspace/agents/dedicated-agent/chats/new",
    );
  });

  it("sends New chat and the logo to the chat with MomoBot Max", () => {
    const { container } = renderAs("client", <WorkspaceHeader />);
    const links = hrefs(container);
    expect(links).toContain("/workspace/agents/momobot-max/chats/new");
    expect(links).not.toContain("/workspace/command-center");
    expect(links).not.toContain("/workspace/chats/new");
  });
});

describe("the internal sidebar", () => {
  it.each(["admin", "exec", "user"] as const)(
    "keeps the short staff list for a %s",
    (role) => {
      const { container } = renderAs(role, <WorkspaceNavChatList />);
      const links = hrefs(container);
      for (const href of [
        "/workspace/control-panel",
        "/workspace/agents/momobot-max/chats/new",
        "/workspace/reports",
        "/workspace/tools",
        "/workspace/scheduled-tasks",
        "/workspace/chats",
        "/workspace/start-here",
        // Oct 24: everyone on the team approves their own sends here.
        "/workspace/approvals",
      ]) {
        expect(links, href).toContain(href);
      }
      // Oct 22: the Command Center and agents sit in the admin group.
      for (const href of ["/workspace/command-center", "/workspace/agents"]) {
        if (role === "admin") expect(links, href).toContain(href);
        else expect(links, href).not.toContain(href);
      }
    },
  );

  it("shows the Easy / Medium / Hard switch to every employee", () => {
    for (const role of ["admin", "exec", "user"] as const) {
      const { container, unmount } = renderAs(role, <WorkspaceNavChatList />);
      expect(container.querySelectorAll('[role="radio"]').length).toBe(3);
      unmount();
    }
  });

  it("starts a new chat the usual way and keeps the Command Center logo", () => {
    const { container } = renderAs("admin", <WorkspaceHeader />);
    const links = hrefs(container);
    expect(links).toContain("/workspace/chats/new");
    expect(links).toContain("/workspace/command-center");
  });
});

describe("the Growth link", () => {
  it.each(["admin", "exec", "user"] as const)(
    "stays hidden for a %s while the CRM flag is off",
    (role) => {
      const { container } = renderAs(role, <WorkspaceNavChatList />);
      expect(screen.queryByText("Growth")).toBeNull();
      expect(hrefs(container)).not.toContain("/crm/");
    },
  );

  it.each(["admin", "exec", "user"] as const)(
    "is a plain link to /crm/ for a %s when the CRM flag is on",
    (role) => {
      mocks.crm = true;
      const { container } = renderAs(role, <WorkspaceNavChatList />);
      const growth = screen.getByText("Growth").closest("a");
      expect(growth?.getAttribute("href")).toBe("/crm/");
      // /crm/ is served by the reverse proxy, not by Next.js, so it must be a
      // plain anchor (a full page load) and never a client-routed next/link.
      expect(growth?.hasAttribute("data-next-link")).toBe(false);
      expect(
        container
          .querySelector('a[href="/workspace/approvals"]')
          ?.hasAttribute("data-next-link"),
      ).toBe(true);
    },
  );

  it("never shows a client the Growth link, even with the CRM flag on", () => {
    mocks.crm = true;
    const { container } = renderAs("client", <WorkspaceNavChatList />);
    expect(screen.queryByText("Growth")).toBeNull();
    expect(hrefs(container)).not.toContain("/crm/");
  });
});

describe("opening an internal page directly", () => {
  it("shows a client a polite not available page with a way back", () => {
    mocks.pathname = "/workspace/command-center";
    renderAs(
      "client",
      <RoleRouteGuard>
        <p>Internal dashboard</p>
      </RoleRouteGuard>,
    );
    expect(screen.queryByText("Internal dashboard")).toBeNull();
    expect(screen.getByText("This page isn't available")).toBeDefined();
    const back = screen.getByRole("link", { name: "Back to chat" });
    expect(back.getAttribute("href")).toBe(
      "/workspace/agents/momobot-max/chats/new",
    );
  });

  it.each([
    "/workspace/control-panel",
    "/workspace/start-here",
    "/workspace/inbox",
    "/workspace/chats",
    "/workspace/chats/t-1",
    "/workspace/agents/momobot-max/chats/new",
    "/workspace/lineup",
    "/workspace/about",
    "/workspace/tools",
  ])("lets a client open %s", (path) => {
    mocks.pathname = path;
    renderAs(
      "client",
      <RoleRouteGuard>
        <p>Chat page</p>
      </RoleRouteGuard>,
    );
    expect(screen.getByText("Chat page")).toBeDefined();
    expect(mocks.replace).not.toHaveBeenCalled();
  });

  it("moves a client from a new default chat to the chat with MomoBot Max", () => {
    mocks.pathname = "/workspace/chats/new";
    renderAs(
      "client",
      <RoleRouteGuard>
        <p>Default chat</p>
      </RoleRouteGuard>,
    );
    expect(screen.queryByText("Default chat")).toBeNull();
    expect(mocks.replace).toHaveBeenCalledWith(
      "/workspace/agents/momobot-max/chats/new",
    );
  });

  it.each(["admin", "exec", "user"] as const)("never blocks a %s", (role) => {
    mocks.pathname = "/workspace/command-center";
    renderAs(
      role,
      <RoleRouteGuard>
        <p>Internal dashboard</p>
      </RoleRouteGuard>,
    );
    expect(screen.getByText("Internal dashboard")).toBeDefined();
  });
});
