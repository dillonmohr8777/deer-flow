import { afterEach, beforeEach, describe, expect, it, rs } from "@rstest/core";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";

const mocks = rs.hoisted(() => ({
  fetch: rs.fn(),
  copy: rs.fn(),
}));

rs.mock("@/core/api/fetcher", () => ({
  fetch: mocks.fetch,
  getCsrfHeaders: () => ({}),
  setLoggingOut: rs.fn(),
}));
rs.mock("@/core/clipboard", () => ({ writeTextToClipboard: mocks.copy }));
rs.mock("next/dynamic", () => ({ default: () => () => null }));
rs.mock("next/navigation", () => ({
  useRouter: () => ({ push: rs.fn(), replace: rs.fn(), refresh: rs.fn() }),
  usePathname: () => "/workspace",
}));

import { ConnectAiSettingsPage } from "@/components/workspace/settings/connect-ai-settings-page";
import { SettingsDialog } from "@/components/workspace/settings/settings-dialog";
import { AuthProvider } from "@/core/auth/AuthProvider";
import type { User } from "@/core/auth/types";
import { I18nProvider } from "@/core/i18n/context";
import { enUS } from "@/core/i18n/locales/en-US";

const t = enUS.settings.connectAi;
const SITE = "https://momo.example.test";
const SECRET = "dfp_TESTSECRET_0123456789abcdef";

type Pat = {
  id: string;
  name: string;
  scopes: string[];
  expires_at: string | null;
  last_used_at: string | null;
  created_at: string;
  revoked_at: string | null;
};

function pat(overrides: Partial<Pat>): Pat {
  return {
    id: "pat-1",
    name: "Laptop assistant",
    scopes: ["clients:read"],
    expires_at: "2027-03-01T00:00:00Z",
    last_used_at: "2026-12-04T09:30:00Z",
    created_at: "2026-12-01T10:00:00Z",
    revoked_at: null,
    ...overrides,
  };
}

function jsonResponse(status: number, body: unknown) {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  } as Response;
}

let tokens: Pat[];

function patCalls(method: string) {
  return mocks.fetch.mock.calls.filter(
    ([url, init]) =>
      typeof url === "string" &&
      url.includes("/api/v1/auth/pats") &&
      ((init as RequestInit | undefined)?.method ?? "GET") === method,
  ) as [string, RequestInit][];
}

function mount(role: User["system_role"] | null = "user") {
  return render(
    <I18nProvider initialLocale="en-US">
      <AuthProvider
        initialUser={
          role === null
            ? null
            : {
                id: "u1",
                email: "u@example.test",
                system_role: role,
                needs_setup: false,
              }
        }
      >
        <ConnectAiSettingsPage />
      </AuthProvider>
    </I18nProvider>,
  );
}

function setSiteUrl(url: string) {
  (
    window as unknown as { happyDOM: { setURL: (url: string) => void } }
  ).happyDOM.setURL(url);
}

async function createToken(name = "Desk assistant") {
  fireEvent.change(await screen.findByLabelText(t.nameLabel), {
    target: { value: name },
  });
  fireEvent.click(screen.getByRole("button", { name: t.submit }));
}

beforeEach(() => {
  setSiteUrl(`${SITE}/workspace`);
  tokens = [pat({})];
  mocks.fetch.mockReset();
  mocks.copy.mockReset();
  mocks.copy.mockResolvedValue(true);
  mocks.fetch.mockImplementation(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    if (!url.includes("/api/v1/auth/pats")) return jsonResponse(404, {});
    if (method === "POST") {
      const body = JSON.parse(init?.body as string) as { name: string };
      const created = pat({
        id: "pat-new",
        name: body.name,
        last_used_at: null,
        created_at: "2026-12-05T12:00:00Z",
      });
      tokens = [...tokens, created];
      return jsonResponse(201, {
        id: created.id,
        name: created.name,
        scopes: created.scopes,
        expires_at: created.expires_at,
        created_at: created.created_at,
        token: SECRET,
      });
    }
    if (method === "DELETE") {
      const id = decodeURIComponent(url.split("/pats/")[1] ?? "");
      tokens = tokens.filter((token) => token.id !== id);
      return jsonResponse(200, { message: "Token revoked" });
    }
    return jsonResponse(200, tokens);
  });
  window.localStorage.clear();
  window.sessionStorage.clear();
});

afterEach(() => {
  cleanup();
  rs.restoreAllMocks();
});

describe("ConnectAiSettingsPage token secret", () => {
  it("creates a clients:read token and shows the secret once", async () => {
    mount();
    await createToken("Desk assistant");

    const secretField = await screen.findByLabelText(t.secretLabel);
    expect((secretField as HTMLInputElement).value).toBe(SECRET);
    expect(screen.getByText(t.secretShownOnce)).toBeTruthy();

    const [url, init] = patCalls("POST")[0]!;
    expect(url).toContain("/api/v1/auth/pats");
    expect(JSON.parse(init.body as string)).toEqual({
      name: "Desk assistant",
      scopes: ["clients:read"],
      expires_in_days: 90,
    });
  });

  it("clears the secret when dismissed and never brings it back", async () => {
    const { unmount } = mount();
    await createToken();
    await screen.findByLabelText(t.secretLabel);

    fireEvent.click(screen.getByRole("button", { name: t.secretDone }));

    expect(screen.queryByLabelText(t.secretLabel)).toBeNull();
    expect(document.body.textContent).not.toContain(SECRET);

    // The refreshed token list never carries the secret either.
    await waitFor(() => expect(patCalls("GET").length).toBeGreaterThan(1));
    expect(document.body.textContent).not.toContain(SECRET);

    // A fresh mount (reopening the screen) cannot recover it.
    unmount();
    mount();
    await screen.findByText("Laptop assistant");
    expect(document.body.textContent).not.toContain(SECRET);
  });

  it("copies the secret and never writes it to storage or the console", async () => {
    const consoleSpies = (
      ["log", "info", "warn", "error", "debug"] as const
    ).map((method) =>
      rs.spyOn(console, method).mockImplementation(() => undefined),
    );
    mount();
    await createToken();
    await screen.findByLabelText(t.secretLabel);
    fireEvent.click(screen.getByRole("button", { name: t.copySecret }));

    await waitFor(() => expect(mocks.copy).toHaveBeenCalledWith(SECRET));
    expect(JSON.stringify({ ...window.localStorage })).not.toContain(SECRET);
    expect(JSON.stringify({ ...window.sessionStorage })).not.toContain(SECRET);
    for (const spy of consoleSpies) {
      expect(JSON.stringify(spy.mock.calls)).not.toContain(SECRET);
    }
  });

  it("shows a plain-language error and no secret when creation fails", async () => {
    mocks.fetch.mockImplementation(async (_url: string, init?: RequestInit) =>
      init?.method === "POST"
        ? jsonResponse(403, {})
        : jsonResponse(200, tokens),
    );
    mount();
    await createToken();
    expect((await screen.findByRole("alert")).textContent).toBe(
      t.errors.forbidden,
    );
    expect(screen.queryByLabelText(t.secretLabel)).toBeNull();
  });
});

describe("ConnectAiSettingsPage token list and revoke", () => {
  it("lists active tokens with created and last-used dates", async () => {
    tokens = [
      pat({ id: "a", name: "Laptop assistant" }),
      pat({ id: "b", name: "Never used", last_used_at: null }),
      pat({
        id: "c",
        name: "Already revoked",
        revoked_at: "2026-12-02T00:00:00Z",
      }),
    ];
    mount();
    const rows = await screen.findAllByTestId("connect-ai-token");
    expect(rows).toHaveLength(2);
    const text = rows.map((row) => row.textContent).join(" ");
    expect(text).toContain("Laptop assistant");
    expect(text).toContain(
      t.createdOn(new Date("2026-12-01T10:00:00Z").toLocaleDateString()),
    );
    expect(text).toContain(
      t.lastUsed(new Date("2026-12-04T09:30:00Z").toLocaleDateString()),
    );
    expect(text).toContain(t.neverUsed);
    expect(text).not.toContain("Already revoked");
  });

  it("asks for confirmation, then revokes and removes the token", async () => {
    mount();
    await screen.findByText("Laptop assistant");

    fireEvent.click(
      screen.getByRole("button", { name: `${t.revoke}: Laptop assistant` }),
    );
    const confirm = screen.getByRole("alertdialog");
    expect(
      within(confirm).getByText(t.revokeConfirm("Laptop assistant")),
    ).toBeTruthy();
    expect(patCalls("DELETE")).toHaveLength(0);

    fireEvent.click(
      within(confirm).getByRole("button", { name: t.revokeConfirmYes }),
    );

    await waitFor(() => expect(patCalls("DELETE")).toHaveLength(1));
    expect(patCalls("DELETE")[0]![0]).toContain("/api/v1/auth/pats/pat-1");
    await waitFor(() =>
      expect(screen.queryByText("Laptop assistant")).toBeNull(),
    );
    expect(screen.getByText(t.listEmpty)).toBeTruthy();
  });

  it("leaves the token alone when the confirmation is cancelled", async () => {
    mount();
    await screen.findByText("Laptop assistant");
    fireEvent.click(
      screen.getByRole("button", { name: `${t.revoke}: Laptop assistant` }),
    );
    fireEvent.click(screen.getByRole("button", { name: t.revokeCancel }));

    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(patCalls("DELETE")).toHaveLength(0);
    expect(screen.getByText("Laptop assistant")).toBeTruthy();
  });

  it("keeps the token and says so when the revoke fails", async () => {
    const base = mocks.fetch.getMockImplementation()!;
    mocks.fetch.mockImplementation(async (url: string, init?: RequestInit) =>
      init?.method === "DELETE" ? jsonResponse(503, {}) : base(url, init),
    );
    mount();
    await screen.findByText("Laptop assistant");
    fireEvent.click(
      screen.getByRole("button", { name: `${t.revoke}: Laptop assistant` }),
    );
    fireEvent.click(screen.getByRole("button", { name: t.revokeConfirmYes }));

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toBe(t.errors.unavailable);
    expect(screen.getByText("Laptop assistant")).toBeTruthy();
  });
});

describe("ConnectAiSettingsPage setup snippets", () => {
  it("builds every snippet from the site origin", async () => {
    mount();
    await screen.findByText("Laptop assistant");
    const expected = `${SITE}/api/momo-mcp`;
    const snippets = screen.getAllByTestId("connect-ai-snippet");
    expect(snippets).toHaveLength(3);
    for (const snippet of snippets) {
      expect(snippet.textContent).toContain(expected);
      expect(snippet.textContent).toContain("Bearer dfp_your_token_here");
    }
    expect(screen.getByText(t.setupIntro(expected))).toBeTruthy();
  });

  it("follows a different site origin", async () => {
    setSiteUrl("https://other.example.test/workspace");
    mount();
    await screen.findByText("Laptop assistant");
    for (const snippet of screen.getAllByTestId("connect-ai-snippet")) {
      expect(snippet.textContent).toContain(
        "https://other.example.test/api/momo-mcp",
      );
      expect(snippet.textContent).not.toContain(SITE);
    }
  });

  it("copies a snippet and states the warnings and the OAuth limit", async () => {
    mount();
    await screen.findByText("Laptop assistant");
    fireEvent.click(
      screen.getByRole("button", {
        name: `${t.copySnippet}: ${t.snippetCurlTitle}`,
      }),
    );
    await waitFor(() => expect(mocks.copy).toHaveBeenCalledTimes(1));
    expect(String(mocks.copy.mock.calls[0]![0])).toContain(
      `${SITE}/api/momo-mcp`,
    );
    expect(screen.getByText(t.warnings.password)).toBeTruthy();
    expect(screen.getByText(t.warnings.readOnly)).toBeTruthy();
    expect(screen.getByText(t.warnings.revoke)).toBeTruthy();
    expect(screen.getByText(t.oauthNote)).toBeTruthy();
  });
});

describe("ConnectAiSettingsPage by role", () => {
  it("renders nothing for a client and never asks for tokens", async () => {
    const { container } = mount("client");
    expect(container.textContent).toBe("");
    expect(mocks.fetch).not.toHaveBeenCalled();
  });

  it("renders nothing while the role is unresolved", () => {
    const { container } = mount(null);
    expect(container.textContent).toBe("");
    expect(mocks.fetch).not.toHaveBeenCalled();
  });

  it("is in the settings menu for staff and missing for a client", async () => {
    const dialog = (role: User["system_role"]) =>
      render(
        <I18nProvider initialLocale="en-US">
          <AuthProvider
            initialUser={{
              id: "u1",
              email: "u@example.test",
              system_role: role,
              needs_setup: false,
            }}
          >
            <SettingsDialog open />
          </AuthProvider>
        </I18nProvider>,
      );
    const labels = () =>
      Array.from(
        screen
          .getByRole("navigation", { name: enUS.settings.title })
          .querySelectorAll("button"),
      ).map((button) => button.textContent);

    const staff = dialog("user");
    await screen.findByRole("button", {
      name: enUS.settings.sections.appearance,
    });
    expect(labels()).toContain(enUS.settings.sections.connectAi);
    staff.unmount();

    dialog("client");
    await screen.findByRole("button", {
      name: enUS.settings.sections.appearance,
    });
    expect(labels()).not.toContain(enUS.settings.sections.connectAi);
  });
});
