"use client";

import { Menu, Moon, Search, Sun } from "lucide-react";
import { useTheme } from "next-themes";
import { Button } from "@/components/ui/button";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { useLive } from "@/lib/live";
import { useHealth } from "@/lib/queries";
import { cn } from "@/lib/utils";


function HealthIndicator() {
  const { data: health, isError } = useHealth();
  const live = useLive();
  const ok = !isError && health?.status === "ok";
  const tone = isError ? "bg-destructive" : ok ? "bg-success" : "bg-warning";
  const label = isError
    ? "API unreachable"
    : !health
      ? "Checking…"
      : ok
        ? live.connected
          ? "All systems healthy · live"
          : "Healthy · reconnecting live feed"
        : `Degraded (db ${health.database ? "ok" : "down"}, redis ${health.redis ? "ok" : "down"})`;
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <div className="flex h-8 shrink-0 items-center gap-2 rounded-md px-2 text-xs font-medium text-muted-foreground" role="status" aria-label={label}>
          <span className="relative flex size-2">
            {ok && live.connected && (
              <span className={cn("absolute inline-flex size-full animate-ping rounded-full opacity-60", tone)} />
            )}
            <span className={cn("relative inline-flex size-2 rounded-full", tone)} />
          </span>
          <span className="hidden md:inline">{isError ? "Offline" : ok ? "Healthy" : "Degraded"}</span>
        </div>
      </TooltipTrigger>
      <TooltipContent>
        <div className="space-y-0.5">
          <div>{label}</div>
          {health && health.integrations_missing > 0 && (
            <div className="text-muted-foreground">{health.integrations_missing} integrations need API keys</div>
          )}
        </div>
      </TooltipContent>
    </Tooltip>
  );
}




export function Topbar({ onOpenSearch, onOpenMobileNav }: { onOpenSearch: () => void; onOpenMobileNav: () => void }) {
  const { resolvedTheme, setTheme } = useTheme();
  return (
    <header className="sticky top-0 z-30 flex h-16 items-center gap-2 border-b border-border/70 bg-background/75 px-4 backdrop-blur-xl backdrop-saturate-150 md:px-6">
      <Button variant="ghost" size="icon" className="md:hidden" onClick={onOpenMobileNav} aria-label="Open navigation">
        <Menu className="size-4" />
      </Button>
      <button
        type="button"
        onClick={onOpenSearch}
        className="group flex h-9 w-full min-w-0 max-w-sm cursor-pointer items-center gap-2 rounded-lg border bg-surface-raised/80 px-3 text-sm text-muted-foreground shadow-xs transition-[color,border-color,box-shadow,max-width] duration-200 ease-out hover:border-primary/40 hover:text-foreground hover:shadow-glow focus-visible:max-w-md md:hover:max-w-md"
        aria-label="Search (Ctrl+K)"
      >
        <Search className="size-3.5 transition-transform duration-200 group-hover:scale-110 group-hover:text-primary" aria-hidden />
        <span className="truncate">Search leads, pages, actions…</span>
        <kbd className="ml-auto hidden rounded border bg-background px-1.5 font-mono text-xs transition-colors group-hover:border-primary/40 group-hover:text-primary sm:inline">Ctrl K</kbd>
      </button>
      <div className="ml-auto flex shrink-0 items-center gap-1.5 sm:gap-2">
        <HealthIndicator />
        <Button
          variant="ghost"
          size="icon"
          onClick={() => setTheme(resolvedTheme === "dark" ? "light" : "dark")}
          aria-label="Toggle colour theme"
        >
          <Sun className="size-4 scale-100 rotate-0 transition-all dark:scale-0 dark:-rotate-90" />
          <Moon className="absolute size-4 scale-0 rotate-90 transition-all dark:scale-100 dark:rotate-0" />
        </Button>
      </div>
    </header>
  );
}
