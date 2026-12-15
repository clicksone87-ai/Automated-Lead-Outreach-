"use client";

import Image from "next/image";
import { cn } from "@/lib/utils";

/**
 * Clicksone Leads mark: a signal reaching out from the corner to a found lead, on the solid
 * accent. `live` animates the signal while work is running (honours reduced motion via CSS).
 */
export function BrandMark({ className, live = false, title = "Clicksone Leads" }: { className?: string; live?: boolean; title?: string }) {
  return (
    <svg viewBox="0 0 32 32" className={cn("brand-mark", live && "is-live", className)} role="img" aria-label={title}>
      <rect width="32" height="32" rx="8" fill="var(--primary)" />
      <g fill="none" stroke="var(--primary-foreground)" strokeLinecap="round">
        <path className="bm-ring bm-ring-1" d="M8.5 16.5a7 7 0 0 1 7 7" strokeWidth="2.4" opacity="0.95" />
        <path className="bm-ring bm-ring-2" d="M8.5 10.5a13 13 0 0 1 13 13" strokeWidth="2.4" opacity="0.6" />
      </g>
      <circle cx="8.5" cy="23.5" r="2.4" fill="var(--primary-foreground)" />
      <circle className="bm-lead" cx="22.5" cy="9.5" r="2.7" fill="var(--primary-foreground)" />
    </svg>
  );
}

/** Wordmark lockup: mark + name. */
export function BrandLockup({ live = false, compact = false }: { live?: boolean; compact?: boolean }) {
  return (
    <div className="flex min-w-0 items-center gap-3">
      <Image src="/clicksone.png" alt="ClicksOne" width={36} height={36} unoptimized className={cn("size-9 rounded-lg bg-white p-1", live && "ring-1 ring-primary/30")} />
      {!compact && (
        <div className="min-w-0 leading-tight">
          <div className="truncate text-[15px] font-semibold tracking-tight text-sidebar-strong">ClicksOne Leads</div>
          <div className="truncate text-xs text-sidebar-muted">Find, prepare, reach out</div>
        </div>
      )}
    </div>
  );
}
