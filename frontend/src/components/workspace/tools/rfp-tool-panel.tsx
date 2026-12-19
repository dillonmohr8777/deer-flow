"use client";

import {
  AlertTriangle,
  CheckCircle2,
  FileCode2,
  FileJson,
  FileText,
  FolderPlus,
  Plus,
  Printer,
  RefreshCw,
  Save,
  Send,
  Sparkles,
  Trash2,
  Upload,
  X,
  XCircle,
} from "lucide-react";
import {
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type DragEvent,
  type FormEvent,
  type KeyboardEvent,
} from "react";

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
import { Textarea } from "@/components/ui/textarea";
import { exportRfp, getRfpExportUrl } from "@/core/tools/api";
import {
  useAnalyzeRfp,
  useCreateRfp,
  useDeleteRfp,
  useDraftRfpSection,
  useGhlPipelines,
  useGhlStatus,
  usePushRfpToGhl,
  useRfp,
  useRfps,
  useUpdateRfp,
} from "@/core/tools/hooks";
import {
  RFP_SECTION_META,
  type ComplianceStatus,
  type RfpComplianceRow,
  type RfpDocument,
  type RfpFitBreakdown,
  type RfpPricingItem,
  type RfpRecommendation,
  type RfpSectionKey,
  type RfpStatus,
  type ToolPanelProps,
} from "@/core/tools/types";
import { cn } from "@/lib/utils";

const FIELD_CLASS =
  "border-input bg-background text-foreground focus-visible:ring-ring min-h-10 w-full min-w-0 rounded-md border px-3 py-2 text-sm shadow-xs focus-visible:outline-none focus-visible:ring-2 disabled:cursor-not-allowed disabled:opacity-60";

const RFP_STATUS_OPTIONS: readonly { value: RfpStatus; label: string }[] = [
  { value: "draft", label: "Draft" },
  { value: "in_review", label: "In Review" },
  { value: "submitted", label: "Submitted" },
  { value: "won", label: "Won" },
  { value: "lost", label: "Lost" },
  { value: "no_bid", label: "No Bid" },
];

const COMPLIANCE_STATUS_OPTIONS: readonly {
  value: ComplianceStatus;
  label: string;
}[] = [
  { value: "compliant", label: "Compliant" },
  { value: "partial", label: "Partial" },
  { value: "gap", label: "Gap" },
  { value: "tbd", label: "TBD" },
];

const BREAKDOWN_META: readonly {
  key: keyof RfpFitBreakdown;
  label: string;
  max: number;
  isPenalty?: boolean;
}[] = [
  { key: "scope_alignment", label: "Scope Alignment", max: 30 },
  { key: "budget_viability", label: "Budget Viability", max: 25 },
  { key: "timeline_feasibility", label: "Timeline Feasibility", max: 20 },
  {
    key: "mrr_expansion_potential",
    label: "MRR Expansion Potential",
    max: 25,
  },
  { key: "risk_penalty", label: "Risk Penalty", max: 25, isPenalty: true },
];

const CURRENCY_FMT = new Intl.NumberFormat("en-US", {
  style: "currency",
  currency: "USD",
  maximumFractionDigits: 0,
});

function formatCurrency(value: number | null | undefined): string {
  const safe = typeof value === "number" && Number.isFinite(value) ? value : 0;
  return CURRENCY_FMT.format(safe);
}

function deriveRecommendation(rfp: RfpDocument): RfpRecommendation {
  if (rfp.analysis?.recommendation) return rfp.analysis.recommendation;
  if (rfp.recommendation) return rfp.recommendation;
  if (rfp.go_no_go_score >= 70) return "go";
  if (rfp.go_no_go_score >= 45) return "conditional_go";
  return "no_go";
}

function recommendationPresentation(rec: RfpRecommendation): {
  label: string;
  badgeClass: string;
  barClass: string;
} {
  if (rec === "go") {
    return {
      label: "GO",
      badgeClass:
        "border-emerald-600/30 bg-emerald-600/15 text-emerald-800 dark:text-emerald-300",
      barClass: "bg-emerald-600 dark:bg-emerald-500",
    };
  }
  if (rec === "conditional_go") {
    return {
      label: "CONDITIONAL GO",
      badgeClass:
        "border-amber-600/30 bg-amber-500/15 text-amber-900 dark:text-amber-300",
      barClass: "bg-amber-500",
    };
  }
  return {
    label: "NO GO",
    badgeClass:
      "border-rose-600/30 bg-rose-600/15 text-rose-800 dark:text-rose-300",
    barClass: "bg-rose-600 dark:bg-rose-500",
  };
}

function priorityBadgeClass(priority: string): string {
  const normalized = priority.toLowerCase();
  if (normalized === "mandatory" || normalized === "high") {
    return "border-rose-600/30 bg-rose-500/10 text-rose-800 dark:text-rose-300";
  }
  if (normalized === "medium") {
    return "border-amber-600/30 bg-amber-500/10 text-amber-900 dark:text-amber-300";
  }
  return "border-border bg-muted text-muted-foreground";
}

function emptySections(): Record<RfpSectionKey, string> {
  return {
    executive_summary: "",
    understanding_and_scope: "",
    technical_architecture: "",
    delivery_timeline: "",
    proof_and_case_studies: "",
    terms_and_risk_mitigation: "",
  };
}

function normalizeSections(
  sections?: Partial<Record<RfpSectionKey, string>>,
): Record<RfpSectionKey, string> {
  const base = emptySections();
  if (!sections) return base;
  for (const meta of RFP_SECTION_META) {
    base[meta.key] = sections[meta.key] ?? "";
  }
  return base;
}

function computePricingTotals(items: RfpPricingItem[]): {
  oneTimeTotal: number;
  monthlyMrrTotal: number;
  twelveMonthValue: number;
} {
  let oneTimeTotal = 0;
  let monthlyMrrTotal = 0;
  for (const item of items) {
    const qty = Number.isFinite(item.quantity) ? Math.max(0, item.quantity) : 0;
    const price = Number.isFinite(item.unit_price_usd)
      ? Math.max(0, item.unit_price_usd)
      : 0;
    const line = qty * price;
    if (item.billing_type === "monthly_mrr") {
      monthlyMrrTotal += line;
    } else {
      oneTimeTotal += line;
    }
  }
  return {
    oneTimeTotal,
    monthlyMrrTotal,
    twelveMonthValue: oneTimeTotal + monthlyMrrTotal * 12,
  };
}

function openNativeDialog(dialog: HTMLDialogElement | null): void {
  if (!dialog) return;
  if (typeof dialog.showModal === "function") {
    if (!dialog.open) {
      dialog.showModal();
    }
  } else {
    dialog.setAttribute("open", "");
  }
}

function closeNativeDialog(dialog: HTMLDialogElement | null): void {
  if (!dialog) return;
  if (typeof dialog.close === "function" && dialog.open) {
    dialog.close();
  } else {
    dialog.removeAttribute("open");
  }
}

function triggerFileDownload(
  content: string,
  contentType: string,
  filename: string,
): void {
  const blob = new Blob([content], { type: contentType });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function readUploadedFileText(file: File): Promise<string> {
  if (typeof file.text === "function") {
    return file.text();
  }
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () =>
      resolve(typeof reader.result === "string" ? reader.result : "");
    reader.onerror = () => reject(new Error("Could not read file."));
    reader.readAsText(file);
  });
}

export function RfpToolPanel({ onNotify, onOpenTab }: ToolPanelProps) {
  const uid = useId();
  const rfpsQuery = useRfps();
  const rfps = useMemo(() => rfpsQuery.data ?? [], [rfpsQuery.data]);

  const [selectedRfpId, setSelectedRfpId] = useState<string | null>(null);
  const [searchTerm, setSearchTerm] = useState("");
  const [activeSection, setActiveSection] =
    useState<RfpSectionKey>("executive_summary");
  const [draftInstructions, setDraftInstructions] = useState("");
  const [statusMessage, setStatusMessage] = useState<string | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [exportBusy, setExportBusy] = useState<string | null>(null);
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);
  const [rawTextExpanded, setRawTextExpanded] = useState(false);

  // Native modal dialogs
  const newRfpDialogRef = useRef<HTMLDialogElement | null>(null);
  const [newRfpOpen, setNewRfpOpen] = useState(false);
  const [newTitle, setNewTitle] = useState("");
  const [newClientName, setNewClientName] = useState("");
  const [newClientCompany, setNewClientCompany] = useState("");
  const [newClientEmail, setNewClientEmail] = useState("");
  const [newDueDate, setNewDueDate] = useState("");
  const [newBudgetHint, setNewBudgetHint] = useState("");
  const [newRawText, setNewRawText] = useState("");
  const [newFileError, setNewFileError] = useState<string | null>(null);
  const [newTitleError, setNewTitleError] = useState<string | null>(null);
  const [dragActive, setDragActive] = useState(false);

  const ghlDialogRef = useRef<HTMLDialogElement | null>(null);
  const [ghlModalOpen, setGhlModalOpen] = useState(false);
  const [ghlPipelineId, setGhlPipelineId] = useState("");
  const [ghlStageId, setGhlStageId] = useState("");
  const [ghlContactEmail, setGhlContactEmail] = useState("");

  // Editable local draft state for active RFP
  const [draftStatus, setDraftStatus] = useState<RfpStatus>("draft");
  const [draftRawText, setDraftRawText] = useState("");
  const [draftSections, setDraftSections] =
    useState<Record<RfpSectionKey, string>>(emptySections);
  const [draftCompliance, setDraftCompliance] = useState<RfpComplianceRow[]>(
    [],
  );
  const [draftPricing, setDraftPricing] = useState<RfpPricingItem[]>([]);
  const [isDirty, setIsDirty] = useState(false);

  const sectionTabRefs = useRef<Record<string, HTMLButtonElement | null>>({});

  const effectiveSelectedId = useMemo(() => {
    if (selectedRfpId && rfps.some((item) => item.id === selectedRfpId)) {
      return selectedRfpId;
    }
    return rfps[0]?.id ?? null;
  }, [rfps, selectedRfpId]);

  const detailQuery = useRfp(effectiveSelectedId);
  const activeRfp: RfpDocument | null = useMemo(() => {
    if (detailQuery.data?.id === effectiveSelectedId) {
      return detailQuery.data;
    }
    return rfps.find((item) => item.id === effectiveSelectedId) ?? null;
  }, [detailQuery.data, effectiveSelectedId, rfps]);

  const ghlStatusQuery = useGhlStatus();
  const ghlConnected = Boolean(
    ghlStatusQuery.data?.connected ?? ghlStatusQuery.data?.configured,
  );
  const ghlPipelinesQuery = useGhlPipelines(ghlModalOpen && ghlConnected);
  const ghlPipelines = useMemo(
    () => ghlPipelinesQuery.data ?? [],
    [ghlPipelinesQuery.data],
  );

  const createRfpMutation = useCreateRfp();
  const updateRfpMutation = useUpdateRfp();
  const deleteRfpMutation = useDeleteRfp();
  const analyzeRfpMutation = useAnalyzeRfp();
  const draftSectionMutation = useDraftRfpSection();
  const pushGhlMutation = usePushRfpToGhl();

  // Hydrate editable state when active RFP changes
  useEffect(() => {
    if (!activeRfp) {
      setDraftStatus("draft");
      setDraftRawText("");
      setDraftSections(emptySections());
      setDraftCompliance([]);
      setDraftPricing([]);
      setIsDirty(false);
      return;
    }
    setDraftStatus(activeRfp.status);
    setDraftRawText(activeRfp.raw_rfp_text ?? "");
    setDraftSections(normalizeSections(activeRfp.sections));
    setDraftCompliance(
      Array.isArray(activeRfp.compliance_matrix)
        ? activeRfp.compliance_matrix
        : [],
    );
    setDraftPricing(
      Array.isArray(activeRfp.pricing_items) ? activeRfp.pricing_items : [],
    );
    setIsDirty(false);
  }, [activeRfp]);

  useEffect(() => {
    if (newRfpOpen) {
      openNativeDialog(newRfpDialogRef.current);
    } else {
      closeNativeDialog(newRfpDialogRef.current);
    }
  }, [newRfpOpen]);

  useEffect(() => {
    if (ghlModalOpen) {
      openNativeDialog(ghlDialogRef.current);
    } else {
      closeNativeDialog(ghlDialogRef.current);
    }
  }, [ghlModalOpen]);

  const filteredRfps = useMemo(() => {
    const q = searchTerm.trim().toLowerCase();
    if (!q) return rfps;
    return rfps.filter(
      (item) =>
        item.title.toLowerCase().includes(q) ||
        item.client_company.toLowerCase().includes(q) ||
        item.client_name.toLowerCase().includes(q),
    );
  }, [rfps, searchTerm]);

  const pricingTotals = useMemo(
    () => computePricingTotals(draftPricing),
    [draftPricing],
  );

  function announce(msg: string) {
    setErrorMessage(null);
    setStatusMessage(msg);
    onNotify?.(msg);
  }

  function showError(err: unknown, fallback: string) {
    const msg = err instanceof Error && err.message ? err.message : fallback;
    setErrorMessage(msg);
    setStatusMessage(null);
  }

  async function handleFileLoad(file: File | null | undefined) {
    if (!file) return;
    const lowerName = file.name.toLowerCase();
    if (
      !lowerName.endsWith(".txt") &&
      !lowerName.endsWith(".md") &&
      file.type !== "text/plain" &&
      file.type !== "text/markdown"
    ) {
      setNewFileError("Upload a .txt or .md RFP file.");
      return;
    }
    try {
      const content = await readUploadedFileText(file);
      setNewFileError(null);
      setNewRawText(content);
      if (!newTitle.trim()) {
        const cleanTitle = file.name
          .replace(/\.(txt|md)$/i, "")
          .replace(/[_-]+/g, " ")
          .trim();
        if (cleanTitle) setNewTitle(cleanTitle);
      }
    } catch (err) {
      setNewFileError(
        err instanceof Error ? err.message : "Could not read uploaded file.",
      );
    }
  }

  function handleDrop(event: DragEvent<HTMLDivElement>) {
    event.preventDefault();
    setDragActive(false);
    const file = event.dataTransfer.files?.[0];
    void handleFileLoad(file);
  }

  async function handleCreateRfp(event: FormEvent) {
    event.preventDefault();
    const trimmedTitle = newTitle.trim();
    if (!trimmedTitle) {
      setNewTitleError("Enter an RFP title before creating.");
      return;
    }
    setNewTitleError(null);
    const parsedBudget = newBudgetHint.trim()
      ? Number(newBudgetHint.trim())
      : null;

    try {
      const created = await createRfpMutation.mutateAsync({
        title: trimmedTitle,
        client_name: newClientName.trim() || undefined,
        client_company: newClientCompany.trim() || undefined,
        client_email: newClientEmail.trim() || undefined,
        due_date: newDueDate.trim() || undefined,
        budget_hint_usd:
          parsedBudget !== null && Number.isFinite(parsedBudget)
            ? parsedBudget
            : null,
        raw_rfp_text: newRawText.trim() || undefined,
      });
      setSelectedRfpId(created.id);
      setNewRfpOpen(false);
      setNewTitle("");
      setNewClientName("");
      setNewClientCompany("");
      setNewClientEmail("");
      setNewDueDate("");
      setNewBudgetHint("");
      setNewRawText("");
      setNewFileError(null);
      announce(`Created RFP "${created.title}" with Go/No-Go analysis.`);
    } catch (err) {
      showError(err, "Failed to create RFP.");
    }
  }

  async function handleSaveAll(override?: {
    status?: RfpStatus;
    sections?: Record<RfpSectionKey, string>;
    compliance_matrix?: RfpComplianceRow[];
    pricing_items?: RfpPricingItem[];
  }) {
    if (!activeRfp) return;
    try {
      const updated = await updateRfpMutation.mutateAsync({
        rfpId: activeRfp.id,
        payload: {
          status: override?.status ?? draftStatus,
          raw_rfp_text: draftRawText,
          sections: override?.sections ?? draftSections,
          compliance_matrix: override?.compliance_matrix ?? draftCompliance,
          pricing_items: override?.pricing_items ?? draftPricing,
        },
      });
      setDraftStatus(updated.status);
      setIsDirty(false);
      announce(`Saved changes to "${updated.title}".`);
    } catch (err) {
      showError(err, "Could not save RFP changes.");
    }
  }

  async function handleReanalyze() {
    if (!activeRfp) return;
    try {
      const updated = await analyzeRfpMutation.mutateAsync({
        rfpId: activeRfp.id,
        rawRfpText: draftRawText,
      });
      setDraftCompliance(
        Array.isArray(updated.compliance_matrix)
          ? updated.compliance_matrix
          : [],
      );
      announce(
        `Re-analyzed "${updated.title}": Fit Score ${updated.go_no_go_score}/100.`,
      );
    } catch (err) {
      showError(err, "Could not re-analyze RFP.");
    }
  }

  async function handleDraftSection(sectionKey: RfpSectionKey) {
    if (!activeRfp) return;
    try {
      const res = await draftSectionMutation.mutateAsync({
        rfpId: activeRfp.id,
        payload: {
          section_key: sectionKey,
          instructions: draftInstructions.trim() || undefined,
        },
      });
      setDraftSections((prev) => ({
        ...prev,
        [sectionKey]: res.content,
      }));
      setIsDirty(false);
      const label =
        RFP_SECTION_META.find((item) => item.key === sectionKey)?.label ??
        sectionKey;
      announce(`Drafted ${label} in Momentum AI voice.`);
    } catch (err) {
      showError(err, "Could not draft proposal section.");
    }
  }

  async function handleExport(
    format: "html" | "markdown" | "json",
    mode: "preview" | "download",
  ) {
    if (!activeRfp) return;
    const busyKey = `${mode}-${format}`;
    setExportBusy(busyKey);
    try {
      const result = await exportRfp(activeRfp.id, format);
      if (mode === "preview") {
        const blob = new Blob([result.content], {
          type: "text/html;charset=utf-8",
        });
        const blobUrl = URL.createObjectURL(blob);
        const win = window.open(blobUrl, "_blank", "noopener,noreferrer");
        if (!win) {
          window.open(
            getRfpExportUrl(activeRfp.id, "html"),
            "_blank",
            "noopener,noreferrer",
          );
        }
        window.setTimeout(() => URL.revokeObjectURL(blobUrl), 60_000);
        announce(`Opened print-ready preview for "${activeRfp.title}".`);
      } else {
        triggerFileDownload(
          result.content,
          result.contentType,
          result.filename,
        );
        announce(`Downloaded ${result.filename}.`);
      }
    } catch (err) {
      showError(err, `Failed to export RFP as ${format.toUpperCase()}.`);
    } finally {
      setExportBusy(null);
    }
  }

  function openGhlPushModal() {
    if (!activeRfp) return;
    setGhlContactEmail(activeRfp.client_email ?? "");
    setGhlPipelineId("");
    setGhlStageId("");
    setGhlModalOpen(true);
  }

  async function handlePushToGhl(event: FormEvent) {
    event.preventDefault();
    if (!activeRfp) return;
    try {
      const res = await pushGhlMutation.mutateAsync({
        rfpId: activeRfp.id,
        payload: {
          pipeline_id: ghlPipelineId.trim() || undefined,
          stage_id: ghlStageId.trim() || undefined,
          contact_email: ghlContactEmail.trim() || undefined,
        },
      });
      setGhlModalOpen(false);
      announce(
        res.opportunity_id
          ? `Pushed deal to GHL (Opportunity ${res.opportunity_id}).`
          : (res.detail ?? "Pushed RFP deal to GoHighLevel."),
      );
    } catch (err) {
      showError(err, "Could not push RFP deal to GoHighLevel.");
    }
  }

  async function handleDeleteRfp(rfpId: string) {
    try {
      await deleteRfpMutation.mutateAsync(rfpId);
      setConfirmDeleteId(null);
      if (selectedRfpId === rfpId) {
        setSelectedRfpId(null);
      }
      announce("Deleted RFP document.");
    } catch (err) {
      showError(err, "Could not delete RFP.");
    }
  }

  function updateComplianceRow(
    index: number,
    patch: Partial<RfpComplianceRow>,
  ) {
    setDraftCompliance((prev) =>
      prev.map((row, idx) => (idx === index ? { ...row, ...patch } : row)),
    );
    setIsDirty(true);
  }

  function addComplianceRow() {
    const nextNum = draftCompliance.length + 1;
    setDraftCompliance((prev) => [
      ...prev,
      {
        req_id: `REQ-${String(nextNum).padStart(2, "0")}`,
        requirement: "",
        priority: "mandatory",
        status: "tbd",
        response: "",
        evidence: "",
      },
    ]);
    setIsDirty(true);
  }

  function removeComplianceRow(index: number) {
    setDraftCompliance((prev) => prev.filter((_, idx) => idx !== index));
    setIsDirty(true);
  }

  function updatePricingItem(index: number, patch: Partial<RfpPricingItem>) {
    setDraftPricing((prev) =>
      prev.map((item, idx) => (idx === index ? { ...item, ...patch } : item)),
    );
    setIsDirty(true);
  }

  function addPricingItem(billingType: "one_time" | "monthly_mrr") {
    setDraftPricing((prev) => [
      ...prev,
      {
        id: `item-${Date.now()}-${prev.length + 1}`,
        name:
          billingType === "monthly_mrr"
            ? "Managed AI Agent Retainer"
            : "Discovery & Architecture Sprint",
        billing_type: billingType,
        quantity: 1,
        unit_price_usd: billingType === "monthly_mrr" ? 3500 : 5000,
      },
    ]);
    setIsDirty(true);
  }

  function removePricingItem(index: number) {
    setDraftPricing((prev) => prev.filter((_, idx) => idx !== index));
    setIsDirty(true);
  }

  function handleSectionKeyDown(
    event: KeyboardEvent<HTMLButtonElement>,
    index: number,
  ) {
    const total = RFP_SECTION_META.length;
    let nextIndex: number | null = null;
    if (event.key === "ArrowRight") nextIndex = (index + 1) % total;
    else if (event.key === "ArrowLeft") nextIndex = (index - 1 + total) % total;
    else if (event.key === "Home") nextIndex = 0;
    else if (event.key === "End") nextIndex = total - 1;
    if (nextIndex === null) return;
    event.preventDefault();
    const targetMeta = RFP_SECTION_META[nextIndex];
    if (!targetMeta) return;
    setActiveSection(targetMeta.key);
    const btn = sectionTabRefs.current[targetMeta.key];
    btn?.focus();
    btn?.scrollIntoView({ block: "nearest", inline: "nearest" });
  }

  const activeRec = activeRfp ? deriveRecommendation(activeRfp) : "conditional_go";
  const recMeta = recommendationPresentation(activeRec);
  const selectedPipelineObj = ghlPipelines.find((p) => p.id === ghlPipelineId);

  const complianceCounts = useMemo(() => {
    const counts: Record<ComplianceStatus, number> = {
      compliant: 0,
      partial: 0,
      gap: 0,
      tbd: 0,
    };
    for (const row of draftCompliance) {
      if (row.status in counts) {
        counts[row.status] += 1;
      }
    }
    return counts;
  }, [draftCompliance]);

  const activeSectionMeta =
    RFP_SECTION_META.find((item) => item.key === activeSection) ??
    RFP_SECTION_META[0]!;
  const activeSectionText = draftSections[activeSection] ?? "";
  const activeWordCount = activeSectionText.trim()
    ? activeSectionText.trim().split(/\s+/).length
    : 0;

  return (
    <div className="space-y-5">
      {/* Live status & error banners */}
      {statusMessage ? (
        <div
          role="status"
          aria-live="polite"
          className="border-emerald-600/30 bg-emerald-500/10 text-emerald-900 dark:text-emerald-200 flex items-center justify-between gap-3 rounded-lg border px-4 py-2.5 text-sm"
        >
          <span className="flex items-center gap-2">
            <CheckCircle2 className="size-4 shrink-0" aria-hidden="true" />
            {statusMessage}
          </span>
          <button
            type="button"
            className="text-xs underline underline-offset-2"
            onClick={() => setStatusMessage(null)}
          >
            Dismiss
          </button>
        </div>
      ) : null}

      {errorMessage ? (
        <div
          role="alert"
          className="border-destructive/40 bg-destructive/10 text-destructive flex items-center justify-between gap-3 rounded-lg border px-4 py-2.5 text-sm"
        >
          <span className="flex items-center gap-2">
            <AlertTriangle className="size-4 shrink-0" aria-hidden="true" />
            {errorMessage}
          </span>
          <button
            type="button"
            className="text-xs underline underline-offset-2"
            onClick={() => setErrorMessage(null)}
          >
            Dismiss
          </button>
        </div>
      ) : null}

      {/* Main split layout: Left RFP selector rail + Right active proposal builder */}
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-[300px_minmax(0,1fr)]">
        {/* Left rail: RFP Selector */}
        <aside aria-label="RFP list" className="min-w-0 space-y-3">
          <Card className="gap-4 py-4">
            <CardHeader className="px-4 pb-0">
              <div className="flex items-center justify-between gap-2">
                <div>
                  <CardTitle className="text-base">RFP Pipeline</CardTitle>
                  <CardDescription>
                    {rfps.length} {rfps.length === 1 ? "proposal" : "proposals"}
                  </CardDescription>
                </div>
                <Button
                  type="button"
                  size="sm"
                  onClick={() => setNewRfpOpen(true)}
                >
                  <FolderPlus className="size-4" aria-hidden="true" />
                  New RFP
                </Button>
              </div>
            </CardHeader>
            <CardContent className="space-y-3 px-4">
              <div role="search">
                <label htmlFor={`${uid}-rfp-search`} className="sr-only">
                  Filter RFPs
                </label>
                <Input
                  id={`${uid}-rfp-search`}
                  type="search"
                  placeholder="Search title or company..."
                  value={searchTerm}
                  onChange={(e) => setSearchTerm(e.target.value)}
                />
              </div>

              {rfpsQuery.isLoading ? (
                <p className="text-muted-foreground py-6 text-center text-sm">
                  Loading RFPs...
                </p>
              ) : filteredRfps.length === 0 ? (
                <div className="border-border rounded-lg border border-dashed p-5 text-center">
                  <p className="text-sm font-medium">No RFPs found</p>
                  <p className="text-muted-foreground mt-1 text-xs">
                    Paste an RFP brief or upload a .txt/.md document to run
                    Go/No-Go scoring and build a branded proposal.
                  </p>
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    className="mt-3"
                    onClick={() => setNewRfpOpen(true)}
                  >
                    <Plus className="size-4" aria-hidden="true" />
                    Create First RFP
                  </Button>
                </div>
              ) : (
                <ul className="space-y-2" role="list">
                  {filteredRfps.map((item) => {
                    const selected = item.id === activeRfp?.id;
                    const itemRec = recommendationPresentation(
                      deriveRecommendation(item),
                    );
                    return (
                      <li key={item.id}>
                        <button
                          type="button"
                          onClick={() => {
                            setSelectedRfpId(item.id);
                            setConfirmDeleteId(null);
                          }}
                          aria-current={selected ? "true" : undefined}
                          className={cn(
                            "hover:bg-accent/60 focus-visible:ring-ring w-full rounded-lg border p-3 text-left transition-colors focus-visible:ring-2 focus-visible:outline-none",
                            selected
                              ? "border-primary bg-accent/50"
                              : "border-border bg-card",
                          )}
                        >
                          <div className="flex items-start justify-between gap-2">
                            <span className="line-clamp-2 text-sm font-medium">
                              {item.title}
                            </span>
                            <Badge
                              variant="outline"
                              className={cn(
                                "shrink-0 text-[11px]",
                                itemRec.badgeClass,
                              )}
                            >
                              {item.go_no_go_score}
                            </Badge>
                          </div>
                          <p className="text-muted-foreground mt-1 truncate text-xs">
                            {item.client_company || item.client_name || "Unassigned client"}
                          </p>
                          <div className="mt-2 flex flex-wrap items-center justify-between gap-1.5 text-xs">
                            <Badge variant="secondary" className="capitalize">
                              {item.status.replace("_", " ")}
                            </Badge>
                            <span className="font-medium tabular-nums">
                              {formatCurrency(item.monthly_mrr_usd)}/mo
                            </span>
                          </div>
                        </button>
                      </li>
                    );
                  })}
                </ul>
              )}
            </CardContent>
          </Card>
        </aside>

        {/* Right workspace: Active RFP Builder */}
        <div className="min-w-0 space-y-5">
          {!activeRfp ? (
            <Card>
              <CardContent className="flex flex-col items-center justify-center py-14 text-center">
                <img
                  src="/tools/brand/momentum-ai-logo-horizontal.svg"
                  alt="Momentum AI, Managed Agent Services"
                  className="mb-5 h-10 w-auto rounded bg-white px-3 py-1.5"
                />
                <h2 className="text-lg font-semibold">
                  RFP &amp; Proposal Builder
                </h2>
                <p className="text-muted-foreground mt-1 max-w-md text-sm">
                  Score opportunity fit across 5 weighted axes, track mandatory
                  compliance rows, draft proposal sections in Momentum AI voice,
                  model one-time plus MRR tiers, and export print-ready HTML or
                  push directly to GoHighLevel.
                </p>
                <Button
                  type="button"
                  className="mt-5"
                  onClick={() => setNewRfpOpen(true)}
                >
                  <FolderPlus className="size-4" aria-hidden="true" />
                  New RFP
                </Button>
              </CardContent>
            </Card>
          ) : (
            <>
              {/* Brand Header Preview + Export & Sync Bar */}
              <Card className="gap-4 overflow-hidden py-0">
                {/* Light paper proposal masthead using real AMA logo */}
                <div className="border-border flex flex-wrap items-center justify-between gap-4 border-b bg-white px-6 py-4 text-slate-900">
                  <div className="min-w-0 space-y-1.5">
                    <img
                      src="/tools/brand/momentum-ai-logo-horizontal.svg"
                      alt="Momentum AI, Managed Agent Services"
                      className="h-9 w-auto max-w-full"
                    />
                    <div className="pt-1">
                      <h2 className="text-lg font-semibold tracking-tight text-slate-900">
                        {activeRfp.title}
                      </h2>
                      <p className="text-xs text-slate-600">
                        Prepared for{" "}
                        <span className="font-medium text-slate-900">
                          {activeRfp.client_company || "Client Organization"}
                        </span>
                        {activeRfp.client_name
                          ? ` (${activeRfp.client_name})`
                          : ""}
                        {activeRfp.due_date
                          ? ` | Due ${activeRfp.due_date}`
                          : ""}
                      </p>
                    </div>
                  </div>

                  <div className="flex flex-wrap items-center gap-2">
                    <Badge
                      variant="outline"
                      className={cn("font-semibold", recMeta.badgeClass)}
                    >
                      {recMeta.label} ({activeRfp.go_no_go_score}/100)
                    </Badge>
                    {activeRfp.ghl_opportunity_id ? (
                      <Badge
                        variant="outline"
                        className="border-sky-600/30 bg-sky-50 text-sky-900"
                      >
                        GHL Synced
                      </Badge>
                    ) : null}
                    {activeRfp.source_upwork_gig_id ? (
                      <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        className="border-slate-300 bg-white text-slate-800 hover:bg-slate-100"
                        onClick={() => onOpenTab?.("upwork")}
                      >
                        From Upwork Gig
                      </Button>
                    ) : null}
                  </div>
                </div>

                {/* Export, Save & Sync Control Bar */}
                <div className="bg-muted/30 flex flex-wrap items-center justify-between gap-3 px-6 py-3.5">
                  <div className="flex flex-wrap items-center gap-2">
                    <label
                      htmlFor={`${uid}-rfp-status`}
                      className="text-muted-foreground text-xs font-medium"
                    >
                      Stage
                    </label>
                    <select
                      id={`${uid}-rfp-status`}
                      name="rfp_status"
                      className="border-input bg-background text-foreground focus-visible:ring-ring h-9 rounded-md border px-2.5 text-sm focus-visible:ring-2 focus-visible:outline-none"
                      value={draftStatus}
                      onChange={(e) => {
                        setDraftStatus(e.target.value as RfpStatus);
                        setIsDirty(true);
                      }}
                    >
                      {RFP_STATUS_OPTIONS.map((opt) => (
                        <option key={opt.value} value={opt.value}>
                          {opt.label}
                        </option>
                      ))}
                    </select>

                    <Button
                      type="button"
                      size="sm"
                      variant={isDirty ? "default" : "outline"}
                      disabled={updateRfpMutation.isPending}
                      onClick={() => void handleSaveAll()}
                    >
                      <Save className="size-4" aria-hidden="true" />
                      {updateRfpMutation.isPending
                        ? "Saving..."
                        : isDirty
                          ? "Save Changes"
                          : "Saved"}
                    </Button>
                  </div>

                  <div className="flex flex-wrap items-center gap-2">
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      disabled={exportBusy !== null}
                      onClick={() => void handleExport("html", "preview")}
                    >
                      <Printer className="size-4" aria-hidden="true" />
                      Print / PDF Preview
                    </Button>
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      disabled={exportBusy !== null}
                      onClick={() => void handleExport("html", "download")}
                    >
                      <FileCode2 className="size-4" aria-hidden="true" />
                      Download HTML
                    </Button>
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      disabled={exportBusy !== null}
                      onClick={() => void handleExport("markdown", "download")}
                    >
                      <FileText className="size-4" aria-hidden="true" />
                      Download Markdown
                    </Button>
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      disabled={exportBusy !== null}
                      onClick={() => void handleExport("json", "download")}
                    >
                      <FileJson className="size-4" aria-hidden="true" />
                      Download JSON
                    </Button>
                    <Button
                      type="button"
                      size="sm"
                      disabled={pushGhlMutation.isPending}
                      onClick={openGhlPushModal}
                    >
                      <Send className="size-4" aria-hidden="true" />
                      Push Deal to GHL
                    </Button>

                    {confirmDeleteId === activeRfp.id ? (
                      <div className="flex items-center gap-1.5">
                        <Button
                          type="button"
                          size="sm"
                          variant="destructive"
                          disabled={deleteRfpMutation.isPending}
                          onClick={() => void handleDeleteRfp(activeRfp.id)}
                        >
                          Confirm Delete
                        </Button>
                        <Button
                          type="button"
                          size="sm"
                          variant="ghost"
                          onClick={() => setConfirmDeleteId(null)}
                        >
                          Cancel
                        </Button>
                      </div>
                    ) : (
                      <Button
                        type="button"
                        size="icon-sm"
                        variant="ghost"
                        aria-label={`Delete RFP ${activeRfp.title}`}
                        onClick={() => setConfirmDeleteId(activeRfp.id)}
                      >
                        <Trash2 className="size-4" aria-hidden="true" />
                      </Button>
                    )}
                  </div>
                </div>
              </Card>

              {/* Go/No-Go Fit Score Card */}
              <Card className="gap-4 py-5">
                <CardHeader className="px-6 pb-0">
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div>
                      <CardTitle className="text-base">
                        Go/No-Go Fit Score
                      </CardTitle>
                      <CardDescription>
                        Deterministic 5-axis qualification with extracted
                        deadlines, deliverables, and risk flags.
                      </CardDescription>
                    </div>
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      disabled={analyzeRfpMutation.isPending}
                      onClick={() => void handleReanalyze()}
                    >
                      <RefreshCw
                        className={cn(
                          "size-4",
                          analyzeRfpMutation.isPending && "animate-spin",
                        )}
                        aria-hidden="true"
                      />
                      {analyzeRfpMutation.isPending
                        ? "Analyzing..."
                        : "Re-Analyze RFP"}
                    </Button>
                  </div>
                </CardHeader>

                <CardContent className="space-y-5 px-6">
                  <div className="grid grid-cols-1 gap-5 md:grid-cols-[220px_minmax(0,1fr)]">
                    {/* Score Summary Tile */}
                    <div className="bg-muted/40 flex flex-col justify-between rounded-xl border p-4">
                      <div>
                        <p className="text-muted-foreground text-xs font-medium tracking-wide uppercase">
                          Overall Fit Score
                        </p>
                        <div className="mt-2 flex items-baseline gap-1.5">
                          <span className="text-4xl font-bold tabular-nums">
                            {activeRfp.go_no_go_score}
                          </span>
                          <span className="text-muted-foreground text-sm">
                            / 100
                          </span>
                        </div>
                      </div>
                      <div className="mt-4 space-y-2">
                        <Badge
                          variant="outline"
                          className={cn("gap-1.5 font-semibold", recMeta.badgeClass)}
                        >
                          {activeRec === "go" ? (
                            <CheckCircle2 className="size-3.5" aria-hidden="true" />
                          ) : activeRec === "conditional_go" ? (
                            <AlertTriangle className="size-3.5" aria-hidden="true" />
                          ) : (
                            <XCircle className="size-3.5" aria-hidden="true" />
                          )}
                          {recMeta.label}
                        </Badge>
                        <p className="text-muted-foreground text-xs">
                          Budget Hint:{" "}
                          {activeRfp.budget_hint_usd
                            ? formatCurrency(activeRfp.budget_hint_usd)
                            : "Not specified"}
                        </p>
                      </div>
                    </div>

                    {/* 5-Axis Breakdown Bars */}
                    <div className="space-y-3">
                      {BREAKDOWN_META.map((axis) => {
                        const rawVal = activeRfp.analysis?.breakdown?.[axis.key] ?? 0;
                        const absVal = Math.abs(rawVal);
                        const pct = Math.min(
                          100,
                          Math.max(0, Math.round((absVal / axis.max) * 100)),
                        );
                        return (
                          <div key={axis.key} className="space-y-1">
                            <div className="flex items-center justify-between text-xs">
                              <span className="font-medium">{axis.label}</span>
                              <span className="text-muted-foreground tabular-nums">
                                {axis.isPenalty ? `-${absVal}` : rawVal} /{" "}
                                {axis.max}
                              </span>
                            </div>
                            <div
                              role="progressbar"
                              aria-label={axis.label}
                              aria-valuemin={0}
                              aria-valuemax={axis.max}
                              aria-valuenow={absVal}
                              className="bg-muted h-2 w-full overflow-hidden rounded-full"
                            >
                              <div
                                className={cn(
                                  "h-full rounded-full transition-all",
                                  axis.isPenalty
                                    ? "bg-rose-600 dark:bg-rose-500"
                                    : recMeta.barClass,
                                )}
                                style={{ width: `${pct}%` }}
                              />
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  </div>

                  {/* Extracted Signals: Deadlines, Deliverables, Red Flags */}
                  <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
                    <div className="rounded-lg border p-3.5">
                      <h3 className="text-xs font-semibold tracking-wide uppercase">
                        Extracted Deadlines
                      </h3>
                      {(activeRfp.analysis?.deadlines?.length ?? 0) > 0 ? (
                        <ul className="mt-2 list-disc space-y-1 pl-4 text-xs">
                          {activeRfp.analysis?.deadlines.map((line, idx) => (
                            <li key={idx}>{line}</li>
                          ))}
                        </ul>
                      ) : (
                        <p className="text-muted-foreground mt-2 text-xs">
                          {activeRfp.due_date
                            ? `Submission target: ${activeRfp.due_date}`
                            : "No explicit deadlines extracted yet."}
                        </p>
                      )}
                    </div>

                    <div className="rounded-lg border p-3.5">
                      <h3 className="text-xs font-semibold tracking-wide uppercase">
                        Key Deliverables
                      </h3>
                      {(activeRfp.analysis?.deliverables?.length ?? 0) > 0 ? (
                        <ul className="mt-2 list-disc space-y-1 pl-4 text-xs">
                          {activeRfp.analysis?.deliverables.map((line, idx) => (
                            <li key={idx}>{line}</li>
                          ))}
                        </ul>
                      ) : (
                        <p className="text-muted-foreground mt-2 text-xs">
                          Paste full RFP text and run Re-Analyze RFP to extract
                          deliverables.
                        </p>
                      )}
                    </div>

                    <div className="rounded-lg border p-3.5">
                      <h3 className="text-xs font-semibold tracking-wide uppercase">
                        Red Flags &amp; Risks
                      </h3>
                      {(activeRfp.analysis?.risk_flags?.length ?? 0) > 0 ? (
                        <ul className="mt-2 list-disc space-y-1 pl-4 text-xs text-rose-800 dark:text-rose-300">
                          {activeRfp.analysis?.risk_flags.map((line, idx) => (
                            <li key={idx}>{line}</li>
                          ))}
                        </ul>
                      ) : (
                        <p className="text-muted-foreground mt-2 text-xs">
                          No critical red flags detected.
                        </p>
                      )}
                    </div>
                  </div>

                  {/* Collapsible Source RFP Text for Re-Analysis */}
                  <div className="rounded-lg border p-3">
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-xs font-medium">
                        Source RFP Brief ({draftRawText.length} chars)
                      </span>
                      <Button
                        type="button"
                        size="sm"
                        variant="ghost"
                        aria-expanded={rawTextExpanded}
                        onClick={() => setRawTextExpanded((prev) => !prev)}
                      >
                        {rawTextExpanded ? "Hide Source Text" : "Edit Source Text"}
                      </Button>
                    </div>
                    {rawTextExpanded ? (
                      <div className="mt-3 space-y-2">
                        <label
                          htmlFor={`${uid}-raw-rfp-source`}
                          className="text-xs font-medium"
                        >
                          Raw RFP Text (used by Re-Analyze RFP)
                        </label>
                        <Textarea
                          id={`${uid}-raw-rfp-source`}
                          rows={5}
                          value={draftRawText}
                          onChange={(e) => {
                            setDraftRawText(e.target.value);
                            setIsDirty(true);
                          }}
                          placeholder="Paste raw RFP requirements, evaluation criteria, and schedule..."
                        />
                      </div>
                    ) : null}
                  </div>
                </CardContent>
              </Card>

              {/* Proposal Sections Workspace */}
              <Card className="gap-4 py-5">
                <CardHeader className="px-6 pb-0">
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div>
                      <CardTitle className="text-base">
                        Proposal Sections
                      </CardTitle>
                      <CardDescription>
                        Draft each section in Momentum AI executive voice and
                        refine before export.
                      </CardDescription>
                    </div>
                    <Button
                      type="button"
                      size="sm"
                      disabled={draftSectionMutation.isPending}
                      onClick={() => void handleDraftSection(activeSection)}
                    >
                      <Sparkles className="size-4" aria-hidden="true" />
                      {draftSectionMutation.isPending
                        ? "Drafting..."
                        : "Draft with Momentum Voice"}
                    </Button>
                  </div>
                </CardHeader>

                <CardContent className="space-y-4 px-6">
                  {/* Accessible single-row scrollable tablist */}
                  <div
                    role="tablist"
                    aria-label="Proposal sections"
                    className="border-border flex flex-nowrap gap-1 overflow-x-auto border-b pb-1"
                  >
                    {RFP_SECTION_META.map((meta, idx) => {
                      const selected = meta.key === activeSection;
                      const tabId = `${uid}-section-tab-${meta.key}`;
                      return (
                        <button
                          key={meta.key}
                          ref={(node) => {
                            sectionTabRefs.current[meta.key] = node;
                          }}
                          id={tabId}
                          type="button"
                          role="tab"
                          aria-selected={selected}
                          tabIndex={selected ? 0 : -1}
                          onClick={() => setActiveSection(meta.key)}
                          onKeyDown={(e) => handleSectionKeyDown(e, idx)}
                          className={cn(
                            "focus-visible:ring-ring relative shrink-0 rounded-t-md px-3 py-2 text-sm font-medium whitespace-nowrap transition-colors focus-visible:ring-2 focus-visible:outline-none",
                            selected
                              ? "text-foreground after:border-primary after:absolute after:inset-x-0 after:bottom-0 after:border-b-2"
                              : "text-muted-foreground hover:text-foreground",
                          )}
                        >
                          {meta.label}
                        </button>
                      );
                    })}
                  </div>

                  {/* Active section tabpanel */}
                  <div
                    role="tabpanel"
                    aria-labelledby={`${uid}-section-tab-${activeSectionMeta.key}`}
                    className="space-y-3"
                  >
                    <div className="grid grid-cols-1 gap-3 sm:grid-cols-[minmax(0,1fr)_auto]">
                      <div className="space-y-1">
                        <label
                          htmlFor={`${uid}-draft-angle`}
                          className="text-xs font-medium"
                        >
                          Optional drafting instructions for{" "}
                          {activeSectionMeta.label}
                        </label>
                        <Input
                          id={`${uid}-draft-angle`}
                          value={draftInstructions}
                          onChange={(e) => setDraftInstructions(e.target.value)}
                          placeholder="Example: Emphasize 14-day pilot, GHL integration, and clear SLA ownership"
                        />
                      </div>
                      <div className="flex items-end">
                        <Button
                          type="button"
                          variant="outline"
                          disabled={updateRfpMutation.isPending}
                          onClick={() => void handleSaveAll()}
                        >
                          <Save className="size-4" aria-hidden="true" />
                          Save Section
                        </Button>
                      </div>
                    </div>

                    <div className="space-y-1.5">
                      <div className="flex items-center justify-between gap-2">
                        <label
                          htmlFor={`${uid}-section-editor`}
                          className="text-sm font-medium"
                        >
                          {activeSectionMeta.label} Content
                        </label>
                        <span className="text-muted-foreground text-xs tabular-nums">
                          {activeWordCount} words
                        </span>
                      </div>
                      <Textarea
                        id={`${uid}-section-editor`}
                        rows={10}
                        value={activeSectionText}
                        onChange={(e) => {
                          const nextVal = e.target.value;
                          setDraftSections((prev) => ({
                            ...prev,
                            [activeSection]: nextVal,
                          }));
                          setIsDirty(true);
                        }}
                        placeholder={`Write or draft ${activeSectionMeta.label} content...`}
                      />
                    </div>
                  </div>
                </CardContent>
              </Card>

              {/* Interactive Compliance Matrix Editor */}
              <Card className="gap-4 py-5">
                <CardHeader className="px-6 pb-0">
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div>
                      <CardTitle className="text-base">
                        Compliance Matrix
                      </CardTitle>
                      <CardDescription>
                        {complianceCounts.compliant} compliant |{" "}
                        {complianceCounts.partial} partial |{" "}
                        {complianceCounts.gap} gap | {complianceCounts.tbd} TBD
                      </CardDescription>
                    </div>
                    <div className="flex flex-wrap items-center gap-2">
                      <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        onClick={addComplianceRow}
                      >
                        <Plus className="size-4" aria-hidden="true" />
                        Add Requirement
                      </Button>
                      <Button
                        type="button"
                        size="sm"
                        disabled={updateRfpMutation.isPending}
                        onClick={() => void handleSaveAll()}
                      >
                        <Save className="size-4" aria-hidden="true" />
                        Save Matrix
                      </Button>
                    </div>
                  </div>
                </CardHeader>

                <CardContent className="px-6">
                  <div
                    tabIndex={0}
                    role="region"
                    aria-labelledby={`${uid}-compliance-caption`}
                    className="max-w-full overflow-x-auto rounded-lg border"
                  >
                    <table className="w-full min-w-[760px] border-collapse text-left text-sm">
                      <caption
                        id={`${uid}-compliance-caption`}
                        className="sr-only"
                      >
                        RFP compliance matrix requirements and responses
                      </caption>
                      <thead className="bg-muted/60 sticky top-0 z-10 border-b text-xs uppercase">
                        <tr>
                          <th scope="col" className="w-24 px-3 py-2.5">
                            Req ID
                          </th>
                          <th scope="col" className="min-w-[180px] px-3 py-2.5">
                            Requirement
                          </th>
                          <th scope="col" className="w-28 px-3 py-2.5">
                            Priority
                          </th>
                          <th scope="col" className="w-36 px-3 py-2.5">
                            Status
                          </th>
                          <th scope="col" className="min-w-[200px] px-3 py-2.5">
                            Response
                          </th>
                          <th scope="col" className="min-w-[160px] px-3 py-2.5">
                            Evidence
                          </th>
                          <th scope="col" className="w-12 px-2 py-2.5">
                            <span className="sr-only">Actions</span>
                          </th>
                        </tr>
                      </thead>
                      <tbody className="divide-y">
                        {draftCompliance.length === 0 ? (
                          <tr>
                            <td
                              colSpan={7}
                              className="text-muted-foreground px-4 py-6 text-center text-sm"
                            >
                              No requirements yet. Add a row or click Re-Analyze
                              RFP to extract requirements from the RFP brief.
                            </td>
                          </tr>
                        ) : (
                          draftCompliance.map((row, idx) => (
                            <tr key={`${row.req_id}-${idx}`} className="align-top">
                              <th
                                scope="row"
                                className="px-3 py-2.5 font-mono text-xs font-semibold"
                              >
                                <label
                                  htmlFor={`${uid}-req-id-${idx}`}
                                  className="sr-only"
                                >
                                  Requirement ID row {idx + 1}
                                </label>
                                <Input
                                  id={`${uid}-req-id-${idx}`}
                                  value={row.req_id}
                                  onChange={(e) =>
                                    updateComplianceRow(idx, {
                                      req_id: e.target.value,
                                    })
                                  }
                                  className="h-8 font-mono text-xs"
                                />
                              </th>
                              <td className="px-3 py-2.5">
                                <label
                                  htmlFor={`${uid}-req-text-${idx}`}
                                  className="sr-only"
                                >
                                  Requirement description {row.req_id}
                                </label>
                                <Textarea
                                  id={`${uid}-req-text-${idx}`}
                                  rows={2}
                                  value={row.requirement}
                                  onChange={(e) =>
                                    updateComplianceRow(idx, {
                                      requirement: e.target.value,
                                    })
                                  }
                                  className="min-h-14 text-xs"
                                />
                              </td>
                              <td className="px-3 py-2.5">
                                <Badge
                                  variant="outline"
                                  className={cn(
                                    "capitalize",
                                    priorityBadgeClass(row.priority),
                                  )}
                                >
                                  {row.priority}
                                </Badge>
                              </td>
                              <td className="px-3 py-2.5">
                                <label
                                  htmlFor={`${uid}-req-status-${idx}`}
                                  className="sr-only"
                                >
                                  Compliance status for {row.req_id}
                                </label>
                                <select
                                  id={`${uid}-req-status-${idx}`}
                                  value={row.status}
                                  onChange={(e) =>
                                    updateComplianceRow(idx, {
                                      status: e.target.value as ComplianceStatus,
                                    })
                                  }
                                  className="border-input bg-background text-foreground focus-visible:ring-ring h-9 w-full rounded-md border px-2 text-xs focus-visible:ring-2 focus-visible:outline-none"
                                >
                                  {COMPLIANCE_STATUS_OPTIONS.map((opt) => (
                                    <option key={opt.value} value={opt.value}>
                                      {opt.label}
                                    </option>
                                  ))}
                                </select>
                              </td>
                              <td className="px-3 py-2.5">
                                <label
                                  htmlFor={`${uid}-req-resp-${idx}`}
                                  className="sr-only"
                                >
                                  Response for {row.req_id}
                                </label>
                                <Textarea
                                  id={`${uid}-req-resp-${idx}`}
                                  rows={2}
                                  value={row.response}
                                  onChange={(e) =>
                                    updateComplianceRow(idx, {
                                      response: e.target.value,
                                    })
                                  }
                                  placeholder="How Momentum AI meets this requirement..."
                                  className="min-h-14 text-xs"
                                />
                              </td>
                              <td className="px-3 py-2.5">
                                <label
                                  htmlFor={`${uid}-req-evid-${idx}`}
                                  className="sr-only"
                                >
                                  Evidence for {row.req_id}
                                </label>
                                <Input
                                  id={`${uid}-req-evid-${idx}`}
                                  value={row.evidence}
                                  onChange={(e) =>
                                    updateComplianceRow(idx, {
                                      evidence: e.target.value,
                                    })
                                  }
                                  placeholder="Case study, SLA, doc..."
                                  className="h-9 text-xs"
                                />
                              </td>
                              <td className="px-2 py-2.5">
                                <Button
                                  type="button"
                                  size="icon-sm"
                                  variant="ghost"
                                  aria-label={`Remove requirement ${row.req_id}`}
                                  onClick={() => removeComplianceRow(idx)}
                                >
                                  <Trash2 className="size-3.5" aria-hidden="true" />
                                </Button>
                              </td>
                            </tr>
                          ))
                        )}
                      </tbody>
                    </table>
                  </div>
                </CardContent>
              </Card>

              {/* Interactive Pricing & MRR Retainer Tier Calculator */}
              <Card className="gap-4 py-5">
                <CardHeader className="px-6 pb-0">
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div>
                      <CardTitle className="text-base">
                        Pricing &amp; MRR Retainer Tier Calculator
                      </CardTitle>
                      <CardDescription>
                        Combine one-time implementation sprints with ongoing
                        monthly MRR retainers.
                      </CardDescription>
                    </div>
                    <div className="flex flex-wrap items-center gap-2">
                      <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        onClick={() => addPricingItem("one_time")}
                      >
                        <Plus className="size-4" aria-hidden="true" />
                        Add One-Time Item
                      </Button>
                      <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        onClick={() => addPricingItem("monthly_mrr")}
                      >
                        <Plus className="size-4" aria-hidden="true" />
                        Add Monthly MRR Tier
                      </Button>
                      <Button
                        type="button"
                        size="sm"
                        disabled={updateRfpMutation.isPending}
                        onClick={() => void handleSaveAll()}
                      >
                        <Save className="size-4" aria-hidden="true" />
                        Save Pricing
                      </Button>
                    </div>
                  </div>
                </CardHeader>

                <CardContent className="space-y-4 px-6">
                  {/* Live Computed Totals Strip */}
                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                    <div className="bg-muted/40 rounded-lg border p-3.5">
                      <p className="text-muted-foreground text-xs font-medium">
                        One-Time Total
                      </p>
                      <p
                        data-testid="rfp-onetime-total"
                        className="mt-1 text-2xl font-bold tabular-nums"
                      >
                        {formatCurrency(pricingTotals.oneTimeTotal)}
                      </p>
                    </div>
                    <div className="bg-emerald-500/10 border-emerald-600/30 rounded-lg border p-3.5">
                      <p className="text-emerald-900 dark:text-emerald-300 text-xs font-medium">
                        Monthly MRR Total
                      </p>
                      <p
                        data-testid="rfp-mrr-total"
                        className="text-emerald-900 dark:text-emerald-200 mt-1 text-2xl font-bold tabular-nums"
                      >
                        {formatCurrency(pricingTotals.monthlyMrrTotal)}/mo
                      </p>
                    </div>
                    <div className="bg-muted/40 rounded-lg border p-3.5">
                      <p className="text-muted-foreground text-xs font-medium">
                        12-Month Contract Value
                      </p>
                      <p
                        data-testid="rfp-12mo-total"
                        className="mt-1 text-2xl font-bold tabular-nums"
                      >
                        {formatCurrency(pricingTotals.twelveMonthValue)}
                      </p>
                    </div>
                  </div>

                  {/* Line Items Table */}
                  <div
                    tabIndex={0}
                    role="region"
                    aria-labelledby={`${uid}-pricing-caption`}
                    className="max-w-full overflow-x-auto rounded-lg border"
                  >
                    <table className="w-full min-w-[680px] border-collapse text-left text-sm">
                      <caption
                        id={`${uid}-pricing-caption`}
                        className="sr-only"
                      >
                        Proposal pricing and monthly retainer line items
                      </caption>
                      <thead className="bg-muted/60 sticky top-0 z-10 border-b text-xs uppercase">
                        <tr>
                          <th scope="col" className="min-w-[220px] px-3 py-2.5">
                            Line Item
                          </th>
                          <th scope="col" className="w-40 px-3 py-2.5">
                            Billing Type
                          </th>
                          <th scope="col" className="w-24 px-3 py-2.5">
                            Qty
                          </th>
                          <th scope="col" className="w-36 px-3 py-2.5">
                            Unit Price (USD)
                          </th>
                          <th scope="col" className="w-32 px-3 py-2.5 text-right">
                            Line Subtotal
                          </th>
                          <th scope="col" className="w-12 px-2 py-2.5">
                            <span className="sr-only">Remove</span>
                          </th>
                        </tr>
                      </thead>
                      <tbody className="divide-y">
                        {draftPricing.length === 0 ? (
                          <tr>
                            <td
                              colSpan={6}
                              className="text-muted-foreground px-4 py-6 text-center text-sm"
                            >
                              Add one-time setup deliverables and monthly MRR
                              retainer tiers to model contract value.
                            </td>
                          </tr>
                        ) : (
                          draftPricing.map((item, idx) => {
                            const lineSubtotal =
                              Math.max(0, item.quantity || 0) *
                              Math.max(0, item.unit_price_usd || 0);
                            return (
                              <tr key={item.id ?? `price-${idx}`}>
                                <td className="px-3 py-2.5">
                                  <label
                                    htmlFor={`${uid}-price-name-${idx}`}
                                    className="sr-only"
                                  >
                                    Line item name {idx + 1}
                                  </label>
                                  <Input
                                    id={`${uid}-price-name-${idx}`}
                                    value={item.name}
                                    onChange={(e) =>
                                      updatePricingItem(idx, {
                                        name: e.target.value,
                                      })
                                    }
                                    placeholder="Deliverable or retainer tier name"
                                  />
                                </td>
                                <td className="px-3 py-2.5">
                                  <label
                                    htmlFor={`${uid}-price-type-${idx}`}
                                    className="sr-only"
                                  >
                                    Billing type for item {idx + 1}
                                  </label>
                                  <select
                                    id={`${uid}-price-type-${idx}`}
                                    value={item.billing_type}
                                    onChange={(e) =>
                                      updatePricingItem(idx, {
                                        billing_type: e.target.value as
                                          | "one_time"
                                          | "monthly_mrr",
                                      })
                                    }
                                    className="border-input bg-background text-foreground focus-visible:ring-ring h-9 w-full rounded-md border px-2 text-sm focus-visible:ring-2 focus-visible:outline-none"
                                  >
                                    <option value="one_time">One-Time</option>
                                    <option value="monthly_mrr">
                                      Monthly MRR
                                    </option>
                                  </select>
                                </td>
                                <td className="px-3 py-2.5">
                                  <label
                                    htmlFor={`${uid}-price-qty-${idx}`}
                                    className="sr-only"
                                  >
                                    Quantity for item {idx + 1}
                                  </label>
                                  <Input
                                    id={`${uid}-price-qty-${idx}`}
                                    type="number"
                                    min={1}
                                    step={1}
                                    value={item.quantity}
                                    onChange={(e) =>
                                      updatePricingItem(idx, {
                                        quantity: Math.max(
                                          0,
                                          Number(e.target.value) || 0,
                                        ),
                                      })
                                    }
                                  />
                                </td>
                                <td className="px-3 py-2.5">
                                  <label
                                    htmlFor={`${uid}-price-unit-${idx}`}
                                    className="sr-only"
                                  >
                                    Unit price USD for item {idx + 1}
                                  </label>
                                  <Input
                                    id={`${uid}-price-unit-${idx}`}
                                    type="number"
                                    min={0}
                                    step={100}
                                    value={item.unit_price_usd}
                                    onChange={(e) =>
                                      updatePricingItem(idx, {
                                        unit_price_usd: Math.max(
                                          0,
                                          Number(e.target.value) || 0,
                                        ),
                                      })
                                    }
                                  />
                                </td>
                                <td className="px-3 py-2.5 text-right font-medium tabular-nums">
                                  {formatCurrency(lineSubtotal)}
                                  {item.billing_type === "monthly_mrr"
                                    ? "/mo"
                                    : ""}
                                </td>
                                <td className="px-2 py-2.5">
                                  <Button
                                    type="button"
                                    size="icon-sm"
                                    variant="ghost"
                                    aria-label={`Remove pricing item ${item.name || idx + 1}`}
                                    onClick={() => removePricingItem(idx)}
                                  >
                                    <Trash2 className="size-3.5" aria-hidden="true" />
                                  </Button>
                                </td>
                              </tr>
                            );
                          })
                        )}
                      </tbody>
                    </table>
                  </div>
                </CardContent>
              </Card>
            </>
          )}
        </div>
      </div>

      {/* Native <dialog> Modal: New RFP Intake */}
      <dialog
        ref={newRfpDialogRef}
        aria-labelledby={`${uid}-new-rfp-heading`}
        onClose={() => setNewRfpOpen(false)}
        className="bg-background text-foreground border-border m-auto w-[min(680px,calc(100vw-2rem))] rounded-xl border p-0 shadow-xl backdrop:bg-black/60 backdrop:overflow-hidden backdrop:overscroll-contain [&:modal]:overscroll-contain"
      >
        <div className="border-border flex items-center justify-between border-b px-6 py-4">
          <h1 id={`${uid}-new-rfp-heading`} className="text-lg font-semibold">
            New RFP Intake
          </h1>
          <Button
            type="button"
            size="icon-sm"
            variant="ghost"
            aria-label="Close New RFP dialog"
            onClick={() => setNewRfpOpen(false)}
          >
            <X className="size-4" aria-hidden="true" />
          </Button>
        </div>

        <form
          onSubmit={handleCreateRfp}
          aria-labelledby={`${uid}-new-rfp-heading`}
          className="space-y-4 p-6"
          noValidate
        >
          <div className="space-y-1.5">
            <label htmlFor={`${uid}-new-title`} className="text-sm font-medium">
              RFP Title <span aria-hidden="true">*</span>
            </label>
            <Input
              id={`${uid}-new-title`}
              name="title"
              required
              autoFocus
              value={newTitle}
              aria-invalid={newTitleError ? "true" : undefined}
              aria-describedby={newTitleError ? `${uid}-new-title-err` : undefined}
              onChange={(e) => {
                setNewTitle(e.target.value);
                if (newTitleError) setNewTitleError(null);
              }}
              placeholder="Example: AI Agent Automation & CRM RevOps Modernization"
            />
            {newTitleError ? (
              <p
                id={`${uid}-new-title-err`}
                role="alert"
                className="text-destructive text-xs"
              >
                {newTitleError}
              </p>
            ) : null}
          </div>

          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <div className="space-y-1.5">
              <label
                htmlFor={`${uid}-new-client-name`}
                className="text-sm font-medium"
              >
                Client Contact Name
              </label>
              <Input
                id={`${uid}-new-client-name`}
                name="client_name"
                autoComplete="name"
                value={newClientName}
                onChange={(e) => setNewClientName(e.target.value)}
                placeholder="Jordan Taylor"
              />
            </div>
            <div className="space-y-1.5">
              <label
                htmlFor={`${uid}-new-client-company`}
                className="text-sm font-medium"
              >
                Client Company
              </label>
              <Input
                id={`${uid}-new-client-company`}
                name="client_company"
                autoComplete="organization"
                value={newClientCompany}
                onChange={(e) => setNewClientCompany(e.target.value)}
                placeholder="Acme Logistics Group"
              />
            </div>
          </div>

          <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
            <div className="space-y-1.5">
              <label
                htmlFor={`${uid}-new-client-email`}
                className="text-sm font-medium"
              >
                Client Email
              </label>
              <Input
                id={`${uid}-new-client-email`}
                name="client_email"
                type="email"
                autoComplete="email"
                value={newClientEmail}
                onChange={(e) => setNewClientEmail(e.target.value)}
                placeholder="jordan@acmelogistics.com"
              />
            </div>
            <div className="space-y-1.5">
              <label
                htmlFor={`${uid}-new-due-date`}
                className="text-sm font-medium"
              >
                Due Date
              </label>
              <Input
                id={`${uid}-new-due-date`}
                name="due_date"
                type="date"
                value={newDueDate}
                onChange={(e) => setNewDueDate(e.target.value)}
              />
            </div>
            <div className="space-y-1.5">
              <label
                htmlFor={`${uid}-new-budget`}
                className="text-sm font-medium"
              >
                Budget Hint (USD)
              </label>
              <Input
                id={`${uid}-new-budget`}
                name="budget_hint_usd"
                type="number"
                min={0}
                step={500}
                value={newBudgetHint}
                onChange={(e) => setNewBudgetHint(e.target.value)}
                placeholder="45000"
              />
            </div>
          </div>

          {/* Drag-and-drop .txt / .md upload zone */}
          <div className="space-y-1.5">
            <div className="flex items-center justify-between gap-2">
              <label
                htmlFor={`${uid}-new-raw-text`}
                className="text-sm font-medium"
              >
                Raw RFP Text or File Upload (.txt / .md)
              </label>
              <label
                htmlFor={`${uid}-new-file`}
                className="text-primary cursor-pointer text-xs font-medium underline underline-offset-2"
              >
                Choose .txt / .md file
              </label>
              <input
                id={`${uid}-new-file`}
                type="file"
                accept=".txt,.md,text/plain,text/markdown"
                className="sr-only"
                onChange={(e) => {
                  const file = e.target.files?.[0];
                  void handleFileLoad(file);
                  e.target.value = "";
                }}
              />
            </div>
            <div
              onDragOver={(e) => {
                e.preventDefault();
                setDragActive(true);
              }}
              onDragLeave={() => setDragActive(false)}
              onDrop={handleDrop}
              className={cn(
                "rounded-lg border border-dashed p-3 transition-colors",
                dragActive
                  ? "border-primary bg-primary/5"
                  : "border-border bg-muted/20",
              )}
            >
              <div className="text-muted-foreground mb-2 flex items-center gap-2 text-xs">
                <Upload className="size-3.5" aria-hidden="true" />
                <span>
                  Drop a .txt or .md RFP document here, or paste requirements
                  directly below.
                </span>
              </div>
              <Textarea
                id={`${uid}-new-raw-text`}
                name="raw_rfp_text"
                rows={6}
                value={newRawText}
                onChange={(e) => setNewRawText(e.target.value)}
                placeholder="Paste mandatory requirements, evaluation criteria, submission deadlines, deliverables, and target budget..."
              />
            </div>
            {newFileError ? (
              <p role="alert" className="text-destructive text-xs">
                {newFileError}
              </p>
            ) : null}
          </div>

          <div className="flex items-center justify-end gap-2 pt-2">
            <Button
              type="button"
              variant="outline"
              onClick={() => setNewRfpOpen(false)}
            >
              Cancel
            </Button>
            <Button type="submit" disabled={createRfpMutation.isPending}>
              {createRfpMutation.isPending
                ? "Creating & Scoring..."
                : "Create RFP & Run Fit Score"}
            </Button>
          </div>
        </form>
      </dialog>

      {/* Native <dialog> Modal: Push Deal to GHL */}
      <dialog
        ref={ghlDialogRef}
        aria-labelledby={`${uid}-ghl-push-heading`}
        onClose={() => setGhlModalOpen(false)}
        className="bg-background text-foreground border-border m-auto w-[min(520px,calc(100vw-2rem))] rounded-xl border p-0 shadow-xl backdrop:bg-black/60 backdrop:overflow-hidden backdrop:overscroll-contain [&:modal]:overscroll-contain"
      >
        <div className="border-border flex items-center justify-between border-b px-6 py-4">
          <h1 id={`${uid}-ghl-push-heading`} className="text-lg font-semibold">
            Push Deal to GoHighLevel
          </h1>
          <Button
            type="button"
            size="icon-sm"
            variant="ghost"
            aria-label="Close Push Deal to GHL dialog"
            onClick={() => setGhlModalOpen(false)}
          >
            <X className="size-4" aria-hidden="true" />
          </Button>
        </div>

        <form
          onSubmit={handlePushToGhl}
          aria-labelledby={`${uid}-ghl-push-heading`}
          className="space-y-4 p-6"
        >
          {!ghlConnected ? (
            <div className="border-amber-600/30 bg-amber-500/10 text-amber-900 dark:text-amber-200 rounded-lg border p-3 text-xs">
              <p className="font-medium">
                GoHighLevel API v2 is not connected yet.
              </p>
              <p className="mt-1">
                Configure your Private Integration Token (PIT) and Location ID
                in the GHL APIs tab, or submit if already configured on the
                server.
              </p>
              {onOpenTab ? (
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  className="mt-2"
                  onClick={() => {
                    setGhlModalOpen(false);
                    onOpenTab("ghl");
                  }}
                >
                  Open GHL APIs Tab
                </Button>
              ) : null}
            </div>
          ) : null}

          <div className="space-y-1.5">
            <label
              htmlFor={`${uid}-ghl-email`}
              className="text-sm font-medium"
            >
              Contact Email (optional)
            </label>
            <Input
              id={`${uid}-ghl-email`}
              type="email"
              autoComplete="email"
              value={ghlContactEmail}
              onChange={(e) => setGhlContactEmail(e.target.value)}
              placeholder="client@company.com"
            />
          </div>

          {ghlPipelines.length > 0 ? (
            <>
              <div className="space-y-1.5">
                <label
                  htmlFor={`${uid}-ghl-pipeline-select`}
                  className="text-sm font-medium"
                >
                  GHL Pipeline
                </label>
                <select
                  id={`${uid}-ghl-pipeline-select`}
                  className={FIELD_CLASS}
                  value={ghlPipelineId}
                  onChange={(e) => {
                    setGhlPipelineId(e.target.value);
                    const nextPipe = ghlPipelines.find(
                      (p) => p.id === e.target.value,
                    );
                    setGhlStageId(nextPipe?.stages[0]?.id ?? "");
                  }}
                >
                  <option value="">Use default pipeline</option>
                  {ghlPipelines.map((pipe) => (
                    <option key={pipe.id} value={pipe.id}>
                      {pipe.name}
                    </option>
                  ))}
                </select>
              </div>
              {selectedPipelineObj && selectedPipelineObj.stages.length > 0 ? (
                <div className="space-y-1.5">
                  <label
                    htmlFor={`${uid}-ghl-stage-select`}
                    className="text-sm font-medium"
                  >
                    Pipeline Stage
                  </label>
                  <select
                    id={`${uid}-ghl-stage-select`}
                    className={FIELD_CLASS}
                    value={ghlStageId}
                    onChange={(e) => setGhlStageId(e.target.value)}
                  >
                    {selectedPipelineObj.stages.map((st) => (
                      <option key={st.id} value={st.id}>
                        {st.name}
                      </option>
                    ))}
                  </select>
                </div>
              ) : null}
            </>
          ) : (
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div className="space-y-1.5">
                <label
                  htmlFor={`${uid}-ghl-pipeline-input`}
                  className="text-sm font-medium"
                >
                  Pipeline ID (optional)
                </label>
                <Input
                  id={`${uid}-ghl-pipeline-input`}
                  value={ghlPipelineId}
                  onChange={(e) => setGhlPipelineId(e.target.value)}
                  placeholder="Default pipeline"
                />
              </div>
              <div className="space-y-1.5">
                <label
                  htmlFor={`${uid}-ghl-stage-input`}
                  className="text-sm font-medium"
                >
                  Stage ID (optional)
                </label>
                <Input
                  id={`${uid}-ghl-stage-input`}
                  value={ghlStageId}
                  onChange={(e) => setGhlStageId(e.target.value)}
                  placeholder="First stage"
                />
              </div>
            </div>
          )}

          <div className="bg-muted/40 rounded-lg border p-3 text-xs">
            <p className="font-medium">Deal Summary</p>
            <p className="text-muted-foreground mt-1">
              12-Month Contract Value:{" "}
              <span className="text-foreground font-semibold">
                {formatCurrency(pricingTotals.twelveMonthValue)}
              </span>{" "}
              ({formatCurrency(pricingTotals.monthlyMrrTotal)}/mo MRR +{" "}
              {formatCurrency(pricingTotals.oneTimeTotal)} one-time)
            </p>
          </div>

          <div className="flex items-center justify-end gap-2 pt-1">
            <Button
              type="button"
              variant="outline"
              onClick={() => setGhlModalOpen(false)}
            >
              Cancel
            </Button>
            <Button type="submit" disabled={pushGhlMutation.isPending}>
              <Send className="size-4" aria-hidden="true" />
              {pushGhlMutation.isPending ? "Pushing..." : "Confirm Push to GHL"}
            </Button>
          </div>
        </form>
      </dialog>
    </div>
  );
}
