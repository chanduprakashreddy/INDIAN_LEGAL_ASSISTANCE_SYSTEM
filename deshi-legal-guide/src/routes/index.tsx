import { Link, createFileRoute } from "@tanstack/react-router";
import {
  ArrowRight,
  BookOpen,
  Briefcase,
  FileSignature,
  Languages,
  MessagesSquare,
  ScanLine,
  ShieldCheck,
  Sparkles,
} from "lucide-react";

import { AppShell } from "@/components/app-shell";
import { useLanguage } from "@/components/language-provider";
import { Legal3DHeroScene } from "@/components/legal-3d-hero";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { LANGUAGES } from "@/lib/i18n";

export const Route = createFileRoute("/")({
  head: () => ({
    meta: [
      { title: "LexAI — Indian Legal Intelligence" },
      {
        name: "description",
        content:
          "Ask any question about Indian law and get answers cited to the Acts, draft affidavits and notices, and understand your documents in 12 Indian languages.",
      },
      { property: "og:title", content: "LexAI — Indian Legal Intelligence" },
      {
        property: "og:description",
        content:
          "Cited answers from the Constitution and Indian Acts, document drafting, and plain-language explanations of your papers.",
      },
    ],
  }),
  component: Home,
});

function Home() {
  const { t } = useLanguage();

  const features = [
    {
      icon: MessagesSquare,
      title: "Continuous Consultation",
      body: "Describe your legal situation in plain terms. Every statutory answer cites the exact Indian Act, section, or Supreme Court precedent.",
      to: "/chat",
      cta: "Open Consult",
    },
    {
      icon: FileSignature,
      title: "Draft Legal Paperwork",
      body: "Generate structured affidavits, legal notices, RTI applications, bail petitions, rent agreements, and complaints ready for PDF or Word export.",
      to: "/documents",
      cta: "Open Studio",
    },
    {
      icon: ScanLine,
      title: "Analyze Served Papers",
      body: "Upload a summons, notice, agreement, or court order for clause-by-clause extraction of obligations, dates, and potential risks.",
      to: "/documents",
      cta: "Analyze File",
    },
    {
      icon: Sparkles,
      title: "Restore & Enhance Scans",
      body: "Faint, skewed, or shadowed photographs and PDFs are analyzed first and repaired into clean, legible archival records.",
      to: "/documents",
      cta: "Restore Scan",
    },
    {
      icon: BookOpen,
      title: "Statutory Knowledge Base",
      body: "Grounded in an indexed corpus of the Constitution of India, BNS, BNSS, BSA, 28 Central Acts, Supreme Court judgments, and India Code.",
      to: "/library",
      cta: "Search Library",
    },
    {
      icon: Briefcase,
      title: "Organized Case Files",
      body: "Keep private facts, dates, and notes separated by matter so consultations open with your relevant case context attached.",
      to: "/matters",
      cta: "Manage Cases",
    },
  ] as const;

  const steps = [
    {
      num: "01",
      title: "Ask or Upload in Any Script",
      detail: `Write in English, Hindi, Telugu, or ${LANGUAGES.length} Indian languages, or attach PDFs, DOCX, and scanned pages.`,
    },
    {
      num: "02",
      title: "Statutory & Precedent Retrieval",
      detail:
        "LexAI matches exact Act sections, Supreme Court holdings, and transitional IPC-to-BNS provisions before generating.",
    },
    {
      num: "03",
      title: "Verify Sources & Export Drafts",
      detail:
        "Click inline gold citations [1] to inspect the original legal excerpt side-by-side or export formatted PDF/Word drafts.",
    },
  ];

  return (
    <AppShell>
      {/* Hero Chambers Section */}
      <section className="chamber-surface relative overflow-hidden border-b border-[#C5A46D]/20 text-[#F5F2EB]">
        <div
          className="pointer-events-none absolute inset-0 opacity-20"
          style={{
            backgroundImage:
              "linear-gradient(to right, rgba(197,164,109,0.12) 1px, transparent 1px), linear-gradient(to bottom, rgba(197,164,109,0.12) 1px, transparent 1px)",
            backgroundSize: "56px 56px",
          }}
        />
        <div className="relative mx-auto grid w-full max-w-7xl items-center gap-10 px-4 py-14 sm:px-6 lg:grid-cols-[1.15fr_0.85fr] lg:py-20">
          <div className="max-w-2xl">
            <div className="inline-flex items-center gap-2 rounded-full border border-[#C5A46D]/40 bg-[#C5A46D]/12 px-3.5 py-1 text-xs font-medium text-[#E8CF9F]">
              <ShieldCheck className="size-3.5 text-[#C5A46D]" />
              <span>Indian Statutory &amp; Judicial RAG Platform</span>
            </div>

            <h1 className="mt-6 font-serif text-4xl font-semibold leading-[1.12] tracking-tight text-[#F7F5F0] sm:text-5xl lg:text-[3.4rem]">
              Indian legal intelligence, grounded in cited statutes.
            </h1>

            <p className="mt-5 text-base leading-relaxed text-[#A9B8C9] sm:text-lg">
              {t("app.tagline")}. Research Constitutional Articles, criminal codes, and Central
              Acts, inspect scanned agreements, and draft formal legal documents across{" "}
              {LANGUAGES.length} Indian languages.
            </p>

            <div className="mt-8 flex flex-wrap items-center gap-3.5">
              <Button
                asChild
                size="lg"
                className="h-12 rounded-xl bg-[#C5A46D] px-6 text-sm font-semibold text-[#0B1220] shadow-lg transition-all hover:bg-[#D4B47D]"
              >
                <Link to="/chat" className="inline-flex items-center gap-2">
                  <span>{t("cta.start")}</span>
                  <ArrowRight className="size-4" />
                </Link>
              </Button>
              <Button
                asChild
                size="lg"
                variant="outline"
                className="h-12 rounded-xl border-[#C5A46D]/45 bg-[#111C2E]/70 px-6 text-sm font-medium text-[#F5F2EB] hover:bg-[#1B2B45] hover:text-white"
              >
                <Link to="/documents">{t("cta.documents")}</Link>
              </Button>
            </div>

            <div className="mt-9 grid grid-cols-2 gap-3 border-t border-[#C5A46D]/20 pt-6 sm:grid-cols-3">
              <div>
                <p className="font-mono text-xs uppercase tracking-wider text-[#C5A46D]">
                  Statutes
                </p>
                <p className="mt-1 text-sm font-medium text-[#F5F2EB]">
                  Constitution, BNS, BNSS, BSA &amp; 28 Central Acts
                </p>
              </div>
              <div>
                <p className="font-mono text-xs uppercase tracking-wider text-[#C5A46D]">
                  Languages
                </p>
                <p className="mt-1 flex items-center gap-1.5 text-sm font-medium text-[#F5F2EB]">
                  <Languages className="size-3.5 text-[#C5A46D]" />
                  <span>{LANGUAGES.length} Indian Scripts Supported</span>
                </p>
              </div>
              <div className="col-span-2 sm:col-span-1">
                <p className="font-mono text-xs uppercase tracking-wider text-[#C5A46D]">
                  Documents
                </p>
                <p className="mt-1 text-sm font-medium text-[#F5F2EB]">
                  Restore, Analyze, Verify &amp; Compare
                </p>
              </div>
            </div>
          </div>

          <Legal3DHeroScene />
        </div>
      </section>

      {/* Workflow Strip */}
      <section className="border-b border-border bg-card/70">
        <div className="mx-auto grid w-full max-w-7xl gap-6 px-4 py-10 sm:grid-cols-3 sm:px-6">
          {steps.map((step) => (
            <div key={step.num} className="flex gap-4">
              <span className="flex size-9 shrink-0 items-center justify-center rounded-lg border border-brass/40 bg-brass/15 font-mono text-xs font-semibold text-brass-foreground dark:text-brass">
                {step.num}
              </span>
              <div>
                <h2 className="font-serif text-base font-semibold text-foreground">{step.title}</h2>
                <p className="mt-1 text-xs leading-relaxed text-muted-foreground">{step.detail}</p>
              </div>
            </div>
          ))}
        </div>
      </section>

      {/* Capabilities Chambers Grid */}
      <section className="paper mx-auto w-full max-w-7xl px-4 py-14 sm:px-6">
        <div className="max-w-2xl">
          <p className="font-mono text-xs uppercase tracking-[0.2em] text-brass-foreground dark:text-brass">
            Platform Modules
          </p>
          <h2 className="mt-2 font-serif text-2xl font-semibold sm:text-3xl">
            Integrated workspace for Indian legal research &amp; paperwork
          </h2>
        </div>

        <div className="mt-8 grid gap-5 sm:grid-cols-2 lg:grid-cols-3">
          {features.map((feature) => (
            <Link key={feature.title} to={feature.to} className="group block focus:outline-none">
              <Card className="relative h-full overflow-hidden border-border/80 bg-card/95 transition-all duration-200 group-hover:-translate-y-0.5 group-hover:border-brass/60 group-hover:shadow-md group-focus-visible:ring-2 group-focus-visible:ring-ring">
                <div className="h-0.5 w-full bg-gradient-to-r from-brass/70 via-brass/25 to-transparent" />
                <CardHeader className="pb-2">
                  <div className="flex items-center justify-between">
                    <span className="flex size-10 items-center justify-center rounded-lg border border-border bg-secondary/70 text-primary transition-colors group-hover:border-brass/40 group-hover:bg-brass/15">
                      <feature.icon className="size-5" />
                    </span>
                    <span className="inline-flex items-center gap-1 text-xs font-medium text-muted-foreground transition-colors group-hover:text-foreground">
                      {feature.cta}
                      <ArrowRight className="size-3 transition-transform group-hover:translate-x-0.5" />
                    </span>
                  </div>
                  <CardTitle className="mt-4 font-serif text-lg">{feature.title}</CardTitle>
                </CardHeader>
                <CardContent className="text-sm leading-relaxed text-muted-foreground">
                  {feature.body}
                </CardContent>
              </Card>
            </Link>
          ))}
        </div>
      </section>

      {/* Responsible Guidance Panel */}
      <section className="border-t border-border bg-muted/40">
        <div className="mx-auto w-full max-w-7xl px-4 py-12 sm:px-6">
          <div className="rounded-xl border border-brass/40 bg-card p-6 shadow-xs sm:p-8">
            <div className="flex flex-col gap-4 sm:flex-row sm:items-start">
              <span className="flex size-10 shrink-0 items-center justify-center rounded-lg bg-brass/15 text-brass-foreground dark:text-brass">
                <ShieldCheck className="size-5" />
              </span>
              <div>
                <h2 className="font-serif text-lg font-semibold text-foreground">
                  Responsible legal information charter
                </h2>
                <p className="mt-2 max-w-4xl text-sm leading-relaxed text-muted-foreground">
                  LexAI provides informational legal research grounded in Indian statutes and
                  indexed judicial records. It is not a substitute for representation by a licensed
                  advocate, cannot appear in court, and does not certify legal documents. Always
                  verify limitation dates and sections before relying on any draft, and avoid
                  entering Aadhaar numbers, passwords, or banking credentials.
                </p>
              </div>
            </div>
          </div>
        </div>
      </section>
    </AppShell>
  );
}
