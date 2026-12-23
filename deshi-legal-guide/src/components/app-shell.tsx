import { Link, useNavigate } from "@tanstack/react-router";
import {
  BookOpen,
  Briefcase,
  FileText,
  Home,
  Languages,
  LogIn,
  LogOut,
  MessagesSquare,
  Moon,
  Sun,
  User,
} from "lucide-react";
import { useEffect, useState } from "react";

import { useAuth } from "@/components/auth-provider";
import { useLanguage } from "@/components/language-provider";
import { LexAiCrest } from "@/components/lexai-brand";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { LANGUAGES, type LanguageCode } from "@/lib/i18n";
import { cn } from "@/lib/utils";

const THEME_KEY = "nyayasahay.theme";

function ThemeToggle() {
  const [dark, setDark] = useState(false);

  useEffect(() => {
    const stored = window.localStorage.getItem(THEME_KEY);
    const isDark = stored ? stored === "dark" : false;
    setDark(isDark);
    document.documentElement.classList.toggle("dark", isDark);
  }, []);

  const toggle = () => {
    const next = !dark;
    setDark(next);
    document.documentElement.classList.toggle("dark", next);
    window.localStorage.setItem(THEME_KEY, next ? "dark" : "light");
  };

  return (
    <Button
      variant="ghost"
      size="icon"
      onClick={toggle}
      aria-label="Switch theme"
      className="rounded-lg border border-transparent hover:border-brass/40 hover:bg-accent/70"
    >
      {dark ? (
        <Sun className="size-4 text-brass" />
      ) : (
        <Moon className="size-4 text-foreground/80" />
      )}
    </Button>
  );
}

export function LanguagePicker({ className }: { className?: string }) {
  const { language, setLanguage } = useLanguage();
  return (
    <Select value={language} onValueChange={(value) => setLanguage(value as LanguageCode)}>
      <SelectTrigger
        className={cn(
          "h-9 w-[144px] rounded-lg border-border/80 bg-card/80 text-xs font-medium shadow-xs transition-colors hover:border-brass/50",
          className,
        )}
        aria-label="Language"
      >
        <div className="flex items-center gap-1.5 truncate">
          <Languages className="size-3.5 shrink-0 text-brass-foreground dark:text-brass" />
          <SelectValue />
        </div>
      </SelectTrigger>
      <SelectContent>
        {LANGUAGES.map((entry) => (
          <SelectItem key={entry.code} value={entry.code}>
            {entry.native}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
}

function AccountControl() {
  const navigate = useNavigate();
  const { user, isDemo, loading, setAuthModalOpen, signOut } = useAuth();
  if (loading) return null;
  if (!user && !isDemo) {
    return (
      <Button
        variant="outline"
        size="sm"
        className="h-9 gap-1.5 rounded-lg border-brass/50 bg-brass/10 px-3 text-xs font-semibold text-brass-foreground hover:bg-brass/25 dark:text-brass"
        onClick={() => setAuthModalOpen(true)}
      >
        <LogIn className="size-3.5" />
        <span>Sign In</span>
      </Button>
    );
  }
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button
          variant="outline"
          size="sm"
          className="h-9 max-w-[175px] gap-1.5 rounded-lg border-border/80 bg-card/80 px-2.5 text-xs font-medium"
        >
          <User className="size-3.5 shrink-0 text-brass-foreground dark:text-brass" />
          <span className="truncate">{user?.email ?? "Demo Account"}</span>
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="w-56">
        <DropdownMenuLabel className="truncate text-xs font-normal text-muted-foreground">
          {user ? user.email : "Demo Session (Local)"}
        </DropdownMenuLabel>
        <DropdownMenuSeparator />
        {isDemo && (
          <DropdownMenuItem onClick={() => setAuthModalOpen(true)}>
            <LogIn className="size-3.5" />
            Sign In / Create Account
          </DropdownMenuItem>
        )}
        <DropdownMenuItem
          className="text-destructive focus:text-destructive"
          onClick={() => {
            void signOut().then(() => navigate({ to: "/login" }));
          }}
        >
          <LogOut className="size-3.5" />
          {isDemo ? "Exit Demo" : "Sign Out"}
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

export function AppShell({
  children,
  fullHeight = false,
  hideFooter,
}: {
  children: React.ReactNode;
  fullHeight?: boolean;
  hideFooter?: boolean;
}) {
  const { t } = useLanguage();

  const items = [
    { to: "/", label: t("nav.home"), icon: Home },
    { to: "/chat", label: t("nav.chat"), icon: MessagesSquare },
    { to: "/documents", label: t("nav.documents"), icon: FileText },
    { to: "/matters", label: t("nav.matters"), icon: Briefcase },
    { to: "/library", label: t("nav.library"), icon: BookOpen },
  ] as const;

  const shouldHideFooter = hideFooter ?? fullHeight;

  return (
    <div
      className={cn(
        "flex flex-col bg-background",
        fullHeight ? "h-screen h-[100dvh] overflow-hidden" : "min-h-screen",
      )}
    >
      <header className="sticky top-0 z-40 shrink-0 border-b border-border/80 bg-background/90 backdrop-blur-md">
        <div className="mx-auto flex h-16 w-full max-w-7xl items-center gap-3 px-4 sm:px-6">
          <Link to="/" className="group flex shrink-0 items-center gap-2.5">
            <LexAiCrest className="transition-transform duration-200 group-hover:scale-[1.03]" />
            <div className="hidden sm:flex sm:flex-col">
              <span className="font-serif text-lg font-bold leading-none tracking-tight text-foreground">
                {t("app.name")}
              </span>
              <span className="mt-0.5 font-mono text-[9.5px] uppercase tracking-[0.18em] text-muted-foreground">
                Legal Intelligence
              </span>
            </div>
          </Link>

          <nav
            aria-label="Primary navigation"
            className="flex flex-1 items-center gap-1 overflow-x-auto px-1 sm:px-3"
          >
            {items.map((item) => {
              const Icon = item.icon;
              return (
                <Link
                  key={item.to}
                  to={item.to}
                  activeOptions={{ exact: item.to === "/" }}
                  activeProps={{
                    className:
                      "bg-primary text-primary-foreground shadow-xs hover:bg-primary hover:text-primary-foreground",
                  }}
                  className="inline-flex shrink-0 items-center gap-1.5 rounded-lg px-3 py-1.5 text-sm font-medium text-muted-foreground transition-all hover:bg-accent/70 hover:text-foreground"
                >
                  <Icon className="size-3.5 shrink-0" />
                  <span>{item.label}</span>
                </Link>
              );
            })}
          </nav>

          <div className="flex shrink-0 items-center gap-1.5">
            <LanguagePicker className="hidden sm:flex" />
            <AccountControl />
            <ThemeToggle />
          </div>
        </div>
      </header>

      <main className={cn("flex-1", fullHeight && "flex min-h-0 flex-col overflow-hidden")}>
        {children}
      </main>

      {!shouldHideFooter && (
        <footer className="shrink-0 border-t border-border bg-sidebar/70">
          <div className="mx-auto flex w-full max-w-7xl flex-col gap-3 px-4 py-7 text-xs text-muted-foreground sm:flex-row sm:items-center sm:justify-between sm:px-6">
            <div className="flex items-start gap-3">
              <LexAiCrest className="size-7 rounded-md" />
              <div>
                <p className="font-serif text-sm font-semibold text-foreground">{t("app.name")}</p>
                <p className="mt-0.5 max-w-2xl leading-relaxed">{t("disclaimer.short")}</p>
              </div>
            </div>
            <p className="font-mono text-[11px] text-muted-foreground/80">
              Constitution · BNS · BNSS · BSA · Central Acts
            </p>
          </div>
        </footer>
      )}
    </div>
  );
}
