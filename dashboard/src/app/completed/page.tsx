"use client";

import { CheckCircle2, ExternalLink, Mail, MessageSquare, Search } from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import { PageHeader } from "@/components/common/page-header";
import { Panel } from "@/components/common/panel";
import { EmptyState, ErrorState, RowsSkeleton } from "@/components/common/states";
import { ServiceChips } from "@/components/leads/lead-bits";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { countryName, dateTime, titleCase } from "@/lib/format";
import { type CompletedRow, type SentItem, useCompleted } from "@/lib/lifecycle";
import { leadStatus } from "@/lib/status";

const PAGE_SIZE = 20;

function safeHref(url: string | null): string | null {
  if (!url) return null;
  try {
    const parsed = new URL(url);
    return parsed.protocol === "http:" || parsed.protocol === "https:" ? parsed.toString() : null;
  } catch {
    return null;
  }
}

function SentEntry({ item }: { item: SentItem }) {
  const Icon = item.kind === "email" ? Mail : MessageSquare;
  const how = item.kind === "email" ? (item.follow_up_number > 0 ? `Follow-up ${item.follow_up_number} by Gmail` : "Email by Gmail") : `By hand (${titleCase(item.channel)})`;
  const link = safeHref(item.to);
  return (
    <li className="flex gap-3">
      <Icon className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-hidden />
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-baseline gap-x-2 text-sm">
          <span className="font-medium">{how}</span>
          <span className="tabular text-muted-foreground">{dateTime(item.sent_at)}</span>
        </div>
        {item.to && (
          <div className="truncate text-xs text-muted-foreground">
            To{" "}
            {link ? (
              <a href={link} target="_blank" rel="noopener noreferrer nofollow" className="underline-offset-2 hover:text-foreground hover:underline">{item.to}</a>
            ) : (
              item.to
            )}
            {item.by && <> · marked by {item.by}</>}
          </div>
        )}
        {item.subject && <div className="mt-1 text-sm">{item.subject}</div>}
        {item.text && (
          <details className="group mt-1">
            <summary className="cursor-pointer text-xs font-medium text-primary hover:underline">Show what was sent</summary>
            <p className="mt-2 whitespace-pre-wrap rounded-md border bg-surface-sunken p-3 text-sm leading-relaxed">{item.text}</p>
          </details>
        )}
      </div>
    </li>
  );
}

function CompletedCard({ row }: { row: CompletedRow }) {
  const status = leadStatus(row.status);
  const source = safeHref(row.source_url);
  return (
    <Panel className="p-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <Link href={`/leads/${row.id}`} className="text-base font-semibold hover:underline">
            {row.business_name ?? row.title ?? "Untitled lead"}
          </Link>
          <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
            <span>{status.label}</span>
            <span>{countryName(row.country)}</span>
            <span>{titleCase(row.source)}</span>
            {source && (
              <a href={source} target="_blank" rel="noopener noreferrer nofollow" className="inline-flex items-center gap-1 hover:text-foreground">
                Source <ExternalLink className="size-3" aria-hidden />
              </a>
            )}
          </div>
        </div>
        <ServiceChips services={row.service_needed} />
      </div>
      {row.sent.length > 0 ? (
        <ol className="mt-4 space-y-3 border-t pt-4">
          {row.sent.map((item) => (
            <SentEntry key={`${item.kind}-${item.sent_at}-${item.follow_up_number}`} item={item} />
          ))}
        </ol>
      ) : (
        <p className="mt-4 border-t pt-4 text-sm text-muted-foreground">No send recorded for this lead.</p>
      )}
      {row.replies.length > 0 && (
        <div className="mt-4 border-t pt-4">
          <h3 className="text-sm font-semibold">Replies</h3>
          <ul className="mt-2 space-y-2">
            {row.replies.map((r) => (
              <li key={r.received_at} className="text-sm">
                <span className="tabular text-muted-foreground">{dateTime(r.received_at)}</span> · {r.from_email}
                {r.classification && <span className="text-muted-foreground"> · {titleCase(r.classification)}</span>}
                {r.subject && <div className="text-muted-foreground">{r.subject}</div>}
              </li>
            ))}
          </ul>
        </div>
      )}
    </Panel>
  );
}

function CompletedView() {
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const page = Number(params.get("page") ?? 1);
  const q = params.get("q") ?? undefined;
  const [search, setSearch] = useState(q ?? "");

  const setParam = (updates: Record<string, string | undefined>) => {
    const next = new URLSearchParams(params.toString());
    Object.entries(updates).forEach(([k, v]) => (v ? next.set(k, v) : next.delete(k)));
    if (!("page" in updates)) next.delete("page");
    router.replace(`${pathname}?${next.toString()}`, { scroll: false });
  };

  useEffect(() => {
    const t = setTimeout(() => {
      if ((q ?? "") !== search) setParam({ q: search || undefined });
    }, 300);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [search]);

  const { data, isLoading, isError, error, refetch } = useCompleted({ q, page, page_size: PAGE_SIZE });
  const pages = data ? Math.max(1, Math.ceil(data.total / PAGE_SIZE)) : 1;

  return (
    <>
      <PageHeader
        title="Completed"
        description="Every lead you have reached, with what was sent, when and how. Leads move here when you mark the email or message as sent."
      />
      <div className="relative mb-4 w-full sm:w-72">
        <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden />
        <Input value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Search by business or title" className="h-9 bg-surface-raised pl-9" aria-label="Search completed leads" />
      </div>
      {isError ? (
        <ErrorState error={error} onRetry={() => refetch()} />
      ) : isLoading || !data ? (
        <RowsSkeleton rows={6} />
      ) : data.items.length === 0 ? (
        <EmptyState icon={CheckCircle2} title="Nothing completed yet" description="When you send an email from Gmail or a message by hand and mark it as sent, the lead and its history appear here." />
      ) : (
        <>
          <p className="tabular mb-3 text-sm text-muted-foreground">{data.total} completed leads</p>
          <div className="space-y-4">
            {data.items.map((row) => (
              <CompletedCard key={row.id} row={row} />
            ))}
          </div>
          {pages > 1 && (
            <div className="mt-6 flex items-center justify-between">
              <Button variant="outline" size="sm" disabled={page <= 1} onClick={() => setParam({ page: String(page - 1) })}>Previous</Button>
              <span className="tabular text-sm text-muted-foreground">Page {page} of {pages}</span>
              <Button variant="outline" size="sm" disabled={page >= pages} onClick={() => setParam({ page: String(page + 1) })}>Next</Button>
            </div>
          )}
        </>
      )}
    </>
  );
}

export default function CompletedPage() {
  return (
    <Suspense fallback={<RowsSkeleton rows={6} />}>
      <CompletedView />
    </Suspense>
  );
}
