"use client";

import {
  AlertTriangle,
  Check,
  Copy,
  Eye,
  EyeOff,
  GitBranch,
  KeyRound,
  Linkedin,
  MessageSquare,
  Play,
  Plus,
  RefreshCw,
  Search,
  ShieldCheck,
  SlidersHorizontal,
  UserPlus,
  Users,
  Webhook,
  Workflow,
} from "lucide-react";
import { useEffect, useId, useMemo, useState, type FormEvent } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { writeTextToClipboard } from "@/core/clipboard";
import {
  useCreateGhlOpportunity,
  useDisconnectGhl,
  useGhlContacts,
  useGhlConversations,
  useGhlCustomFields,
  useGhlPipelines,
  useGhlStatus,
  useGhlWorkflows,
  useImportLinkedInProspects,
  useLinkedInCampaigns,
  useTestGhlConnection,
  useTriggerGhlWorkflow,
  useUpdateGhlConfig,
  useUpsertGhlContact,
} from "@/core/tools/hooks";
import type { GhlContact, ToolPanelProps } from "@/core/tools/types";

type GhlSection =
  | "contacts"
  | "pipelines"
  | "workflows"
  | "conversations"
  | "custom_fields";

const GHL_SAFE_ID_RE = /^[A-Za-z0-9_-]{1,128}$/;

function errorMessage(error: unknown): string {
  if (error instanceof Error && error.message) return error.message;
  return "GoHighLevel request failed.";
}

function firstText(...values: Array<string | null | undefined>): string {
  for (const val of values) {
    if (typeof val === "string" && val.trim().length > 0) {
      return val;
    }
  }
  return "";
}

function contactDisplayName(contact: GhlContact): string {
  return firstText(
    contact.name,
    contact.contactName,
    [
      contact.first_name ?? contact.firstName,
      contact.last_name ?? contact.lastName,
    ]
      .filter(Boolean)
      .join(" "),
    contact.email,
    contact.id,
  );
}

function contactCompany(contact: GhlContact): string {
  return contact.company_name ?? contact.companyName ?? "";
}

export function GhlToolPanel({ onNotify, onOpenTab }: ToolPanelProps) {
  const baseId = useId();
  const [section, setSection] = useState<GhlSection>("contacts");
  const [panelError, setPanelError] = useState<string | null>(null);

  /* ---- GHL Status & Vault Form ---- */
  const statusQuery = useGhlStatus();
  const status = statusQuery.data;
  const updateConfig = useUpdateGhlConfig();
  const testConnection = useTestGhlConnection();
  const disconnectGhl = useDisconnectGhl();

  const [locationId, setLocationId] = useState("");
  const [locationName, setLocationName] = useState("");
  const [apiToken, setApiToken] = useState("");
  const [showToken, setShowToken] = useState(false);
  const [authMode, setAuthMode] = useState<"pit" | "oauth">("pit");

  useEffect(() => {
    if (!status) return;
    setLocationId(status.location_id ?? "");
    setLocationName(status.location_name ?? "");
    if (status.auth_mode === "oauth" || status.auth_mode === "pit") {
      setAuthMode(status.auth_mode);
    }
  }, [status]);

  const ghlConfigured = Boolean(status?.configured);

  /* ---- LinkedIn Campaigns (for 1-click "Send to LinkedIn Campaign") ---- */
  const campaignsQuery = useLinkedInCampaigns();
  const campaigns = useMemo(() => campaignsQuery.data ?? [], [campaignsQuery.data]);
  const [targetCampaignId, setTargetCampaignId] = useState("");
  const importToLinkedIn = useImportLinkedInProspects();

  useEffect(() => {
    if (!targetCampaignId && campaigns.length > 0 && campaigns[0]) {
      setTargetCampaignId(campaigns[0].id);
    }
  }, [campaigns, targetCampaignId]);

  /* ---- Contacts State ---- */
  const [contactSearchDraft, setContactSearchDraft] = useState("");
  const [contactSearchSubmitted, setContactSearchSubmitted] = useState("");
  const contactsQuery = useGhlContacts({
    query: contactSearchSubmitted,
    limit: 25,
    enabled: ghlConfigured && section === "contacts",
  });
  const contacts = contactsQuery.data?.contacts ?? [];
  const upsertContact = useUpsertGhlContact();

  const [upsertFirstName, setUpsertFirstName] = useState("");
  const [upsertLastName, setUpsertLastName] = useState("");
  const [upsertEmail, setUpsertEmail] = useState("");
  const [upsertPhone, setUpsertPhone] = useState("");
  const [upsertCompany, setUpsertCompany] = useState("");
  const [upsertTags, setUpsertTags] = useState("momobot, inbound");

  /* ---- Pipelines & Opportunities State ---- */
  const pipelinesQuery = useGhlPipelines(
    ghlConfigured && section === "pipelines",
  );
  const pipelines = useMemo(() => pipelinesQuery.data ?? [], [pipelinesQuery.data]);
  const createOpportunity = useCreateGhlOpportunity();

  const [selectedPipelineId, setSelectedPipelineId] = useState("");
  const [selectedStageId, setSelectedStageId] = useState("");
  const [oppName, setOppName] = useState("");
  const [oppContactId, setOppContactId] = useState("");
  const [oppValue, setOppValue] = useState("2500");
  const [oppStatus, setOppStatus] = useState<"open" | "won" | "lost" | "abandoned">("open");

  const activePipeline = useMemo(
    () => pipelines.find((p) => p.id === selectedPipelineId) ?? pipelines[0] ?? null,
    [pipelines, selectedPipelineId],
  );

  useEffect(() => {
    if (!activePipeline) return;
    if (!selectedPipelineId) {
      setSelectedPipelineId(activePipeline.id);
    }
    const stages = activePipeline.stages ?? [];
    if (
      stages.length > 0 &&
      stages[0] &&
      !stages.some((s) => s.id === selectedStageId)
    ) {
      setSelectedStageId(stages[0].id);
    }
  }, [activePipeline, selectedPipelineId, selectedStageId]);

  /* ---- Workflows State ---- */
  const workflowsQuery = useGhlWorkflows(
    ghlConfigured && section === "workflows",
  );
  const workflows = useMemo(() => workflowsQuery.data ?? [], [workflowsQuery.data]);
  const triggerWorkflow = useTriggerGhlWorkflow();

  const [wfId, setWfId] = useState("");
  const [wfContactId, setWfContactId] = useState("");
  const [wfDryRun, setWfDryRun] = useState(true);
  const [wfResultMessage, setWfResultMessage] = useState<string | null>(null);

  useEffect(() => {
    if (!wfId && workflows.length > 0 && workflows[0]) {
      setWfId(workflows[0].id);
    }
  }, [workflows, wfId]);

  /* ---- Conversations State ---- */
  const [convSearchDraft, setConvSearchDraft] = useState("");
  const [convSearchSubmitted, setConvSearchSubmitted] = useState("");
  const conversationsQuery = useGhlConversations({
    query: convSearchSubmitted,
    limit: 20,
    enabled: ghlConfigured && section === "conversations",
  });
  const conversations = conversationsQuery.data ?? [];

  /* ---- Custom Fields State ---- */
  const customFieldsQuery = useGhlCustomFields(
    ghlConfigured && section === "custom_fields",
  );
  const customFields = customFieldsQuery.data ?? [];
  const [copiedFieldId, setCopiedFieldId] = useState<string | null>(null);
  const [copyStatusText, setCopyStatusText] = useState("");

  const notify = (msg: string) => {
    setPanelError(null);
    onNotify?.(msg);
  };

  /* ---- Handlers ---- */

  async function handleSaveConfig(event: FormEvent) {
    event.preventDefault();
    setPanelError(null);
    const trimmedLoc = locationId.trim();
    if (!trimmedLoc || !GHL_SAFE_ID_RE.test(trimmedLoc)) {
      setPanelError(
        "Location ID must be 1 to 128 letters, numbers, underscores, or hyphens (no URLs or slashes).",
      );
      return;
    }
    try {
      await updateConfig.mutateAsync({
        location_id: trimmedLoc,
        location_name: locationName.trim() || undefined,
        auth_mode: authMode,
        api_token: apiToken.trim() || undefined,
      });
      setApiToken("");
      notify("Saved encrypted GoHighLevel API v2 config.");
    } catch (err) {
      setPanelError(errorMessage(err));
    }
  }

  async function handleTestConnection() {
    setPanelError(null);
    try {
      const res = await testConnection.mutateAsync();
      notify(
        `GoHighLevel API v2 verified for location ${firstText(res.location_name, res.location_id, "connected")}.`,
      );
    } catch (err) {
      setPanelError(errorMessage(err));
    }
  }

  async function handleDisconnect() {
    setPanelError(null);
    try {
      await disconnectGhl.mutateAsync();
      setApiToken("");
      notify("Disconnected GoHighLevel token from encrypted vault.");
    } catch (err) {
      setPanelError(errorMessage(err));
    }
  }

  function handleSearchContacts(event: FormEvent) {
    event.preventDefault();
    setContactSearchSubmitted(contactSearchDraft.trim());
    void contactsQuery.refetch();
  }

  async function handleUpsertContact(event: FormEvent) {
    event.preventDefault();
    setPanelError(null);
    if (
      !upsertEmail.trim() &&
      !upsertPhone.trim() &&
      !upsertFirstName.trim()
    ) {
      setPanelError("Enter at least an email, phone, or first name.");
      return;
    }
    const tags = upsertTags
      .split(",")
      .map((t) => t.trim())
      .filter(Boolean);
    try {
      const res = await upsertContact.mutateAsync({
        first_name: upsertFirstName.trim() || undefined,
        last_name: upsertLastName.trim() || undefined,
        email: upsertEmail.trim() || undefined,
        phone: upsertPhone.trim() || undefined,
        company_name: upsertCompany.trim() || undefined,
        tags,
      });
      const cid = res.contact?.id ?? res.id ?? "saved";
      setUpsertFirstName("");
      setUpsertLastName("");
      setUpsertEmail("");
      setUpsertPhone("");
      setUpsertCompany("");
      notify(`Upserted GoHighLevel contact (${cid}).`);
    } catch (err) {
      setPanelError(errorMessage(err));
    }
  }

  async function handleSendContactToLinkedIn(contact: GhlContact) {
    setPanelError(null);
    if (!targetCampaignId) {
      setPanelError(
        "Create a LinkedIn campaign first before sending GHL contacts.",
      );
      return;
    }
    try {
      const res = await importToLinkedIn.mutateAsync({
        campaignId: targetCampaignId,
        payload: {
          prospects: [
            {
              first_name: contact.first_name ?? contact.firstName ?? "",
              last_name: contact.last_name ?? contact.lastName ?? "",
              full_name: contactDisplayName(contact),
              email: contact.email ?? "",
              company: contactCompany(contact),
              city: contact.city ?? "",
              state: contact.state ?? "",
              linkedin_url: contact.linkedin_url ?? "",
              ghl_contact_id: contact.id,
              tags: contact.tags ?? [],
            },
          ],
        },
      });
      notify(
        `Sent ${contactDisplayName(contact)} to LinkedIn campaign (${res.imported} imported, ${res.duplicates_skipped ?? 0} duplicates skipped).`,
      );
    } catch (err) {
      setPanelError(errorMessage(err));
    }
  }

  async function handleCreateOpportunity(event: FormEvent) {
    event.preventDefault();
    setPanelError(null);
    if (!selectedPipelineId || !oppName.trim() || !oppContactId.trim()) {
      setPanelError(
        "Pipeline, Opportunity Name, and Contact ID are required.",
      );
      return;
    }
    try {
      const res = await createOpportunity.mutateAsync({
        pipeline_id: selectedPipelineId,
        stage_id: selectedStageId,
        name: oppName.trim(),
        contact_id: oppContactId.trim(),
        monetary_value: Math.max(0, Number(oppValue) || 0),
        status: oppStatus,
      });
      const oid = res.opportunity?.id ?? res.id ?? "created";
      setOppName("");
      notify(`Created GHL Opportunity "${oppName.trim()}" (${oid}).`);
    } catch (err) {
      setPanelError(errorMessage(err));
    }
  }

  async function handleTriggerWorkflow(event: FormEvent) {
    event.preventDefault();
    setPanelError(null);
    setWfResultMessage(null);
    if (!wfId.trim() || !wfContactId.trim()) {
      setPanelError("Workflow ID and Contact ID are required.");
      return;
    }
    try {
      const res = await triggerWorkflow.mutateAsync({
        workflow_id: wfId.trim(),
        contact_id: wfContactId.trim(),
        dry_run: wfDryRun,
      });
      const summary = res.dry_run
        ? `Dry run verified: POST ${res.endpoint ?? "/contacts/.../workflow/..."} (no live trigger sent).`
        : `Triggered GHL workflow ${res.workflow_id} for contact ${res.contact_id}.`;
      setWfResultMessage(summary);
      notify(summary);
    } catch (err) {
      setPanelError(errorMessage(err));
    }
  }

  function handleSearchConversations(event: FormEvent) {
    event.preventDefault();
    setConvSearchSubmitted(convSearchDraft.trim());
    void conversationsQuery.refetch();
  }

  async function handleCopyCustomFieldKey(fieldId: string, keyText: string) {
    const ok = await writeTextToClipboard(keyText);
    setCopiedFieldId(fieldId);
    setCopyStatusText(ok ? `Copied ${keyText}` : "Copy failed");
    setTimeout(() => {
      setCopiedFieldId(null);
      setCopyStatusText("");
    }, 2000);
  }

  const maskedToken = status?.api_token_masked ?? status?.token_masked ?? null;

  return (
    <div className="space-y-5">
      {/* Connection & Encrypted PIT Vault Card */}
      <Card className="border-border bg-card shadow-xs">
        <CardHeader>
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <CardTitle className="flex items-center gap-2 text-base">
                <Webhook className="size-4" aria-hidden="true" />
                GoHighLevel (LeadConnector) API v2 Hub
              </CardTitle>
              <CardDescription>
                Private Integration Token (PIT) or OAuth token stored in the
                encrypted Fernet vault. Plaintext secrets are never returned.
              </CardDescription>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <Badge
                variant="outline"
                className="font-mono text-[11px]"
              >
                services.leadconnectorhq.com · Version: 2021-07-28
              </Badge>
              <Badge
                variant={
                  status?.connected
                    ? "default"
                    : status?.configured
                      ? "secondary"
                      : "outline"
                }
              >
                {status?.connected
                  ? "Connected"
                  : status?.configured
                    ? "Configured (Untested)"
                    : "Not Connected"}
              </Badge>
            </div>
          </div>
        </CardHeader>
        <CardContent className="space-y-4">
          <form
            onSubmit={handleSaveConfig}
            aria-label="GoHighLevel API v2 credentials"
            className="grid grid-cols-1 gap-3 md:grid-cols-12"
          >
            <div className="space-y-1.5 md:col-span-4">
              <label
                htmlFor={`${baseId}-ghl-location-id`}
                className="text-foreground block text-xs font-medium"
              >
                Location ID
              </label>
              <Input
                id={`${baseId}-ghl-location-id`}
                name="location_id"
                required
                value={locationId}
                onChange={(e) => setLocationId(e.target.value)}
                placeholder="loc_abc123XYZ"
                autoComplete="off"
                spellCheck={false}
              />
            </div>

            <div className="space-y-1.5 md:col-span-5">
              <label
                htmlFor={`${baseId}-ghl-pit-token`}
                className="text-foreground block text-xs font-medium"
              >
                Private Integration Token (PIT){" "}
                {maskedToken && (
                  <span className="text-muted-foreground font-mono font-normal">
                    (Stored: {maskedToken})
                  </span>
                )}
              </label>
              <div className="flex items-center gap-1.5">
                <Input
                  id={`${baseId}-ghl-pit-token`}
                  name="api_token"
                  type={showToken ? "text" : "password"}
                  value={apiToken}
                  onChange={(e) => setApiToken(e.target.value)}
                  placeholder={
                    maskedToken
                      ? "Leave blank to keep stored token"
                      : "pit-xxxxxxxx-xxxx-xxxx"
                  }
                  autoComplete="new-password"
                />
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  className="min-h-9 min-w-9 shrink-0 px-2"
                  aria-pressed={showToken}
                  aria-label={showToken ? "Hide GHL token" : "Show GHL token"}
                  onClick={() => setShowToken((v) => !v)}
                >
                  {showToken ? (
                    <EyeOff className="size-4" aria-hidden="true" />
                  ) : (
                    <Eye className="size-4" aria-hidden="true" />
                  )}
                </Button>
              </div>
            </div>

            <div className="space-y-1.5 md:col-span-3">
              <label
                htmlFor={`${baseId}-ghl-auth-mode`}
                className="text-foreground block text-xs font-medium"
              >
                Auth Mode
              </label>
              <select
                id={`${baseId}-ghl-auth-mode`}
                value={authMode}
                onChange={(e) =>
                  setAuthMode(e.target.value === "oauth" ? "oauth" : "pit")
                }
                className="border-input bg-background text-foreground focus-visible:ring-ring min-h-9 w-full rounded-md border px-3 text-sm focus-visible:ring-2 focus-visible:outline-none"
              >
                <option value="pit">Private Integration (PIT)</option>
                <option value="oauth">OAuth Access Token</option>
              </select>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-2 md:col-span-12">
              <div className="flex flex-wrap items-center gap-2">
                <Button
                  type="submit"
                  size="sm"
                  disabled={updateConfig.isPending}
                  className="min-h-9 gap-1.5"
                >
                  <KeyRound className="size-3.5" aria-hidden="true" />
                  <span>
                    {updateConfig.isPending ? "Saving..." : "Save GHL Vault"}
                  </span>
                </Button>
                <Button
                  type="button"
                  size="sm"
                  variant="secondary"
                  disabled={testConnection.isPending || !ghlConfigured}
                  className="min-h-9 gap-1.5"
                  onClick={handleTestConnection}
                >
                  <ShieldCheck className="size-3.5" aria-hidden="true" />
                  <span>
                    {testConnection.isPending
                      ? "Testing..."
                      : "Test Connection"}
                  </span>
                </Button>
                {ghlConfigured && (
                  <Button
                    type="button"
                    size="sm"
                    variant="destructive"
                    disabled={disconnectGhl.isPending}
                    className="min-h-9"
                    onClick={handleDisconnect}
                  >
                    Disconnect
                  </Button>
                )}
              </div>

              {status?.location_name && (
                <span className="text-muted-foreground text-xs">
                  Sub-account:{" "}
                  <strong className="text-foreground">
                    {status.location_name}
                  </strong>
                </span>
              )}
            </div>
          </form>

          {status?.last_error && (
            <p className="text-destructive text-xs">
              Last API error: {status.last_error}
            </p>
          )}
        </CardContent>
      </Card>

      {panelError && (
        <div
          role="alert"
          className="border-destructive/40 bg-destructive/10 text-foreground flex items-start gap-2.5 rounded-lg border px-4 py-3 text-sm"
        >
          <AlertTriangle
            className="text-destructive mt-0.5 size-4 shrink-0"
            aria-hidden="true"
          />
          <span className="min-w-0 break-words">{panelError}</span>
        </div>
      )}

      {/* Sub-navigation across GHL API v2 modules */}
      <div
        role="group"
        aria-label="GoHighLevel API sections"
        className="flex flex-wrap items-center gap-1.5"
      >
        {(
          [
            { id: "contacts", label: "Contacts & LinkedIn Sync", icon: Users },
            { id: "pipelines", label: "Pipelines & Deals", icon: GitBranch },
            { id: "workflows", label: "Workflows", icon: Workflow },
            { id: "conversations", label: "Conversations", icon: MessageSquare },
            {
              id: "custom_fields",
              label: "Custom Fields",
              icon: SlidersHorizontal,
            },
          ] as const
        ).map((item) => {
          const Icon = item.icon;
          return (
            <Button
              key={item.id}
              type="button"
              size="sm"
              variant={section === item.id ? "default" : "outline"}
              aria-pressed={section === item.id}
              className="min-h-9 gap-1.5"
              onClick={() => setSection(item.id)}
            >
              <Icon className="size-3.5" aria-hidden="true" />
              <span>{item.label}</span>
            </Button>
          );
        })}
      </div>

      {/* SECTION 1: CONTACTS SEARCH + UPSERT + 1-CLICK SEND TO LINKEDIN */}
      {section === "contacts" && (
        <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
          <Card className="border-border bg-card shadow-xs lg:col-span-7">
            <CardHeader>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <CardTitle className="text-base">
                    Contacts Search &amp; LinkedIn Handoff
                  </CardTitle>
                  <CardDescription>
                    Search your GoHighLevel location contacts and send any lead
                    directly into a LinkedIn outreach sequence.
                  </CardDescription>
                </div>
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  disabled={!ghlConfigured || contactsQuery.isFetching}
                  className="min-h-9 gap-1"
                  onClick={() => void contactsQuery.refetch()}
                >
                  <RefreshCw className="size-3.5" aria-hidden="true" />
                  <span>Reload</span>
                </Button>
              </div>
            </CardHeader>
            <CardContent className="space-y-4">
              <div role="search">
                <form
                  onSubmit={handleSearchContacts}
                  className="flex flex-wrap items-center gap-2"
                >
                  <label htmlFor={`${baseId}-contact-q`} className="sr-only">
                    Search GHL contacts
                  </label>
                  <Input
                    id={`${baseId}-contact-q`}
                    type="search"
                    className="min-w-48 flex-1"
                    value={contactSearchDraft}
                    onChange={(e) => setContactSearchDraft(e.target.value)}
                    placeholder="Search name, email, phone, or company..."
                  />
                  <Button
                    type="submit"
                    size="sm"
                    disabled={!ghlConfigured}
                    className="min-h-9 gap-1.5"
                  >
                    <Search className="size-3.5" aria-hidden="true" />
                    <span>Search</span>
                  </Button>
                </form>
              </div>

              {/* Target LinkedIn Campaign Selector */}
              <div className="border-border bg-muted/40 flex flex-wrap items-center justify-between gap-2 rounded-lg border px-3 py-2">
                <div className="flex flex-wrap items-center gap-2">
                  <label
                    htmlFor={`${baseId}-target-li-cmp`}
                    className="text-foreground text-xs font-medium"
                  >
                    LinkedIn Target Campaign:
                  </label>
                  <select
                    id={`${baseId}-target-li-cmp`}
                    value={targetCampaignId}
                    onChange={(e) => setTargetCampaignId(e.target.value)}
                    className="border-input bg-background text-foreground focus-visible:ring-ring min-h-8 rounded-md border px-2 text-xs focus-visible:ring-2 focus-visible:outline-none"
                  >
                    {campaigns.length === 0 ? (
                      <option value="">No LinkedIn campaigns yet</option>
                    ) : (
                      campaigns.map((cmp) => (
                        <option key={cmp.id} value={cmp.id}>
                          {cmp.name}
                        </option>
                      ))
                    )}
                  </select>
                </div>
                <Button
                  type="button"
                  variant="link"
                  size="sm"
                  className="h-auto p-0 text-xs"
                  onClick={() => onOpenTab?.("linkedin")}
                >
                  Open LinkedIn Dev
                </Button>
              </div>

              {!ghlConfigured ? (
                <p className="text-muted-foreground text-sm">
                  Save your GoHighLevel Location ID and PIT token above to
                  search live contacts.
                </p>
              ) : contactsQuery.error ? (
                <p role="alert" className="text-destructive text-sm">
                  {errorMessage(contactsQuery.error)}
                </p>
              ) : contacts.length === 0 ? (
                <p className="text-muted-foreground text-sm">
                  No contacts matched this search.
                </p>
              ) : (
                <ul className="border-border divide-border divide-y rounded-lg border">
                  {contacts.map((contact) => (
                    <li
                      key={contact.id}
                      className="flex flex-wrap items-center justify-between gap-3 px-3 py-2.5 text-sm"
                    >
                      <div className="min-w-0">
                        <p className="text-foreground font-medium">
                          {contactDisplayName(contact)}
                        </p>
                        <p className="text-muted-foreground text-xs">
                          {[contact.email, contact.phone, contactCompany(contact)]
                            .filter(Boolean)
                            .join(" · ") || contact.id}
                        </p>
                        {contact.tags && contact.tags.length > 0 && (
                          <div className="mt-1 flex flex-wrap gap-1">
                            {contact.tags.slice(0, 5).map((tag) => (
                              <Badge
                                key={tag}
                                variant="secondary"
                                className="text-[10px]"
                              >
                                {tag}
                              </Badge>
                            ))}
                          </div>
                        )}
                      </div>
                      <div className="flex flex-wrap items-center gap-1.5">
                        <Button
                          type="button"
                          size="sm"
                          variant="outline"
                          className="min-h-8 text-xs"
                          onClick={() => {
                            setOppContactId(contact.id);
                            setWfContactId(contact.id);
                            notify(
                              `Selected ${contactDisplayName(contact)} (${contact.id}) for Pipelines and Workflows.`,
                            );
                          }}
                        >
                          Use ID
                        </Button>
                        <Button
                          type="button"
                          size="sm"
                          variant="secondary"
                          disabled={
                            importToLinkedIn.isPending || !targetCampaignId
                          }
                          className="min-h-8 gap-1 text-xs"
                          onClick={() => handleSendContactToLinkedIn(contact)}
                        >
                          <Linkedin className="size-3.5" aria-hidden="true" />
                          <span>Send to LinkedIn Campaign</span>
                        </Button>
                      </div>
                    </li>
                  ))}
                </ul>
              )}
            </CardContent>
          </Card>

          {/* Upsert Contact Form */}
          <Card className="border-border bg-card shadow-xs lg:col-span-5">
            <CardHeader>
              <CardTitle className="flex items-center gap-2 text-base">
                <UserPlus className="size-4" aria-hidden="true" />
                Upsert Contact (POST /contacts/upsert)
              </CardTitle>
              <CardDescription>
                Create or update a GoHighLevel contact with tags and company
                metadata.
              </CardDescription>
            </CardHeader>
            <CardContent>
              <form onSubmit={handleUpsertContact} className="space-y-3">
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                  <div className="space-y-1">
                    <label
                      htmlFor={`${baseId}-u-first`}
                      className="text-foreground block text-xs font-medium"
                    >
                      First Name
                    </label>
                    <Input
                      id={`${baseId}-u-first`}
                      value={upsertFirstName}
                      onChange={(e) => setUpsertFirstName(e.target.value)}
                      autoComplete="given-name"
                    />
                  </div>
                  <div className="space-y-1">
                    <label
                      htmlFor={`${baseId}-u-last`}
                      className="text-foreground block text-xs font-medium"
                    >
                      Last Name
                    </label>
                    <Input
                      id={`${baseId}-u-last`}
                      value={upsertLastName}
                      onChange={(e) => setUpsertLastName(e.target.value)}
                      autoComplete="family-name"
                    />
                  </div>
                </div>

                <div className="space-y-1">
                  <label
                    htmlFor={`${baseId}-u-email`}
                    className="text-foreground block text-xs font-medium"
                  >
                    Email
                  </label>
                  <Input
                    id={`${baseId}-u-email`}
                    type="email"
                    value={upsertEmail}
                    onChange={(e) => setUpsertEmail(e.target.value)}
                    placeholder="jordan@company.com"
                    autoComplete="email"
                  />
                </div>

                <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                  <div className="space-y-1">
                    <label
                      htmlFor={`${baseId}-u-phone`}
                      className="text-foreground block text-xs font-medium"
                    >
                      Phone
                    </label>
                    <Input
                      id={`${baseId}-u-phone`}
                      type="tel"
                      value={upsertPhone}
                      onChange={(e) => setUpsertPhone(e.target.value)}
                      placeholder="+1 215-555-0199"
                      autoComplete="tel"
                    />
                  </div>
                  <div className="space-y-1">
                    <label
                      htmlFor={`${baseId}-u-company`}
                      className="text-foreground block text-xs font-medium"
                    >
                      Company
                    </label>
                    <Input
                      id={`${baseId}-u-company`}
                      value={upsertCompany}
                      onChange={(e) => setUpsertCompany(e.target.value)}
                      autoComplete="organization"
                    />
                  </div>
                </div>

                <div className="space-y-1">
                  <label
                    htmlFor={`${baseId}-u-tags`}
                    className="text-foreground block text-xs font-medium"
                  >
                    Tags (comma separated)
                  </label>
                  <Input
                    id={`${baseId}-u-tags`}
                    value={upsertTags}
                    onChange={(e) => setUpsertTags(e.target.value)}
                  />
                </div>

                <Button
                  type="submit"
                  size="sm"
                  disabled={!ghlConfigured || upsertContact.isPending}
                  className="min-h-9 w-full gap-1.5"
                >
                  <Plus className="size-3.5" aria-hidden="true" />
                  <span>
                    {upsertContact.isPending ? "Saving..." : "Upsert Contact"}
                  </span>
                </Button>
              </form>
            </CardContent>
          </Card>
        </div>
      )}

      {/* SECTION 2: PIPELINES & CREATE OPPORTUNITY */}
      {section === "pipelines" && (
        <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
          <Card className="border-border bg-card shadow-xs lg:col-span-6">
            <CardHeader>
              <CardTitle className="text-base">
                GHL Pipelines &amp; Stages
              </CardTitle>
              <CardDescription>
                Inspect active pipelines from GET /opportunities/pipelines.
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-3">
              {!ghlConfigured ? (
                <p className="text-muted-foreground text-sm">
                  Configure GoHighLevel credentials above to inspect pipelines.
                </p>
              ) : pipelines.length === 0 ? (
                <p className="text-muted-foreground text-sm">
                  No pipelines returned for this location yet.
                </p>
              ) : (
                pipelines.map((pipe) => (
                  <div
                    key={pipe.id}
                    className="border-border bg-muted/30 space-y-2 rounded-lg border p-3"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-foreground text-sm font-semibold">
                        {pipe.name}
                      </span>
                      <span className="text-muted-foreground font-mono text-[11px]">
                        {pipe.id}
                      </span>
                    </div>
                    <div className="flex flex-wrap gap-1.5">
                      {pipe.stages.map((stage) => (
                        <Badge
                          key={stage.id}
                          variant="outline"
                          className="text-xs"
                        >
                          {stage.name}
                        </Badge>
                      ))}
                    </div>
                  </div>
                ))
              )}
            </CardContent>
          </Card>

          <Card className="border-border bg-card shadow-xs lg:col-span-6">
            <CardHeader>
              <CardTitle className="text-base">
                Create Opportunity (POST /opportunities/)
              </CardTitle>
              <CardDescription>
                Open a tracked deal in GoHighLevel linked to a contact.
              </CardDescription>
            </CardHeader>
            <CardContent>
              <form onSubmit={handleCreateOpportunity} className="space-y-3">
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                  <div className="space-y-1">
                    <label
                      htmlFor={`${baseId}-opp-pipeline`}
                      className="text-foreground block text-xs font-medium"
                    >
                      Pipeline
                    </label>
                    <select
                      id={`${baseId}-opp-pipeline`}
                      value={selectedPipelineId}
                      onChange={(e) => setSelectedPipelineId(e.target.value)}
                      className="border-input bg-background text-foreground focus-visible:ring-ring min-h-9 w-full rounded-md border px-2.5 text-sm focus-visible:ring-2 focus-visible:outline-none"
                    >
                      {pipelines.map((pipe) => (
                        <option key={pipe.id} value={pipe.id}>
                          {pipe.name}
                        </option>
                      ))}
                    </select>
                  </div>
                  <div className="space-y-1">
                    <label
                      htmlFor={`${baseId}-opp-stage`}
                      className="text-foreground block text-xs font-medium"
                    >
                      Stage
                    </label>
                    <select
                      id={`${baseId}-opp-stage`}
                      value={selectedStageId}
                      onChange={(e) => setSelectedStageId(e.target.value)}
                      className="border-input bg-background text-foreground focus-visible:ring-ring min-h-9 w-full rounded-md border px-2.5 text-sm focus-visible:ring-2 focus-visible:outline-none"
                    >
                      {(activePipeline?.stages ?? []).map((stage) => (
                        <option key={stage.id} value={stage.id}>
                          {stage.name}
                        </option>
                      ))}
                    </select>
                  </div>
                </div>

                <div className="space-y-1">
                  <label
                    htmlFor={`${baseId}-opp-name`}
                    className="text-foreground block text-xs font-medium"
                  >
                    Opportunity Name
                  </label>
                  <Input
                    id={`${baseId}-opp-name`}
                    required
                    value={oppName}
                    onChange={(e) => setOppName(e.target.value)}
                    placeholder="Keystone HVAC - AI Managed Agents Retainer"
                  />
                </div>

                <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                  <div className="space-y-1">
                    <label
                      htmlFor={`${baseId}-opp-contact`}
                      className="text-foreground block text-xs font-medium"
                    >
                      Contact ID
                    </label>
                    <Input
                      id={`${baseId}-opp-contact`}
                      required
                      value={oppContactId}
                      onChange={(e) => setOppContactId(e.target.value)}
                      placeholder="cnt_12345"
                    />
                  </div>
                  <div className="space-y-1">
                    <label
                      htmlFor={`${baseId}-opp-value`}
                      className="text-foreground block text-xs font-medium"
                    >
                      Monetary Value (USD)
                    </label>
                    <Input
                      id={`${baseId}-opp-value`}
                      type="number"
                      min={0}
                      step={50}
                      value={oppValue}
                      onChange={(e) => setOppValue(e.target.value)}
                    />
                  </div>
                  <div className="space-y-1">
                    <label
                      htmlFor={`${baseId}-opp-status`}
                      className="text-foreground block text-xs font-medium"
                    >
                      Status
                    </label>
                    <select
                      id={`${baseId}-opp-status`}
                      value={oppStatus}
                      onChange={(e) =>
                        setOppStatus(
                          e.target.value as "open" | "won" | "lost" | "abandoned",
                        )
                      }
                      className="border-input bg-background text-foreground focus-visible:ring-ring min-h-9 w-full rounded-md border px-2.5 text-sm focus-visible:ring-2 focus-visible:outline-none"
                    >
                      <option value="open">Open</option>
                      <option value="won">Won</option>
                      <option value="lost">Lost</option>
                      <option value="abandoned">Abandoned</option>
                    </select>
                  </div>
                </div>

                <Button
                  type="submit"
                  size="sm"
                  disabled={!ghlConfigured || createOpportunity.isPending}
                  className="min-h-9 w-full"
                >
                  {createOpportunity.isPending
                    ? "Creating..."
                    : "Create Opportunity"}
                </Button>
              </form>
            </CardContent>
          </Card>
        </div>
      )}

      {/* SECTION 3: WORKFLOWS LIST + TRIGGER WITH DRY-RUN TOGGLE */}
      {section === "workflows" && (
        <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
          <Card className="border-border bg-card shadow-xs lg:col-span-6">
            <CardHeader>
              <CardTitle className="text-base">
                Available GHL Workflows
              </CardTitle>
              <CardDescription>
                Published and draft workflows loaded from GET /workflows/.
              </CardDescription>
            </CardHeader>
            <CardContent>
              {!ghlConfigured ? (
                <p className="text-muted-foreground text-sm">
                  Configure GoHighLevel credentials above to list workflows.
                </p>
              ) : workflows.length === 0 ? (
                <p className="text-muted-foreground text-sm">
                  No workflows found for this location.
                </p>
              ) : (
                <ul className="border-border divide-border divide-y rounded-lg border">
                  {workflows.map((wf) => (
                    <li
                      key={wf.id}
                      className="flex items-center justify-between gap-2 px-3 py-2.5 text-sm"
                    >
                      <div className="min-w-0">
                        <p className="text-foreground truncate font-medium">
                          {wf.name}
                        </p>
                        <p className="text-muted-foreground font-mono text-xs">
                          {wf.id}
                        </p>
                      </div>
                      <div className="flex shrink-0 items-center gap-2">
                        <Badge variant="outline" className="text-[11px]">
                          {firstText(wf.status, "published")}
                        </Badge>
                        <Button
                          type="button"
                          size="sm"
                          variant="outline"
                          className="min-h-8 text-xs"
                          onClick={() => setWfId(wf.id)}
                        >
                          Select
                        </Button>
                      </div>
                    </li>
                  ))}
                </ul>
              )}
            </CardContent>
          </Card>

          <Card className="border-border bg-card shadow-xs lg:col-span-6">
            <CardHeader>
              <CardTitle className="text-base">
                Trigger Workflow (with Dry-Run Guard)
              </CardTitle>
              <CardDescription>
                Test safely in Dry-Run mode first or enroll a contact into a
                live GoHighLevel workflow.
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              <form onSubmit={handleTriggerWorkflow} className="space-y-3">
                <div className="space-y-1">
                  <label
                    htmlFor={`${baseId}-wf-id`}
                    className="text-foreground block text-xs font-medium"
                  >
                    Workflow ID
                  </label>
                  <Input
                    id={`${baseId}-wf-id`}
                    required
                    value={wfId}
                    onChange={(e) => setWfId(e.target.value)}
                    placeholder="wf_speed_to_lead"
                  />
                </div>
                <div className="space-y-1">
                  <label
                    htmlFor={`${baseId}-wf-contact`}
                    className="text-foreground block text-xs font-medium"
                  >
                    Contact ID
                  </label>
                  <Input
                    id={`${baseId}-wf-contact`}
                    required
                    value={wfContactId}
                    onChange={(e) => setWfContactId(e.target.value)}
                    placeholder="cnt_12345"
                  />
                </div>

                <div className="flex items-center gap-2.5 pt-1">
                  <input
                    id={`${baseId}-wf-dry-run`}
                    type="checkbox"
                    checked={wfDryRun}
                    onChange={(e) => setWfDryRun(e.target.checked)}
                    className="accent-primary size-4 rounded border"
                  />
                  <label
                    htmlFor={`${baseId}-wf-dry-run`}
                    className="text-foreground text-sm"
                  >
                    Dry run only (validate IDs and endpoint without enrolling
                    contact)
                  </label>
                </div>

                <Button
                  type="submit"
                  size="sm"
                  variant={wfDryRun ? "secondary" : "default"}
                  disabled={!ghlConfigured || triggerWorkflow.isPending}
                  className="min-h-9 w-full gap-1.5"
                >
                  <Play className="size-3.5" aria-hidden="true" />
                  <span>
                    {triggerWorkflow.isPending
                      ? "Running..."
                      : wfDryRun
                        ? "Run Workflow Dry-Run"
                        : "Trigger Live Workflow"}
                  </span>
                </Button>
              </form>

              {wfResultMessage && (
                <div
                  role="status"
                  className="border-border bg-muted/50 text-foreground rounded-lg border px-3 py-2.5 text-xs"
                >
                  {wfResultMessage}
                </div>
              )}
            </CardContent>
          </Card>
        </div>
      )}

      {/* SECTION 4: CONVERSATIONS SEARCH */}
      {section === "conversations" && (
        <Card className="border-border bg-card shadow-xs">
          <CardHeader>
            <CardTitle className="text-base">
              Conversations Search (GET /conversations/search)
            </CardTitle>
            <CardDescription>
              Search SMS, email, and social threads across your GoHighLevel
              sub-account.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            <div role="search">
              <form
                onSubmit={handleSearchConversations}
                className="flex flex-wrap items-center gap-2"
              >
                <label htmlFor={`${baseId}-conv-q`} className="sr-only">
                  Search conversations
                </label>
                <Input
                  id={`${baseId}-conv-q`}
                  type="search"
                  className="min-w-48 flex-1"
                  value={convSearchDraft}
                  onChange={(e) => setConvSearchDraft(e.target.value)}
                  placeholder="Search contact name, phone, or keyword..."
                />
                <Button
                  type="submit"
                  size="sm"
                  disabled={!ghlConfigured}
                  className="min-h-9 gap-1.5"
                >
                  <Search className="size-3.5" aria-hidden="true" />
                  <span>Search Conversations</span>
                </Button>
              </form>
            </div>

            {!ghlConfigured ? (
              <p className="text-muted-foreground text-sm">
                Configure GoHighLevel credentials above to search conversations.
              </p>
            ) : conversations.length === 0 ? (
              <p className="text-muted-foreground text-sm">
                No conversations matched this query.
              </p>
            ) : (
              <ul className="border-border divide-border divide-y rounded-lg border">
                {conversations.map((conv) => {
                  const name = firstText(
                    conv.contact_name,
                    conv.contactName,
                    conv.fullName,
                    conv.email,
                    conv.id,
                  );
                  const body =
                    conv.last_message_body ?? conv.lastMessageBody ?? "";
                  const unread = conv.unread_count ?? conv.unreadCount ?? 0;
                  return (
                    <li key={conv.id} className="space-y-1 px-3 py-3 text-sm">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="text-foreground font-medium">
                          {name}
                        </span>
                        <div className="flex items-center gap-1.5">
                          {conv.type && (
                            <Badge variant="outline" className="text-[11px]">
                              {conv.type}
                            </Badge>
                          )}
                          {unread > 0 && (
                            <Badge variant="default" className="text-[11px]">
                              {unread} unread
                            </Badge>
                          )}
                        </div>
                      </div>
                      <p className="text-muted-foreground text-xs break-words">
                        {body || "No message preview available."}
                      </p>
                    </li>
                  );
                })}
              </ul>
            )}
          </CardContent>
        </Card>
      )}

      {/* SECTION 5: CUSTOM FIELDS INSPECTOR */}
      {section === "custom_fields" && (
        <Card className="border-border bg-card shadow-xs">
          <CardHeader>
            <CardTitle className="text-base">
              Custom Fields Inspector (GET /locations/&#123;id&#125;/customFields)
            </CardTitle>
            <CardDescription>
              Inspect location custom field keys and data types for clean CRM
              and LinkedIn mapping.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-3">
            <div role="status" aria-live="polite" className="sr-only">
              {copyStatusText}
            </div>
            {!ghlConfigured ? (
              <p className="text-muted-foreground text-sm">
                Configure GoHighLevel credentials above to inspect custom
                fields.
              </p>
            ) : customFields.length === 0 ? (
              <p className="text-muted-foreground text-sm">
                No custom fields found for this location.
              </p>
            ) : (
              <div className="border-border overflow-x-auto rounded-lg border">
                <table className="w-full border-collapse text-left text-sm">
                  <caption className="sr-only">
                    GoHighLevel location custom fields
                  </caption>
                  <thead className="bg-muted/50 border-border border-b text-xs uppercase">
                    <tr>
                      <th scope="col" className="px-3 py-2.5 font-medium">
                        Name
                      </th>
                      <th scope="col" className="px-3 py-2.5 font-medium">
                        Field Key
                      </th>
                      <th scope="col" className="px-3 py-2.5 font-medium">
                        Type
                      </th>
                      <th scope="col" className="px-3 py-2.5 font-medium">
                        Model
                      </th>
                      <th scope="col" className="px-3 py-2.5 font-medium">
                        Action
                      </th>
                    </tr>
                  </thead>
                  <tbody className="divide-border divide-y">
                    {customFields.map((field) => {
                      const key = field.field_key ?? field.fieldKey ?? field.id;
                      const dataType = field.data_type ?? field.dataType ?? "TEXT";
                      return (
                        <tr key={field.id}>
                          <td className="text-foreground px-3 py-2 font-medium">
                            {field.name}
                          </td>
                          <td className="text-muted-foreground px-3 py-2 font-mono text-xs">
                            {key}
                          </td>
                          <td className="px-3 py-2">
                            <Badge variant="secondary" className="text-[11px]">
                              {dataType}
                            </Badge>
                          </td>
                          <td className="text-muted-foreground px-3 py-2 text-xs">
                            {field.model ?? "contact"}
                          </td>
                          <td className="px-3 py-2">
                            <Button
                              type="button"
                              size="sm"
                              variant="ghost"
                              className="h-8 gap-1 px-2 text-xs"
                              aria-label={`Copy field key for ${field.name}`}
                              onClick={() =>
                                handleCopyCustomFieldKey(field.id, key)
                              }
                            >
                              {copiedFieldId === field.id ? (
                                <Check className="size-3.5" aria-hidden="true" />
                              ) : (
                                <Copy className="size-3.5" aria-hidden="true" />
                              )}
                              <span>
                                {copiedFieldId === field.id ? "Copied" : "Copy Key"}
                              </span>
                            </Button>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </CardContent>
        </Card>
      )}
    </div>
  );
}
