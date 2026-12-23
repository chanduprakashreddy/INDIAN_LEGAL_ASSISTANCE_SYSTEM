import { useQuery, useQueryClient } from "@tanstack/react-query";
import { createFileRoute } from "@tanstack/react-router";
import {
  AlertTriangle,
  ArrowLeftRight,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Copy,
  Download,
  FileDown,
  FileSearch,
  FileText,
  Info,
  Loader2,
  RefreshCw,
  Search,
  Shield,
  SlidersHorizontal,
  Sparkles,
  Upload,
  Wand2,
  XCircle,
  ZoomIn,
  ZoomOut,
} from "lucide-react";
import { useCallback, useRef, useState } from "react";
import { toast } from "sonner";

import { AppShell, LanguagePicker } from "@/components/app-shell";
import { useLanguage } from "@/components/language-provider";
import { MarkdownText } from "@/components/markdown-text";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Slider } from "@/components/ui/slider";
import { Switch } from "@/components/ui/switch";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";
import { useSessionId } from "@/hooks/use-session";
import {
  DOCUMENT_TYPES,
  type AnalyzeQualityResult,
  type AuthenticityResult,
  type CompareResult,
  type ProcessedPageResult,
  type RestoreEnhanceResult,
  type SummarizeResult,
  type DocumentQAResult,
} from "@/lib/legal";

const BACKEND_URL =
  (import.meta.env["VITE_BACKEND_URL"] as string | undefined) || "http://localhost:8000";

export const Route = createFileRoute("/documents")({
  head: () => ({
    meta: [
      { title: "Document Intelligence — LexAI" },
      {
        name: "description",
        content:
          "AI-powered document generation, enhancement, restoration, analysis, authenticity assessment, and comparison for Indian legal documents.",
      },
      { property: "og:title", content: "Document Intelligence — LexAI" },
      {
        property: "og:description",
        content:
          "AI-powered legal document intelligence — generate, enhance, restore, analyze, verify, and compare.",
      },
    ],
  }),
  component: DocumentsPage,
});

/* ── Helpers ─────────────────────────────────────────────────────── */

type DocumentAnalysisData = {
  documentType?: string;
  summary?: string;
  executive_summary?: string;
  parties?: string[];
  obligations?: string[];
  dates?: string[];
  risks?: string[];
  nextSteps?: string[];
  quality?: string;
  cleanedText?: string | null;
  ai_assisted?: boolean;
  document_identification?: {
    filename: string;
    category: string;
    format: string;
    file_size_bytes: number;
    sha256: string;
  };
  metadata_analysis?: {
    present: Record<string, unknown>;
    unavailable: string[];
  };
  structure_summary?: {
    page_count?: number;
    table_count?: number;
    image_count?: number;
    is_scanned?: boolean;
    pdf_kind?: string;
  };
  sections?: { title: string; page: number; excerpt: string; word_count: number }[];
  entities?: {
    dates: { value: string; page: number; context: string }[];
    amounts: { value: string; page: number; context: string }[];
    statutes: { value: string; page: number }[];
  };
  tables?: { page: number; rows: string[][] }[];
  legal_clauses?: { clause_type: string; present: boolean; excerpt: string }[];
  relationships?: { source: string; relation: string; target: string; page: number }[];
  inconsistencies?: {
    type: string;
    severity: string;
    description: string;
    evidence: string;
    explanation: string;
  }[];
  completeness?: { missing_elements: string[]; status: string };
  important_findings?: {
    title: string;
    detail: string;
    page: number;
    evidence: string;
    importance: string;
  }[];
  rag_legal_references?: {
    actName: string;
    section?: string | null;
    year?: number | null;
    origin: string;
    excerpt: string;
    sourceUrl?: string | null;
  }[];
  limitations?: string[];
  page_previews?: {
    page_number: number;
    is_scanned: boolean;
    preview_url?: string | null;
    table_count: number;
    image_count: number;
  }[];
  report_download_url?: string | null;
};

type StoredDocument = {
  id: string;
  filename: string;
  mimeType: string;
  fileSize: number;
  analysis: DocumentAnalysisData | null;
  cleanedText: string | null;
  createdAt: string;
  threadId: string | null;
};

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

async function uploadFile(
  file: File,
  sessionId: string,
): Promise<{ id: string; filename: string; mimeType: string }> {
  const formData = new FormData();
  formData.append("file", file);
  formData.append("sessionId", sessionId);
  const response = await fetch(`${BACKEND_URL}/api/upload`, {
    method: "POST",
    body: formData,
  });
  if (!response.ok) {
    const err = await response.json().catch(() => ({ error: "Upload failed" }));
    throw new Error(err.error || "Upload failed");
  }
  return response.json();
}

async function downloadExport(content: string, title: string, type: "pdf" | "docx") {
  const endpoint = type === "pdf" ? "/api/export-pdf" : "/api/export-docx";
  const response = await fetch(`${BACKEND_URL}${endpoint}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ content, title }),
  });
  if (!response.ok) throw new Error(`Export failed`);
  const blob = await response.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  const safeName = title
    .replace(/[^a-zA-Z0-9_\-\s]/g, "")
    .trim()
    .replace(/\s+/g, "_");
  a.download = `${safeName || "document"}.${type}`;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
}

function backendFileUrl(path: string | null | undefined): string | null {
  if (!path) return null;
  if (path.startsWith("http://") || path.startsWith("https://")) return path;
  return `${BACKEND_URL}${path.startsWith("/") ? "" : "/"}${path}`;
}

function VisualComparisonViewer({
  pages,
  fallbackOriginal,
  fallbackProcessed,
  processedLabel = "Restored & Enhanced",
  enableZoom = false,
}: {
  pages?: ProcessedPageResult[] | undefined;
  fallbackOriginal?: string | null | undefined;
  fallbackProcessed?: string | null | undefined;
  processedLabel?: string | undefined;
  enableZoom?: boolean | undefined;
}) {
  const [pageIdx, setPageIdx] = useState(0);
  const [zoom, setZoom] = useState(100);
  const [viewMode, setViewMode] = useState<"side-by-side" | "slider">("side-by-side");
  const [splitPct, setSplitPct] = useState(50);

  const items: ProcessedPageResult[] =
    pages && pages.length > 0
      ? pages
      : fallbackOriginal || fallbackProcessed
        ? [
            {
              page_number: 1,
              kind: "document",
              status: "completed",
              operations_performed: [],
              original_preview_url: fallbackOriginal ?? null,
              processed_preview_url: fallbackProcessed ?? null,
              error: null,
            },
          ]
        : [];

  if (items.length === 0) return null;

  const safeIdx = Math.min(pageIdx, items.length - 1);
  const current = items[safeIdx]!;
  const origUrl = backendFileUrl(current.original_preview_url);
  const procUrl = backendFileUrl(current.processed_preview_url);

  if (!origUrl && !procUrl) return null;

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          {items.length > 1 && (
            <>
              <Button
                variant="outline"
                size="sm"
                disabled={safeIdx === 0}
                onClick={() => setPageIdx((i) => Math.max(0, i - 1))}
              >
                <ChevronLeft className="size-4" />
              </Button>
              <span className="text-xs font-medium">
                {current.filename ? `${current.filename} · ` : "Page "}
                {safeIdx + 1} of {items.length}
              </span>
              <Button
                variant="outline"
                size="sm"
                disabled={safeIdx >= items.length - 1}
                onClick={() => setPageIdx((i) => Math.min(items.length - 1, i + 1))}
              >
                <ChevronRight className="size-4" />
              </Button>
            </>
          )}
          <Badge
            variant={current.status === "failed" ? "destructive" : "secondary"}
            className="text-[11px]"
          >
            {current.kind.replace("_", " ")} ·{" "}
            {current.verdict ? current.verdict.replace(/_/g, " ") : current.status}
          </Badge>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {origUrl && procUrl && (
            <div className="flex rounded-md border border-border p-0.5 text-xs">
              <button
                type="button"
                onClick={() => setViewMode("side-by-side")}
                className={`rounded px-2 py-1 ${viewMode === "side-by-side" ? "bg-primary text-primary-foreground" : "text-muted-foreground"}`}
              >
                Side-by-Side
              </button>
              <button
                type="button"
                onClick={() => setViewMode("slider")}
                className={`rounded px-2 py-1 ${viewMode === "slider" ? "bg-primary text-primary-foreground" : "text-muted-foreground"}`}
              >
                Comparison Slider
              </button>
            </div>
          )}

          {enableZoom && viewMode === "side-by-side" && (
            <div className="flex items-center gap-1">
              <Button
                variant="outline"
                size="sm"
                disabled={zoom <= 50}
                onClick={() => setZoom((z) => Math.max(50, z - 25))}
                title="Zoom out"
              >
                <ZoomOut className="size-3.5" />
              </Button>
              <span className="min-w-[3rem] text-center text-xs font-medium">{zoom}%</span>
              <Button
                variant="outline"
                size="sm"
                disabled={zoom >= 200}
                onClick={() => setZoom((z) => Math.min(200, z + 25))}
                title="Zoom in"
              >
                <ZoomIn className="size-3.5" />
              </Button>
            </div>
          )}
        </div>
      </div>

      {current.error && (
        <div className="rounded-md border border-destructive/40 bg-destructive/10 p-3 text-xs text-destructive">
          Page/image processing error: {current.error}
        </div>
      )}

      {viewMode === "slider" && origUrl && procUrl ? (
        <div className="space-y-3 rounded-md border border-border bg-muted/20 p-3">
          <div className="flex items-center justify-between text-xs">
            <span className="font-semibold text-muted-foreground">
              ◀ Original ({100 - splitPct}%)
            </span>
            <span className="font-semibold text-primary">
              {processedLabel} ({splitPct}%) ▶
            </span>
          </div>
          <div className="relative mx-auto max-h-[30rem] overflow-hidden rounded border border-border bg-background select-none">
            <img
              src={origUrl}
              alt={`Original ${current.page_number}`}
              className="mx-auto block max-h-[29rem] w-full object-contain"
            />
            <div
              className="absolute inset-0 overflow-hidden"
              style={{ clipPath: `inset(0 ${100 - splitPct}% 0 0)` }}
            >
              <img
                src={procUrl}
                alt={`${processedLabel} ${current.page_number}`}
                className="mx-auto block max-h-[29rem] w-full object-contain"
              />
            </div>
            <div
              className="pointer-events-none absolute inset-y-0 w-0.5 bg-primary shadow"
              style={{ left: `${splitPct}%` }}
            />
          </div>
          <Slider
            value={[splitPct]}
            min={0}
            max={100}
            step={1}
            onValueChange={(val) => setSplitPct(val[0] ?? 50)}
            aria-label="Before and after comparison slider"
          />
        </div>
      ) : (
        <div className="grid gap-4 md:grid-cols-2">
          <div className="rounded-md border border-border bg-muted/20 p-3">
            <p className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
              Original
            </p>
            <div className="max-h-[28rem] overflow-auto rounded border border-border bg-background p-2">
              {origUrl ? (
                <img
                  src={origUrl}
                  alt={`Original ${current.page_number}`}
                  style={{ width: `${zoom}%`, maxWidth: zoom > 100 ? "none" : "100%" }}
                  className="mx-auto block h-auto rounded object-contain"
                />
              ) : (
                <p className="py-10 text-center text-xs text-muted-foreground">
                  Preview unavailable
                </p>
              )}
            </div>
          </div>
          <div className="rounded-md border border-primary/30 bg-primary/5 p-3">
            <p className="mb-2 text-xs font-semibold uppercase tracking-wide text-primary">
              {processedLabel}
            </p>
            <div className="max-h-[28rem] overflow-auto rounded border border-border bg-background p-2">
              {procUrl ? (
                <img
                  src={procUrl}
                  alt={`${processedLabel} ${current.page_number}`}
                  style={{ width: `${zoom}%`, maxWidth: zoom > 100 ? "none" : "100%" }}
                  className="mx-auto block h-auto rounded object-contain"
                />
              ) : (
                <p className="py-10 text-center text-xs text-muted-foreground">
                  Processed preview unavailable
                </p>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

/* ── Tab 1: Generate ─────────────────────────────────────────────── */

function GenerateTab() {
  const sessionId = useSessionId();
  const { language } = useLanguage();
  const [mode, setMode] = useState<"template" | "freeform">("freeform");
  const [typeId, setTypeId] = useState<string>(DOCUMENT_TYPES[0].id);
  const [fields, setFields] = useState<Record<string, string>>({});
  const [freeText, setFreeText] = useState("");
  const [draftText, setDraftText] = useState("");
  const [generating, setGenerating] = useState(false);
  const [downloading, setDownloading] = useState<"pdf" | "docx" | null>(null);

  const type = DOCUMENT_TYPES.find((entry) => entry.id === typeId)!;

  const handleGenerate = useCallback(async () => {
    if (!sessionId) return;
    setGenerating(true);
    try {
      const body =
        mode === "template"
          ? {
              sessionId,
              language,
              docType: type.name,
              fields,
              freeText: freeText || undefined,
            }
          : {
              sessionId,
              language,
              docType: "Custom Legal Document",
              freeText,
            };

      const response = await fetch(`${BACKEND_URL}/api/generate-document`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });

      if (!response.ok) {
        const err = await response.json().catch(() => ({ error: "Generation failed" }));
        throw new Error(err.error || "Generation failed");
      }

      const result = await response.json();
      setDraftText(result.content);
      toast.success("Draft ready. Review and edit before you use it.");
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "Drafting failed.");
    } finally {
      setGenerating(false);
    }
  }, [sessionId, type.name, language, fields, freeText, mode]);

  const handleDownload = useCallback(
    async (exportType: "pdf" | "docx") => {
      if (!draftText) return;
      setDownloading(exportType);
      try {
        await downloadExport(draftText, "Legal Document", exportType);
        toast.success(`${exportType.toUpperCase()} downloaded!`);
      } catch {
        toast.error("Download failed");
      } finally {
        setDownloading(null);
      }
    },
    [draftText],
  );

  const missing =
    mode === "template"
      ? type.fields.filter((field) => field.required && !fields[field.name]?.trim())
      : [];
  const canGenerate = mode === "freeform" ? freeText.trim().length > 10 : missing.length === 0;

  return (
    <div className="grid gap-6 lg:grid-cols-[24rem_1fr]">
      <Card>
        <CardHeader>
          <CardTitle className="font-serif text-base">Generate Document</CardTitle>
        </CardHeader>
        <CardContent className="space-y-4">
          {/* Mode selector */}
          <div className="grid gap-2">
            <Label>Input mode</Label>
            <div className="flex gap-2">
              <Button
                variant={mode === "freeform" ? "default" : "outline"}
                size="sm"
                onClick={() => setMode("freeform")}
              >
                <Sparkles className="mr-1.5 size-3.5" /> Natural language
              </Button>
              <Button
                variant={mode === "template" ? "default" : "outline"}
                size="sm"
                onClick={() => setMode("template")}
              >
                <FileText className="mr-1.5 size-3.5" /> Template
              </Button>
            </div>
          </div>

          {mode === "freeform" ? (
            <div className="grid gap-2">
              <Label htmlFor="freeTextInput">Describe the document you need</Label>
              <Textarea
                id="freeTextInput"
                rows={6}
                placeholder={
                  'E.g. "Generate a legal notice for a tenant who has not paid rent for 6 months" or "Draft a rental agreement between Amit and Suresh for a flat in Mumbai"'
                }
                value={freeText}
                onChange={(e) => setFreeText(e.target.value)}
              />
              <p className="text-xs text-muted-foreground">
                Describe what you need in plain language. The AI will identify the document type,
                retrieve relevant legal provisions, and generate a professional draft.
              </p>
            </div>
          ) : (
            <>
              <div className="grid gap-2">
                <Label>Document type</Label>
                <div className="grid gap-2 max-h-48 overflow-y-auto">
                  {DOCUMENT_TYPES.map((entry) => (
                    <button
                      key={entry.id}
                      type="button"
                      onClick={() => {
                        setTypeId(entry.id);
                        setFields({});
                      }}
                      className={`rounded-md border p-3 text-left text-sm transition-colors ${
                        entry.id === typeId
                          ? "border-primary bg-primary/5"
                          : "border-border hover:bg-accent/50"
                      }`}
                    >
                      <span className="font-medium">{entry.name}</span>
                      <span className="mt-0.5 block text-xs text-muted-foreground">
                        {entry.blurb}
                      </span>
                    </button>
                  ))}
                </div>
              </div>

              <div className="space-y-3 border-t border-border pt-4">
                {type.fields.map((field) => (
                  <div key={field.name} className="grid gap-1.5">
                    <Label htmlFor={field.name}>
                      {field.label}
                      {field.required && <span className="text-destructive"> *</span>}
                    </Label>
                    {"long" in field && field.long ? (
                      <Textarea
                        id={field.name}
                        rows={4}
                        value={fields[field.name] ?? ""}
                        onChange={(event) =>
                          setFields((current) => ({
                            ...current,
                            [field.name]: event.target.value,
                          }))
                        }
                      />
                    ) : (
                      <Input
                        id={field.name}
                        value={fields[field.name] ?? ""}
                        onChange={(event) =>
                          setFields((current) => ({
                            ...current,
                            [field.name]: event.target.value,
                          }))
                        }
                      />
                    )}
                  </div>
                ))}

                <div className="grid gap-1.5 border-t border-border pt-3">
                  <Label htmlFor="freeText">Additional instructions (optional)</Label>
                  <Textarea
                    id="freeText"
                    rows={3}
                    placeholder="Any special requirements or additional details..."
                    value={freeText}
                    onChange={(e) => setFreeText(e.target.value)}
                  />
                </div>
              </div>
            </>
          )}

          <Button
            className="w-full"
            disabled={generating || !canGenerate || !sessionId}
            onClick={handleGenerate}
          >
            {generating ? (
              <>
                <Loader2 className="size-4 animate-spin" /> Generating…
              </>
            ) : (
              <>
                <Sparkles className="size-4" /> Generate Document
              </>
            )}
          </Button>
          {mode === "template" && missing.length > 0 && (
            <p className="text-xs text-muted-foreground">
              Fill in: {missing.map((field) => field.label).join(", ")}
            </p>
          )}
        </CardContent>
      </Card>

      <Card className="min-h-[28rem]">
        <CardHeader className="flex-row items-center justify-between gap-2">
          <CardTitle className="font-serif text-base">Draft</CardTitle>
          {draftText && (
            <div className="flex gap-2">
              <Button
                variant="outline"
                size="sm"
                disabled={downloading === "pdf"}
                onClick={() => handleDownload("pdf")}
              >
                {downloading === "pdf" ? (
                  <Loader2 className="size-4 animate-spin" />
                ) : (
                  <Download className="size-4" />
                )}
                PDF
              </Button>
              <Button
                variant="outline"
                size="sm"
                disabled={downloading === "docx"}
                onClick={() => handleDownload("docx")}
              >
                {downloading === "docx" ? (
                  <Loader2 className="size-4 animate-spin" />
                ) : (
                  <FileDown className="size-4" />
                )}
                Word
              </Button>
              <Button
                variant="ghost"
                size="sm"
                onClick={() => {
                  navigator.clipboard.writeText(draftText);
                  toast.success("Copied!");
                }}
              >
                <Copy className="size-4" />
              </Button>
            </div>
          )}
        </CardHeader>
        <CardContent>
          {draftText ? (
            <Textarea
              value={draftText}
              onChange={(event) => setDraftText(event.target.value)}
              className="min-h-[24rem] font-serif text-sm leading-relaxed"
            />
          ) : (
            <div className="flex min-h-[22rem] flex-col items-center justify-center text-center text-sm text-muted-foreground">
              <FileText className="size-8 text-primary/60" />
              <p className="mt-3 max-w-sm">
                Describe the document you need in natural language or choose a template. A
                RAG-powered draft will appear here for you to review and edit.
              </p>
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}

/* ── Tab 2: Restore & Enhance (Unified Intelligent Engine) ───────── */

function RestoreEnhanceTab() {
  const sessionId = useSessionId();
  const { language } = useLanguage();
  const fileInputRef = useRef<HTMLInputElement>(null);

  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [uploadedDocId, setUploadedDocId] = useState<string | null>(null);
  const [dragActive, setDragActive] = useState(false);

  const [stage, setStage] = useState<"idle" | "uploading" | "analyzing" | "processing" | "done">(
    "idle",
  );
  const [analysisResult, setAnalysisResult] = useState<AnalyzeQualityResult | null>(null);
  const [result, setResult] = useState<RestoreEnhanceResult | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  // Advanced Settings (defaults to fully automatic)
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [preset, setPreset] = useState<"auto" | "conservative" | "manual">("auto");
  const [denoiseIntensity, setDenoiseIntensity] = useState(4);
  const [sharpenIntensity, setSharpenIntensity] = useState(4);
  const [contrastIntensity, setContrastIntensity] = useState(4);
  const [backgroundCorrection, setBackgroundCorrection] = useState(false);
  const [deskewEnabled, setDeskewEnabled] = useState(true);
  const [preserveColors, setPreserveColors] = useState(true);
  const [textMode, setTextMode] = useState<string>("none");

  const buildSettingsPayload = useCallback(() => {
    if (preset !== "manual") {
      return { preset, preserve_colors: preserveColors };
    }
    return {
      preset: "manual" as const,
      denoise_intensity: denoiseIntensity,
      sharpen_intensity: sharpenIntensity,
      contrast_intensity: contrastIntensity,
      background_correction: backgroundCorrection,
      deskew: deskewEnabled,
      preserve_colors: preserveColors,
    };
  }, [
    preset,
    denoiseIntensity,
    sharpenIntensity,
    contrastIntensity,
    backgroundCorrection,
    deskewEnabled,
    preserveColors,
  ]);

  const handleUploadAndAnalyze = useCallback(
    async (file: File | undefined) => {
      if (!file || !sessionId) return;
      setSelectedFile(file);
      setUploadedDocId(null);
      setAnalysisResult(null);
      setResult(null);
      setErrorMsg(null);
      setStage("uploading");

      try {
        const uploaded = await uploadFile(file, sessionId);
        setUploadedDocId(uploaded.id);
        setStage("analyzing");

        const analyzeResp = await fetch(
          `${BACKEND_URL}/api/document-intelligence/analyze-quality`,
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              sessionId,
              documentId: uploaded.id,
              settings: buildSettingsPayload(),
            }),
          },
        );
        const analyzeData = await analyzeResp.json().catch(() => ({ error: "Analysis failed" }));
        if (!analyzeResp.ok || !analyzeData.success) {
          throw new Error(analyzeData.error || "Document quality analysis failed");
        }
        setAnalysisResult(analyzeData as AnalyzeQualityResult);

        // Immediately execute the adaptive processing plan so the user gets full results in one seamless flow
        setStage("processing");
        const procResp = await fetch(`${BACKEND_URL}/api/document-intelligence/restore-enhance`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            sessionId,
            documentId: uploaded.id,
            language,
            text_mode: textMode === "none" ? undefined : textMode,
            settings: buildSettingsPayload(),
          }),
        });
        const procData = await procResp.json().catch(() => ({ error: "Processing failed" }));
        if (!procResp.ok || !procData.success) {
          throw new Error(procData.error || "Document restoration & enhancement failed");
        }
        setResult(procData as RestoreEnhanceResult);
        setStage("done");

        const verdict = procData.validation?.verdict;
        if (verdict === "preserved_no_op") {
          toast.info("Document is already clear — original preserved unchanged.");
        } else if (verdict === "rejected_kept_original") {
          toast.info("Quality check preserved the original document to protect fidelity.");
        } else {
          toast.success("Document restored & enhanced and passed quality validation!");
        }
      } catch (error) {
        const msg = error instanceof Error ? error.message : "Processing failed.";
        setErrorMsg(msg);
        setStage("idle");
        toast.error(msg);
      } finally {
        if (fileInputRef.current) fileInputRef.current.value = "";
      }
    },
    [sessionId, language, textMode, buildSettingsPayload],
  );

  const handleReprocess = useCallback(async () => {
    if (!uploadedDocId || !sessionId) return;
    setErrorMsg(null);
    setStage("analyzing");
    try {
      const analyzeResp = await fetch(`${BACKEND_URL}/api/document-intelligence/analyze-quality`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          sessionId,
          documentId: uploadedDocId,
          settings: buildSettingsPayload(),
        }),
      });
      const analyzeData = await analyzeResp.json().catch(() => ({ error: "Analysis failed" }));
      if (!analyzeResp.ok || !analyzeData.success) {
        throw new Error(analyzeData.error || "Analysis failed");
      }
      setAnalysisResult(analyzeData as AnalyzeQualityResult);

      setStage("processing");
      const procResp = await fetch(`${BACKEND_URL}/api/document-intelligence/restore-enhance`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          sessionId,
          documentId: uploadedDocId,
          language,
          text_mode: textMode === "none" ? undefined : textMode,
          settings: buildSettingsPayload(),
        }),
      });
      const procData = await procResp.json().catch(() => ({ error: "Processing failed" }));
      if (!procResp.ok || !procData.success) {
        throw new Error(procData.error || "Processing failed");
      }
      setResult(procData as RestoreEnhanceResult);
      setStage("done");
      toast.success("Re-processed with updated settings!");
    } catch (error) {
      const msg = error instanceof Error ? error.message : "Re-processing failed.";
      setErrorMsg(msg);
      setStage("done");
      toast.error(msg);
    }
  }, [uploadedDocId, sessionId, language, textMode, buildSettingsPayload]);

  const busy = stage === "uploading" || stage === "analyzing" || stage === "processing";
  const downloadUrl = backendFileUrl(
    result?.output_file?.download_url || result?.download_url || result?.restored_path,
  );
  const activeAnalysis = result?.analysis || analysisResult?.analysis;
  const activePlan = result?.plan || analysisResult?.plan;
  const validation = result?.validation;

  const conditionBadge = (cond?: string) => {
    if (!cond) return { label: "Analyzed", variant: "secondary" as const };
    if (cond === "already_clear") return { label: "Already Clear", variant: "secondary" as const };
    if (cond === "mild_degradation")
      return { label: "Mild Degradation", variant: "outline" as const };
    if (cond === "moderate_degradation")
      return { label: "Moderate Degradation", variant: "outline" as const };
    return { label: "Significant Degradation", variant: "destructive" as const };
  };

  const verdictLabel = (v?: string) => {
    if (v === "improved") return "Passed Validation · Improved";
    if (v === "preserved_no_op") return "No-Op · Original Already Clear";
    if (v === "reverted_to_safer_pass") return "Conservative Fallback Applied";
    if (v === "rejected_kept_original") return "Original Preserved (Quality Gate)";
    return "Completed";
  };

  return (
    <div className="space-y-6">
      {/* Stage 1: Upload + Advanced Settings */}
      <Card>
        <CardHeader>
          <CardTitle className="font-serif text-base flex items-center gap-2">
            <Wand2 className="size-5 text-primary" /> Restore &amp; Enhance (Intelligent Quality
            Engine)
          </CardTitle>
        </CardHeader>
        <CardContent className="space-y-4">
          <p className="text-sm text-muted-foreground">
            Upload an image, PDF (digital, scanned, or mixed), or DOCX. The engine analyzes the
            document first, creates an adaptive processing plan tailored to actual quality issues,
            protects text/stamps/signatures, and validates the result before delivery.
          </p>

          <label
            onDragOver={(e) => {
              e.preventDefault();
              setDragActive(true);
            }}
            onDragLeave={() => setDragActive(false)}
            onDrop={(e) => {
              e.preventDefault();
              setDragActive(false);
              if (!busy) void handleUploadAndAnalyze(e.dataTransfer.files?.[0]);
            }}
            className={`flex cursor-pointer flex-col items-center justify-center rounded-lg border border-dashed px-6 py-10 text-center transition-colors ${
              dragActive
                ? "border-primary bg-primary/10"
                : "border-border bg-muted/30 hover:bg-muted/60"
            }`}
          >
            <input
              ref={fileInputRef}
              type="file"
              accept="image/*,application/pdf,.docx,.txt"
              className="hidden"
              disabled={busy}
              onChange={(event) => void handleUploadAndAnalyze(event.target.files?.[0])}
            />
            {busy ? (
              <Loader2 className="size-7 animate-spin text-primary" />
            ) : (
              <Upload className="size-7 text-primary" />
            )}
            <span className="mt-3 text-sm font-medium">
              {stage === "uploading"
                ? `Uploading ${selectedFile?.name ?? "document"}…`
                : stage === "analyzing"
                  ? `Analyzing quality & regions of ${selectedFile?.name ?? "document"}…`
                  : stage === "processing"
                    ? `Executing adaptive plan & validating ${selectedFile?.name ?? "document"}…`
                    : "Drag & drop or click to upload a document"}
            </span>
            <span className="mt-1 text-xs text-muted-foreground">
              JPG, PNG, TIFF, BMP, WEBP, PDF (single/multi-page/mixed), DOCX, or TXT — up to 50 MB
            </span>
            {selectedFile && !busy && (
              <span className="mt-2 rounded bg-background px-2.5 py-1 text-xs text-muted-foreground border border-border">
                Selected: <strong>{selectedFile.name}</strong> ({formatBytes(selectedFile.size)})
              </span>
            )}
          </label>

          {/* Expandable Advanced Settings */}
          <div className="rounded-md border border-border">
            <button
              type="button"
              onClick={() => setShowAdvanced((v) => !v)}
              className="flex w-full items-center justify-between px-4 py-2.5 text-sm font-medium hover:bg-muted/40"
            >
              <span className="flex items-center gap-2">
                <SlidersHorizontal className="size-4 text-primary" />
                Advanced Quality Settings (Default: Automatic)
              </span>
              <span className="text-xs text-muted-foreground">
                {showAdvanced ? "Hide" : "Show"}
              </span>
            </button>

            {showAdvanced && (
              <div className="space-y-4 border-t border-border p-4 text-sm">
                <div className="grid gap-4 sm:grid-cols-2">
                  <div className="grid gap-1.5">
                    <Label>Processing Strategy</Label>
                    <Select
                      value={preset}
                      onValueChange={(v) => setPreset(v as "auto" | "conservative" | "manual")}
                    >
                      <SelectTrigger>
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="auto">
                          Automatic — Analyze &amp; decide selectively (Recommended)
                        </SelectItem>
                        <SelectItem value="conservative">
                          Conservative — Minimal safe touch-ups
                        </SelectItem>
                        <SelectItem value="manual">
                          Manual — Custom slider intensities (safety checks active)
                        </SelectItem>
                      </SelectContent>
                    </Select>
                  </div>

                  <div className="grid gap-1.5">
                    <Label>Optional Digital Text Refinement</Label>
                    <Select value={textMode} onValueChange={setTextMode}>
                      <SelectTrigger>
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="none">None — Preserve original wording</SelectItem>
                        <SelectItem value="basic">
                          Basic — Grammar &amp; punctuation only
                        </SelectItem>
                        <SelectItem value="professional">Professional — Formal clarity</SelectItem>
                        <SelectItem value="legal">Legal — Legal drafting standards</SelectItem>
                      </SelectContent>
                    </Select>
                  </div>
                </div>

                {preset === "manual" && (
                  <div className="grid gap-4 rounded-md border border-border bg-muted/20 p-3 sm:grid-cols-3">
                    <div className="space-y-2">
                      <div className="flex justify-between text-xs">
                        <span>Denoising</span>
                        <span>{denoiseIntensity}/10</span>
                      </div>
                      <Slider
                        value={[denoiseIntensity]}
                        min={0}
                        max={10}
                        step={1}
                        onValueChange={(v) => setDenoiseIntensity(v[0] ?? 0)}
                      />
                    </div>
                    <div className="space-y-2">
                      <div className="flex justify-between text-xs">
                        <span>Sharpening</span>
                        <span>{sharpenIntensity}/10</span>
                      </div>
                      <Slider
                        value={[sharpenIntensity]}
                        min={0}
                        max={10}
                        step={1}
                        onValueChange={(v) => setSharpenIntensity(v[0] ?? 0)}
                      />
                    </div>
                    <div className="space-y-2">
                      <div className="flex justify-between text-xs">
                        <span>Contrast</span>
                        <span>{contrastIntensity}/10</span>
                      </div>
                      <Slider
                        value={[contrastIntensity]}
                        min={0}
                        max={10}
                        step={1}
                        onValueChange={(v) => setContrastIntensity(v[0] ?? 0)}
                      />
                    </div>
                  </div>
                )}

                <div className="flex flex-wrap gap-6">
                  <label className="flex items-center gap-2 text-xs">
                    <Switch checked={preserveColors} onCheckedChange={setPreserveColors} />
                    Protect colored stamps, seals &amp; ink
                  </label>
                  {preset === "manual" && (
                    <>
                      <label className="flex items-center gap-2 text-xs">
                        <Switch
                          checked={backgroundCorrection}
                          onCheckedChange={setBackgroundCorrection}
                        />
                        Illumination / shadow correction
                      </label>
                      <label className="flex items-center gap-2 text-xs">
                        <Switch checked={deskewEnabled} onCheckedChange={setDeskewEnabled} />
                        Auto deskew rotation
                      </label>
                    </>
                  )}
                </div>

                {preset === "manual" &&
                  (denoiseIntensity >= 8 || sharpenIntensity >= 8 || contrastIntensity >= 8) && (
                    <p className="rounded border border-yellow-300 bg-yellow-50 dark:bg-yellow-950/30 p-2 text-xs text-yellow-800 dark:text-yellow-200">
                      ⚠️ High manual settings will still pass through the Quality Validation Gate to
                      protect text strokes and prevent washing out.
                    </p>
                  )}

                {uploadedDocId && (
                  <Button
                    variant="outline"
                    size="sm"
                    disabled={busy}
                    onClick={() => void handleReprocess()}
                  >
                    <RefreshCw className="size-3.5" /> Re-run with Current Settings
                  </Button>
                )}
              </div>
            )}
          </div>

          {errorMsg && (
            <div className="rounded-md border border-destructive/40 bg-destructive/10 p-3 text-sm text-destructive">
              {errorMsg}
            </div>
          )}
        </CardContent>
      </Card>

      {/* Stage 2-5: Analysis, Previews, Validation & Report */}
      {(analysisResult || result) && (
        <Card>
          <CardHeader className="flex-row flex-wrap items-center justify-between gap-3">
            <div>
              <CardTitle className="font-serif text-base">
                {result?.filename || analysisResult?.filename || selectedFile?.name}
              </CardTitle>
              <p className="mt-1 text-xs text-muted-foreground">
                {result?.quality_assessment || analysisResult?.quality_summary}
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              {activeAnalysis?.overall_condition && (
                <Badge variant={conditionBadge(activeAnalysis.overall_condition).variant}>
                  {conditionBadge(activeAnalysis.overall_condition).label}
                </Badge>
              )}
              {validation && (
                <Badge variant={validation.verdict === "improved" ? "default" : "secondary"}>
                  {verdictLabel(validation.verdict)}
                </Badge>
              )}
              {result?.total_pages !== undefined && result.total_pages > 0 && (
                <Badge variant="outline">
                  {result.processed_pages ?? 0}/{result.total_pages} processed
                  {(result.failed_pages ?? 0) > 0 ? ` (${result.failed_pages} failed)` : ""}
                </Badge>
              )}
              {downloadUrl && (
                <Button size="sm" onClick={() => window.open(downloadUrl, "_blank")}>
                  <Download className="size-4" /> Download{" "}
                  {result?.file_kind?.toUpperCase() || "Output"}
                </Button>
              )}
              {(result?.enhanced_text || result?.extracted_text) && (
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => {
                    navigator.clipboard.writeText(result.enhanced_text || result.extracted_text);
                    toast.success("Text copied!");
                  }}
                >
                  <Copy className="size-4" /> Copy Text
                </Button>
              )}
            </div>
          </CardHeader>

          <CardContent className="space-y-6">
            {/* Stage 4: Visual Previews (Side-by-Side + Comparison Slider + Zoom + Page Nav) */}
            {result && (
              <VisualComparisonViewer
                pages={result.pages}
                fallbackOriginal={result.original_preview_url}
                fallbackProcessed={result.preview_url}
                processedLabel="Restore & Enhance Output"
                enableZoom
              />
            )}

            {/* Stage 5: Detailed Processing Report (3 columns on desktop) */}
            <div className="grid gap-4 lg:grid-cols-3">
              {/* 1. Original Analysis */}
              <div className="rounded-md border border-border p-4 space-y-2.5">
                <h3 className="font-serif text-sm font-semibold">1. Original Analysis</h3>
                {activeAnalysis?.detected_elements && (
                  <div className="flex flex-wrap gap-1">
                    {activeAnalysis.detected_elements.map((el) => (
                      <Badge key={el} variant="outline" className="text-[10px]">
                        {el}
                      </Badge>
                    ))}
                  </div>
                )}
                {activeAnalysis?.issues && activeAnalysis.issues.length > 0 ? (
                  <ul className="space-y-1 text-xs text-muted-foreground">
                    {activeAnalysis.issues.map((iss, idx) => (
                      <li key={idx} className="flex items-start gap-1.5">
                        <AlertTriangle className="size-3.5 mt-0.5 text-yellow-600 shrink-0" />
                        <span>{iss.label}</span>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p className="text-xs text-muted-foreground flex items-center gap-1.5">
                    <CheckCircle2 className="size-3.5 text-green-600 shrink-0" />
                    No quality degradations detected; input is clear.
                  </p>
                )}
              </div>

              {/* 2. Adaptive Processing Plan */}
              <div className="rounded-md border border-border p-4 space-y-2.5">
                <h3 className="font-serif text-sm font-semibold">2. Processing Plan</h3>
                {activePlan && (
                  <>
                    <p className="text-xs text-muted-foreground">{activePlan.summary}</p>
                    {activePlan.selected_operations.length > 0 && (
                      <div>
                        <p className="text-[11px] font-semibold text-primary mb-1">
                          Selected Operations:
                        </p>
                        <ul className="list-disc pl-4 space-y-1 text-xs text-muted-foreground">
                          {activePlan.selected_operations.map((op, i) => (
                            <li key={i}>
                              <span className="font-medium text-foreground">{op.operation}</span> —{" "}
                              {op.reason}
                            </li>
                          ))}
                        </ul>
                      </div>
                    )}
                    {activePlan.avoided_operations.length > 0 && (
                      <details className="pt-1">
                        <summary className="cursor-pointer text-[11px] font-semibold text-muted-foreground">
                          Operations Avoided ({activePlan.avoided_operations.length})
                        </summary>
                        <ul className="mt-1 list-disc pl-4 space-y-1 text-[11px] text-muted-foreground">
                          {activePlan.avoided_operations.map((av, i) => (
                            <li key={i}>
                              <strong>{av.operation}:</strong> {av.reason}
                            </li>
                          ))}
                        </ul>
                      </details>
                    )}
                    {activePlan.warnings && activePlan.warnings.length > 0 && (
                      <div className="text-[11px] text-yellow-700 dark:text-yellow-300">
                        {activePlan.warnings.map((w, i) => (
                          <p key={i}>⚠️ {w}</p>
                        ))}
                      </div>
                    )}
                  </>
                )}
              </div>

              {/* 3. Quality Validation */}
              <div className="rounded-md border border-border p-4 space-y-2.5">
                <h3 className="font-serif text-sm font-semibold">3. Quality Validation</h3>
                {validation ? (
                  <>
                    <p className="text-xs text-muted-foreground">{validation.reason}</p>
                    {validation.ssim !== undefined && (
                      <div className="flex flex-wrap gap-2 text-xs">
                        <Badge variant="outline">SSIM: {validation.ssim.toFixed(3)}</Badge>
                        {validation.psnr !== undefined && (
                          <Badge variant="outline">PSNR: {validation.psnr.toFixed(1)} dB</Badge>
                        )}
                      </div>
                    )}
                    {validation.metrics_before && validation.metrics_after && (
                      <div className="grid grid-cols-3 gap-1 rounded bg-muted/40 p-2 text-[11px]">
                        <span className="font-semibold">Metric</span>
                        <span className="font-semibold text-right">Before</span>
                        <span className="font-semibold text-right">After</span>

                        <span>Paper Bg</span>
                        <span className="text-right">{validation.metrics_before.brightness}</span>
                        <span className="text-right">{validation.metrics_after.brightness}</span>

                        <span>Contrast Sep</span>
                        <span className="text-right">
                          {validation.metrics_before.contrast_separation}
                        </span>
                        <span className="text-right">
                          {validation.metrics_after.contrast_separation}
                        </span>

                        <span>Noise σ</span>
                        <span className="text-right">{validation.metrics_before.noise_sigma}</span>
                        <span className="text-right">{validation.metrics_after.noise_sigma}</span>

                        <span>Edge Crisp</span>
                        <span className="text-right">
                          {validation.metrics_before.edge_sharpness}
                        </span>
                        <span className="text-right">
                          {validation.metrics_after.edge_sharpness}
                        </span>

                        <span>White Clip %</span>
                        <span className="text-right">
                          {validation.metrics_before.clipped_white_pct}%
                        </span>
                        <span className="text-right">
                          {validation.metrics_after.clipped_white_pct}%
                        </span>
                      </div>
                    )}
                  </>
                ) : (
                  <p className="text-xs text-muted-foreground">
                    Validation runs automatically after processing.
                  </p>
                )}
              </div>
            </div>

            {(result?.enhanced_text || result?.extracted_text) && (
              <div>
                <h3 className="font-serif text-sm font-semibold mb-2">Extracted / Document Text</h3>
                <div className="rounded-md border border-border p-4 max-h-80 overflow-y-auto">
                  <MarkdownText content={result.enhanced_text || result.extracted_text} />
                </div>
              </div>
            )}

            {result?.disclaimer && (
              <div className="rounded-md border border-border bg-muted/40 p-3 text-xs text-muted-foreground">
                ℹ️ {result.disclaimer}
              </div>
            )}
          </CardContent>
        </Card>
      )}
    </div>
  );
}

/* ── Reusable Grounded Follow-Up Q&A Panel ───────────────────────── */

function FollowupPanel({
  module,
  contextData,
  suggestions,
  title = "Ask Follow-Up Questions",
}: {
  module: "analyze" | "authenticity" | "compare";
  contextData: Record<string, unknown>;
  suggestions: string[];
  title?: string;
}) {
  const sessionId = useSessionId();
  const { language } = useLanguage();
  const [question, setQuestion] = useState("");
  const [answer, setAnswer] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const ask = useCallback(
    async (qText?: string) => {
      const q = (qText ?? question).trim();
      if (!q || !sessionId) return;
      if (qText) setQuestion(qText);
      setLoading(true);
      setAnswer(null);
      try {
        const res = await fetch(`${BACKEND_URL}/api/document-intelligence/followup`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            sessionId,
            module,
            question: q,
            contextData,
            language,
          }),
        });
        const data = await res.json().catch(() => ({ error: "Could not answer question" }));
        if (!res.ok) throw new Error(data.error || "Follow-up failed");
        setAnswer(String(data.answer ?? ""));
      } catch (err) {
        toast.error(err instanceof Error ? err.message : "Follow-up failed");
      } finally {
        setLoading(false);
      }
    },
    [sessionId, module, question, contextData, language],
  );

  return (
    <div className="rounded-md border border-border bg-muted/20 p-4 space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="font-serif text-sm font-semibold flex items-center gap-2">
          <Search className="size-4 text-primary" /> {title}
        </h3>
        <div className="flex flex-wrap gap-1.5">
          {suggestions.map((s) => (
            <button
              key={s}
              type="button"
              disabled={loading}
              onClick={() => void ask(s)}
              className="rounded-full border border-border bg-background px-2.5 py-0.5 text-[11px] text-muted-foreground hover:border-primary/40 hover:text-foreground"
            >
              {s}
            </button>
          ))}
        </div>
      </div>
      <div className="flex gap-2">
        <Input
          placeholder="Ask about a finding, clause, date, verification check, or change…"
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter") void ask();
          }}
        />
        <Button size="sm" disabled={loading || !question.trim()} onClick={() => void ask()}>
          {loading ? <Loader2 className="size-4 animate-spin" /> : "Ask"}
        </Button>
      </div>
      {answer && (
        <div className="rounded-md border border-border bg-background p-3">
          <MarkdownText content={answer} />
        </div>
      )}
    </div>
  );
}

/* ── Tab 4: Analyze ──────────────────────────────────────────────── */

function AnalyzedDocCard({ document }: { document: StoredDocument }) {
  const an = document.analysis;
  const [selectedPage, setSelectedPage] = useState(1);
  const [findingFilter, setFindingFilter] = useState<"all" | "high" | "medium">("all");
  const [sectionSearch, setSectionSearch] = useState("");

  const previews = an?.page_previews ?? [];
  const activePreview = previews.find((p) => p.page_number === selectedPage) ?? previews[0];
  const previewUrl = backendFileUrl(activePreview?.preview_url);
  const reportUrl = backendFileUrl(an?.report_download_url);

  const filteredFindings = (an?.important_findings ?? []).filter(
    (f) => findingFilter === "all" || f.importance === findingFilter,
  );
  const filteredSections = (an?.sections ?? []).filter(
    (s) =>
      !sectionSearch.trim() ||
      s.title.toLowerCase().includes(sectionSearch.toLowerCase()) ||
      s.excerpt.toLowerCase().includes(sectionSearch.toLowerCase()),
  );

  return (
    <Card>
      <CardHeader className="flex-row flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <CardTitle className="truncate font-serif text-base">{document.filename}</CardTitle>
          <p className="mt-1 text-xs text-muted-foreground">
            {an?.documentType ?? "Document"} · {formatBytes(document.fileSize)}
            {an?.structure_summary?.page_count
              ? ` · ${an.structure_summary.page_count} page(s)`
              : ""}
            {an?.structure_summary?.table_count
              ? ` · ${an.structure_summary.table_count} table(s)`
              : ""}
            {" · "}
            {new Date(document.createdAt).toLocaleString("en-IN")}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          {an?.completeness && (
            <Badge
              variant={an.completeness.missing_elements.length > 0 ? "outline" : "secondary"}
              className="text-[11px]"
            >
              {an.completeness.status}
            </Badge>
          )}
          {reportUrl && (
            <Button variant="outline" size="sm" onClick={() => window.open(reportUrl, "_blank")}>
              <Download className="size-3.5" /> Report (.md)
            </Button>
          )}
        </div>
      </CardHeader>

      <CardContent className="space-y-5">
        {/* Executive Summary */}
        {(an?.executive_summary || an?.summary) && (
          <div className="rounded-md border border-border bg-muted/20 p-3.5">
            <h3 className="font-serif text-sm font-semibold mb-1">Executive Summary</h3>
            <MarkdownText content={an.executive_summary || an.summary || ""} />
          </div>
        )}

        {/* Important Findings + Page Jump */}
        {an?.important_findings && an.important_findings.length > 0 && (
          <div className="space-y-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3 className="font-serif text-sm font-semibold">
                Key Findings ({filteredFindings.length})
              </h3>
              <div className="flex gap-1 text-xs">
                {(["all", "high", "medium"] as const).map((lvl) => (
                  <button
                    key={lvl}
                    type="button"
                    onClick={() => setFindingFilter(lvl)}
                    className={`rounded px-2 py-0.5 capitalize border ${
                      findingFilter === lvl
                        ? "border-primary bg-primary text-primary-foreground"
                        : "border-border text-muted-foreground"
                    }`}
                  >
                    {lvl}
                  </button>
                ))}
              </div>
            </div>
            <div className="space-y-2">
              {filteredFindings.map((f, idx) => (
                <div key={idx} className="rounded-md border border-border p-3 text-xs space-y-1">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-semibold text-sm">{f.title}</span>
                    <div className="flex items-center gap-1.5">
                      <Badge
                        variant={f.importance === "high" ? "destructive" : "secondary"}
                        className="text-[10px]"
                      >
                        {f.importance}
                      </Badge>
                      {f.page > 0 && (
                        <button
                          type="button"
                          onClick={() => setSelectedPage(f.page)}
                          className="rounded border border-primary/40 bg-primary/5 px-2 py-0.5 text-[10px] font-medium text-primary hover:bg-primary/15"
                        >
                          Page {f.page}
                        </button>
                      )}
                    </div>
                  </div>
                  <p className="text-muted-foreground">{f.detail}</p>
                  {f.evidence && (
                    <p className="rounded bg-muted/40 p-1.5 font-mono text-[11px] text-foreground/80">
                      Evidence: {f.evidence}
                    </p>
                  )}
                </div>
              ))}
            </div>
          </div>
        )}

        {/* Interactive Page Preview (if previews rendered) */}
        {previews.length > 0 && previewUrl && (
          <details className="rounded-md border border-border p-3" open={previews.length > 1}>
            <summary className="cursor-pointer text-sm font-semibold">
              Document Page Viewer (Page {activePreview?.page_number} of {previews.length})
            </summary>
            <div className="mt-3 space-y-2">
              {previews.length > 1 && (
                <div className="flex flex-wrap items-center gap-1.5">
                  {previews.map((pg) => (
                    <button
                      key={pg.page_number}
                      type="button"
                      onClick={() => setSelectedPage(pg.page_number)}
                      className={`rounded px-2 py-0.5 text-xs border ${
                        selectedPage === pg.page_number
                          ? "border-primary bg-primary text-primary-foreground"
                          : "border-border text-muted-foreground"
                      }`}
                    >
                      P.{pg.page_number}
                    </button>
                  ))}
                </div>
              )}
              <img
                src={previewUrl}
                alt={`Page ${activePreview?.page_number}`}
                className="mx-auto max-h-96 rounded border border-border object-contain"
              />
            </div>
          </details>
        )}

        {/* Obligations, Parties, Dates, Risks, Next Steps */}
        <div className="grid gap-4 sm:grid-cols-2">
          {(
            [
              ["Parties & Entities", an?.parties],
              ["Obligations & Requirements", an?.obligations],
              ["Dates & Deadlines", an?.dates],
              ["Risks & Consequences", an?.risks],
              ["Recommended Next Steps", an?.nextSteps],
            ] as const
          )
            .filter(([, items]) => items && items.length > 0)
            .map(([heading, items]) => (
              <div key={heading}>
                <h3 className="font-serif text-sm font-semibold">{heading}</h3>
                <ul className="mt-1 list-disc space-y-1 pl-4 text-sm text-muted-foreground">
                  {items!.map((item, index) => (
                    <li key={index}>{item}</li>
                  ))}
                </ul>
              </div>
            ))}
        </div>

        {/* Legal Clauses, Entities, Relationships, Inconsistencies */}
        {(an?.entities ||
          an?.legal_clauses?.length ||
          an?.inconsistencies?.length ||
          an?.relationships?.length) && (
          <div className="grid gap-4 md:grid-cols-2">
            {an?.entities &&
              (an.entities.amounts.length > 0 || an.entities.statutes.length > 0) && (
                <div className="rounded-md border border-border p-3 space-y-2">
                  <h3 className="font-serif text-sm font-semibold">
                    Extracted Figures &amp; Statutes
                  </h3>
                  {an.entities.amounts.length > 0 && (
                    <div className="flex flex-wrap gap-1.5">
                      {an.entities.amounts.slice(0, 8).map((a, i) => (
                        <Badge key={i} variant="secondary" className="text-[11px]">
                          {a.value} (P.{a.page})
                        </Badge>
                      ))}
                    </div>
                  )}
                  {an.entities.statutes.length > 0 && (
                    <div className="flex flex-wrap gap-1.5">
                      {an.entities.statutes.slice(0, 8).map((s, i) => (
                        <Badge key={i} variant="outline" className="text-[11px]">
                          {s.value} (P.{s.page})
                        </Badge>
                      ))}
                    </div>
                  )}
                </div>
              )}

            {an?.relationships && an.relationships.length > 0 && (
              <div className="rounded-md border border-border p-3 space-y-1.5">
                <h3 className="font-serif text-sm font-semibold">Key Relationships</h3>
                <ul className="space-y-1 text-xs text-muted-foreground">
                  {an.relationships.slice(0, 6).map((rel, i) => (
                    <li key={i}>
                      <strong>{rel.source}</strong> → <em>{rel.relation}</em> → {rel.target} (P.
                      {rel.page})
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        )}

        {/* Inconsistencies & Completeness */}
        {((an?.inconsistencies?.length ?? 0) > 0 ||
          (an?.completeness?.missing_elements?.length ?? 0) > 0) && (
          <div className="rounded-md border border-yellow-300 bg-yellow-50/70 dark:border-yellow-900 dark:bg-yellow-950/30 p-3 text-xs space-y-1.5">
            <h3 className="font-serif text-sm font-semibold text-yellow-900 dark:text-yellow-200">
              Inconsistencies &amp; Completeness Checks
            </h3>
            {(an?.inconsistencies ?? []).map((inc, i) => (
              <p key={i}>
                <strong>[{inc.severity.toUpperCase()}]</strong> {inc.description} —{" "}
                {inc.explanation}
              </p>
            ))}
            {(an?.completeness?.missing_elements ?? []).map((m, i) => (
              <p key={`m-${i}`}>• Missing/incomplete check: {m}</p>
            ))}
          </div>
        )}

        {/* Section-by-Section Explorer */}
        {an?.sections && an.sections.length > 0 && (
          <details className="rounded-md border border-border p-3">
            <summary className="cursor-pointer text-sm font-semibold">
              Section-by-Section Breakdown ({an.sections.length} section(s))
            </summary>
            <div className="mt-3 space-y-2">
              <Input
                placeholder="Search sections…"
                value={sectionSearch}
                onChange={(e) => setSectionSearch(e.target.value)}
                className="h-8 text-xs"
              />
              <div className="max-h-64 overflow-y-auto space-y-2">
                {filteredSections.map((sec, i) => (
                  <div key={i} className="rounded border border-border p-2.5 text-xs">
                    <div className="flex items-center justify-between gap-2 font-semibold">
                      <span>{sec.title}</span>
                      <Badge variant="outline" className="text-[10px]">
                        Page {sec.page}
                      </Badge>
                    </div>
                    <p className="mt-1 text-muted-foreground">{sec.excerpt}</p>
                  </div>
                ))}
              </div>
            </div>
          </details>
        )}

        {/* Separate RAG Knowledge-Base Statutory Links */}
        {an?.rag_legal_references && an.rag_legal_references.length > 0 && (
          <details className="rounded-md border border-primary/25 bg-primary/5 p-3">
            <summary className="cursor-pointer text-sm font-semibold text-primary">
              Linked Statutory Context from LexAI Corpus ({an.rag_legal_references.length} —
              Separate from Document)
            </summary>
            <div className="mt-2 space-y-2 text-xs">
              {an.rag_legal_references.map((ref, i) => (
                <div key={i} className="rounded bg-background p-2 border border-border">
                  <p className="font-semibold">
                    {ref.actName}
                    {ref.section ? `, Section ${ref.section}` : ""}
                    {ref.year ? ` (${ref.year})` : ""}
                  </p>
                  <p className="mt-1 text-muted-foreground">{ref.excerpt}</p>
                </div>
              ))}
            </div>
          </details>
        )}

        {/* Metadata & Limitations */}
        {an?.metadata_analysis && (
          <details className="rounded-md border border-border p-3">
            <summary className="cursor-pointer text-sm font-medium">
              Metadata &amp; Extracted Full Text
            </summary>
            <div className="mt-2 space-y-3 text-xs">
              <div className="grid gap-1 sm:grid-cols-2">
                {Object.entries(an.metadata_analysis.present || {}).map(([k, v]) => (
                  <div key={k} className="truncate">
                    <span className="text-muted-foreground">{k}: </span>
                    <span className="font-mono">{String(v)}</span>
                  </div>
                ))}
              </div>
              {an.metadata_analysis.unavailable?.length > 0 && (
                <p className="text-muted-foreground">
                  Unavailable metadata: {an.metadata_analysis.unavailable.join(", ")}
                </p>
              )}
              {document.cleanedText && (
                <pre className="max-h-60 overflow-y-auto whitespace-pre-wrap rounded border border-border p-2 text-xs text-foreground/80">
                  {document.cleanedText}
                </pre>
              )}
            </div>
          </details>
        )}

        {an?.limitations && an.limitations.length > 0 && (
          <div className="rounded-md border border-border bg-muted/30 p-2.5 text-[11px] text-muted-foreground space-y-0.5">
            {an.limitations.map((lim, i) => (
              <p key={i}>ℹ️ {lim}</p>
            ))}
          </div>
        )}

        <FollowupPanel
          module="analyze"
          title={`Ask Follow-Up Questions about ${document.filename}`}
          contextData={{ ...an, filename: document.filename, cleanedText: document.cleanedText }}
          suggestions={[
            "Summarize high-priority findings",
            "What are the deadlines & amounts?",
            "List potential risks or missing clauses",
          ]}
        />
      </CardContent>
    </Card>
  );
}

function AnalyzeTab() {
  const sessionId = useSessionId();
  const { language } = useLanguage();
  const queryClient = useQueryClient();
  const [pending, setPending] = useState(false);

  const documentsQuery = useQuery({
    queryKey: ["documents", sessionId],
    queryFn: async (): Promise<StoredDocument[]> => {
      const response = await fetch(
        `${BACKEND_URL}/api/documents?sessionId=${encodeURIComponent(sessionId)}`,
      );
      if (!response.ok) throw new Error("Could not load documents");
      return response.json();
    },
    enabled: Boolean(sessionId),
  });

  const onFile = useCallback(
    async (file: File | undefined) => {
      if (!file || !sessionId) return;
      setPending(true);
      try {
        const uploaded = await uploadFile(file, sessionId);
        const analyzeResponse = await fetch(`${BACKEND_URL}/api/analyze-document`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            sessionId,
            documentId: uploaded.id,
            language,
          }),
        });
        const errOrOk = await analyzeResponse.json().catch(() => ({ error: "Analysis failed" }));
        if (!analyzeResponse.ok) {
          throw new Error(errOrOk.error || "Analysis failed");
        }
        await queryClient.invalidateQueries({ queryKey: ["documents", sessionId] });
        toast.success("Deep document intelligence analysis complete!");
      } catch (error) {
        toast.error(error instanceof Error ? error.message : "Analysis failed.");
      } finally {
        setPending(false);
      }
    },
    [sessionId, language, queryClient],
  );

  const docs = documentsQuery.data ?? [];

  return (
    <div className="space-y-6">
      <Card>
        <CardHeader>
          <CardTitle className="font-serif text-base flex items-center gap-2">
            <FileSearch className="size-5 text-primary" /> Deep Document Analysis
          </CardTitle>
        </CardHeader>
        <CardContent className="space-y-3">
          <p className="text-sm text-muted-foreground">
            Upload PDFs, DOCX files, images, or text documents for complete structural parsing,
            entity &amp; clause extraction, relationship mapping, inconsistency checks, and RAG
            statutory linking.
          </p>
          <label className="flex cursor-pointer flex-col items-center justify-center rounded-lg border border-dashed border-border bg-muted/30 px-6 py-10 text-center transition-colors hover:bg-muted/60">
            <input
              type="file"
              accept="image/*,application/pdf,.docx,.txt"
              className="hidden"
              disabled={pending}
              onChange={(event) => void onFile(event.target.files?.[0])}
            />
            {pending ? (
              <Loader2 className="size-7 animate-spin text-primary" />
            ) : (
              <Upload className="size-7 text-primary" />
            )}
            <span className="mt-3 text-sm font-medium">
              {pending
                ? "Inspecting structure, extracting entities, and generating report…"
                : "Upload a document to analyze"}
            </span>
            <span className="mt-1 text-xs text-muted-foreground">
              PDF, DOCX, Image, or TXT — up to 50 MB
            </span>
          </label>
        </CardContent>
      </Card>

      <div className="space-y-4">
        {docs.map((document) => (
          <AnalyzedDocCard key={document.id} document={document} />
        ))}
        {docs.length === 0 && !pending && (
          <p className="text-sm text-muted-foreground">
            Documents you upload will be analyzed and displayed here.
          </p>
        )}
      </div>
    </div>
  );
}

/* ── Tab 5: Authenticity ─────────────────────────────────────────── */

function AuthenticityTab() {
  const sessionId = useSessionId();
  const { language } = useLanguage();
  const fileInputRef = useRef<HTMLInputElement>(null);
  const [processing, setProcessing] = useState(false);
  const [result, setResult] = useState<AuthenticityResult | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [fileName, setFileName] = useState("");
  const [severityFilter, setSeverityFilter] = useState<"all" | "high" | "medium" | "low">("all");

  const handleFile = useCallback(
    async (file: File | undefined) => {
      if (!file || !sessionId) return;
      setProcessing(true);
      setResult(null);
      setErrorMsg(null);
      setFileName(file.name);
      try {
        const uploaded = await uploadFile(file, sessionId);
        const response = await fetch(`${BACKEND_URL}/api/document-intelligence/authenticity`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ sessionId, documentId: uploaded.id, language }),
        });
        const data = await response.json().catch(() => ({ error: "Assessment failed" }));
        if (!response.ok || !data.success) {
          throw new Error(data.error || "Assessment failed");
        }
        setResult(data as AuthenticityResult);
        toast.success("Forensic authenticity verification complete!");
      } catch (error) {
        const msg = error instanceof Error ? error.message : "Assessment failed.";
        setErrorMsg(msg);
        toast.error(msg);
      } finally {
        setProcessing(false);
        if (fileInputRef.current) fileInputRef.current.value = "";
      }
    },
    [sessionId, language],
  );

  const riskColor = (level: string) => {
    const l = level.toLowerCase();
    if (l.includes("low")) return "text-green-600";
    if (l.includes("medium")) return "text-yellow-600";
    if (l.includes("high") || l.includes("critical")) return "text-red-600";
    return "text-muted-foreground";
  };

  const checkIcon = (status: string) => {
    const s = status.toLowerCase();
    if (s === "passed") return <CheckCircle2 className="size-4 text-green-600 shrink-0" />;
    if (s === "warning") return <AlertTriangle className="size-4 text-yellow-600 shrink-0" />;
    if (s === "failed") return <XCircle className="size-4 text-red-600 shrink-0" />;
    return <Info className="size-4 text-muted-foreground shrink-0" />;
  };

  const severityIcon = (severity: string) => {
    const s = severity.toLowerCase();
    if (s.includes("low") || s.includes("info"))
      return <Info className="size-4 text-blue-500 shrink-0" />;
    if (s.includes("medium") || s.includes("warning"))
      return <AlertTriangle className="size-4 text-yellow-500 shrink-0" />;
    return <XCircle className="size-4 text-red-500 shrink-0" />;
  };

  const reportUrl = backendFileUrl(result?.report_download_url);
  const elaUrl = backendFileUrl(result?.ela_heatmap_url);
  const filteredFindings = (result?.findings ?? []).filter(
    (f) => severityFilter === "all" || f.severity.toLowerCase() === severityFilter,
  );

  return (
    <div className="space-y-6">
      <Card>
        <CardHeader>
          <CardTitle className="font-serif text-base flex items-center gap-2">
            <Shield className="size-5 text-primary" /> Forensic Authenticity &amp; Signature
            Verification
          </CardTitle>
        </CardHeader>
        <CardContent className="space-y-4">
          <p className="text-sm text-muted-foreground">
            Upload a PDF, DOCX, or Image to run SHA-256 integrity checks, PKCS#7 digital signature
            &amp; X.509 certificate inspection, OOXML/PDF structural forensics, Error Level Analysis
            (ELA), and content-vs-metadata cross-checks.
          </p>
          <label className="flex cursor-pointer flex-col items-center justify-center rounded-lg border border-dashed border-border bg-muted/30 px-6 py-10 text-center transition-colors hover:bg-muted/60">
            <input
              ref={fileInputRef}
              type="file"
              accept="image/*,application/pdf,.docx,.txt"
              className="hidden"
              disabled={processing}
              onChange={(event) => void handleFile(event.target.files?.[0])}
            />
            {processing ? (
              <Loader2 className="size-7 animate-spin text-primary" />
            ) : (
              <Shield className="size-7 text-primary" />
            )}
            <span className="mt-3 text-sm font-medium">
              {processing
                ? `Inspecting metadata, signatures & forensics for ${fileName}…`
                : "Upload a document to verify"}
            </span>
            <span className="mt-1 text-xs text-muted-foreground">
              PDF, DOCX, or Image — up to 50 MB
            </span>
          </label>

          {errorMsg && (
            <div className="rounded-md border border-destructive/40 bg-destructive/10 p-3 text-sm text-destructive">
              {errorMsg}
            </div>
          )}
        </CardContent>
      </Card>

      {result && result.success && (
        <Card>
          <CardHeader className="flex-row flex-wrap items-start justify-between gap-2">
            <div>
              <CardTitle className="font-serif text-base">
                Forensic Assessment: {result.document_info?.filename || result.filename || fileName}
              </CardTitle>
              {result.summary && (
                <p className="mt-1 text-sm text-muted-foreground">{result.summary}</p>
              )}
            </div>
            {reportUrl && (
              <Button variant="outline" size="sm" onClick={() => window.open(reportUrl, "_blank")}>
                <Download className="size-4" /> Download Report (.md)
              </Button>
            )}
          </CardHeader>
          <CardContent className="space-y-6">
            {/* 1. Overall Analysis Status */}
            <div className="grid gap-3 sm:grid-cols-3">
              <div className="rounded-md border border-border p-3">
                <p className="text-xs text-muted-foreground">Verification Status</p>
                <p className="mt-1 text-sm font-semibold">
                  {result.verification_status || "Completed"}
                </p>
              </div>
              <div className="rounded-md border border-border p-3">
                <p className="text-xs text-muted-foreground">Anomaly Indicator</p>
                <p className={`mt-1 text-lg font-bold ${riskColor(result.overall_risk_level)}`}>
                  {result.overall_risk_level}
                </p>
              </div>
              <div className="rounded-md border border-border p-3">
                <p className="text-xs text-muted-foreground">Evidence Calibration</p>
                <p className="mt-1 text-sm font-semibold">{result.confidence}</p>
              </div>
            </div>

            {/* 2. Cryptographic Signature Verification (PDF) */}
            {result.signature_verification && (
              <div className="rounded-md border border-border bg-muted/20 p-4 space-y-2">
                <h3 className="font-serif text-sm font-semibold">Digital Signature Inspection</h3>
                <p className="text-xs text-muted-foreground">
                  {result.signature_verification.summary}
                </p>
                {result.signature_verification.signatures.map((sig, idx) => (
                  <div
                    key={idx}
                    className="rounded border border-border bg-background p-3 text-xs space-y-1"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="font-semibold">Field: {sig.field_name}</span>
                      <Badge
                        variant={sig.covers_full_document ? "secondary" : "outline"}
                        className="text-[10px]"
                      >
                        {sig.covers_full_document ? "Full ByteRange" : "Partial / Unsigned"}
                      </Badge>
                    </div>
                    {sig.signer_name && (
                      <p>
                        Signer: <strong>{sig.signer_name}</strong>
                      </p>
                    )}
                    {sig.coverage_note && (
                      <p className="text-muted-foreground">Coverage: {sig.coverage_note}</p>
                    )}
                    {sig.certificate_status && (
                      <p className="text-muted-foreground">Certificate: {sig.certificate_status}</p>
                    )}
                    {sig.certificates?.map((c, ci) => (
                      <div
                        key={ci}
                        className="mt-1 rounded bg-muted/40 p-2 font-mono text-[11px] space-y-0.5"
                      >
                        <p>Subject: {c.subject}</p>
                        <p>Issuer: {c.issuer}</p>
                        <p>
                          Valid: {c.valid_from.slice(0, 10)} → {c.valid_until.slice(0, 10)}{" "}
                          {c.expired_now ? "(EXPIRED)" : ""}
                        </p>
                      </div>
                    ))}
                  </div>
                ))}
              </div>
            )}

            {/* 3. Document Information */}
            {result.document_info && (
              <div className="rounded-md border border-border bg-muted/20 p-4 space-y-2">
                <h3 className="font-serif text-sm font-semibold">Document Information</h3>
                <div className="grid gap-2 text-xs sm:grid-cols-2 lg:grid-cols-4">
                  <div>
                    <span className="text-muted-foreground">Filename: </span>
                    <span className="font-medium break-all">{result.document_info.filename}</span>
                  </div>
                  <div>
                    <span className="text-muted-foreground">Format: </span>
                    <span className="font-medium">{result.document_info.file_type}</span>
                  </div>
                  <div>
                    <span className="text-muted-foreground">Size: </span>
                    <span className="font-medium">
                      {formatBytes(result.document_info.file_size)}
                    </span>
                  </div>
                  <div>
                    <span className="text-muted-foreground">SHA-256: </span>
                    <span className="font-mono break-all">{result.document_info.sha256}</span>
                  </div>
                </div>
                {result.document_info.metadata &&
                  Object.keys(result.document_info.metadata).length > 0 && (
                    <details className="pt-2">
                      <summary className="cursor-pointer text-xs font-medium text-primary">
                        View extracted metadata ({Object.keys(result.document_info.metadata).length}{" "}
                        fields)
                      </summary>
                      <div className="mt-2 grid gap-1.5 text-xs sm:grid-cols-2">
                        {Object.entries(result.document_info.metadata).map(([k, v]) => (
                          <div key={k} className="truncate">
                            <span className="text-muted-foreground">{k}: </span>
                            <span className="font-mono">{String(v)}</span>
                          </div>
                        ))}
                      </div>
                    </details>
                  )}
              </div>
            )}

            {/* 4. ELA Visual Forensics Heatmap */}
            {elaUrl && (
              <details className="rounded-md border border-border p-3">
                <summary className="cursor-pointer text-sm font-semibold">
                  Error Level Analysis (ELA) Residual Heatmap (Indicative Visual Aid)
                </summary>
                <div className="mt-3 space-y-2">
                  <p className="text-xs text-muted-foreground">
                    Highlights JPEG compression error-level residuals. Bright spots around crisp
                    text or stamps are normal; sharp isolated rectangular patches can merit closer
                    inspection.
                  </p>
                  <img
                    src={elaUrl}
                    alt="ELA Heatmap"
                    className="mx-auto max-h-80 rounded border border-border object-contain"
                  />
                </div>
              </details>
            )}

            {/* 5. Individual Verification Checks */}
            {result.checks && result.checks.length > 0 && (
              <div>
                <h3 className="font-serif text-sm font-semibold mb-2">Verification Checks</h3>
                <div className="space-y-2">
                  {result.checks.map((chk, idx) => (
                    <div
                      key={idx}
                      className="flex items-start gap-2.5 rounded-md border border-border p-3"
                    >
                      {checkIcon(chk.status)}
                      <div className="min-w-0 flex-1 space-y-0.5">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <span className="text-sm font-medium">{chk.name}</span>
                          <Badge
                            variant={chk.status === "warning" ? "destructive" : "secondary"}
                            className="text-[11px]"
                          >
                            {chk.result}
                          </Badge>
                        </div>
                        {chk.inspected && (
                          <p className="text-[11px] text-muted-foreground">
                            <strong>Inspected:</strong> {chk.inspected}
                          </p>
                        )}
                        <p className="text-xs text-muted-foreground">{chk.explanation}</p>
                        {chk.evidence && (
                          <p className="font-mono text-[11px] text-foreground/75">{chk.evidence}</p>
                        )}
                        {chk.limitation && (
                          <p className="text-[11px] italic text-muted-foreground">
                            Limitation: {chk.limitation}
                          </p>
                        )}
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {/* 6. Filterable Findings */}
            <div>
              <div className="flex flex-wrap items-center justify-between gap-2 mb-2">
                <h3 className="font-serif text-sm font-semibold">
                  Findings ({filteredFindings.length})
                </h3>
                {result.findings && result.findings.length > 0 && (
                  <div className="flex gap-1 text-xs">
                    {(["all", "high", "medium", "low"] as const).map((lvl) => (
                      <button
                        key={lvl}
                        type="button"
                        onClick={() => setSeverityFilter(lvl)}
                        className={`rounded px-2 py-0.5 capitalize border ${
                          severityFilter === lvl
                            ? "border-primary bg-primary text-primary-foreground"
                            : "border-border text-muted-foreground"
                        }`}
                      >
                        {lvl}
                      </button>
                    ))}
                  </div>
                )}
              </div>
              {filteredFindings.length > 0 ? (
                <div className="space-y-2">
                  {filteredFindings.map((finding, i) => (
                    <div
                      key={i}
                      className="flex items-start gap-2 rounded-md border border-border p-3"
                    >
                      {severityIcon(finding.severity)}
                      <div className="min-w-0 space-y-1">
                        <p className="text-sm font-medium">
                          {finding.description}
                          <Badge variant="outline" className="ml-2 text-[10px]">
                            {finding.category}
                          </Badge>
                          <Badge variant="secondary" className="ml-1 text-[10px]">
                            {finding.severity}
                          </Badge>
                          {finding.page && (
                            <Badge variant="outline" className="ml-1 text-[10px]">
                              Page {finding.page}
                            </Badge>
                          )}
                        </p>
                        <p className="text-xs text-muted-foreground">{finding.details}</p>
                        {finding.possible_explanation && (
                          <p className="text-xs text-foreground/80">
                            <strong>Possible explanation:</strong> {finding.possible_explanation}
                          </p>
                        )}
                        {finding.recommendation && (
                          <p className="text-xs text-primary">{finding.recommendation}</p>
                        )}
                      </div>
                    </div>
                  ))}
                </div>
              ) : (
                <p className="rounded-md border border-border bg-muted/20 p-3 text-xs text-muted-foreground">
                  No metadata, structural, or consistency anomalies match this filter.
                </p>
              )}
            </div>

            {/* 7. Recommendations & Limitations */}
            {result.recommendations && result.recommendations.length > 0 && (
              <div>
                <h3 className="font-serif text-sm font-semibold mb-2">
                  Recommended Verification Steps
                </h3>
                <ul className="list-disc space-y-1 pl-4 text-sm text-muted-foreground">
                  {result.recommendations.map((rec, i) => (
                    <li key={i}>{rec}</li>
                  ))}
                </ul>
              </div>
            )}

            <div className="rounded-md border border-yellow-200 bg-yellow-50 dark:border-yellow-900 dark:bg-yellow-950/30 p-3 text-xs text-yellow-800 dark:text-yellow-200 space-y-1">
              <p className="font-semibold">⚠️ Limitations &amp; Forensic Caveat</p>
              <p>{result.disclaimer}</p>
              {result.limitations && result.limitations.length > 0 && (
                <ul className="list-disc pl-4 pt-1 space-y-0.5">
                  {result.limitations.map((lim, i) => (
                    <li key={i}>{lim}</li>
                  ))}
                </ul>
              )}
            </div>

            <FollowupPanel
              module="authenticity"
              title="Ask About Authenticity & Forensic Findings"
              contextData={result as unknown as Record<string, unknown>}
              suggestions={[
                "Explain finding #1",
                "Explain the verification status",
                "What did digital signature inspection find?",
              ]}
            />
          </CardContent>
        </Card>
      )}
    </div>
  );
}

/* ── Tab 6: Compare ──────────────────────────────────────────────── */

function CompareTab() {
  const sessionId = useSessionId();
  const { language } = useLanguage();
  const [processing, setProcessing] = useState(false);
  const [file1, setFile1] = useState<File | null>(null);
  const [file2, setFile2] = useState<File | null>(null);
  const [result, setResult] = useState<CompareResult | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [changeFilter, setChangeFilter] = useState<"all" | "high" | "moved" | "added" | "removed">(
    "all",
  );

  const handleCompare = useCallback(async () => {
    if (!file1 || !file2 || !sessionId) return;
    setProcessing(true);
    setResult(null);
    setErrorMsg(null);
    try {
      const [uploaded1, uploaded2] = await Promise.all([
        uploadFile(file1, sessionId),
        uploadFile(file2, sessionId),
      ]);
      const response = await fetch(`${BACKEND_URL}/api/document-intelligence/compare`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          sessionId,
          documentId1: uploaded1.id,
          documentId2: uploaded2.id,
          language,
        }),
      });
      const data = await response.json().catch(() => ({ error: "Comparison failed" }));
      if (!response.ok || !data.success) {
        throw new Error(data.error || "Comparison failed");
      }
      setResult(data as CompareResult);
      toast.success("Comparison complete!");
    } catch (error) {
      const msg = error instanceof Error ? error.message : "Comparison failed.";
      setErrorMsg(msg);
      toast.error(msg);
    } finally {
      setProcessing(false);
    }
  }, [file1, file2, sessionId, language]);

  const changeColor = (type: string) => {
    if (type === "added")
      return "border-green-200 bg-green-50 dark:border-green-900 dark:bg-green-950/30";
    if (type === "removed")
      return "border-red-200 bg-red-50 dark:border-red-900 dark:bg-red-950/30";
    if (type === "moved")
      return "border-blue-200 bg-blue-50 dark:border-blue-900 dark:bg-blue-950/30";
    return "border-yellow-200 bg-yellow-50 dark:border-yellow-900 dark:bg-yellow-950/30";
  };

  const reportUrl = backendFileUrl(result?.report_download_url);
  const preview1Url = backendFileUrl(result?.doc1_preview_url);
  const preview2Url = backendFileUrl(result?.doc2_preview_url);
  const visualDiffUrl = backendFileUrl(result?.visual_diff_url);

  const filteredChanges = (result?.changes ?? []).filter((ch) => {
    if (changeFilter === "all") return true;
    if (changeFilter === "high") return ch.significance === "high";
    return ch.type === changeFilter;
  });

  return (
    <div className="space-y-6">
      <Card>
        <CardHeader>
          <CardTitle className="font-serif text-base flex items-center gap-2">
            <ArrowLeftRight className="size-5 text-primary" /> Intelligent Document Comparison
          </CardTitle>
        </CardHeader>
        <CardContent className="space-y-4">
          <p className="text-sm text-muted-foreground">
            Upload two PDFs, two DOCX files, two Images, or text documents for word-level,
            moved-clause, table-cell, aligned visual diff, and semantic legal change comparison.
          </p>
          <div className="grid gap-4 sm:grid-cols-2">
            <label className="flex cursor-pointer flex-col items-center justify-center rounded-lg border border-dashed border-border bg-muted/30 p-6 text-center transition-colors hover:bg-muted/60">
              <input
                type="file"
                accept="image/*,application/pdf,.docx,.txt"
                className="hidden"
                onChange={(e) => {
                  setFile1(e.target.files?.[0] ?? null);
                  setResult(null);
                  setErrorMsg(null);
                }}
              />
              <FileText className="size-6 text-primary" />
              <span className="mt-2 text-sm font-medium">
                {file1 ? file1.name : "Document A (Original)"}
              </span>
              <span className="text-xs text-muted-foreground">
                {file1 ? formatBytes(file1.size) : "Click to upload"}
              </span>
            </label>
            <label className="flex cursor-pointer flex-col items-center justify-center rounded-lg border border-dashed border-border bg-muted/30 p-6 text-center transition-colors hover:bg-muted/60">
              <input
                type="file"
                accept="image/*,application/pdf,.docx,.txt"
                className="hidden"
                onChange={(e) => {
                  setFile2(e.target.files?.[0] ?? null);
                  setResult(null);
                  setErrorMsg(null);
                }}
              />
              <FileText className="size-6 text-primary" />
              <span className="mt-2 text-sm font-medium">
                {file2 ? file2.name : "Document B (Revised)"}
              </span>
              <span className="text-xs text-muted-foreground">
                {file2 ? formatBytes(file2.size) : "Click to upload"}
              </span>
            </label>
          </div>
          <Button
            className="w-full"
            disabled={processing || !file1 || !file2 || !sessionId}
            onClick={handleCompare}
          >
            {processing ? (
              <>
                <Loader2 className="size-4 animate-spin" /> Analyzing &amp; comparing documents…
              </>
            ) : (
              <>
                <ArrowLeftRight className="size-4" /> Compare Documents
              </>
            )}
          </Button>

          {errorMsg && (
            <div className="rounded-md border border-destructive/40 bg-destructive/10 p-3 text-sm text-destructive">
              {errorMsg}
            </div>
          )}
        </CardContent>
      </Card>

      {result && result.success && (
        <Card>
          <CardHeader className="flex-row flex-wrap items-center justify-between gap-2">
            <div>
              <CardTitle className="font-serif text-base">
                Comparison: {result.document1?.filename} vs {result.document2?.filename}
              </CardTitle>
              {result.comparison_type && (
                <p className="mt-1 text-xs text-muted-foreground">
                  Mode: {result.comparison_type.replace(/_/g, " ")}
                </p>
              )}
            </div>
            {reportUrl && (
              <Button variant="outline" size="sm" onClick={() => window.open(reportUrl, "_blank")}>
                <Download className="size-4" /> Download Report (.md)
              </Button>
            )}
          </CardHeader>
          <CardContent className="space-y-5">
            {/* 1. Difference Statistics */}
            <div className="grid gap-3 grid-cols-2 sm:grid-cols-6">
              <div className="rounded-md border border-border p-3 text-center">
                <p className="text-xs text-muted-foreground">Similarity</p>
                <p className="text-2xl font-bold text-primary">
                  {result.similarity_percentage ?? Math.round((result.similarity_score ?? 0) * 100)}
                  %
                </p>
              </div>
              <div className="rounded-md border border-border p-3 text-center">
                <p className="text-xs text-muted-foreground">Added</p>
                <p className="text-2xl font-bold text-green-600">
                  {String(result.statistics?.["lines_added"] ?? 0)}
                </p>
              </div>
              <div className="rounded-md border border-border p-3 text-center">
                <p className="text-xs text-muted-foreground">Removed</p>
                <p className="text-2xl font-bold text-red-600">
                  {String(result.statistics?.["lines_removed"] ?? 0)}
                </p>
              </div>
              <div className="rounded-md border border-border p-3 text-center">
                <p className="text-xs text-muted-foreground">Modified</p>
                <p className="text-2xl font-bold text-yellow-600">
                  {String(result.statistics?.["lines_modified"] ?? 0)}
                </p>
              </div>
              <div className="rounded-md border border-border p-3 text-center">
                <p className="text-xs text-muted-foreground">Moved</p>
                <p className="text-2xl font-bold text-blue-600">
                  {String(result.statistics?.["lines_moved"] ?? 0)}
                </p>
              </div>
              <div className="rounded-md border border-border p-3 text-center">
                <p className="text-xs text-muted-foreground">Table Diffs</p>
                <p className="text-2xl font-bold">{result.table_changes?.length ?? 0}</p>
              </div>
            </div>

            {/* 2. Summary / Identical state */}
            <div className="rounded-md border border-border bg-muted/20 p-4">
              <h3 className="font-serif text-sm font-semibold mb-1">Summary</h3>
              <p className="text-sm">
                {result.identical ? "No meaningful differences detected." : result.summary}
              </p>
            </div>

            {/* 3. Side-by-Side Image / PDF Previews + Visual Diff */}
            {(preview1Url || preview2Url || visualDiffUrl) && (
              <div className="space-y-2">
                <h3 className="font-serif text-sm font-semibold">Visual Side-by-Side Comparison</h3>
                <div
                  className={`grid gap-4 ${visualDiffUrl ? "md:grid-cols-3" : "md:grid-cols-2"}`}
                >
                  {preview1Url && (
                    <div className="rounded-md border border-border p-2">
                      <p className="mb-1 text-xs font-medium text-muted-foreground truncate">
                        {result.document1?.filename}
                      </p>
                      <img
                        src={preview1Url}
                        alt="Document 1"
                        className="max-h-72 mx-auto rounded object-contain"
                      />
                    </div>
                  )}
                  {preview2Url && (
                    <div className="rounded-md border border-border p-2">
                      <p className="mb-1 text-xs font-medium text-muted-foreground truncate">
                        {result.document2?.filename}
                      </p>
                      <img
                        src={preview2Url}
                        alt="Document 2"
                        className="max-h-72 mx-auto rounded object-contain"
                      />
                    </div>
                  )}
                  {visualDiffUrl && (
                    <div className="rounded-md border border-primary/40 bg-primary/5 p-2">
                      <p className="mb-1 text-xs font-medium text-primary">
                        Aligned Visual Difference Overlay
                      </p>
                      <img
                        src={visualDiffUrl}
                        alt="Visual Diff"
                        className="max-h-72 mx-auto rounded object-contain"
                      />
                    </div>
                  )}
                </div>
              </div>
            )}

            {/* Side-by-side text previews */}
            {(result.doc1_preview || result.doc2_preview) && (
              <div className="grid gap-4 md:grid-cols-2">
                <div className="rounded-md border border-border p-3">
                  <p className="mb-2 text-xs font-semibold text-muted-foreground truncate">
                    {result.document1?.filename} (Preview)
                  </p>
                  <pre className="max-h-56 overflow-y-auto whitespace-pre-wrap text-xs text-foreground/80">
                    {result.doc1_preview}
                  </pre>
                </div>
                <div className="rounded-md border border-border p-3">
                  <p className="mb-2 text-xs font-semibold text-muted-foreground truncate">
                    {result.document2?.filename} (Preview)
                  </p>
                  <pre className="max-h-56 overflow-y-auto whitespace-pre-wrap text-xs text-foreground/80">
                    {result.doc2_preview}
                  </pre>
                </div>
              </div>
            )}

            {/* Page-by-page status for PDFs */}
            {result.page_differences && result.page_differences.length > 0 && (
              <div>
                <h3 className="font-serif text-sm font-semibold mb-2">Page-by-Page Status</h3>
                <div className="flex flex-wrap gap-2">
                  {result.page_differences.map((pg) => (
                    <Badge
                      key={pg.page_number}
                      variant={pg.status === "unchanged" ? "secondary" : "outline"}
                      className="text-xs"
                    >
                      Page {pg.page_number}: {pg.status} ({Math.round(pg.similarity_score * 100)}%)
                    </Badge>
                  ))}
                </div>
              </div>
            )}

            {/* 4. Filterable Word-Highlighted Detailed Changes */}
            {result.changes && result.changes.length > 0 && (
              <div>
                <div className="flex flex-wrap items-center justify-between gap-2 mb-2">
                  <h3 className="font-serif text-sm font-semibold">
                    Detailed Changes ({filteredChanges.length})
                  </h3>
                  <div className="flex flex-wrap gap-1 text-xs">
                    {(["all", "high", "moved", "added", "removed"] as const).map((f) => (
                      <button
                        key={f}
                        type="button"
                        onClick={() => setChangeFilter(f)}
                        className={`rounded px-2 py-0.5 capitalize border ${
                          changeFilter === f
                            ? "border-primary bg-primary text-primary-foreground"
                            : "border-border text-muted-foreground"
                        }`}
                      >
                        {f === "high" ? "High Significance" : f}
                      </button>
                    ))}
                  </div>
                </div>
                <div className="space-y-2 max-h-[30rem] overflow-y-auto">
                  {filteredChanges.map((change, i) => (
                    <div key={i} className={`rounded-md border p-3 ${changeColor(change.type)}`}>
                      <div className="flex flex-wrap items-center gap-2 mb-1">
                        <Badge variant="outline" className="text-[10px]">
                          {change.type}
                        </Badge>
                        <Badge variant="secondary" className="text-[10px]">
                          {change.category.replace(/_/g, " ")}
                        </Badge>
                        {change.significance && (
                          <Badge
                            variant={change.significance === "high" ? "destructive" : "outline"}
                            className="text-[10px]"
                          >
                            {change.significance}
                          </Badge>
                        )}
                        {change.location && (
                          <span className="text-[11px] text-muted-foreground">
                            {change.location}
                          </span>
                        )}
                      </div>
                      <p className="text-sm">{change.description}</p>

                      {/* Word-level inline highlighting */}
                      {change.inline_diff && change.inline_diff.length > 0 ? (
                        <div className="mt-2 rounded bg-background/80 p-2.5 text-xs leading-relaxed">
                          {change.inline_diff.map((tok, ti) =>
                            tok.op === "delete" ? (
                              <del
                                key={ti}
                                className="bg-red-200/80 dark:bg-red-900/60 px-0.5 text-red-900 dark:text-red-100"
                              >
                                {tok.text}
                              </del>
                            ) : tok.op === "insert" ? (
                              <ins
                                key={ti}
                                className="bg-green-200/80 dark:bg-green-900/60 px-0.5 text-green-900 dark:text-green-100 no-underline"
                              >
                                {tok.text}
                              </ins>
                            ) : (
                              <span key={ti}>{tok.text}</span>
                            ),
                          )}
                        </div>
                      ) : (
                        (change.original || change.modified) && (
                          <div className="mt-2 grid gap-2 text-xs sm:grid-cols-2">
                            {change.original && (
                              <div className="rounded bg-background/70 p-2">
                                <span className="font-semibold text-red-600">Original: </span>
                                <span className="whitespace-pre-wrap">{change.original}</span>
                              </div>
                            )}
                            {change.modified && (
                              <div className="rounded bg-background/70 p-2">
                                <span className="font-semibold text-green-600">Modified: </span>
                                <span className="whitespace-pre-wrap">{change.modified}</span>
                              </div>
                            )}
                          </div>
                        )
                      )}
                    </div>
                  ))}
                </div>
              </div>
            )}

            {/* Table Cell-by-Cell Changes */}
            {result.table_changes && result.table_changes.length > 0 && (
              <div>
                <h3 className="font-serif text-sm font-semibold mb-2">
                  Table Cell Differences ({result.table_changes.length})
                </h3>
                <div className="overflow-x-auto rounded-md border border-border">
                  <table className="w-full text-xs">
                    <thead className="bg-muted/50">
                      <tr>
                        <th className="p-2 text-left">Table / Cell</th>
                        <th className="p-2 text-left">Document A</th>
                        <th className="p-2 text-left">Document B</th>
                      </tr>
                    </thead>
                    <tbody>
                      {result.table_changes.map((tc, i) => (
                        <tr key={i} className="border-t border-border">
                          <td className="p-2 font-mono">
                            T{tc.table_index} R{tc.row}C{tc.col}
                          </td>
                          <td className="p-2 text-red-700 dark:text-red-300">
                            {tc.original || "—"}
                          </td>
                          <td className="p-2 text-green-700 dark:text-green-300">
                            {tc.modified || "—"}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            )}

            {/* 5. Semantic Analysis */}
            {result.semantic_analysis && (
              <div>
                <h3 className="font-serif text-sm font-semibold mb-2">
                  Legal Semantic Interpretation
                </h3>
                <div className="rounded-md border border-border p-4">
                  <MarkdownText content={result.semantic_analysis} />
                </div>
              </div>
            )}

            <FollowupPanel
              module="compare"
              title="Ask About Document Differences"
              contextData={result as unknown as Record<string, unknown>}
              suggestions={[
                "What changed between the documents?",
                "Explain high-significance changes",
                "Summarize table or amount changes",
              ]}
            />
          </CardContent>
        </Card>
      )}
    </div>
  );
}

/* ── Main Page ───────────────────────────────────────────────────── */

function DocumentsPage() {
  return (
    <AppShell>
      <div className="paper min-h-full">
        <div className="mx-auto w-full max-w-7xl px-4 py-8 sm:px-6">
          <div className="flex flex-wrap items-end justify-between gap-4 rounded-2xl border border-border bg-card/95 p-6 shadow-xs">
            <div>
              <p className="font-mono text-[11px] uppercase tracking-[0.2em] text-brass-foreground dark:text-brass">
                Document Intelligence Studio
              </p>
              <h1 className="mt-1 text-3xl font-semibold text-foreground">Document Intelligence</h1>
              <p className="mt-1.5 max-w-2xl text-sm text-muted-foreground">
                Generate legal drafts, restore and enhance scanned papers, extract deep clause and
                entity reports, check forensic authenticity cues, and compare document revisions.
              </p>
            </div>
            <LanguagePicker />
          </div>

          <Tabs defaultValue="generate" className="mt-8">
            <TabsList className="h-auto w-full flex-wrap justify-start gap-1.5 rounded-xl border border-border bg-card/90 p-1.5 shadow-2xs sm:w-auto">
              <TabsTrigger
                value="generate"
                className="gap-1.5 rounded-lg px-3.5 py-2 text-xs font-medium data-[state=active]:bg-primary data-[state=active]:text-primary-foreground"
              >
                <Sparkles className="size-3.5" /> Generate
              </TabsTrigger>
              <TabsTrigger
                value="restore-enhance"
                className="gap-1.5 rounded-lg px-3.5 py-2 text-xs font-medium data-[state=active]:bg-primary data-[state=active]:text-primary-foreground"
              >
                <Wand2 className="size-3.5" /> Restore &amp; Enhance
              </TabsTrigger>
              <TabsTrigger
                value="analyze"
                className="gap-1.5 rounded-lg px-3.5 py-2 text-xs font-medium data-[state=active]:bg-primary data-[state=active]:text-primary-foreground"
              >
                <FileSearch className="size-3.5" /> Analyze
              </TabsTrigger>
              <TabsTrigger
                value="authenticity"
                className="gap-1.5 rounded-lg px-3.5 py-2 text-xs font-medium data-[state=active]:bg-primary data-[state=active]:text-primary-foreground"
              >
                <Shield className="size-3.5" /> Authenticity
              </TabsTrigger>
              <TabsTrigger
                value="compare"
                className="gap-1.5 rounded-lg px-3.5 py-2 text-xs font-medium data-[state=active]:bg-primary data-[state=active]:text-primary-foreground"
              >
                <ArrowLeftRight className="size-3.5" /> Compare
              </TabsTrigger>
            </TabsList>
            <TabsContent value="generate" className="mt-6">
              <GenerateTab />
            </TabsContent>
            <TabsContent value="restore-enhance" className="mt-6">
              <RestoreEnhanceTab />
            </TabsContent>
            <TabsContent value="analyze" className="mt-6">
              <AnalyzeTab />
            </TabsContent>
            <TabsContent value="authenticity" className="mt-6">
              <AuthenticityTab />
            </TabsContent>
            <TabsContent value="compare" className="mt-6">
              <CompareTab />
            </TabsContent>
          </Tabs>
        </div>
      </div>
    </AppShell>
  );
}
