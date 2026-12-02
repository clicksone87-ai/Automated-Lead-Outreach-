import { cn } from "@/lib/utils";

export function PageHeader({
  title,
  description,
  actions,
  className,
}: {
  title: string;
  description?: React.ReactNode;
  actions?: React.ReactNode;
  className?: string;
}) {
  return (
    <div className={cn("flex flex-wrap items-end justify-between gap-4 pb-6", className)}>
      <div className="min-w-0 space-y-1">
        <h1 className="font-display text-[1.75rem] font-semibold leading-tight tracking-tight text-foreground">
          {title}
          <span className="ml-2 inline-block size-2 translate-y-[-0.35em] rounded-full bg-[image:var(--brand-gradient)] align-middle" aria-hidden />
        </h1>
        {description && <p className="max-w-2xl text-sm text-muted-foreground">{description}</p>}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
}
