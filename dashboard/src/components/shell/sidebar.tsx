"use client";

import { motion } from "framer-motion";
import { ChevronsLeft } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { BrandLockup } from "@/components/brand/brand-mark";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { useLive } from "@/lib/live";
import { useOverview } from "@/lib/queries";
import { cn } from "@/lib/utils";
import { NAV } from "./nav";

export function isActive(pathname: string, href: string) {
  return href === "/" ? pathname === "/" : pathname === href || pathname.startsWith(`${href}/`);
}

export function Sidebar({
  collapsed,
  onToggle,
  onNavigate,
  className,
}: {
  collapsed: boolean;
  onToggle?: () => void;
  onNavigate?: () => void;
  className?: string;
}) {
  const pathname = usePathname();
  const { data: overview } = useOverview();
  const live = useLive();
  // Counts beside the pages that hold work for a person; the highlighted ones need a decision.
  const badges: Record<string, number | undefined> = {
    "/leads": overview?.leads_today || undefined,
    "/approvals": overview?.awaiting_approval || undefined,
    "/gmail-outbox": overview?.gmail_drafts || undefined,
    "/inbox": overview?.inbox_count || undefined,
  };
  const urgent = new Set(["/approvals", "/inbox"]);

  return (
    <motion.aside
      animate={{ width: collapsed ? 68 : 248 }}
      transition={{ duration: 0.25, ease: [0.22, 1, 0.36, 1] }}
      className={cn(
        "flex h-full shrink-0 flex-col border-r border-sidebar-border bg-sidebar bg-[image:var(--sidebar-gradient)] text-sidebar-foreground",
        className,
      )}
      aria-label="Main navigation"
    >
      <Link href="/" onClick={onNavigate} className={cn("flex h-16 items-center px-4", collapsed && "justify-center px-0")} aria-label="Clicksone Leads overview">
        <BrandLockup live={live.connected} compact={collapsed} />
      </Link>

      <nav className="scrollbar-thin flex-1 space-y-5 overflow-y-auto px-3 py-3">
        {NAV.map((group) => (
          <div key={group.label}>
            {!collapsed && (
              <div className="px-2 pb-1.5 text-[10.5px] font-semibold uppercase tracking-[0.14em] text-sidebar-muted">
                {group.label}
              </div>
            )}
            <ul className="space-y-0.5">
              {group.items.map((item) => {
                const active = isActive(pathname, item.href);
                const badge = badges[item.href];
                const link = (
                  <Link
                    href={item.href}
                    onClick={onNavigate}
                    aria-current={active ? "page" : undefined}
                    className={cn(
                      "group relative flex h-9 items-center gap-3 rounded-lg px-2.5 text-sm font-medium transition-[background-color,color] duration-200",
                      "hover:bg-sidebar-active/70 hover:text-sidebar-strong",
                      active && "text-sidebar-strong",
                      collapsed && "justify-center px-0",
                    )}
                  >
                    {active && (
                      <motion.span
                        layoutId="nav-active"
                        className="absolute inset-0 rounded-lg bg-[linear-gradient(90deg,color-mix(in_oklch,var(--sidebar-accent)_24%,transparent),color-mix(in_oklch,var(--sidebar-accent)_6%,transparent))] ring-1 ring-inset ring-white/[0.07]"
                        transition={{ type: "spring", stiffness: 420, damping: 34 }}
                      >
                        <span className="absolute inset-y-1.5 left-0 w-[3px] rounded-full bg-sidebar-accent shadow-[0_0_12px_var(--sidebar-accent)]" />
                      </motion.span>
                    )}
                    <item.icon
                      className={cn(
                        "relative size-4 shrink-0 transition-[color,transform] duration-200 ease-out group-hover:scale-110",
                        !collapsed && "group-hover:translate-x-0.5",
                        active ? "text-sidebar-accent" : "text-sidebar-muted group-hover:text-sidebar-strong",
                      )}
                      aria-hidden
                    />
                    {!collapsed && (
                      <span className="relative truncate transition-transform duration-200 ease-out group-hover:translate-x-0.5">
                        {item.label}
                      </span>
                    )}
                    {!collapsed && badge ? (
                      <span
                        key={badge}
                        className={cn(
                          "tabular relative ml-auto animate-pop rounded-full px-1.5 text-xs font-semibold",
                          urgent.has(item.href)
                            ? "bg-sidebar-accent text-sidebar shadow-[0_0_10px_-2px_var(--sidebar-accent)]"
                            : "bg-sidebar-active text-sidebar-strong",
                        )}
                      >
                        {badge > 999 ? "999+" : badge}
                      </span>
                    ) : null}
                    {collapsed && badge && urgent.has(item.href) ? (
                      <span className="absolute right-3 top-1.5 flex size-2" aria-hidden>
                        <span className="absolute inline-flex size-full animate-ping rounded-full bg-sidebar-accent opacity-60" />
                        <span className="relative inline-flex size-2 rounded-full bg-sidebar-accent" />
                      </span>
                    ) : null}
                  </Link>
                );
                return (
                  <li key={item.href}>
                    {collapsed ? (
                      <Tooltip>
                        <TooltipTrigger asChild>{link}</TooltipTrigger>
                        <TooltipContent side="right">{item.label}</TooltipContent>
                      </Tooltip>
                    ) : (
                      link
                    )}
                  </li>
                );
              })}
            </ul>
          </div>
        ))}
      </nav>

      {onToggle && (
        <div className="border-t border-sidebar-border p-3">
          <button
            type="button"
            onClick={onToggle}
            className={cn(
              "group flex h-8 w-full items-center gap-2 rounded-lg px-2.5 text-xs font-medium text-sidebar-muted transition-colors duration-200 hover:bg-sidebar-active/70 hover:text-sidebar-strong",
              collapsed && "justify-center px-0",
            )}
            aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
          >
            <ChevronsLeft
              className={cn(
                "size-4 transition-transform duration-300 ease-out",
                collapsed ? "rotate-180 group-hover:translate-x-0.5" : "group-hover:-translate-x-0.5",
              )}
              aria-hidden
            />
            {!collapsed && <span>Collapse</span>}
            {!collapsed && <kbd className="ml-auto rounded border border-sidebar-border px-1 font-mono text-xs">[</kbd>}
          </button>
        </div>
      )}
    </motion.aside>
  );
}
