"use client";

import { Check, Copy, ExternalLink, Inbox, MessageCircle, SkipForward } from "lucide-react";
import { Search } from "lucide-react";
import { useEffect, useState } from "react";
import { toast } from "sonner";
import { countryName } from "@/lib/format";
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
} from "@/lib/outreach";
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
  const sent = useManualMarkSent();
  const pending = skip.isPending || confirm.isPending || failed.isPending || found.isPending || sent.isPending;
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
      {(item.phone || item.whatsapp_url) && (
        <div className="mb-3 flex flex-wrap items-center gap-2 text-sm">
          {item.phone && <span className="text-muted-foreground">Phone: {item.phone}</span>}
          {item.whatsapp_url && (
            <Button asChild variant="outline" size="sm">
              <a href={item.whatsapp_url} target="_blank" rel="noopener noreferrer">
                <MessageCircle className="size-4" aria-hidden /> Open WhatsApp draft
              </a>
            </Button>
          )}
        </div>
      )}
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

const PAGE_SIZE = 25;

export default function ManualOutreachPage() {
  const [page, setPage] = useState(1);
  const [search, setSearch] = useState("");
  const [debouncedSearch, setDebouncedSearch] = useState("");
  const [filter, setFilter] = useState<(typeof FILTERS)[number]["key"]>("all");
  const [section, setSection] = useState<"whatsapp" | "other">("whatsapp");
  const whatsappQueue = useManualOutreach("pending", page, debouncedSearch, "whatsapp");
  const otherQueue = useManualOutreach("pending", page, debouncedSearch, "other");
  const selectedQueue = section === "whatsapp" ? whatsappQueue : otherQueue;
  const { data, isLoading, isError, error, refetch, isFetching } = selectedQueue;
  const active = FILTERS.find((f) => f.key === filter) ?? FILTERS[0];
  const items = (data?.items ?? []).filter(active.test);
  const pageCount = Math.max(1, Math.ceil((data?.total ?? 0) / PAGE_SIZE));
  const whatsappCount = whatsappQueue.data?.total ?? 0;
  const otherCount = otherQueue.data?.total ?? 0;

  useEffect(() => {
    const timer = window.setTimeout(() => {
      setDebouncedSearch(search.trim());
      setPage(1);
    }, 250);
    return () => window.clearTimeout(timer);
  }, [search]);

  return (
    <>
      <PageHeader
        title="Manual outreach"
        description="WhatsApp leads and other manual outreach are kept in separate lists. Send each message yourself, then mark it as sent."
        actions={data ? <p className="tabular text-sm text-muted-foreground">{data.total} waiting{isFetching ? " · refreshing" : ""}</p> : null}
      />
      {isError ? (
        <ErrorState error={error} onRetry={() => refetch()} />
      ) : isLoading ? (
        <CardsSkeleton count={3} />
      ) : !data ? (
        <CardsSkeleton count={3} />
      ) : (
        <>
          <div role="tablist" aria-label="Manual outreach type" className="mb-4 flex flex-wrap gap-2">
            {([
              ["whatsapp", "WhatsApp leads", whatsappCount],
              ["other", "Other manual outreach", otherCount],
            ] as const).map(([key, label, count]) => (
              <button
                key={key}
                type="button"
                role="tab"
                aria-selected={section === key}
                onClick={() => { setSection(key); setPage(1); setFilter("all"); }}
                className={cn(
                  "cursor-pointer rounded-full border px-3 py-2 text-sm font-medium transition-colors focus-visible:outline-2 focus-visible:outline-primary",
                  section === key ? "border-primary bg-primary text-primary-foreground" : "hover:bg-muted",
                )}
              >
                {label} <span className="tabular opacity-70">{count}</span>
              </button>
            ))}
          </div>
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
          {data.total === 0 ? (
            <EmptyState
              icon={section === "whatsapp" ? MessageCircle : Inbox}
              title={section === "whatsapp" ? "No WhatsApp leads waiting" : "No other manual outreach waiting"}
              description={section === "whatsapp" ? "Leads with a valid phone number and prepared message will appear here." : "Social posts, contact forms, and leads needing a contact search will appear here."}
            />
          ) : items.length === 0 ? <p className="text-sm text-muted-foreground">No businesses on this page match this filter.</p> : (
            <div className="grid items-start gap-4">
              {items.map((item) => <DraftCard key={item.id} item={item} />)}
            </div>
          )}
          <div className="mt-5 flex flex-wrap items-center justify-between gap-3 border-t pt-4">
            <span className="text-sm text-muted-foreground">Page {page} of {pageCount} - up to {PAGE_SIZE} full messages per page</span>
            <div className="flex gap-2">
              <Button variant="outline" size="sm" onClick={() => refetch()} disabled={isFetching}>Refresh</Button>
              <Button variant="outline" size="sm" disabled={page <= 1 || isFetching} onClick={() => setPage((n) => n - 1)}>Previous</Button>
              <Button variant="outline" size="sm" disabled={page >= pageCount || isFetching} onClick={() => setPage((n) => n + 1)}>Next</Button>
            </div>
          </div>
        </>
      )}
    </>
  );
}
