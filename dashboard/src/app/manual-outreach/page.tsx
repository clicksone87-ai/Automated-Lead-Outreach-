"use client";

import { Check, Copy, ExternalLink, Inbox, SkipForward } from "lucide-react";
import { Search } from "lucide-react";
import { useEffect, useState } from "react";
import { toast } from "sonner";
import { PageHeader } from "@/components/common/page-header";
import { CardsSkeleton, EmptyState, ErrorState } from "@/components/common/states";
import { ManualSteps } from "@/components/outreach/manual-steps";
import { DraftFiles } from "@/components/outreach/draft-files";
import { MANUAL_TEAM } from "@/lib/api";
import { Button } from "@/components/ui/button";
import {
  type ManualOutreachItem,
  useConfirmContact,
  useContactFailed,
  useContactFound,
  useManualMarkSent,
  useManualOutreach,
  useManualOutreachSkip,
  usePrepareAssets,
} from "@/lib/outreach";
import { countryName } from "@/lib/format";
import { cn } from "@/lib/utils";

function safeHref(url: string | null): string | null {
  if (!url) return null;
  try {
    const parsed = new URL(url);
    return parsed.protocol === "http:" || parsed.protocol === "https:" ? parsed.toString() : null;
  } catch {
    return null;
  }
}

function CopyButton({ text, label }: { text: string; label: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <Button
      variant="outline"
      size="sm"
      onClick={async () => {
        try {
          await navigator.clipboard.writeText(text);
          setCopied(true);
          toast.success(`${label} copied`);
        } catch {
          toast.error("Could not copy the draft");
        }
      }}
    >
      {copied ? <Check className="size-3.5" /> : <Copy className="size-3.5" />}
      {copied ? "Copied" : "Copy"}
    </Button>
  );
}

const CHANNEL_LABELS: Record<string, string> = {
  platform_reply: "Reply on the post or profile",
  contact_form: "Website contact form",
  find_contact: "No contact yet: find one",
};

function DraftCard({ item }: { item: ManualOutreachItem }) {
  const skip = useManualOutreachSkip();
  const confirm = useConfirmContact();
  const failed = useContactFailed();
  const found = useContactFound();
  const prepare = usePrepareAssets();
  const sent = useManualMarkSent();
  const pending = skip.isPending || confirm.isPending || failed.isPending || found.isPending || prepare.isPending || sent.isPending;
  const href = safeHref(item.post_link);
  const drafts = [
    ["Comment", item.comment],
    ["DM", item.dm],
    ["Contact form", item.contact_form],
  ] as const;
  return (
    <article className="rounded-xl border bg-card p-4 shadow-sm">
      <header className="mb-4 flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="font-semibold">{item.business_name ?? "Manual lead"}</h2>
          <p className="text-sm text-muted-foreground">
            {[CHANNEL_LABELS[item.channel] ?? item.channel, item.social ? "Social media" : null, item.country ? countryName(item.country) : null]
              .filter(Boolean)
              .join(" · ")}
          </p>
        </div>
        {href ? (
          <a
            href={href}
            target="_blank"
            rel="noopener noreferrer nofollow"
            className="inline-flex items-center gap-1 text-sm text-primary hover:underline"
          >
            {item.channel === "find_contact" ? "Open where we found them" : "Open post"} <ExternalLink className="size-3.5" />
          </a>
        ) : null}
      </header>
      <div className="grid gap-3 md:grid-cols-3">
        {drafts.map(([label, text]) => (
          <section key={label} className="rounded-lg border p-3">
            <div className="mb-2 flex items-center justify-between">
              <span className="text-sm font-medium">{label}</span>
              {text ? <CopyButton text={text} label={label} /> : null}
            </div>
            <p className="whitespace-pre-wrap text-sm leading-relaxed">{text || "No draft"}</p>
          </section>
        ))}
      </div>
      {MANUAL_TEAM ? (
        <>
          <DraftFiles leadId={item.lead_id} files={item.attachments} note="Download the files you need for this message." />
          <Button size="sm" disabled={pending} onClick={() => sent.mutate(item.id)}>Mark as sent</Button>
        </>
      ) : (<>
      <ManualSteps
        item={item}
        pending={pending}
        onConfirm={() => confirm.mutate(item.id)}
        onContactFailed={() => failed.mutate(item.id)}
        onContactFound={(value) => found.mutate({ id: item.id, value })}
        onPrepare={(kinds) => prepare.mutate({ id: item.id, kinds })}
        onMarkSent={() => sent.mutate(item.id)}
      />
      <footer className="mt-3 flex justify-end">
        <Button variant="ghost" size="sm" onClick={() => skip.mutate(item.id)} disabled={pending}>
          <SkipForward className="size-3.5" /> Skip
        </Button>
      </footer>
      </>)}
    </article>
  );
}

const FILTERS = [
  { key: "all", label: "All", test: () => true },
  { key: "social", label: "Social media", test: (i: ManualOutreachItem) => !!i.social },
  { key: "find", label: "Find a contact", test: (i: ManualOutreachItem) => i.channel === "find_contact" },
  { key: "form", label: "Website forms", test: (i: ManualOutreachItem) => i.channel === "contact_form" },
  { key: "ready", label: "Files ready", test: (i: ManualOutreachItem) => i.attachments.length > 0 },
] as const;

const PAGE_SIZE = 100;

export default function ManualOutreachPage() {
  const [page, setPage] = useState(1);
  const [search, setSearch] = useState("");
  const [debouncedSearch, setDebouncedSearch] = useState("");
  const [filter, setFilter] = useState<(typeof FILTERS)[number]["key"]>("all");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const { data, isLoading, isError, error, refetch, isFetching } = useManualOutreach("pending", page, debouncedSearch);
  const active = FILTERS.find((f) => f.key === filter) ?? FILTERS[0];
  const items = (data?.items ?? []).filter(active.test);
  const selected = items.find((item) => item.id === selectedId) ?? items[0] ?? null;
  const pageCount = Math.max(1, Math.ceil((data?.total ?? 0) / PAGE_SIZE));

  useEffect(() => {
    const timer = window.setTimeout(() => {
      setDebouncedSearch(search.trim());
      setPage(1);
    }, 250);
    return () => window.clearTimeout(timer);
  }, [search]);

  useEffect(() => {
    if (selected && selected.id !== selectedId) setSelectedId(selected.id);
  }, [selected, selectedId]);

  return (
    <>
      <PageHeader
        title="Manual outreach"
        description={MANUAL_TEAM ? "Send the message yourself, then mark it as sent to update the shared list." : "Reach leads by hand with messages that are already written: check or find the contact, send the message, then mark it as sent. Leads with no contact you can find go to the trash."}
        actions={data ? <p className="tabular text-sm text-muted-foreground">{data.total} waiting{isFetching ? " · refreshing" : ""}</p> : null}
      />
      {isError ? (
        <ErrorState error={error} onRetry={() => refetch()} />
      ) : isLoading ? (
        <CardsSkeleton count={3} />
      ) : !data || data.total === 0 ? (
        <EmptyState icon={Inbox} title="Nothing to send by hand" description="Leads reached through a post, profile, contact form or a contact you still have to find appear here." />
      ) : (
        <>
          <label className="mb-4 flex h-10 max-w-xl items-center gap-2 rounded-md border bg-background px-3 text-muted-foreground focus-within:ring-2 focus-within:ring-ring">
            <Search className="size-4 shrink-0" aria-hidden />
            <span className="sr-only">Search businesses</span>
            <input
              value={search}
              onChange={(event) => setSearch(event.target.value)}
              placeholder="Find a business by name"
              className="min-w-0 flex-1 bg-transparent text-sm text-foreground outline-none placeholder:text-muted-foreground"
            />
          </label>
          <div role="group" aria-label="Filter" className="mb-4 flex flex-wrap gap-2">
            {FILTERS.map((f) => (
              <button
                key={f.key}
                type="button"
                aria-pressed={filter === f.key}
                onClick={() => {
                  setFilter(f.key);
                }}
                className={cn(
                  "cursor-pointer rounded-full border px-3 py-1.5 text-sm transition-colors focus-visible:outline-2 focus-visible:outline-primary",
                  filter === f.key ? "border-primary bg-primary text-primary-foreground" : "hover:bg-muted",
                )}
              >
                {f.label} <span className="tabular opacity-70">{data.items.filter(f.test).length}</span>
              </button>
            ))}
          </div>
          {items.length === 0 ? <p className="text-sm text-muted-foreground">No businesses on this page match this filter.</p> : (
            <div className="grid items-start gap-4 xl:grid-cols-[minmax(320px,0.8fr)_minmax(0,1.2fr)]">
              <div className="overflow-hidden rounded-xl border bg-card">
                <div className="max-h-[70vh] overflow-auto">
                  <table className="w-full text-sm">
                    <thead className="sticky top-0 z-10 border-b bg-surface-raised text-left text-xs text-muted-foreground">
                      <tr>
                        <th scope="col" className="px-3 py-2 font-medium">Business</th>
                        <th scope="col" className="px-3 py-2 font-medium">Next step</th>
                        <th scope="col" className="px-3 py-2"><span className="sr-only">Open</span></th>
                      </tr>
                    </thead>
                    <tbody>
                      {items.map((item) => (
                        <tr key={item.id} className={cn("border-b last:border-0", selected?.id === item.id && "bg-primary-soft/60")}>
                          <td className="max-w-[230px] px-3 py-2">
                            <div className="truncate font-medium" title={item.business_name ?? undefined}>{item.business_name ?? "Manual lead"}</div>
                            <div className="truncate text-xs text-muted-foreground">
                              {[item.country ? countryName(item.country) : null, item.services.slice(0, 2).join(", ")].filter(Boolean).join(" · ")}
                            </div>
                          </td>
                          <td className="whitespace-nowrap px-3 py-2 text-xs text-muted-foreground">
                            {item.attachments.length ? "Files ready" : item.step.replaceAll("_", " ")}
                          </td>
                          <td className="px-2 py-2 text-right">
                            <Button variant="ghost" size="xs" aria-pressed={selected?.id === item.id} onClick={() => setSelectedId(item.id)}>Open</Button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                <div className="flex items-center justify-between gap-2 border-t px-3 py-2">
                  <span className="text-xs text-muted-foreground">Page {page} of {pageCount}</span>
                  <div className="flex gap-2">
                    <Button variant="outline" size="sm" disabled={page <= 1 || isFetching} onClick={() => setPage((n) => n - 1)}>Previous</Button>
                    <Button variant="outline" size="sm" disabled={page >= pageCount || isFetching} onClick={() => setPage((n) => n + 1)}>Next</Button>
                  </div>
                </div>
              </div>
              <div className="min-w-0">{selected ? <DraftCard key={selected.id} item={selected} /> : null}</div>
            </div>
          )}
        </>
      )}
    </>
  );
}
