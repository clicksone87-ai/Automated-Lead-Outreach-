"use client";

import type { LucideIcon } from "lucide-react";
import { cn } from "@/lib/utils";
import { CountUp } from "./count-up";
import { Panel } from "./panel";

export function StatCard({
  label,
  value,
  hint,
  icon: Icon,
  footer,
  className,
  index = 0,
}: {
  label: string;
  value: React.ReactNode;
  hint?: React.ReactNode;
  icon?: LucideIcon;
  footer?: React.ReactNode;
  className?: string;
  index?: number;
}) {
  return (
    <div data-index={index}>
      <Panel className={cn("relative flex h-full flex-col gap-3 overflow-hidden p-5", className)} as="div">
        <div className="flex items-center justify-between">
          <span className="text-sm font-medium text-muted-foreground">
            {label}
          </span>
          {Icon && (
            <Icon className="size-4 text-muted-foreground" aria-hidden />
          )}
        </div>
        <div className="tabular text-3xl font-semibold leading-none tracking-tight">
          {typeof value === "number" ? <CountUp value={value} /> : value}
        </div>
        {hint && <div className="text-xs text-muted-foreground">{hint}</div>}
        {footer && <div className="mt-auto">{footer}</div>}
      </Panel>
    </div>
  );
}
