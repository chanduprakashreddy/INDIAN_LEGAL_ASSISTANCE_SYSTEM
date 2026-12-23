import { supabase } from "@/integrations/supabase/client";

export type Matter = {
  id: string;
  title: string;
  category: string | null;
  description: string | null;
  notes: string | null;
  createdAt: string;
};

const DEMO_MATTERS_KEY = "lexai.demo_matters";

function readDemoMatters(): Matter[] {
  if (typeof window === "undefined") return [];
  try {
    const raw = window.localStorage.getItem(DEMO_MATTERS_KEY);
    return raw ? (JSON.parse(raw) as Matter[]) : [];
  } catch {
    return [];
  }
}

function writeDemoMatters(items: Matter[]): void {
  if (typeof window === "undefined") return;
  window.localStorage.setItem(DEMO_MATTERS_KEY, JSON.stringify(items));
}

/**
 * Authenticated users read/write Supabase `matters` under RLS (`auth.uid() = user_id`).
 * Demo Account users fall back cleanly to local browser storage.
 */
export async function listMatters(_input?: { data?: { sessionId?: string } }): Promise<Matter[]> {
  const {
    data: { user },
  } = await supabase.auth.getUser();
  if (!user) return readDemoMatters();

  const { data: rows, error } = await supabase
    .from("matters")
    .select("id, title, category, description, notes, created_at")
    .eq("user_id", user.id)
    .order("created_at", { ascending: false });

  if (error) throw new Error("Could not load your case files.");
  return (rows ?? []).map((row) => ({
    id: row.id,
    title: row.title,
    category: row.category,
    description: row.description,
    notes: row.notes,
    createdAt: row.created_at,
  }));
}

export async function saveMatter({
  data,
}: {
  data: {
    sessionId?: string;
    id?: string | null;
    title: string;
    category?: string | null;
    description?: string | null;
    notes?: string | null;
  };
}): Promise<{ id: string }> {
  const {
    data: { user },
  } = await supabase.auth.getUser();
  if (!user) {
    const list = readDemoMatters();
    if (data.id) {
      const updated = list.map((m) =>
        m.id === data.id
          ? {
              ...m,
              title: data.title,
              category: data.category ?? null,
              description: data.description ?? null,
              notes: data.notes ?? null,
            }
          : m,
      );
      writeDemoMatters(updated);
      return { id: data.id };
    }
    const newItem: Matter = {
      id: crypto.randomUUID(),
      title: data.title,
      category: data.category ?? null,
      description: data.description ?? null,
      notes: data.notes ?? null,
      createdAt: new Date().toISOString(),
    };
    writeDemoMatters([newItem, ...list]);
    return { id: newItem.id };
  }

  const payload = {
    user_id: user.id,
    title: data.title,
    category: data.category ?? null,
    description: data.description ?? null,
    notes: data.notes ?? null,
    updated_at: new Date().toISOString(),
  };

  if (data.id) {
    const { error } = await supabase
      .from("matters")
      .update(payload)
      .eq("id", data.id)
      .eq("user_id", user.id);
    if (error) throw new Error("Could not save the case file.");
    return { id: data.id };
  }

  const { data: row, error } = await supabase.from("matters").insert(payload).select("id").single();
  if (error || !row) throw new Error("Could not create the case file.");
  return { id: row.id };
}

export async function deleteMatter({
  data,
}: {
  data: { sessionId?: string; id: string };
}): Promise<{ ok: boolean }> {
  const {
    data: { user },
  } = await supabase.auth.getUser();
  if (!user) {
    writeDemoMatters(readDemoMatters().filter((m) => m.id !== data.id));
    return { ok: true };
  }

  const { error } = await supabase
    .from("matters")
    .delete()
    .eq("id", data.id)
    .eq("user_id", user.id);
  if (error) throw new Error("Could not delete the case file.");
  return { ok: true };
}
