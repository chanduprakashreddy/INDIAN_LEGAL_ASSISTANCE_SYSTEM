import { cn } from "@/lib/utils";

/** Custom geometric emblem for LexAI — fluted chamber pillar + balanced beam + neural node. */
export function LexAiCrest({ className }: { className?: string }) {
  return (
    <svg
      viewBox="0 0 36 36"
      fill="none"
      aria-hidden="true"
      className={cn("size-9 shrink-0", className)}
    >
      <defs>
        <linearGradient
          id="lexai-navy"
          x1="0"
          y1="0"
          x2="36"
          y2="36"
          gradientUnits="userSpaceOnUse"
        >
          <stop offset="0%" stopColor="#192844" />
          <stop offset="100%" stopColor="#0B1220" />
        </linearGradient>
        <linearGradient
          id="lexai-gold"
          x1="6"
          y1="6"
          x2="30"
          y2="30"
          gradientUnits="userSpaceOnUse"
        >
          <stop offset="0%" stopColor="#E4C892" />
          <stop offset="55%" stopColor="#C5A46D" />
          <stop offset="100%" stopColor="#9A7A42" />
        </linearGradient>
      </defs>
      <rect width="36" height="36" rx="9" fill="url(#lexai-navy)" />
      <rect
        x="0.75"
        y="0.75"
        width="34.5"
        height="34.5"
        rx="8.25"
        stroke="url(#lexai-gold)"
        strokeOpacity="0.45"
        strokeWidth="1.5"
      />
      {/* Top beam */}
      <path
        d="M9.5 12.25H26.5"
        stroke="url(#lexai-gold)"
        strokeWidth="1.75"
        strokeLinecap="round"
      />
      {/* Central fluted pillar */}
      <path d="M18 9.25V26.75" stroke="url(#lexai-gold)" strokeWidth="1.8" strokeLinecap="round" />
      <path
        d="M14.5 26.75H21.5"
        stroke="url(#lexai-gold)"
        strokeWidth="1.75"
        strokeLinecap="round"
      />
      {/* Left and right balanced geometric arcs */}
      <path
        d="M11 12.5L9.5 18.2C9.5 19.7 11 20.6 12.5 20.6C14 20.6 15.5 19.7 15.5 18.2L14 12.5"
        stroke="#F5F2EB"
        strokeOpacity="0.88"
        strokeWidth="1.25"
        strokeLinejoin="round"
      />
      <path
        d="M22 12.5L20.5 18.2C20.5 19.7 22 20.6 23.5 20.6C25 20.6 26.5 19.7 26.5 18.2L25 12.5"
        stroke="#F5F2EB"
        strokeOpacity="0.88"
        strokeWidth="1.25"
        strokeLinejoin="round"
      />
      {/* Subtle AI node apex */}
      <circle cx="18" cy="8.5" r="1.75" fill="#E4C892" />
    </svg>
  );
}
