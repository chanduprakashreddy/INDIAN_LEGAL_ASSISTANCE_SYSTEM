import { BookOpen, CheckCircle2, Languages, Scale, ShieldCheck } from "lucide-react";
import { useState } from "react";

/**
 * Interactive 3D Sculptural Indian Legal Visual:
 * - Architectural column colonnade silhouette (inspired by Indian high-court architecture)
 * - Stylized 24-spoke geometric Dharma-inspired brass compass ring (non-emblem)
 * - Layered 3D Constitutional Statute Volume stack with gilt foil pages
 * - Floating glassmorphic RAG citation & multilingual planes in real Z-space
 */
export function Legal3DHeroScene() {
  const [tilt, setTilt] = useState({ x: -4, y: 6 });

  const handleMove = (e: React.PointerEvent<HTMLDivElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    const nx = (e.clientX - rect.left) / rect.width - 0.5;
    const ny = (e.clientY - rect.top) / rect.height - 0.5;
    setTilt({
      x: Number((-ny * 10).toFixed(2)),
      y: Number((nx * 12).toFixed(2)),
    });
  };

  const resetTilt = () => setTilt({ x: -4, y: 6 });

  return (
    <div
      onPointerMove={handleMove}
      onPointerLeave={resetTilt}
      className="relative flex min-h-[380px] w-full items-center justify-center select-none sm:min-h-[460px]"
      style={{ perspective: "1250px" }}
      aria-label="Interactive 3D illustration representing Indian statutes and AI legal research"
    >
      {/* Ambient chamber glow */}
      <div
        className="pointer-events-none absolute inset-4 rounded-full blur-3xl"
        style={{
          background:
            "radial-gradient(circle at 50% 48%, rgba(197, 164, 109, 0.22), rgba(37, 68, 120, 0.14) 55%, transparent 78%)",
        }}
      />

      {/* Architectural columns backdrop */}
      <div className="pointer-events-none absolute inset-x-6 bottom-6 top-8 flex items-end justify-between opacity-25">
        {[0, 1, 2, 3].map((col) => (
          <div
            key={col}
            className="h-[78%] w-7 rounded-t-sm border-x border-t border-[#C5A46D]/25"
            style={{
              background:
                "repeating-linear-gradient(90deg, rgba(197,164,109,0.10) 0px, rgba(197,164,109,0.10) 2px, rgba(17,28,46,0.5) 2px, rgba(17,28,46,0.5) 6px)",
            }}
          />
        ))}
      </div>

      {/* Subtle geometric 24-ray halo ring (pure architectural geometry, not an official emblem) */}
      <svg
        viewBox="0 0 240 240"
        aria-hidden="true"
        className="animate-spin-subtle pointer-events-none absolute size-[310px] text-[#C5A46D]/20 sm:size-[360px]"
      >
        <circle
          cx="120"
          cy="120"
          r="110"
          fill="none"
          stroke="currentColor"
          strokeWidth="1"
          strokeDasharray="4 6"
        />
        <circle cx="120" cy="120" r="88" fill="none" stroke="currentColor" strokeWidth="0.8" />
        {Array.from({ length: 24 }).map((_, i) => {
          const angle = (i * 15 * Math.PI) / 180;
          const x1 = 120 + Math.cos(angle) * 88;
          const y1 = 120 + Math.sin(angle) * 88;
          const x2 = 120 + Math.cos(angle) * 104;
          const y2 = 120 + Math.sin(angle) * 104;
          return (
            <line key={i} x1={x1} y1={y1} x2={x2} y2={y2} stroke="currentColor" strokeWidth="0.9" />
          );
        })}
      </svg>

      {/* Main 3D Interactive Stage */}
      <div
        className="relative h-[320px] w-[300px] transition-transform duration-300 ease-out sm:h-[360px] sm:w-[360px]"
        style={{
          transformStyle: "preserve-3d",
          transform: `rotateX(${tilt.x}deg) rotateY(${tilt.y}deg)`,
        }}
      >
        {/* Base Pedestal Shadow */}
        <div
          className="absolute bottom-2 left-1/2 h-10 w-64 -translate-x-1/2 rounded-full bg-black/55 blur-xl"
          style={{ transform: "translateZ(-40px) rotateX(75deg)" }}
        />

        {/* Layer 1: Bottom Statutory Tome (Central Acts & SC Archive) */}
        <div
          className="absolute bottom-9 left-1/2 w-[252px] -translate-x-1/2 rounded-lg border border-[#C5A46D]/35 bg-gradient-to-br from-[#182742] to-[#0D1627] p-3.5 shadow-2xl sm:w-[276px]"
          style={{
            transform: "translateZ(10px) rotateX(10deg)",
            boxShadow: "0 16px 0 #09101D, 0 24px 40px rgba(0,0,0,0.65)",
          }}
        >
          <div className="flex items-center justify-between border-b border-[#C5A46D]/25 pb-2">
            <span className="font-mono text-[10px] tracking-[0.18em] text-[#C5A46D] uppercase">
              28 Central Acts · Case Law
            </span>
            <span className="h-1.5 w-8 rounded-full bg-[#C5A46D]/50" />
          </div>
          <div className="mt-2.5 flex items-center justify-between text-[11px] text-[#A9B8C9]">
            <span>Contract · NI · Arbitration · DPDP</span>
            <BookOpen className="size-3.5 text-[#C5A46D]" />
          </div>
        </div>

        {/* Layer 2: Middle Criminal Code Trio (BNS · BNSS · BSA 2023) */}
        <div
          className="absolute bottom-[106px] left-1/2 w-[238px] -translate-x-1/2 rounded-lg border border-[#C5A46D]/45 bg-gradient-to-br from-[#1C2D4D] to-[#111C2E] p-3.5 shadow-2xl sm:w-[260px]"
          style={{
            transform: "translateZ(34px) rotateX(6deg)",
            boxShadow: "0 12px 0 #0B1322, 0 22px 35px rgba(0,0,0,0.55)",
          }}
        >
          <div className="flex items-center justify-between">
            <span className="font-serif text-xs font-semibold tracking-wide text-[#F5F2EB]">
              BNS · BNSS · BSA, 2023
            </span>
            <span className="rounded bg-[#C5A46D]/20 px-1.5 py-0.5 font-mono text-[10px] text-[#E4C892]">
              IPC Crosswalk
            </span>
          </div>
          <div className="mt-2 h-1 w-full overflow-hidden rounded-full bg-[#0B1220]">
            <div className="h-full w-4/5 rounded-full bg-gradient-to-r from-[#C5A46D] to-[#E6CA95]" />
          </div>
        </div>

        {/* Layer 3: Upright Constitutional Codex Hero Volume */}
        <div
          className="absolute left-1/2 top-7 w-[224px] -translate-x-1/2 rounded-xl border border-[#C5A46D]/65 bg-gradient-to-b from-[#162540] via-[#111C2E] to-[#0A111F] p-5 shadow-2xl sm:w-[244px]"
          style={{
            transform: "translateZ(62px)",
            boxShadow: "inset 5px 0 0 rgba(197, 164, 109, 0.55), 0 26px 50px rgba(4, 8, 18, 0.72)",
          }}
        >
          <div className="flex items-center justify-between">
            <div className="flex size-8 items-center justify-center rounded-lg border border-[#C5A46D]/40 bg-[#C5A46D]/15 text-[#E4C892]">
              <Scale className="size-4" />
            </div>
            <span className="font-mono text-[10px] tracking-widest text-[#C5A46D] uppercase">
              Part III · Art. 14–32
            </span>
          </div>
          <div className="mt-4">
            <p className="font-mono text-[10px] tracking-[0.2em] text-[#A9B8C9] uppercase">
              LexAI Statutory Core
            </p>
            <h3 className="mt-1 font-serif text-lg font-semibold leading-snug text-[#F5F2EB]">
              Constitution of India
            </h3>
            <p className="mt-1.5 text-xs leading-relaxed text-[#A9B8C9]">
              Verified statutory passages linked directly to every answer.
            </p>
          </div>
          <div className="mt-4 flex items-center gap-1.5 border-t border-[#C5A46D]/20 pt-3 text-[11px] font-medium text-[#E4C892]">
            <ShieldCheck className="size-3.5" />
            <span>Exact Section Lookup</span>
          </div>
        </div>

        {/* Floating Satellite Card A (Top-Right): Citation Grounded */}
        <div
          className="animate-float-slow absolute -right-2 top-3 hidden w-44 rounded-lg border border-[#C5A46D]/40 bg-[#F7F5F0]/95 p-2.5 text-[#172238] shadow-xl backdrop-blur sm:block"
          style={{ transform: "translateZ(92px)" }}
        >
          <div className="flex items-center gap-1.5 text-[11px] font-semibold text-[#111C2E]">
            <CheckCircle2 className="size-3.5 text-emerald-700" />
            <span>BNS Section 103 [1]</span>
          </div>
          <p className="mt-1 text-[10px] leading-snug text-[#51607A]">
            Inline clickable statutory citation verified in corpus
          </p>
        </div>

        {/* Floating Satellite Card B (Bottom-Left): Multilingual Intelligence */}
        <div
          className="animate-float-delayed absolute -left-3 bottom-20 hidden w-44 rounded-lg border border-[#C5A46D]/35 bg-[#111C2E]/95 p-2.5 text-[#F5F2EB] shadow-xl backdrop-blur sm:block"
          style={{ transform: "translateZ(88px)" }}
        >
          <div className="flex items-center gap-1.5 text-[11px] font-semibold text-[#E4C892]">
            <Languages className="size-3.5" />
            <span>English · हिन्दी · తెలుగు</span>
          </div>
          <p className="mt-1 text-[10px] leading-snug text-[#A9B8C9]">
            Multilingual Indian script search &amp; 12-language answers
          </p>
        </div>
      </div>
    </div>
  );
}
