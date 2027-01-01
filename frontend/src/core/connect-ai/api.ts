import { UnauthorizedError } from "@/core/api/errors";
import { fetch } from "@/core/api/fetcher";
import { getBackendBaseURL } from "@/core/config";

/** The one scope the Momo MCP server accepts. Read-only. */
export const MOMO_MCP_SCOPE = "clients:read";

/** Path of the Momo MCP endpoint on the gateway, relative to the site origin. */
export const MOMO_MCP_PATH = "/api/momo-mcp";

/** Placeholder shown in every snippet. The real secret is never put in one. */
export const TOKEN_PLACEHOLDER = "dfp_your_token_here";

export const EXPIRY_CHOICES_DAYS: readonly number[] = [30, 90, 365];
export const DEFAULT_EXPIRY_DAYS = 90;
export const MAX_TOKEN_NAME_LENGTH = 100;

export type ConnectToken = {
  id: string;
  name: string;
  scopes: string[];
  expires_at: string | null;
  last_used_at: string | null;
  created_at: string;
  revoked_at: string | null;
};

/** Create response. `token` is the show-once secret: hold it in memory only. */
export type CreatedConnectToken = Omit<
  ConnectToken,
  "last_used_at" | "revoked_at"
> & { token: string };

export type ConnectFailureKind =
  | "forbidden"
  | "invalid"
  | "unavailable"
  | "network"
  | "unknown";

export class ConnectRequestError extends Error {
  readonly kind: ConnectFailureKind;

  constructor(kind: ConnectFailureKind) {
    super(`Connect-your-AI request failed: ${kind}`);
    this.name = "ConnectRequestError";
    this.kind = kind;
  }
}

export function classifyConnectFailure(status: number): ConnectFailureKind {
  if (status === 401 || status === 403) return "forbidden";
  if (status === 400 || status === 422) return "invalid";
  if (status === 503) return "unavailable";
  return "unknown";
}

/** `https://<site>/api/momo-mcp` for the given site origin. */
export function buildMcpUrl(origin: string): string {
  return `${origin.replace(/\/+$/, "")}${MOMO_MCP_PATH}`;
}

/** Claude Desktop style `mcpServers` entry using the remote HTTP form. */
export function buildDesktopConfigSnippet(url: string): string {
  return JSON.stringify(
    {
      mcpServers: {
        momo: {
          type: "http",
          url,
          headers: { Authorization: `Bearer ${TOKEN_PLACEHOLDER}` },
        },
      },
    },
    null,
    2,
  );
}

/** The connection details any MCP client asks for. */
export function buildGenericClientSnippet(url: string): string {
  return [
    "Transport:  Streamable HTTP",
    `URL:        ${url}`,
    `Header:     Authorization: Bearer ${TOKEN_PLACEHOLDER}`,
  ].join("\n");
}

/** A curl call that lists Momo's tools. A 200 answer means the token works. */
export function buildCurlSnippet(url: string): string {
  return [
    `curl -sS ${url} \\`,
    `  -H "Authorization: Bearer ${TOKEN_PLACEHOLDER}" \\`,
    `  -H "Content-Type: application/json" \\`,
    `  -H "Accept: application/json, text/event-stream" \\`,
    `  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'`,
  ].join("\n");
}

async function send(path: string, init?: RequestInit): Promise<Response> {
  let response: Response;
  try {
    response = await fetch(`${getBackendBaseURL()}${path}`, init);
  } catch (error) {
    if (error instanceof UnauthorizedError) throw error;
    if (error instanceof DOMException && error.name === "AbortError") {
      throw error;
    }
    throw new ConnectRequestError("network");
  }
  if (!response.ok) {
    throw new ConnectRequestError(classifyConnectFailure(response.status));
  }
  return response;
}

/** Tokens that are neither revoked nor expired, newest first. */
export function activeTokens(
  tokens: readonly ConnectToken[],
  now: number = Date.now(),
): ConnectToken[] {
  return tokens
    .filter((token) => {
      if (token.revoked_at) return false;
      if (!token.expires_at) return true;
      const expires = new Date(token.expires_at).getTime();
      return Number.isNaN(expires) || expires > now;
    })
    .sort((a, b) => b.created_at.localeCompare(a.created_at));
}

export async function listConnectTokens(
  signal?: AbortSignal,
): Promise<ConnectToken[]> {
  const response = await send("/api/v1/auth/pats", { signal });
  return (await response.json()) as ConnectToken[];
}

export async function createConnectToken(
  input: { name: string; expiresInDays: number },
  signal?: AbortSignal,
): Promise<CreatedConnectToken> {
  const response = await send("/api/v1/auth/pats", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      name: input.name.trim(),
      scopes: [MOMO_MCP_SCOPE],
      expires_in_days: input.expiresInDays,
    }),
    signal,
  });
  return (await response.json()) as CreatedConnectToken;
}

export async function revokeConnectToken(
  id: string,
  signal?: AbortSignal,
): Promise<void> {
  await send(`/api/v1/auth/pats/${encodeURIComponent(id)}`, {
    method: "DELETE",
    signal,
  });
}
