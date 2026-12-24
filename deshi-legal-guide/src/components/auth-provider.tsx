import type { Session, User } from "@supabase/supabase-js";
import { useQueryClient } from "@tanstack/react-query";
import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";

import { supabase } from "@/integrations/supabase/client";

const DEMO_STORAGE_KEY = "lexai.demo";

type AuthContextValue = {
  user: User | null;
  session: Session | null;
  accessToken: string | null;
  isDemo: boolean;
  isAuthenticated: boolean;
  loading: boolean;
  authModalOpen: boolean;
  setAuthModalOpen: (open: boolean) => void;
  signIn: (email: string, password: string) => Promise<void>;
  signUp: (email: string, password: string) => Promise<{ needsConfirmation: boolean }>;
  enterDemoMode: () => void;
  signOut: () => Promise<void>;
};

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const queryClient = useQueryClient();
  const [session, setSession] = useState<Session | null>(null);
  const [isDemo, setIsDemo] = useState(false);
  const [loading, setLoading] = useState(true);
  const [authModalOpen, setAuthModalOpen] = useState(false);

  useEffect(() => {
    let active = true;
    const savedDemo =
      typeof window !== "undefined" && window.localStorage.getItem(DEMO_STORAGE_KEY) === "1";

    let unsubscribe: (() => void) | undefined;
    try {
      void supabase.auth
        .getSession()
        .then(({ data }) => {
          if (!active) return;
          setSession(data.session ?? null);
          if (!data.session && savedDemo) {
            setIsDemo(true);
          }
          setLoading(false);
        })
        .catch(() => {
          if (!active) return;
          if (savedDemo) setIsDemo(true);
          setLoading(false);
        });

      const { data: sub } = supabase.auth.onAuthStateChange((_event, nextSession) => {
        setSession(nextSession ?? null);
        if (nextSession) {
          setIsDemo(false);
          if (typeof window !== "undefined") window.localStorage.removeItem(DEMO_STORAGE_KEY);
        }
        setLoading(false);
        void queryClient.invalidateQueries({ queryKey: ["threads"] });
        void queryClient.invalidateQueries({ queryKey: ["matters"] });
      });
      unsubscribe = () => sub.subscription.unsubscribe();
    } catch {
      if (savedDemo) setIsDemo(true);
      setLoading(false);
    }

    return () => {
      active = false;
      unsubscribe?.();
    };
  }, [queryClient]);

  const signIn = useCallback(async (email: string, password: string) => {
    const { error } = await supabase.auth.signInWithPassword({ email, password });
    if (error) throw new Error(error.message);
    setIsDemo(false);
    if (typeof window !== "undefined") window.localStorage.removeItem(DEMO_STORAGE_KEY);
  }, []);

  const signUp = useCallback(async (email: string, password: string) => {
    const { data, error } = await supabase.auth.signUp({ email, password });
    if (error) throw new Error(error.message);
    if (data.session) {
      setIsDemo(false);
      if (typeof window !== "undefined") window.localStorage.removeItem(DEMO_STORAGE_KEY);
    }
    return { needsConfirmation: !data.session };
  }, []);

  const enterDemoMode = useCallback(() => {
    if (typeof window !== "undefined") window.localStorage.setItem(DEMO_STORAGE_KEY, "1");
    setIsDemo(true);
    void queryClient.invalidateQueries({ queryKey: ["threads"] });
    void queryClient.invalidateQueries({ queryKey: ["matters"] });
  }, [queryClient]);

  const signOut = useCallback(async () => {
    if (typeof window !== "undefined") window.localStorage.removeItem(DEMO_STORAGE_KEY);
    setIsDemo(false);
    if (session) {
      const { error } = await supabase.auth.signOut();
      if (error) throw new Error(error.message);
    }
    void queryClient.invalidateQueries({ queryKey: ["threads"] });
    void queryClient.invalidateQueries({ queryKey: ["matters"] });
  }, [queryClient, session]);

  const value = useMemo<AuthContextValue>(
    () => ({
      user: session?.user ?? null,
      session,
      accessToken: session?.access_token ?? null,
      isDemo,
      isAuthenticated: Boolean(session?.user) || isDemo,
      loading,
      authModalOpen,
      setAuthModalOpen,
      signIn,
      signUp,
      enterDemoMode,
      signOut,
    }),
    [authModalOpen, enterDemoMode, isDemo, loading, session, signIn, signOut, signUp],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside AuthProvider");
  return ctx;
}
