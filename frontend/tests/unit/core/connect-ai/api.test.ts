import { describe, expect, it } from "@rstest/core";

import {
  activeTokens,
  buildCurlSnippet,
  buildDesktopConfigSnippet,
  buildGenericClientSnippet,
  buildMcpUrl,
  classifyConnectFailure,
  type ConnectToken,
  MOMO_MCP_SCOPE,
  TOKEN_PLACEHOLDER,
} from "@/core/connect-ai/api";

const ORIGIN = "https://momo.example.test";

function token(overrides: Partial<ConnectToken>): ConnectToken {
  return {
    id: "t1",
    name: "Laptop",
    scopes: [MOMO_MCP_SCOPE],
    expires_at: null,
    last_used_at: null,
    created_at: "2026-12-01T10:00:00Z",
    revoked_at: null,
    ...overrides,
  };
}

describe("buildMcpUrl", () => {
  it("joins the site origin and the MCP path", () => {
    expect(buildMcpUrl(ORIGIN)).toBe(`${ORIGIN}/api/momo-mcp`);
  });

  it("does not double a trailing slash", () => {
    expect(buildMcpUrl(`${ORIGIN}/`)).toBe(`${ORIGIN}/api/momo-mcp`);
  });
});

describe("setup snippets", () => {
  const url = buildMcpUrl(ORIGIN);

  it("put the site's MCP URL and the bearer header in the config JSON", () => {
    const parsed = JSON.parse(buildDesktopConfigSnippet(url)) as {
      mcpServers: {
        momo: { type: string; url: string; headers: Record<string, string> };
      };
    };
    expect(parsed.mcpServers.momo.url).toBe(url);
    expect(parsed.mcpServers.momo.type).toBe("http");
    expect(parsed.mcpServers.momo.headers.Authorization).toBe(
      `Bearer ${TOKEN_PLACEHOLDER}`,
    );
  });

  it("use the same URL in the generic and curl examples", () => {
    expect(buildGenericClientSnippet(url)).toContain(url);
    const curl = buildCurlSnippet(url);
    expect(curl).toContain(url);
    expect(curl).toContain('"method":"tools/list"');
    expect(curl).toContain(`Authorization: Bearer ${TOKEN_PLACEHOLDER}`);
  });

  it("never embed anything but the placeholder as the token", () => {
    for (const snippet of [
      buildDesktopConfigSnippet(url),
      buildGenericClientSnippet(url),
      buildCurlSnippet(url),
    ]) {
      expect(snippet).toContain(TOKEN_PLACEHOLDER);
    }
  });
});

describe("activeTokens", () => {
  const now = new Date("2026-12-05T12:00:00Z").getTime();

  it("drops revoked and expired tokens, keeps never-expiring ones", () => {
    const result = activeTokens(
      [
        token({ id: "live" }),
        token({ id: "revoked", revoked_at: "2026-12-02T00:00:00Z" }),
        token({ id: "expired", expires_at: "2026-12-04T00:00:00Z" }),
        token({ id: "future", expires_at: "2027-01-01T00:00:00Z" }),
      ],
      now,
    );
    expect(result.map((t) => t.id).sort()).toEqual(["future", "live"]);
  });

  it("lists the newest token first", () => {
    const result = activeTokens(
      [
        token({ id: "old", created_at: "2026-11-01T00:00:00Z" }),
        token({ id: "new", created_at: "2026-12-03T00:00:00Z" }),
      ],
      now,
    );
    expect(result.map((t) => t.id)).toEqual(["new", "old"]);
  });
});

describe("classifyConnectFailure", () => {
  it("maps statuses to the failure kinds the page words", () => {
    expect(classifyConnectFailure(401)).toBe("forbidden");
    expect(classifyConnectFailure(403)).toBe("forbidden");
    expect(classifyConnectFailure(400)).toBe("invalid");
    expect(classifyConnectFailure(422)).toBe("invalid");
    expect(classifyConnectFailure(503)).toBe("unavailable");
    expect(classifyConnectFailure(500)).toBe("unknown");
  });
});
