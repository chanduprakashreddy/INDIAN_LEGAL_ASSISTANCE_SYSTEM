import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { createFileRoute, useNavigate } from "@tanstack/react-router";
import {
  BookMarked,
  BookOpen,
  Briefcase,
  Check,
  ClipboardList,
  Copy,
  Download,
  ExternalLink,
  FileDown,
  FileSignature,
  FileText,
  GitCompare,
  History,
  Loader2,
  MoreVertical,
  Paperclip,
  Plus,
  RefreshCw,
  Scale,
  Search,
  SendHorizontal,
  ShieldCheck,
  Sparkles,
  Trash2,
  X,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { toast } from "sonner";
import { z } from "zod";

import { AppShell, LanguagePicker } from "@/components/app-shell";
import { useAuth } from "@/components/auth-provider";
import { useLanguage } from "@/components/language-provider";
import { LexAiCrest } from "@/components/lexai-brand";
import { MarkdownText } from "@/components/markdown-text";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Sheet, SheetContent, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { Textarea } from "@/components/ui/textarea";
import { useSessionId } from "@/hooks/use-session";
import { deleteThread, getThread, listThreads } from "@/lib/chat.functions";
import type { Citation, Grounding } from "@/lib/legal";
import { listMatters } from "@/lib/matters.functions";
import { cn } from "@/lib/utils";

const BACKEND_URL =
  (import.meta.env["VITE_BACKEND_URL"] as string | undefined) || "http://localhost:8000";

const searchSchema = z.object({
  thread: z.string().uuid().optional(),
  matter: z.string().uuid().optional(),
});

export const Route = createFileRoute("/chat")({
  validateSearch: (search) => searchSchema.parse(search),
  head: () => ({
    meta: [
      { title: "Consult — LexAI" },
      {
        name: "description",
        content:
          "Ask questions about Indian law and your own case, upload documents for analysis, and get answers cited to the exact Act and section.",
      },
      { property: "og:title", content: "Consult — LexAI" },
      {
        property: "og:description",
        content: "A continuous legal consultation grounded in Indian statutes, in your language.",
      },
    ],
  }),
  component: ChatPage,
});

type LiveTurn = {
  role: "user" | "assistant";
  content: string;
  citations: Citation[];
  grounding: Grounding;
  queryType?: string | undefined;
  attachments?: { id: string; filename: string; mimeType: string }[] | undefined;
};

const GROUNDING_LABEL: Record<Grounding, string> = {
  corpus: "Verified from Indian Statutes",
  indiacode: "India Code Register",
  webscrape: "Legal Web Sources",
  none: "General Guidance",
};

const QUERY_TYPE_META: Record<string, { label: string; icon: typeof Scale }> = {
  personal_case: { label: "Personal Case Guidance", icon: Scale },
  general_legal: { label: "Statutory Research", icon: BookOpen },
  document_generate: { label: "Legal Draft", icon: FileSignature },
  document_enhance: { label: "Document Enhancement", icon: Sparkles },
  document_restore: { label: "Document Restoration", icon: RefreshCw },
  document_authenticity: { label: "Authenticity Assessment", icon: ShieldCheck },
  document_compare: { label: "Document Comparison", icon: GitCompare },
  document_summarize: { label: "Document Summary", icon: ClipboardList },
};

const STARTER_PROMPTS = [
  {
    tag: "Constitutional Law",
    title: "Right to Life & Personal Liberty",
    prompt:
      "What does Article 21 of the Constitution of India guarantee regarding life and personal liberty?",
  },
  {
    tag: "BNS, 2023",
    title: "Arrest Without Warrant Rules",
    prompt: "When can a police officer arrest a person without a warrant under Section 35 of BNSS?",
  },
  {
    tag: "Contract & Civil",
    title: "Valid Contract Essentials",
    prompt:
      "What makes an agreement a valid enforceable contract under Section 10 of the Indian Contract Act, 1872?",
  },
  {
    tag: "Drafting",
    title: "Draft Security Deposit Notice",
    prompt:
      "Draft a formal legal notice to a landlord for non-return of my residential security deposit.",
  },
];

type PendingFile = {
  file: File;
  preview?: string | undefined;
};

function isDocumentDraft(content: string, queryType?: string): boolean {
  if (queryType === "document_generate") return true;
  const patterns = [
    /\b(LEGAL NOTICE|AFFIDAVIT|BEFORE THE HON'BLE|RENT AGREEMENT|SALE DEED|POWER OF ATTORNEY|BAIL APPLICATION|WRIT PETITION|CONSUMER COMPLAINT|RTI APPLICATION)\b/i,
    /#\s*(LEGAL NOTICE|AFFIDAVIT|AGREEMENT|APPLICATION|PETITION|NOTICE|COMPLAINT)/i,
  ];
  return patterns.some((p) => p.test(content));
}

function extractDocumentTitle(content: string): string {
  const lines = content.split("\n").slice(0, 8);
  for (const line of lines) {
    const clean = line.replace(/^[#*\s\-_:]+|[#*\s\-_:]+$/g, "").trim();
    if (clean.length > 3 && clean.length < 80) {
      if (
        /(notice|affidavit|agreement|application|petition|complaint|deed|letter|memorandum)/i.test(
          clean,
        )
      ) {
        return clean;
      }
    }
  }
  return "Legal Document";
}

function ChatPage() {
  const { thread: threadParam, matter: matterParam } = Route.useSearch();
  const navigate = useNavigate({ from: Route.fullPath });
  const sessionId = useSessionId();
  const { user, accessToken, setAuthModalOpen } = useAuth();
  const { language, t } = useLanguage();
  const queryClient = useQueryClient();

  const [draft, setDraft] = useState("");
  const [live, setLive] = useState<LiveTurn[]>([]);
  const [streaming, setStreaming] = useState(false);
  const [historyFilter, setHistoryFilter] = useState("");
  const [sourcePanel, setSourcePanel] = useState<{ citations: Citation[]; focus?: number } | null>(
    null,
  );
  const [pendingFiles, setPendingFiles] = useState<PendingFile[]>([]);
  const [uploading, setUploading] = useState(false);
  const [downloadingState, setDownloadingState] = useState<{
    index: number;
    type: "pdf" | "docx";
  } | null>(null);
  const [copiedIndex, setCopiedIndex] = useState<number | null>(null);
  const [mobileHistoryOpen, setMobileHistoryOpen] = useState(false);
  const [deleteConfirm, setDeleteConfirm] = useState<{ id: string; title: string } | null>(null);
  const [deleteAllConfirm, setDeleteAllConfirm] = useState(false);
  const bottomRef = useRef<HTMLDivElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const composerRef = useRef<HTMLTextAreaElement>(null);
  const scrollAreaRef = useRef<HTMLDivElement>(null);
  const userScrolledUp = useRef(false);

  const threadsQuery = useQuery({
    queryKey: ["threads", sessionId, Boolean(accessToken)],
    queryFn: () => listThreads({ data: { sessionId, accessToken } }),
    enabled: Boolean(sessionId),
  });

  const localChatsQuery = useQuery({
    queryKey: ["local-chats-count", user?.id],
    queryFn: async () => {
      const r = await fetch(`${BACKEND_URL}/api/auth/local-chats-count`);
      if (!r.ok) return { localThreads: 0 };
      return (await r.json()) as { localThreads: number };
    },
    enabled: Boolean(user && accessToken),
  });

  const restoreLocalChats = useMutation({
    mutationFn: async () => {
      const r = await fetch(`${BACKEND_URL}/api/auth/migrate-local-chats`, {
        method: "POST",
        headers: accessToken ? { Authorization: `Bearer ${accessToken}` } : {},
      });
      if (!r.ok) throw new Error("Could not restore local chats.");
      return (await r.json()) as { migratedThreads: number; migratedMessages: number };
    },
    onSuccess: (res) => {
      void queryClient.invalidateQueries({ queryKey: ["threads"] });
      void queryClient.invalidateQueries({ queryKey: ["local-chats-count"] });
      if (res.migratedThreads > 0) {
        toast.success(`Restored ${res.migratedThreads} previous consultation(s) to your account.`);
      } else {
        toast.info("All previous consultations are already synced to your account.");
      }
    },
    onError: (err) => toast.error(err instanceof Error ? err.message : "Could not restore chats."),
  });

  const mattersQuery = useQuery({
    queryKey: ["matters", sessionId],
    queryFn: () => listMatters({ data: { sessionId } }),
    enabled: Boolean(sessionId),
  });

  const threadQuery = useQuery({
    queryKey: ["thread", sessionId, threadParam, Boolean(accessToken)],
    queryFn: () => getThread({ data: { sessionId, threadId: threadParam!, accessToken } }),
    enabled: Boolean(sessionId && threadParam),
  });

  const filteredThreads = useMemo(() => {
    const rows = threadsQuery.data ?? [];
    const q = historyFilter.trim().toLowerCase();
    if (!q) return rows;
    return rows.filter((entry) => entry.title.toLowerCase().includes(q));
  }, [historyFilter, threadsQuery.data]);

  const removeThread = useMutation({
    mutationFn: (threadId: string) => deleteThread({ data: { sessionId, threadId, accessToken } }),
    onSuccess: (_result, threadId) => {
      void queryClient.invalidateQueries({ queryKey: ["threads", sessionId] });
      if (threadId === threadParam) {
        setLive([]);
        void navigate({ search: {} });
      }
      toast.success("Consultation deleted.");
    },
    onError: () => toast.error("That consultation could not be deleted."),
  });

  const removeAllThreads = useMutation({
    mutationFn: async () => {
      const threads = threadsQuery.data ?? [];
      for (const thread of threads) {
        await deleteThread({ data: { sessionId, threadId: thread.id, accessToken } });
      }
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["threads", sessionId] });
      setLive([]);
      void navigate({ search: {} });
      toast.success("All consultations deleted.");
    },
    onError: () => toast.error("Could not delete all consultations."),
  });

  useEffect(() => {
    setLive([]);
    userScrolledUp.current = false;
  }, [threadParam]);

  const turns: LiveTurn[] = [
    ...(threadQuery.data?.turns ?? []).map((turn) => ({
      role: turn.role,
      content: turn.content,
      citations: turn.citations,
      grounding: turn.grounding,
    })),
    ...live,
  ];

  const lastLiveContent = live[live.length - 1]?.content;

  // Smart auto-scroll: only scroll if user is near the bottom
  useEffect(() => {
    if (!userScrolledUp.current) {
      bottomRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
    }
  }, [turns.length, lastLiveContent]);

  // Track user scroll position to decide whether to auto-scroll
  useEffect(() => {
    const scrollViewport = scrollAreaRef.current?.querySelector(
      "[data-radix-scroll-area-viewport]",
    );
    if (!scrollViewport) return;

    const handleScroll = () => {
      const { scrollTop, scrollHeight, clientHeight } = scrollViewport;
      const nearBottom = scrollHeight - scrollTop - clientHeight < 150;
      userScrolledUp.current = !nearBottom;
    };

    scrollViewport.addEventListener("scroll", handleScroll, { passive: true });
    return () => scrollViewport.removeEventListener("scroll", handleScroll);
  }, [threadParam]);

  const handleFileSelect = useCallback((event: React.ChangeEvent<HTMLInputElement>) => {
    const files = event.target.files;
    if (!files) return;
    const newFiles: PendingFile[] = [];
    for (let i = 0; i < files.length; i++) {
      const file = files[i];
      if (!file) continue;
      const preview = file.type.startsWith("image/") ? URL.createObjectURL(file) : undefined;
      newFiles.push({ file, preview });
    }
    setPendingFiles((current) => [...current, ...newFiles]);
    if (event.target) event.target.value = "";
  }, []);

  const removePendingFile = useCallback((index: number) => {
    setPendingFiles((current) => {
      const updated = [...current];
      if (updated[index]?.preview) URL.revokeObjectURL(updated[index].preview!);
      updated.splice(index, 1);
      return updated;
    });
  }, []);

  const handleDownload = useCallback(
    async (content: string, type: "pdf" | "docx", turnIndex: number) => {
      setDownloadingState({ index: turnIndex, type });
      const title = extractDocumentTitle(content);
      const endpoint = type === "pdf" ? "/api/export-pdf" : "/api/export-docx";
      try {
        const response = await fetch(`${BACKEND_URL}${endpoint}`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ content, title }),
        });

        if (!response.ok) {
          const err = await response
            .json()
            .catch(() => ({ error: `Failed to export ${type.toUpperCase()}` }));
          throw new Error(err.error || `Failed to export ${type.toUpperCase()}`);
        }

        const blob = await response.blob();
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;
        const ext = type === "pdf" ? "pdf" : "docx";
        const safeName = title
          .replace(/[^a-zA-Z0-9_\-\s]/g, "")
          .trim()
          .replace(/\s+/g, "_");
        a.download = `${safeName || "legal_document"}.${ext}`;
        document.body.appendChild(a);
        a.click();
        document.body.removeChild(a);
        URL.revokeObjectURL(url);
        toast.success(`${type.toUpperCase()} file downloaded successfully!`);
      } catch (error) {
        toast.error(error instanceof Error ? error.message : "Download failed");
      } finally {
        setDownloadingState(null);
      }
    },
    [],
  );

  const handleCopyContent = useCallback(async (content: string, turnIndex: number) => {
    try {
      await navigator.clipboard.writeText(content);
      setCopiedIndex(turnIndex);
      toast.success("Copied to clipboard!");
      setTimeout(() => setCopiedIndex(null), 2000);
    } catch {
      toast.error("Could not copy to clipboard");
    }
  }, []);

  const uploadFiles = useCallback(
    async (files: PendingFile[], threadId?: string): Promise<string[]> => {
      const fileIds: string[] = [];
      for (const pf of files) {
        const formData = new FormData();
        formData.append("file", pf.file);
        formData.append("sessionId", sessionId);
        if (threadId) formData.append("threadId", threadId);

        const response = await fetch(`${BACKEND_URL}/api/upload`, {
          method: "POST",
          headers: accessToken ? { Authorization: `Bearer ${accessToken}` } : {},
          body: formData,
        });

        if (!response.ok) {
          const err = await response.json().catch(() => ({ error: "Upload failed" }));
          throw new Error(err.error || "Upload failed");
        }

        const result = await response.json();
        fileIds.push(result.id);
      }
      return fileIds;
    },
    [accessToken, sessionId],
  );

  const send = useCallback(
    async (overrideMessage?: string) => {
      const message = (overrideMessage ?? draft).trim();
      if ((!message && pendingFiles.length === 0) || streaming || !sessionId) return;

      const currentFiles = [...pendingFiles];
      const attachmentInfo = currentFiles.map((pf) => ({
        id: "",
        filename: pf.file.name,
        mimeType: pf.file.type,
      }));

      setDraft("");
      setPendingFiles([]);
      setStreaming(true);
      userScrolledUp.current = false;
      setLive((current) => [
        ...current,
        {
          role: "user",
          content: message || `Uploaded ${currentFiles.length} document(s) for analysis`,
          citations: [],
          grounding: "none",
          attachments: attachmentInfo.length > 0 ? attachmentInfo : undefined,
        },
        { role: "assistant", content: "", citations: [], grounding: "none" },
      ]);

      try {
        let fileIds: string[] = [];
        if (currentFiles.length > 0) {
          setUploading(true);
          try {
            fileIds = await uploadFiles(currentFiles, threadParam);
          } catch (error) {
            toast.error(error instanceof Error ? error.message : "Files could not be uploaded.");
          } finally {
            setUploading(false);
          }
        }

        currentFiles.forEach((pf) => {
          if (pf.preview) URL.revokeObjectURL(pf.preview);
        });

        const actualMessage =
          message ||
          (fileIds.length > 0
            ? "Please analyze the uploaded document(s) and explain what they contain, who the parties are, what obligations exist, any important dates or deadlines, risks, and what steps I should take."
            : "");

        const response = await fetch("/api/chat", {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            ...(accessToken ? { Authorization: `Bearer ${accessToken}` } : {}),
          },
          body: JSON.stringify({
            sessionId,
            threadId: threadParam,
            matterId: matterParam,
            message: actualMessage,
            language,
            fileIds,
          }),
        });

        if (!response.ok || !response.body) {
          throw new Error(await response.text().catch(() => "The answer could not be generated."));
        }

        const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
        let buffer = "";
        let newThreadId: string | undefined;

        const applyToAssistant = (update: (turn: LiveTurn) => LiveTurn) => {
          setLive((current) => {
            const next = [...current];
            const index = next.length - 1;
            const turn = next[index];
            if (turn) next[index] = update(turn);
            return next;
          });
        };

        while (true) {
          const { value, done } = await reader.read();
          if (done) break;
          buffer += value;
          const frames = buffer.split("\n\n");
          buffer = frames.pop() ?? "";

          for (const raw of frames) {
            const line = raw.split("\n").find((part) => part.startsWith("data:"));
            if (!line) continue;
            let event: {
              type?: string;
              text?: string;
              threadId?: string;
              citations?: Citation[];
              grounding?: Grounding;
              queryType?: string;
              message?: string;
            };
            try {
              event = JSON.parse(line.slice(5).trim());
            } catch {
              continue;
            }

            if (event.type === "meta") {
              newThreadId = event.threadId;
              applyToAssistant((turn) => ({
                ...turn,
                citations: event.citations ?? [],
                grounding: event.grounding ?? "none",
                queryType: event.queryType,
              }));
            } else if (event.type === "delta" && event.text) {
              applyToAssistant((turn) => ({ ...turn, content: turn.content + event.text }));
            } else if (event.type === "error") {
              throw new Error(event.message || "The answer could not be generated.");
            }
          }
        }

        await queryClient.invalidateQueries({ queryKey: ["threads", sessionId] });
        if (newThreadId && newThreadId !== threadParam) {
          setLive([]);
          await navigate({ search: (prev) => ({ ...prev, thread: newThreadId }) });
        } else {
          setLive([]);
          await queryClient.invalidateQueries({ queryKey: ["thread", sessionId, threadParam] });
        }
      } catch (error) {
        setLive((current) => current.slice(0, -1));
        toast.error(error instanceof Error ? error.message : "The answer could not be generated.");
      } finally {
        setStreaming(false);
        setUploading(false);
      }
    },
    [
      accessToken,
      draft,
      language,
      matterParam,
      navigate,
      pendingFiles,
      queryClient,
      sessionId,
      streaming,
      threadParam,
      uploadFiles,
    ],
  );

  const activeMatter = mattersQuery.data?.find((entry) => entry.id === matterParam);

  const handleDeleteThread = useCallback((id: string, title: string) => {
    setDeleteConfirm({ id, title });
  }, []);

  const confirmDelete = useCallback(() => {
    if (deleteConfirm) {
      removeThread.mutate(deleteConfirm.id);
      setDeleteConfirm(null);
    }
  }, [deleteConfirm, removeThread]);

  const confirmDeleteAll = useCallback(() => {
    removeAllThreads.mutate();
    setDeleteAllConfirm(false);
  }, [removeAllThreads]);

  const ThreadList = ({ onSelect }: { onSelect?: () => void }) => (
    <div className="space-y-1 pr-2">
      <div className="relative mb-3">
        <Search className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground" />
        <Input
          value={historyFilter}
          onChange={(e) => setHistoryFilter(e.target.value)}
          placeholder="Search consultations…"
          aria-label="Search consultations"
          className="h-8 bg-card/70 pl-8 text-xs"
        />
      </div>

      {filteredThreads.map((entry) => {
        const isActive = entry.id === threadParam;
        return (
          <div
            key={entry.id}
            className={cn(
              "group flex items-center gap-1 rounded-lg border border-transparent px-2.5 py-2 text-sm transition-all hover:bg-accent/70",
              isActive &&
                "border-l-2 border-l-brass bg-accent/90 font-medium text-accent-foreground shadow-2xs",
            )}
          >
            <button
              type="button"
              className="flex-1 truncate text-left text-[13px]"
              onClick={() => {
                setLive([]);
                void navigate({ search: (prev) => ({ ...prev, thread: entry.id }) });
                onSelect?.();
              }}
            >
              {entry.title}
            </button>
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <button
                  type="button"
                  aria-label="Thread options"
                  className="shrink-0 rounded-sm p-1 opacity-0 transition-opacity hover:bg-background/70 group-hover:opacity-100 data-[state=open]:opacity-100"
                >
                  <MoreVertical className="size-3.5 text-muted-foreground" />
                </button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end" className="w-40">
                <DropdownMenuItem
                  className="text-destructive focus:text-destructive"
                  onClick={() => handleDeleteThread(entry.id, entry.title)}
                >
                  <Trash2 className="size-3.5" />
                  Delete
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          </div>
        );
      })}

      {threadsQuery.data?.length === 0 && (
        <div className="rounded-lg border border-dashed border-border/80 px-3 py-5 text-center">
          <p className="text-xs text-muted-foreground">
            Your legal consultations will be saved here.
          </p>
        </div>
      )}

      {!user && (
        <button
          type="button"
          onClick={() => setAuthModalOpen(true)}
          className="mt-2 w-full rounded-lg border border-brass/40 bg-brass/10 px-3 py-2 text-left text-xs font-medium text-brass-foreground transition-colors hover:bg-brass/20 dark:text-brass"
        >
          Sign in to sync consultations across devices
        </button>
      )}

      {user && (localChatsQuery.data?.localThreads ?? 0) > 0 && (
        <button
          type="button"
          disabled={restoreLocalChats.isPending}
          onClick={() => restoreLocalChats.mutate()}
          className="mt-2 flex w-full items-center justify-center gap-1.5 rounded-lg border border-brass/40 bg-brass/10 px-3 py-2 text-xs font-medium text-brass-foreground transition-colors hover:bg-brass/20 disabled:opacity-50 dark:text-brass"
        >
          {restoreLocalChats.isPending ? (
            <Loader2 className="size-3.5 animate-spin" />
          ) : (
            <History className="size-3.5" />
          )}
          Restore previous chats ({localChatsQuery.data?.localThreads})
        </button>
      )}

      {(threadsQuery.data?.length ?? 0) > 0 && filteredThreads.length === 0 && (
        <p className="px-2 py-3 text-xs text-muted-foreground">No matching consultations.</p>
      )}

      {(threadsQuery.data?.length ?? 0) > 1 && (
        <>
          <div className="my-3 border-t border-border" />
          <button
            type="button"
            className="flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-xs font-medium text-destructive transition-colors hover:bg-destructive/10"
            onClick={() => setDeleteAllConfirm(true)}
          >
            <Trash2 className="size-3.5" />
            Delete all consultations
          </button>
        </>
      )}
    </div>
  );

  return (
    <AppShell fullHeight hideFooter>
      <div className="mx-auto flex h-full w-full max-w-7xl flex-1 gap-0 px-0 sm:px-6">
        {/* Desktop Consultation Sidebar */}
        <aside className="hidden w-72 shrink-0 flex-col border-r border-border bg-sidebar/40 py-4 pr-4 pl-1 lg:flex">
          <Button
            className="w-full justify-start gap-2 rounded-xl bg-primary text-primary-foreground shadow-xs hover:bg-primary/90"
            onClick={() => {
              setLive([]);
              void navigate({ search: (prev) => ({ matter: prev.matter }) });
            }}
          >
            <Plus className="size-4" />
            {t("chat.new")}
          </Button>
          <p className="mt-5 mb-2 px-1 font-mono text-[10px] font-medium uppercase tracking-[0.16em] text-muted-foreground">
            Consultation History
          </p>
          <ScrollArea className="flex-1">
            <ThreadList />
          </ScrollArea>
        </aside>

        {/* Main Chat Chamber with Supreme Court of India Backdrop */}
        <section className="relative flex min-h-0 flex-1 flex-col overflow-hidden bg-background">
          {/* Supreme Court of India background photograph */}
          <div className="pointer-events-none absolute inset-0 z-0 overflow-hidden" aria-hidden="true">
            <img
              src="/supreme-court-bg.webp"
              alt=""
              decoding="async"
              loading="eager"
              className="h-full w-full object-cover object-center opacity-55 brightness-[1.01] contrast-[1.02] saturate-[0.88] dark:opacity-45 dark:brightness-[0.72] dark:contrast-[1.08] dark:saturate-[0.8]"
            />
            <div className="chat-sc-overlay absolute inset-0" />
          </div>

          {/* Chat Header */}
          <div className="relative z-10 flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-border/80 bg-card/72 px-4 py-3 backdrop-blur-md sm:px-6">
            <div className="min-w-0">
              <div className="flex items-center gap-2">
                <h1 className="truncate font-serif text-lg font-semibold text-foreground">
                  {threadQuery.data?.thread.title ?? t("chat.new")}
                </h1>
              </div>
              {activeMatter && (
                <p className="mt-0.5 flex items-center gap-1.5 truncate text-xs text-brass-foreground dark:text-brass">
                  <Briefcase className="size-3 shrink-0" />
                  <span>Matter file: {activeMatter.title}</span>
                </p>
              )}
            </div>
            <div className="flex items-center gap-2">
              <LanguagePicker />
              <Button
                variant="outline"
                size="sm"
                className="rounded-lg lg:hidden"
                aria-label="Open consultation history"
                onClick={() => setMobileHistoryOpen(true)}
              >
                <History className="size-4" />
              </Button>
              <Button
                variant="outline"
                size="sm"
                className="rounded-lg lg:hidden"
                aria-label={t("chat.new")}
                onClick={() => {
                  setLive([]);
                  void navigate({ search: (prev) => ({ matter: prev.matter }) });
                }}
              >
                <Plus className="size-4" />
              </Button>
            </div>
          </div>

          {/* Dedicated Scrollable Message Area */}
          <ScrollArea ref={scrollAreaRef} className="relative z-10 flex-1 min-h-0">
            <div className="mx-auto max-w-4xl space-y-6 px-4 py-6 sm:px-6">
              {turns.length === 0 && !threadQuery.isLoading && (
                <div className="mx-auto max-w-2xl rounded-2xl border border-border/80 bg-card/78 p-6 shadow-lg backdrop-blur-md dark:border-brass/20 dark:bg-[#111C2E]/74 sm:p-8">
                  <div className="flex flex-col items-center text-center">
                    <LexAiCrest className="size-12 rounded-xl" />
                    <h2 className="mt-4 font-serif text-2xl font-semibold text-foreground">
                      {t("chat.empty.title")}
                    </h2>
                    <p className="mt-2 max-w-lg text-sm leading-relaxed text-muted-foreground">
                      {t("chat.empty.body")}
                    </p>
                    <div className="mt-5 flex flex-wrap justify-center gap-2">
                      <Badge
                        variant="secondary"
                        className="gap-1.5 rounded-full px-3 py-1 text-xs font-medium"
                      >
                        <BookMarked className="size-3.5 text-brass-foreground dark:text-brass" />
                        Statutory Citations
                      </Badge>
                      <Badge
                        variant="secondary"
                        className="gap-1.5 rounded-full px-3 py-1 text-xs font-medium"
                      >
                        <Paperclip className="size-3.5 text-brass-foreground dark:text-brass" />
                        Analyze PDFs &amp; Scans
                      </Badge>
                      <Badge
                        variant="secondary"
                        className="gap-1.5 rounded-full px-3 py-1 text-xs font-medium"
                      >
                        <FileSignature className="size-3.5 text-brass-foreground dark:text-brass" />
                        Draft Notices &amp; Affidavits
                      </Badge>
                      <Badge
                        variant="secondary"
                        className="gap-1.5 rounded-full px-3 py-1 text-xs font-medium"
                      >
                        <Scale className="size-3.5 text-brass-foreground dark:text-brass" />
                        Personal Case Guidance
                      </Badge>
                    </div>
                  </div>

                  {/* Real Clickable Starter Prompts */}
                  <div className="mt-7 grid gap-2.5 sm:grid-cols-2">
                    {STARTER_PROMPTS.map((item) => (
                      <button
                        key={item.title}
                        type="button"
                        onClick={() => {
                          setDraft(item.prompt);
                          composerRef.current?.focus();
                        }}
                        className="group rounded-xl border border-border/80 bg-background/68 p-3.5 text-left backdrop-blur-sm transition-all hover:-translate-y-0.5 hover:border-brass/60 hover:bg-accent/65 dark:bg-[#0B1220]/58"
                      >
                        <span className="font-mono text-[10px] font-medium uppercase tracking-wider text-brass-foreground dark:text-brass">
                          {item.tag}
                        </span>
                        <p className="mt-1 font-serif text-sm font-semibold text-foreground group-hover:text-primary">
                          {item.title}
                        </p>
                        <p className="mt-1 line-clamp-2 text-xs text-muted-foreground">
                          {item.prompt}
                        </p>
                      </button>
                    ))}
                  </div>
                </div>
              )}

              {turns.map((turn, index) => {
                const qMeta = turn.queryType ? QUERY_TYPE_META[turn.queryType] : undefined;
                const QueryIcon = qMeta?.icon ?? Scale;
                return (
                  <div
                    key={index}
                    className={cn(
                      "animate-message-rise flex",
                      turn.role === "user" ? "justify-end" : "justify-start",
                    )}
                  >
                    {turn.role === "user" ? (
                      <div className="max-w-[85%] rounded-2xl rounded-br-sm bg-primary px-4 py-3 text-primary-foreground shadow-sm sm:max-w-[38rem]">
                        {turn.attachments && turn.attachments.length > 0 && (
                          <div className="mb-2 flex flex-wrap gap-1.5">
                            {turn.attachments.map((att, i) => (
                              <div
                                key={i}
                                className="flex items-center gap-1.5 rounded-md bg-primary-foreground/15 px-2.5 py-1 text-xs"
                              >
                                <FileText className="size-3.5" />
                                <span className="max-w-[160px] truncate">{att.filename}</span>
                              </div>
                            ))}
                          </div>
                        )}
                        <MarkdownText content={turn.content} className="text-primary-foreground" />
                      </div>
                    ) : (
                      <div className="w-full max-w-[48rem] overflow-hidden rounded-2xl rounded-tl-sm border border-border/80 bg-card/84 shadow-md backdrop-blur-md dark:border-brass/20 dark:bg-[#111C2E]/82">
                        {/* Assistant Chamber Header */}
                        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border/70 bg-muted/40 px-4 py-2.5">
                          <div className="flex items-center gap-2">
                            <LexAiCrest className="size-6 rounded-md" />
                            <span className="font-serif text-xs font-semibold tracking-wide text-foreground">
                              LexAI Legal Counsel
                            </span>
                            {qMeta && (
                              <Badge
                                variant="outline"
                                className="gap-1 border-brass/40 bg-brass/10 text-[10.5px] font-medium text-brass-foreground dark:text-brass"
                              >
                                <QueryIcon className="size-3" />
                                {qMeta.label}
                              </Badge>
                            )}
                          </div>
                          {turn.content !== "" && (
                            <Badge variant="secondary" className="text-[10.5px] font-medium">
                              {GROUNDING_LABEL[turn.grounding]}
                            </Badge>
                          )}
                        </div>

                        <div className="p-4 sm:p-5">
                          {/* Legal Document Export Banner */}
                          {turn.content.length > 50 &&
                            isDocumentDraft(turn.content, turn.queryType) && (
                              <div className="mb-4 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-brass/40 bg-brass/10 p-3">
                                <div className="flex items-center gap-2 text-xs font-semibold text-foreground">
                                  <FileText className="size-4 shrink-0 text-brass-foreground dark:text-brass" />
                                  <span className="max-w-[200px] truncate sm:max-w-xs">
                                    {extractDocumentTitle(turn.content)}
                                  </span>
                                </div>
                                <div className="flex flex-wrap items-center gap-1.5">
                                  <Button
                                    size="sm"
                                    className="h-7 gap-1.5 px-2.5 text-xs"
                                    disabled={
                                      downloadingState?.index === index &&
                                      downloadingState?.type === "pdf"
                                    }
                                    onClick={() => handleDownload(turn.content, "pdf", index)}
                                  >
                                    {downloadingState?.index === index &&
                                    downloadingState?.type === "pdf" ? (
                                      <Loader2 className="size-3.5 animate-spin" />
                                    ) : (
                                      <Download className="size-3.5" />
                                    )}
                                    PDF
                                  </Button>
                                  <Button
                                    size="sm"
                                    variant="outline"
                                    className="h-7 gap-1.5 px-2.5 text-xs"
                                    disabled={
                                      downloadingState?.index === index &&
                                      downloadingState?.type === "docx"
                                    }
                                    onClick={() => handleDownload(turn.content, "docx", index)}
                                  >
                                    {downloadingState?.index === index &&
                                    downloadingState?.type === "docx" ? (
                                      <Loader2 className="size-3.5 animate-spin" />
                                    ) : (
                                      <FileDown className="size-3.5" />
                                    )}
                                    Word (.docx)
                                  </Button>
                                  <Button
                                    size="sm"
                                    variant="ghost"
                                    className="h-7 gap-1 px-2 text-xs"
                                    onClick={() => handleCopyContent(turn.content, index)}
                                  >
                                    {copiedIndex === index ? (
                                      <Check className="size-3.5 text-emerald-600" />
                                    ) : (
                                      <Copy className="size-3.5" />
                                    )}
                                    {copiedIndex === index ? "Copied" : "Copy"}
                                  </Button>
                                </div>
                              </div>
                            )}

                          {turn.content === "" && streaming ? (
                            <div className="space-y-3 py-1">
                              <p className="flex items-center gap-2 text-sm font-medium text-foreground">
                                <Loader2 className="size-4 animate-spin text-brass-foreground dark:text-brass" />
                                <span>
                                  {uploading
                                    ? "Uploading and analyzing documents…"
                                    : t("chat.thinking")}
                                </span>
                              </p>
                              <div className="space-y-2">
                                <div className="h-3 w-4/5 animate-pulse rounded bg-muted" />
                                <div className="h-3 w-full animate-pulse rounded bg-muted" />
                                <div className="h-3 w-2/3 animate-pulse rounded bg-muted" />
                              </div>
                            </div>
                          ) : (
                            <MarkdownText
                              content={turn.content}
                              onCitation={(citationIndex) =>
                                setSourcePanel({ citations: turn.citations, focus: citationIndex })
                              }
                            />
                          )}

                          {turn.content !== "" && (
                            <div className="mt-4 flex flex-wrap items-center justify-between gap-2 border-t border-border/80 pt-3">
                              <div className="flex flex-wrap items-center gap-2">
                                {turn.citations.length > 0 && (
                                  <Button
                                    variant="outline"
                                    size="sm"
                                    className="h-7 gap-1.5 rounded-lg border-brass/50 bg-brass/10 px-2.5 text-xs font-medium text-brass-foreground hover:bg-brass/25 dark:text-brass"
                                    onClick={() => setSourcePanel({ citations: turn.citations })}
                                  >
                                    <BookOpen className="size-3.5" />
                                    {t("chat.sources")} ({turn.citations.length})
                                  </Button>
                                )}
                              </div>
                              <div className="flex items-center gap-1">
                                <Button
                                  variant="ghost"
                                  size="sm"
                                  className="h-7 px-2 text-xs text-muted-foreground hover:text-foreground"
                                  onClick={() => handleCopyContent(turn.content, index)}
                                >
                                  {copiedIndex === index ? (
                                    <Check className="mr-1 size-3.5 text-emerald-600" />
                                  ) : (
                                    <Copy className="mr-1 size-3.5" />
                                  )}
                                  {copiedIndex === index ? "Copied" : "Copy"}
                                </Button>
                                <Button
                                  variant="ghost"
                                  size="sm"
                                  className="h-7 px-2 text-xs text-muted-foreground hover:text-foreground"
                                  title="Download as PDF"
                                  disabled={
                                    downloadingState?.index === index &&
                                    downloadingState?.type === "pdf"
                                  }
                                  onClick={() => handleDownload(turn.content, "pdf", index)}
                                >
                                  <Download className="mr-1 size-3.5" /> PDF
                                </Button>
                                <Button
                                  variant="ghost"
                                  size="sm"
                                  className="h-7 px-2 text-xs text-muted-foreground hover:text-foreground"
                                  title="Download as Word (.docx)"
                                  disabled={
                                    downloadingState?.index === index &&
                                    downloadingState?.type === "docx"
                                  }
                                  onClick={() => handleDownload(turn.content, "docx", index)}
                                >
                                  <FileDown className="mr-1 size-3.5" /> Word
                                </Button>
                              </div>
                            </div>
                          )}
                        </div>
                      </div>
                    )}
                  </div>
                );
              })}
              <div ref={bottomRef} />
            </div>
          </ScrollArea>

          {/* Pending Attachments Tray */}
          {pendingFiles.length > 0 && (
            <div className="relative z-10 shrink-0 border-t border-border/80 bg-card/74 px-4 py-2 backdrop-blur-md sm:px-6">
              <div className="mx-auto flex max-w-4xl flex-wrap gap-2">
                {pendingFiles.map((pf, index) => (
                  <div
                    key={index}
                    className="relative flex items-center gap-2 rounded-lg border border-border bg-card px-3 py-1.5 text-sm shadow-2xs"
                  >
                    {pf.preview ? (
                      <img
                        src={pf.preview}
                        alt={pf.file.name}
                        className="size-7 rounded object-cover"
                      />
                    ) : (
                      <FileText className="size-4 text-brass-foreground dark:text-brass" />
                    )}
                    <span className="max-w-[150px] truncate text-xs font-medium">
                      {pf.file.name}
                    </span>
                    <button
                      type="button"
                      onClick={() => removePendingFile(index)}
                      aria-label={`Remove ${pf.file.name}`}
                      className="ml-1 rounded-full p-0.5 hover:bg-destructive/15"
                    >
                      <X className="size-3.5 text-muted-foreground hover:text-destructive" />
                    </button>
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* Fixed Bottom Composer */}
          <div className="relative z-10 shrink-0 border-t border-border/80 bg-background/72 px-4 py-3 backdrop-blur-md dark:bg-[#0B1220]/70 sm:px-6">
            <div className="mx-auto max-w-4xl">
              <div className="flex items-end gap-2 rounded-2xl border border-border/90 bg-card/86 p-2 shadow-md backdrop-blur-md transition-all focus-within:border-brass focus-within:ring-2 focus-within:ring-brass/25 dark:border-brass/25 dark:bg-[#111C2E]/82">
                <input
                  ref={fileInputRef}
                  type="file"
                  accept="image/*,application/pdf,.doc,.docx,.txt"
                  multiple
                  className="hidden"
                  onChange={handleFileSelect}
                />
                <Button
                  type="button"
                  variant="ghost"
                  size="icon"
                  className="size-10 shrink-0 rounded-xl text-muted-foreground hover:bg-accent hover:text-foreground"
                  onClick={() => fileInputRef.current?.click()}
                  disabled={streaming}
                  title="Attach images, PDFs, or Word documents"
                  aria-label="Attach documents"
                >
                  <Paperclip className="size-4" />
                </Button>
                <Textarea
                  ref={composerRef}
                  value={draft}
                  onChange={(event) => setDraft(event.target.value)}
                  onKeyDown={(event) => {
                    if (event.key === "Enter" && !event.shiftKey) {
                      event.preventDefault();
                      void send();
                    }
                  }}
                  placeholder={
                    pendingFiles.length > 0
                      ? "Add a question about your attached document(s), or press Enter to analyze…"
                      : t("chat.placeholder")
                  }
                  rows={2}
                  className="max-h-36 min-h-[44px] flex-1 resize-none border-0 bg-transparent px-1 py-2 text-sm shadow-none focus-visible:ring-0"
                />
                <Button
                  type="button"
                  size="icon"
                  className="size-10 shrink-0 rounded-xl bg-primary text-primary-foreground shadow-xs transition-all hover:bg-primary/90 disabled:opacity-45"
                  disabled={streaming || (!draft.trim() && pendingFiles.length === 0)}
                  onClick={() => void send()}
                  aria-label={t("chat.send")}
                >
                  {streaming ? (
                    <Loader2 className="size-4 animate-spin" />
                  ) : (
                    <SendHorizontal className="size-4" />
                  )}
                </Button>
              </div>
              <div className="mt-1.5 flex flex-wrap items-center justify-between gap-2 px-1 text-[11px] text-muted-foreground">
                <span>Press Enter to send · Shift + Enter for new line</span>
                <span>Supports PDF, DOCX, images · Answers grounded in Indian law</span>
              </div>
            </div>
          </div>
        </section>
      </div>

      {/* Mobile Thread History Sheet */}
      <Sheet open={mobileHistoryOpen} onOpenChange={setMobileHistoryOpen}>
        <SheetContent side="left" className="w-[290px] p-0 sm:w-[320px]">
          <SheetHeader className="border-b border-border px-4 py-4">
            <SheetTitle className="font-serif">Consultations</SheetTitle>
          </SheetHeader>
          <div className="p-4 pb-2">
            <Button
              className="w-full justify-start gap-2 rounded-xl"
              onClick={() => {
                setLive([]);
                void navigate({ search: (prev) => ({ matter: prev.matter }) });
                setMobileHistoryOpen(false);
              }}
            >
              <Plus className="size-4" />
              {t("chat.new")}
            </Button>
          </div>
          <ScrollArea className="flex-1 px-4 pb-4" style={{ height: "calc(100vh - 150px)" }}>
            <ThreadList onSelect={() => setMobileHistoryOpen(false)} />
          </ScrollArea>
        </SheetContent>
      </Sheet>

      {/* Cited Sources Drawer */}
      <Sheet open={Boolean(sourcePanel)} onOpenChange={(open) => !open && setSourcePanel(null)}>
        <SheetContent className="w-full overflow-y-auto sm:max-w-xl">
          <SheetHeader className="border-b border-border pb-4">
            <SheetTitle className="flex items-center gap-2 font-serif text-lg">
              <BookOpen className="size-4 text-brass-foreground dark:text-brass" />
              <span>{t("chat.sources")}</span>
            </SheetTitle>
          </SheetHeader>
          <div className="space-y-4 px-4 py-5 pb-10">
            {(sourcePanel?.citations ?? []).map((citation) => {
              const isFocused = sourcePanel?.focus === citation.index;
              return (
                <article
                  key={citation.index}
                  className={cn(
                    "rounded-xl border border-border bg-card p-4 shadow-2xs transition-colors",
                    isFocused && "border-brass bg-brass/10 ring-2 ring-brass/25",
                  )}
                >
                  <div className="flex items-start gap-3">
                    <span className="mt-0.5 flex size-6 shrink-0 items-center justify-center rounded-md border border-brass/50 bg-brass/20 font-mono text-xs font-semibold text-brass-foreground dark:text-brass">
                      {citation.index}
                    </span>
                    <div className="min-w-0 flex-1">
                      <h3 className="font-serif text-base font-semibold leading-snug text-foreground">
                        {citation.actName}
                        {citation.year ? `, ${citation.year}` : ""}
                      </h3>
                      <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
                        {citation.section && (
                          <Badge variant="secondary" className="font-mono text-[10.5px]">
                            Section {citation.section}
                          </Badge>
                        )}
                        <Badge variant="outline" className="text-[10.5px]">
                          {citation.origin === "corpus"
                            ? "Local indexed legal database"
                            : citation.origin === "webscrape"
                              ? "Indian Kanoon web source"
                              : "India Code register"}
                        </Badge>
                      </div>
                    </div>
                  </div>
                  <div className="mt-3 rounded-lg border border-border/70 bg-muted/40 p-3 text-xs leading-relaxed text-foreground/90 whitespace-pre-wrap">
                    {citation.excerpt}
                  </div>
                  {citation.sourceUrl && (
                    <a
                      href={citation.sourceUrl}
                      target="_blank"
                      rel="noreferrer"
                      className="mt-3 inline-flex items-center gap-1.5 text-xs font-medium text-primary hover:underline dark:text-brass"
                    >
                      Open official reference <ExternalLink className="size-3" />
                    </a>
                  )}
                </article>
              );
            })}
            {sourcePanel?.citations.length === 0 && (
              <p className="text-sm text-muted-foreground">
                This response was informational guidance with no matching statutory excerpt.
              </p>
            )}
          </div>
        </SheetContent>
      </Sheet>

      {/* Delete Single Thread Dialog */}
      <AlertDialog
        open={Boolean(deleteConfirm)}
        onOpenChange={(open) => !open && setDeleteConfirm(null)}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Delete consultation?</AlertDialogTitle>
            <AlertDialogDescription>
              This will permanently delete &ldquo;{deleteConfirm?.title}&rdquo; and all its
              messages. This action cannot be undone.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction
              className="bg-destructive text-destructive-foreground hover:bg-destructive/90"
              onClick={confirmDelete}
            >
              Delete
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      {/* Delete All Threads Dialog */}
      <AlertDialog open={deleteAllConfirm} onOpenChange={setDeleteAllConfirm}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Delete all consultations?</AlertDialogTitle>
            <AlertDialogDescription>
              This will permanently delete all {threadsQuery.data?.length ?? 0} consultations and
              their messages. This action cannot be undone.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction
              className="bg-destructive text-destructive-foreground hover:bg-destructive/90"
              onClick={confirmDeleteAll}
            >
              Delete All
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </AppShell>
  );
}
