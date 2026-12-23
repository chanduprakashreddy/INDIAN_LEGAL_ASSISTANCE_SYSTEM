import { Link, useNavigate } from "@tanstack/react-router";
import {
  ArrowRight,
  BookOpen,
  Languages,
  Loader2,
  Lock,
  Mail,
  ShieldCheck,
  Sparkles,
} from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import { useAuth } from "@/components/auth-provider";
import { LexAiCrest } from "@/components/lexai-brand";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";

export function AuthScreen({ mode }: { mode: "login" | "signup" }) {
  const navigate = useNavigate();
  const { signIn, signUp, enterDemoMode } = useAuth();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);

  const isLogin = mode === "login";

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!email.trim() || password.length < 6) {
      toast.error("Enter a valid email and a password of at least 6 characters.");
      return;
    }
    setSubmitting(true);
    try {
      if (isLogin) {
        await signIn(email.trim(), password);
        toast.success("Welcome back to LexAI.");
        void navigate({ to: "/" });
      } else {
        const res = await signUp(email.trim(), password);
        if (res.needsConfirmation) {
          toast.success("Account created! Check your email to confirm, then sign in.");
          void navigate({ to: "/login" });
        } else {
          toast.success("Account created and signed in!");
          void navigate({ to: "/" });
        }
      }
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Authentication failed.");
    } finally {
      setSubmitting(false);
    }
  };

  const handleDemo = () => {
    enterDemoMode();
    toast.success("Entered LexAI Demo Account.");
    void navigate({ to: "/" });
  };

  return (
    <div className="grid min-h-screen bg-background lg:grid-cols-[1.05fr_0.95fr]">
      {/* Left LegalTech Showcase Panel */}
      <aside className="chamber-surface relative hidden flex-col justify-between overflow-hidden border-r border-[#C5A46D]/20 p-10 text-[#F5F2EB] lg:flex">
        <div
          className="pointer-events-none absolute inset-0 opacity-20"
          style={{
            backgroundImage:
              "linear-gradient(to right, rgba(197,164,109,0.12) 1px, transparent 1px), linear-gradient(to bottom, rgba(197,164,109,0.12) 1px, transparent 1px)",
            backgroundSize: "52px 52px",
          }}
        />
        <div className="relative flex items-center gap-3">
          <LexAiCrest className="size-10 rounded-xl" />
          <div>
            <p className="font-serif text-xl font-bold leading-none">LexAI</p>
            <p className="mt-1 font-mono text-[10px] uppercase tracking-[0.2em] text-[#C5A46D]">
              Indian Legal Intelligence
            </p>
          </div>
        </div>

        <div className="relative max-w-lg space-y-6">
          <div className="inline-flex items-center gap-2 rounded-full border border-[#C5A46D]/40 bg-[#C5A46D]/12 px-3 py-1 text-xs font-medium text-[#E8CF9F]">
            <ShieldCheck className="size-3.5 text-[#C5A46D]" />
            <span>Authenticated Legal Workspace</span>
          </div>
          <h1 className="font-serif text-4xl font-semibold leading-tight text-[#F7F5F0]">
            Indian statutory research &amp; document intelligence, built for clarity.
          </h1>
          <p className="text-sm leading-relaxed text-[#A9B8C9]">
            Sign in to save your consultations, case files, and analyzed legal documents securely in
            Supabase Postgres, or explore immediately with the Demo Account.
          </p>

          <div className="grid gap-3 pt-2">
            <div className="flex items-start gap-3 rounded-xl border border-[#C5A46D]/20 bg-[#111C2E]/70 p-3.5">
              <BookOpen className="mt-0.5 size-4 shrink-0 text-[#C5A46D]" />
              <div className="text-xs">
                <p className="font-semibold text-[#F5F2EB]">Cited Statutory Corpus</p>
                <p className="mt-0.5 text-[#A9B8C9]">
                  Constitution of India, BNS, BNSS, BSA, 28 Central Acts, and Supreme Court cases.
                </p>
              </div>
            </div>
            <div className="flex items-start gap-3 rounded-xl border border-[#C5A46D]/20 bg-[#111C2E]/70 p-3.5">
              <Languages className="mt-0.5 size-4 shrink-0 text-[#C5A46D]" />
              <div className="text-xs">
                <p className="font-semibold text-[#F5F2EB]">12 Indian Languages</p>
                <p className="mt-0.5 text-[#A9B8C9]">
                  Native Hindi, Telugu, English, and regional script search &amp; draft generation.
                </p>
              </div>
            </div>
          </div>
        </div>

        <p className="relative text-xs text-[#A9B8C9]/80">
          Informational legal guidance grounded in Indian law. Not a substitute for a licensed
          advocate.
        </p>
      </aside>

      {/* Right Auth Form Panel */}
      <main className="paper flex flex-col items-center justify-center px-4 py-10 sm:px-8">
        <div className="w-full max-w-md rounded-2xl border border-border bg-card p-6 shadow-sm sm:p-8">
          <div className="flex flex-col items-center text-center">
            <LexAiCrest className="size-11 rounded-xl" />
            <h2 className="mt-4 font-serif text-2xl font-semibold text-foreground">
              {isLogin ? "Sign in to LexAI" : "Create your LexAI account"}
            </h2>
            <p className="mt-1.5 text-xs text-muted-foreground">
              {isLogin
                ? "Access your consultations, case files, and legal document studio."
                : "Register once to sync your consultations and case files in Supabase."}
            </p>
          </div>

          <form onSubmit={(e) => void handleSubmit(e)} className="mt-6 space-y-4">
            <div className="space-y-1.5">
              <Label htmlFor="page-auth-email">Email address</Label>
              <div className="relative">
                <Mail className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
                <Input
                  id="page-auth-email"
                  type="email"
                  required
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  placeholder="you@example.com"
                  className="h-10 rounded-xl pl-9"
                />
              </div>
            </div>

            <div className="space-y-1.5">
              <Label htmlFor="page-auth-password">Password</Label>
              <div className="relative">
                <Lock className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
                <Input
                  id="page-auth-password"
                  type="password"
                  required
                  minLength={6}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder="At least 6 characters"
                  className="h-10 rounded-xl pl-9"
                />
              </div>
            </div>

            <Button type="submit" className="h-10 w-full rounded-xl" disabled={submitting}>
              {submitting ? (
                <Loader2 className="mr-2 size-4 animate-spin" />
              ) : (
                <ArrowRight className="mr-2 size-4" />
              )}
              {isLogin ? "Sign In" : "Create Account"}
            </Button>
          </form>

          {/* Divider */}
          <div className="my-5 flex items-center gap-3">
            <div className="h-px flex-1 bg-border" />
            <span className="font-mono text-[10px] uppercase tracking-widest text-muted-foreground">
              Or try instantly
            </span>
            <div className="h-px flex-1 bg-border" />
          </div>

          {/* Demo Account Access Button */}
          <Button
            type="button"
            variant="outline"
            onClick={handleDemo}
            className="h-11 w-full gap-2 rounded-xl border-brass/55 bg-brass/10 font-semibold text-brass-foreground hover:bg-brass/25 dark:text-brass"
          >
            <Sparkles className="size-4" />
            <span>Continue with Demo Account</span>
          </Button>
          <p className="mt-2 text-center text-[11px] text-muted-foreground">
            Instant access to Consult, Documents, Cases &amp; Law Library without signing up.
          </p>

          <div className="mt-6 border-t border-border pt-4 text-center text-xs text-muted-foreground">
            {isLogin ? (
              <>
                Don&apos;t have an account?{" "}
                <Link
                  to="/signup"
                  className="font-semibold text-primary hover:underline dark:text-brass"
                >
                  Create Account
                </Link>
              </>
            ) : (
              <>
                Already have an account?{" "}
                <Link
                  to="/login"
                  className="font-semibold text-primary hover:underline dark:text-brass"
                >
                  Sign In
                </Link>
              </>
            )}
          </div>
        </div>
      </main>
    </div>
  );
}
