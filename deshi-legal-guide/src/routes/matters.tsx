import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, createFileRoute } from "@tanstack/react-router";
import { Briefcase, Loader2, MessagesSquare, Plus, Trash2 } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import { AppShell } from "@/components/app-shell";
import { useAuth } from "@/components/auth-provider";
import { useLanguage } from "@/components/language-provider";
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
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { useSessionId } from "@/hooks/use-session";
import { deleteMatter, listMatters, saveMatter, type Matter } from "@/lib/matters.functions";

export const Route = createFileRoute("/matters")({
  head: () => ({
    meta: [
      { title: "My cases — LexAI" },
      {
        name: "description",
        content:
          "Keep a private file for each matter: what happened, your notes, and consultations linked to that case.",
      },
      { property: "og:title", content: "My cases — LexAI" },
      {
        property: "og:description",
        content: "A private workspace for each of your legal matters.",
      },
    ],
  }),
  component: MattersPage,
});

const EMPTY = { id: null as string | null, title: "", category: "", description: "", notes: "" };

function MattersPage() {
  const sessionId = useSessionId();
  const { user, setAuthModalOpen } = useAuth();
  const { t } = useLanguage();
  const queryClient = useQueryClient();
  const [form, setForm] = useState<typeof EMPTY | null>(null);
  const [deleteConfirm, setDeleteConfirm] = useState<{ id: string; title: string } | null>(null);

  const mattersQuery = useQuery({
    queryKey: ["matters", sessionId],
    queryFn: () => listMatters({ data: { sessionId } }),
    enabled: Boolean(sessionId),
  });

  const save = useMutation({
    mutationFn: (values: typeof EMPTY) =>
      saveMatter({
        data: {
          sessionId,
          id: values.id,
          title: values.title.trim(),
          category: values.category.trim() || null,
          description: values.description.trim() || null,
          notes: values.notes.trim() || null,
        },
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["matters", sessionId] });
      setForm(null);
      toast.success("Case file saved.");
    },
    onError: (error) =>
      toast.error(error instanceof Error ? error.message : "The case file could not be saved."),
  });

  const remove = useMutation({
    mutationFn: (id: string) => deleteMatter({ data: { sessionId, id } }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["matters", sessionId] });
      toast.success("Case file deleted.");
    },
    onError: () => toast.error("The case file could not be deleted."),
  });

  const openEdit = (matter: Matter) =>
    setForm({
      id: matter.id,
      title: matter.title,
      category: matter.category ?? "",
      description: matter.description ?? "",
      notes: matter.notes ?? "",
    });

  const confirmDelete = () => {
    if (deleteConfirm) {
      remove.mutate(deleteConfirm.id);
      setDeleteConfirm(null);
    }
  };

  return (
    <AppShell>
      <div className="paper min-h-full">
        <div className="mx-auto w-full max-w-7xl px-4 py-8 sm:px-6">
          <div className="flex flex-wrap items-end justify-between gap-4 rounded-2xl border border-border bg-card/95 p-6 shadow-xs">
            <div>
              <p className="font-mono text-[11px] uppercase tracking-[0.2em] text-brass-foreground dark:text-brass">
                Case Management
              </p>
              <h1 className="mt-1 text-3xl font-semibold text-foreground">{t("nav.matters")}</h1>
              <p className="mt-1.5 max-w-2xl text-sm text-muted-foreground">
                Keep each legal matter organized separately. A consultation launched from a case
                file carries your facts and timeline context automatically.
              </p>
            </div>
            <Button className="rounded-xl shadow-xs" onClick={() => setForm({ ...EMPTY })}>
              <Plus className="size-4" /> {t("matters.new")}
            </Button>
          </div>

          {form && (
            <Card className="mt-6 border-brass/50 bg-card shadow-sm">
              <CardHeader className="border-b border-border/70 pb-4">
                <CardTitle className="font-serif text-lg">
                  {form.id ? "Edit case file" : t("matters.new")}
                </CardTitle>
              </CardHeader>
              <CardContent className="grid gap-4 pt-5">
                <div className="grid gap-4 sm:grid-cols-2">
                  <div className="grid gap-1.5">
                    <Label htmlFor="title">Title</Label>
                    <Input
                      id="title"
                      value={form.title}
                      placeholder="Security deposit not returned"
                      onChange={(event) => setForm({ ...form, title: event.target.value })}
                    />
                  </div>
                  <div className="grid gap-1.5">
                    <Label htmlFor="category">Area of law</Label>
                    <Input
                      id="category"
                      value={form.category}
                      placeholder="Rent / consumer / criminal / family"
                      onChange={(event) => setForm({ ...form, category: event.target.value })}
                    />
                  </div>
                </div>
                <div className="grid gap-1.5">
                  <Label htmlFor="description">What happened</Label>
                  <Textarea
                    id="description"
                    rows={4}
                    value={form.description}
                    onChange={(event) => setForm({ ...form, description: event.target.value })}
                  />
                </div>
                <div className="grid gap-1.5">
                  <Label htmlFor="notes">Your notes</Label>
                  <Textarea
                    id="notes"
                    rows={3}
                    value={form.notes}
                    placeholder="Dates, people, documents you hold, next hearing…"
                    onChange={(event) => setForm({ ...form, notes: event.target.value })}
                  />
                </div>
                <div className="flex gap-2">
                  <Button
                    disabled={!form.title.trim() || save.isPending}
                    onClick={() => save.mutate(form)}
                  >
                    {save.isPending && <Loader2 className="size-4 animate-spin" />}
                    {t("common.save")}
                  </Button>
                  <Button variant="ghost" onClick={() => setForm(null)}>
                    {t("common.cancel")}
                  </Button>
                </div>
              </CardContent>
            </Card>
          )}

          <div className="mt-8 grid gap-5 md:grid-cols-2">
            {(mattersQuery.data ?? []).map((matter) => (
              <Card
                key={matter.id}
                className="overflow-hidden border-border/90 bg-card shadow-2xs transition-all hover:border-brass/60 hover:shadow-sm"
              >
                <div className="h-0.5 w-full bg-gradient-to-r from-brass/75 via-brass/25 to-transparent" />
                <CardHeader className="flex-row items-start justify-between gap-3">
                  <div className="min-w-0">
                    <span className="inline-flex rounded-full border border-brass/35 bg-brass/10 px-2.5 py-0.5 font-mono text-[10.5px] font-medium text-brass-foreground dark:text-brass">
                      {matter.category || "General Matter"}
                    </span>
                    <CardTitle className="mt-2 truncate font-serif text-lg">
                      {matter.title}
                    </CardTitle>
                    <p className="mt-1 text-xs text-muted-foreground">
                      Opened {new Date(matter.createdAt).toLocaleDateString("en-IN")}
                    </p>
                  </div>
                  <button
                    type="button"
                    aria-label={t("common.delete")}
                    title="Delete case file"
                    className="rounded-lg p-1.5 text-muted-foreground transition-colors hover:bg-destructive/10 hover:text-destructive"
                    onClick={() => setDeleteConfirm({ id: matter.id, title: matter.title })}
                  >
                    <Trash2 className="size-4" />
                  </button>
                </CardHeader>
                <CardContent className="space-y-3">
                  {matter.description && (
                    <p className="line-clamp-4 text-sm leading-relaxed text-muted-foreground">
                      {matter.description}
                    </p>
                  )}
                  {matter.notes && (
                    <p className="line-clamp-3 rounded-lg border border-border/60 bg-muted/50 p-2.5 text-xs leading-relaxed text-muted-foreground">
                      {matter.notes}
                    </p>
                  )}
                  <div className="flex flex-wrap gap-2 pt-1">
                    <Button asChild size="sm" className="rounded-lg">
                      <Link to="/chat" search={{ matter: matter.id }}>
                        <MessagesSquare className="size-4" /> Consult on this case
                      </Link>
                    </Button>
                    <Button
                      variant="outline"
                      size="sm"
                      className="rounded-lg"
                      onClick={() => openEdit(matter)}
                    >
                      Edit
                    </Button>
                  </div>
                </CardContent>
              </Card>
            ))}
          </div>

          {!user && (
            <div className="mt-6 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-brass/45 bg-brass/10 p-4">
              <p className="text-sm text-foreground">
                Demo mode saves case files in this browser. Sign in to sync them to your Supabase
                account.
              </p>
              <Button size="sm" className="rounded-lg" onClick={() => setAuthModalOpen(true)}>
                Sign In / Create Account
              </Button>
            </div>
          )}

          {mattersQuery.data?.length === 0 && !form && (
            <div className="mt-10 rounded-2xl border border-dashed border-brass/40 bg-card/70 p-12 text-center">
              <Briefcase className="mx-auto size-9 text-brass-foreground/80 dark:text-brass" />
              <h2 className="mt-3 font-serif text-lg font-semibold text-foreground">
                No case files yet
              </h2>
              <p className="mx-auto mt-1 max-w-md text-sm text-muted-foreground">
                Create a structured case file to keep key dates, opposing parties, notes, and AI
                consultations organized together.
              </p>
              <Button className="mt-5 rounded-xl" onClick={() => setForm({ ...EMPTY })}>
                <Plus className="size-4" /> {t("matters.new")}
              </Button>
            </div>
          )}
        </div>
      </div>

      {/* Delete confirmation dialog */}
      <AlertDialog
        open={Boolean(deleteConfirm)}
        onOpenChange={(open) => !open && setDeleteConfirm(null)}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Delete case file?</AlertDialogTitle>
            <AlertDialogDescription>
              This will permanently delete &ldquo;{deleteConfirm?.title}&rdquo; and all associated
              notes. Consultations linked to this case will not be deleted.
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
    </AppShell>
  );
}
