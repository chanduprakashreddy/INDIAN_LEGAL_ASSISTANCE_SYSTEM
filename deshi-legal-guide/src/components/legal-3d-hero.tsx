import { useEffect, useRef, useState } from "react";

/**
 * Interactive Pseudo-3D Lady Justice Hero Visual:
 * - Displays the supplied Indian Lady Justice statue cutout (/lady-justice.webp)
 * - Smooth cursor-responsive CSS perspective tilt, parallax, and depth via
 *   requestAnimationFrame + direct DOM transform updates (zero React re-renders per frame)
 * - Respects touch devices (no jitter while scrolling) and prefers-reduced-motion
 */
export function Legal3DHeroScene() {
  const containerRef = useRef<HTMLDivElement>(null);
  const statueStageRef = useRef<HTMLDivElement>(null);
  const haloRef = useRef<SVGSVGElement>(null);
  const glowRef = useRef<HTMLDivElement>(null);
  const [imgError, setImgError] = useState(false);

  const targetRef = useRef({ rx: 0, ry: 0, tx: 0, ty: 0, scale: 1 });
  const currentRef = useRef({ rx: 0, ry: 0, tx: 0, ty: 0, scale: 1 });
  const rafRef = useRef<number | null>(null);
  const reducedMotionRef = useRef(false);

  useEffect(() => {
    const mq = window.matchMedia("(prefers-reduced-motion: reduce)");
    reducedMotionRef.current = mq.matches;
    const onChange = (event: MediaQueryListEvent) => {
      reducedMotionRef.current = event.matches;
      if (event.matches) {
        targetRef.current = { rx: 0, ry: 0, tx: 0, ty: 0, scale: 1 };
        currentRef.current = { rx: 0, ry: 0, tx: 0, ty: 0, scale: 1 };
        if (statueStageRef.current) {
          statueStageRef.current.style.transform =
            "translate3d(0px, 0px, 0px) rotateX(0deg) rotateY(0deg) scale(1)";
        }
        if (haloRef.current) {
          haloRef.current.style.transform = "translate3d(0px, 0px, 0px)";
        }
        if (glowRef.current) {
          glowRef.current.style.transform = "translate3d(0px, 0px, 0px)";
        }
      }
    };
    mq.addEventListener("change", onChange);
    return () => {
      mq.removeEventListener("change", onChange);
      if (rafRef.current !== null) cancelAnimationFrame(rafRef.current);
    };
  }, []);

  const startLoop = () => {
    if (rafRef.current !== null) return;
    const step = () => {
      const c = currentRef.current;
      const t = targetRef.current;
      const ease = 0.12;

      c.rx += (t.rx - c.rx) * ease;
      c.ry += (t.ry - c.ry) * ease;
      c.tx += (t.tx - c.tx) * ease;
      c.ty += (t.ty - c.ty) * ease;
      c.scale += (t.scale - c.scale) * ease;

      if (statueStageRef.current) {
        statueStageRef.current.style.transform = `translate3d(${c.tx.toFixed(2)}px, ${c.ty.toFixed(2)}px, 0px) rotateX(${c.rx.toFixed(2)}deg) rotateY(${c.ry.toFixed(2)}deg) scale(${c.scale.toFixed(4)})`;
      }
      if (haloRef.current) {
        haloRef.current.style.transform = `translate3d(${(-c.tx * 0.45).toFixed(2)}px, ${(-c.ty * 0.45).toFixed(2)}px, 0px)`;
      }
      if (glowRef.current) {
        glowRef.current.style.transform = `translate3d(${(c.tx * 0.8).toFixed(2)}px, ${(c.ty * 0.8).toFixed(2)}px, 0px)`;
      }

      const settled =
        Math.abs(t.rx - c.rx) < 0.02 &&
        Math.abs(t.ry - c.ry) < 0.02 &&
        Math.abs(t.tx - c.tx) < 0.05 &&
        Math.abs(t.ty - c.ty) < 0.05 &&
        Math.abs(t.scale - c.scale) < 0.001;

      if (settled) {
        rafRef.current = null;
        return;
      }
      rafRef.current = requestAnimationFrame(step);
    };
    rafRef.current = requestAnimationFrame(step);
  };

  const handlePointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    if (reducedMotionRef.current || e.pointerType !== "mouse") return;
    const rect = containerRef.current?.getBoundingClientRect();
    if (!rect || rect.width === 0 || rect.height === 0) return;
    const nx = Math.max(-0.5, Math.min(0.5, (e.clientX - rect.left) / rect.width - 0.5));
    const ny = Math.max(-0.5, Math.min(0.5, (e.clientY - rect.top) / rect.height - 0.5));

    targetRef.current = {
      rx: -ny * 14, // subtle upward/downward tilt (±7 deg)
      ry: nx * 18, // subtle left/right tilt (±9 deg)
      tx: nx * 22, // controlled horizontal parallax (±11 px)
      ty: ny * 16, // controlled vertical parallax (±8 px)
      scale: 1.025,
    };
    startLoop();
  };

  const handlePointerLeave = () => {
    targetRef.current = { rx: 0, ry: 0, tx: 0, ty: 0, scale: 1 };
    startLoop();
  };

  return (
    <div
      ref={containerRef}
      onPointerMove={handlePointerMove}
      onPointerLeave={handlePointerLeave}
      className="relative flex min-h-[380px] w-full items-center justify-center select-none sm:min-h-[460px] lg:min-h-[510px]"
      style={{ perspective: "1200px" }}
      aria-label="Interactive Lady Justice statue representing Indian law and impartial justice"
    >
      {/* Ambient chamber glow (subtle parallax layer) */}
      <div
        ref={glowRef}
        className="pointer-events-none absolute inset-4 rounded-full blur-3xl will-change-transform"
        style={{
          background:
            "radial-gradient(circle at 52% 46%, rgba(197, 164, 109, 0.28), rgba(45, 78, 134, 0.16) 52%, transparent 76%)",
        }}
      />

      {/* Architectural columns backdrop */}
      <div className="pointer-events-none absolute inset-x-6 bottom-6 top-8 flex items-end justify-between opacity-20">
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

      {/* Subtle geometric 24-ray halo ring behind statue */}
      <svg
        ref={haloRef}
        viewBox="0 0 240 240"
        aria-hidden="true"
        className="pointer-events-none absolute size-[310px] text-[#C5A46D]/22 will-change-transform sm:size-[390px]"
      >
        <g className="animate-spin-subtle origin-center" style={{ transformOrigin: "120px 120px" }}>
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
              <line
                key={i}
                x1={x1}
                y1={y1}
                x2={x2}
                y2={y2}
                stroke="currentColor"
                strokeWidth="0.9"
              />
            );
          })}
        </g>
      </svg>

      {/* Main Cursor-Responsive Lady Justice Statue Stage */}
      <div
        ref={statueStageRef}
        className="relative flex h-[380px] w-full max-w-[360px] items-end justify-center will-change-transform sm:h-[450px] sm:max-w-[400px] lg:h-[495px] lg:max-w-[430px]"
        style={{
          transformStyle: "preserve-3d",
          transformOrigin: "center 55%",
          transform: "translate3d(0px, 0px, 0px) rotateX(0deg) rotateY(0deg) scale(1)",
        }}
      >
        {/* Grounded pedestal shadow + subtle antique gold rim */}
        <div
          className="pointer-events-none absolute bottom-1 left-1/2 h-8 w-52 -translate-x-1/2 rounded-full blur-xl"
          style={{
            background:
              "radial-gradient(ellipse at center, rgba(197, 164, 109, 0.34), rgba(0, 0, 0, 0.65) 60%, transparent 100%)",
          }}
        />
        <div
          className="pointer-events-none absolute bottom-2 left-1/2 h-[2px] w-44 -translate-x-1/2 rounded-full opacity-65"
          style={{
            background:
              "linear-gradient(90deg, transparent, rgba(197, 164, 109, 0.78), transparent)",
          }}
        />

        {!imgError ? (
          <img
            src="/lady-justice.webp"
            alt="Statue of Lady Justice holding balanced scales and the Constitution of India"
            draggable={false}
            decoding="async"
            loading="eager"
            onError={() => setImgError(true)}
            className="pointer-events-none relative z-10 h-full w-auto max-w-full object-contain object-bottom"
            style={{
              filter:
                "drop-shadow(0 26px 38px rgba(3, 7, 18, 0.78)) drop-shadow(0 0 28px rgba(197, 164, 109, 0.16)) contrast(1.04) brightness(0.99)",
              WebkitMaskImage:
                "linear-gradient(to bottom, #000 0%, #000 94%, transparent 100%)",
              maskImage: "linear-gradient(to bottom, #000 0%, #000 94%, transparent 100%)",
            }}
          />
        ) : (
          <div className="relative z-10 flex h-64 w-56 flex-col items-center justify-center rounded-2xl border border-[#C5A46D]/35 bg-[#111C2E]/80 p-6 text-center text-[#A9B8C9]">
            <p className="font-serif text-base font-semibold text-[#F5F2EB]">LexAI</p>
            <p className="mt-1 text-xs">Lady Justice visual unavailable</p>
          </div>
        )}
      </div>
    </div>
  );
}
