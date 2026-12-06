"use client";

import { CheckIcon, CopyIcon, TriangleAlertIcon } from "lucide-react";
import { useCallback, useEffect, useId, useState } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { UnauthorizedError } from "@/core/api/errors";
import { useIsClient, useIsRoleUnresolved } from "@/core/auth/AuthProvider";
import { writeTextToClipboard } from "@/core/clipboard";
import {
  activeTokens,
  buildCurlSnippet,
  buildDesktopConfigSnippet,
  buildGenericClientSnippet,
  buildMcpUrl,
  type ConnectFailureKind,
  ConnectRequestError,
  type ConnectToken,
  createConnectToken,
  DEFAULT_EXPIRY_DAYS,
  EXPIRY_CHOICES_DAYS,
  listConnectTokens,
  MAX_TOKEN_NAME_LENGTH,
  revokeConnectToken,
} from "@/core/connect-ai/api";
import { useI18n } from "@/core/i18n/hooks";
import { cn } from "@/lib/utils";

import { SettingsSection } from "./settings-section";

type ListState =
  | { status: "loading" }
  | { status: "error" }
  | { status: "ready"; tokens: ConnectToken[] };

/** The show-once secret. Held in component state only, never stored. */
type Secret = { name: string; token: string };

type CopyState = "idle" | "copied" | "failed";

const CONTROL_CLASS =
  "border-input bg-background focus-visible:border-ring focus-visible:ring-ring/50 h-11 w-full min-w-0 rounded-md border px-3 text-base shadow-xs outline-none focus-visible:ring-[3px] md:text-sm";

function formatDate(iso: string): string {
  const parsed = new Date(iso);
  return Number.isNaN(parsed.getTime()) ? iso : parsed.toLocaleDateString();
}

function failureKind(cause: unknown): ConnectFailureKind {
  return cause instanceof ConnectRequestError ? cause.kind : "unknown";
}

function CopyButton({
  text,
  idleLabel,
  copiedLabel,
  failedLabel,
  ariaLabel,
  variant = "outline",
}: {
  text: string;
  idleLabel: string;
  copiedLabel: string;
  failedLabel: string;
  ariaLabel?: string;
  variant?: "outline" | "default";
}) {
  const [state, setState] = useState<CopyState>("idle");
  const copy = async () => {
    const ok = await writeTextToClipboard(text);
    setState(ok ? "copied" : "failed");
    if (ok) setTimeout(() => setState("idle"), 2000);
  };
  return (
    <span className="inline-flex items-center gap-2">
      <Button
        type="button"
        size="sm"
        variant={variant}
        aria-label={ariaLabel}
        onClick={() => void copy()}
      >
        {state === "copied" ? (
          <CheckIcon className="size-4" />
        ) : (
          <CopyIcon className="size-4" />
        )}
        {state === "copied" ? copiedLabel : idleLabel}
      </Button>
      {state === "failed" && (
        <span role="alert" className="text-destructive text-xs">
          {failedLabel}
        </span>
      )}
    </span>
  );
}

function SnippetBlock({
  title,
  note,
  code,
  copyLabel,
  copiedLabel,
  failedLabel,
}: {
  title: string;
  note: string;
  code: string;
  copyLabel: string;
  copiedLabel: string;
  failedLabel: string;
}) {
  return (
    <div className="space-y-2">
      <h5 className="text-sm font-medium">{title}</h5>
      <p className="text-muted-foreground text-sm">{note}</p>
      <pre
        data-testid="connect-ai-snippet"
        className="bg-muted overflow-x-auto rounded-md border p-3 text-xs leading-relaxed"
      >
        <code>{code}</code>
      </pre>
      <CopyButton
        text={code}
        idleLabel={copyLabel}
        copiedLabel={copiedLabel}
        failedLabel={failedLabel}
        ariaLabel={`${copyLabel}: ${title}`}
      />
    </div>
  );
}

export function ConnectAiSettingsPage() {
  const isClient = useIsClient();
  const roleUnresolved = useIsRoleUnresolved();
  // Clients and unresolved roles see nothing: the user may turn out to be a
  // client. The Gateway still decides who may manage tokens.
  if (isClient || roleUnresolved) return null;
  return <ConnectAiSettings />;
}

function ConnectAiSettings() {
  const { t } = useI18n();
  const text = t.settings.connectAi;
  const ids = { name: useId(), expiry: useId(), secret: useId() };

  const [origin] = useState(() =>
    typeof window === "undefined" ? "" : window.location.origin,
  );
  const mcpUrl = buildMcpUrl(origin);

  const [list, setList] = useState<ListState>({ status: "loading" });
  const [reloadKey, setReloadKey] = useState(0);
  const [name, setName] = useState("");
  const [expiry, setExpiry] = useState(DEFAULT_EXPIRY_DAYS);
  const [creating, setCreating] = useState(false);
  const [failure, setFailure] = useState<ConnectFailureKind | null>(null);
  const [secret, setSecret] = useState<Secret | null>(null);
  const [confirmId, setConfirmId] = useState<string | null>(null);
  const [revokingId, setRevokingId] = useState<string | null>(null);
  const [revokeFailure, setRevokeFailure] = useState<ConnectFailureKind | null>(
    null,
  );

  const refreshList = useCallback(async (signal?: AbortSignal) => {
    try {
      const tokens = await listConnectTokens(signal);
      if (signal?.aborted) return;
      setList({ status: "ready", tokens: activeTokens(tokens) });
    } catch (cause) {
      if (signal?.aborted || cause instanceof UnauthorizedError) return;
      setList({ status: "error" });
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    setList({ status: "loading" });
    void refreshList(controller.signal);
    return () => controller.abort();
  }, [refreshList, reloadKey]);

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    const trimmed = name.trim();
    if (!trimmed || creating) return;
    setCreating(true);
    setFailure(null);
    try {
      const created = await createConnectToken({
        name: trimmed,
        expiresInDays: expiry,
      });
      setSecret({ name: created.name, token: created.token });
      setName("");
      void refreshList();
    } catch (cause) {
      if (cause instanceof UnauthorizedError) return;
      setFailure(failureKind(cause));
    } finally {
      setCreating(false);
    }
  };

  const revoke = async (id: string) => {
    setRevokingId(id);
    setRevokeFailure(null);
    try {
      await revokeConnectToken(id);
      setConfirmId(null);
      await refreshList();
    } catch (cause) {
      if (cause instanceof UnauthorizedError) return;
      setRevokeFailure(failureKind(cause));
    } finally {
      setRevokingId(null);
    }
  };

  const copyProps = {
    copyLabel: text.copySnippet,
    copiedLabel: text.copied,
    failedLabel: text.copyFailed,
  };

  return (
    <SettingsSection title={text.title} description={text.description}>
      <div className="space-y-8">
        <div
          role="note"
          className="border-border bg-muted/40 space-y-2 rounded-md border p-4 text-sm"
        >
          <p className="flex items-center gap-2 font-medium">
            <TriangleAlertIcon className="size-4 shrink-0" />
            {text.warningTitle}
          </p>
          <ul className="text-muted-foreground list-disc space-y-1 pl-5">
            <li>{text.warnings.password}</li>
            <li>{text.warnings.readOnly}</li>
            <li>{text.warnings.revoke}</li>
            <li>{text.warnings.dataLeaves}</li>
          </ul>
        </div>

        <section className="space-y-3" aria-labelledby={`${ids.name}-heading`}>
          <h4 id={`${ids.name}-heading`} className="font-medium">
            {text.createTitle}
          </h4>
          {secret ? (
            <div
              role="status"
              className="border-primary/40 bg-muted/40 space-y-3 rounded-md border p-4"
            >
              <p className="font-medium">{text.secretTitle(secret.name)}</p>
              <label htmlFor={ids.secret} className="text-sm font-medium">
                {text.secretLabel}
              </label>
              <Input
                id={ids.secret}
                readOnly
                value={secret.token}
                autoComplete="off"
                spellCheck={false}
                className="font-mono text-xs"
                onFocus={(event) => event.currentTarget.select()}
              />
              <p className="text-muted-foreground text-sm">
                {text.secretShownOnce}
              </p>
              <div className="flex flex-wrap items-center gap-2">
                <CopyButton
                  text={secret.token}
                  idleLabel={text.copySecret}
                  copiedLabel={text.copied}
                  failedLabel={text.copyFailed}
                  variant="default"
                />
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  onClick={() => setSecret(null)}
                >
                  {text.secretDone}
                </Button>
              </div>
            </div>
          ) : (
            <form
              onSubmit={(event) => void submit(event)}
              className="max-w-lg space-y-3"
            >
              <div className="space-y-1.5">
                <label htmlFor={ids.name} className="text-sm font-medium">
                  {text.nameLabel}
                </label>
                <Input
                  id={ids.name}
                  value={name}
                  maxLength={MAX_TOKEN_NAME_LENGTH}
                  placeholder={text.namePlaceholder}
                  autoComplete="off"
                  onChange={(event) => setName(event.target.value)}
                />
              </div>
              <div className="space-y-1.5">
                <label htmlFor={ids.expiry} className="text-sm font-medium">
                  {text.expiryLabel}
                </label>
                <select
                  id={ids.expiry}
                  className={CONTROL_CLASS}
                  value={expiry}
                  onChange={(event) => setExpiry(Number(event.target.value))}
                >
                  {EXPIRY_CHOICES_DAYS.map((days) => (
                    <option key={days} value={days}>
                      {text.expiryOption(days)}
                    </option>
                  ))}
                </select>
              </div>
              {failure && (
                <p role="alert" className="text-destructive text-sm">
                  {text.errors[failure]}
                </p>
              )}
              <Button type="submit" disabled={creating || !name.trim()}>
                {creating ? text.submitting : text.submit}
              </Button>
            </form>
          )}
        </section>

        <section className="space-y-3" aria-label={text.listTitle}>
          <h4 className="font-medium">{text.listTitle}</h4>
          {list.status === "loading" && (
            <p role="status" className="text-muted-foreground text-sm">
              {text.listLoading}
            </p>
          )}
          {list.status === "error" && (
            <div className="flex flex-wrap items-center gap-3 text-sm">
              <p role="alert" className="text-destructive">
                {text.listFailed}
              </p>
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={() => setReloadKey((key) => key + 1)}
              >
                {text.retry}
              </Button>
            </div>
          )}
          {list.status === "ready" && list.tokens.length === 0 && (
            <p className="text-muted-foreground text-sm">{text.listEmpty}</p>
          )}
          {list.status === "ready" && list.tokens.length > 0 && (
            <ul className="divide-y rounded-md border">
              {list.tokens.map((token) => (
                <li
                  key={token.id}
                  data-testid="connect-ai-token"
                  className="space-y-2 p-3"
                >
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div className="min-w-0">
                      <p className="truncate font-medium">{token.name}</p>
                      <p
                        className={cn(
                          "text-muted-foreground text-xs",
                          "space-x-3",
                        )}
                      >
                        <span>
                          {text.createdOn(formatDate(token.created_at))}
                        </span>
                        <span>
                          {token.last_used_at
                            ? text.lastUsed(formatDate(token.last_used_at))
                            : text.neverUsed}
                        </span>
                        <span>
                          {token.expires_at
                            ? text.expiresOn(formatDate(token.expires_at))
                            : text.noExpiry}
                        </span>
                      </p>
                    </div>
                    {confirmId !== token.id && (
                      <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        aria-label={`${text.revoke}: ${token.name}`}
                        onClick={() => {
                          setRevokeFailure(null);
                          setConfirmId(token.id);
                        }}
                      >
                        {text.revoke}
                      </Button>
                    )}
                  </div>
                  {confirmId === token.id && (
                    <div
                      role="alertdialog"
                      aria-label={text.revokeConfirm(token.name)}
                      className="space-y-2 text-sm"
                    >
                      <p>{text.revokeConfirm(token.name)}</p>
                      {revokeFailure && (
                        <p role="alert" className="text-destructive">
                          {text.errors[revokeFailure]}
                        </p>
                      )}
                      <div className="flex flex-wrap gap-2">
                        <Button
                          type="button"
                          size="sm"
                          variant="destructive"
                          disabled={revokingId === token.id}
                          onClick={() => void revoke(token.id)}
                        >
                          {revokingId === token.id
                            ? text.revoking
                            : text.revokeConfirmYes}
                        </Button>
                        <Button
                          type="button"
                          size="sm"
                          variant="outline"
                          disabled={revokingId === token.id}
                          onClick={() => setConfirmId(null)}
                        >
                          {text.revokeCancel}
                        </Button>
                      </div>
                    </div>
                  )}
                </li>
              ))}
            </ul>
          )}
        </section>

        <section className="space-y-5" aria-label={text.setupTitle}>
          <div className="space-y-1">
            <h4 className="font-medium">{text.setupTitle}</h4>
            <p className="text-muted-foreground text-sm">
              {text.setupIntro(mcpUrl)}
            </p>
          </div>
          <SnippetBlock
            title={text.snippetDesktopTitle}
            note={text.snippetDesktopNote}
            code={buildDesktopConfigSnippet(mcpUrl)}
            {...copyProps}
          />
          <SnippetBlock
            title={text.snippetGenericTitle}
            note={text.snippetGenericNote}
            code={buildGenericClientSnippet(mcpUrl)}
            {...copyProps}
          />
          <SnippetBlock
            title={text.snippetCurlTitle}
            note={text.snippetCurlNote}
            code={buildCurlSnippet(mcpUrl)}
            {...copyProps}
          />
          <p className="text-muted-foreground text-sm">{text.oauthNote}</p>
          <p className="text-muted-foreground text-sm">{text.untestedNote}</p>
        </section>
      </div>
    </SettingsSection>
  );
}
