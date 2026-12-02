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
    <div data-index={index} className="group h-full">
      <Panel
        className={cn(
          "relative flex h-full flex-col gap-3 overflow-hidden p-5 transition-[transform,box-shadow,border-color] duration-300 ease-out",
          "hover:-translate-y-0.5 hover:border-primary/30",
          // A brand hairline slides in along the top edge on hover.
          "before:absolute before:inset-x-0 before:top-0 before:h-[2px] before:origin-left before:scale-x-0 before:bg-[image:var(--brand-gradient)] before:transition-transform before:duration-500 before:ease-out hover:before:scale-x-100",
          className,
        )}
        as="div"
      >
        <div className="flex items-center justify-between">
          <span className="text-sm font-medium text-muted-foreground">
            {label}
          </span>
          {Icon && (
            <span className="grid size-8 place-items-center rounded-lg bg-primary-soft text-primary-soft-foreground transition-transform duration-300 ease-[var(--ease-spring)] group-hover:-rotate-6 group-hover:scale-110">
              <Icon className="size-4" aria-hidden />
            </span>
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
