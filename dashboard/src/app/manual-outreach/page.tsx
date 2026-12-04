"use client";

import { Check, Copy, ExternalLink, Inbox, SkipForward } from "lucide-react";
import { useState } from "react";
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

const PAGE = 25;

export default function ManualOutreachPage() {
  const { data, isLoading, isError, error, refetch } = useManualOutreach("pending");
  const [filter, setFilter] = useState<(typeof FILTERS)[number]["key"]>("all");
  const [shown, setShown] = useState(PAGE);
  const active = FILTERS.find((f) => f.key === filter) ?? FILTERS[0];
  const items = (data ?? []).filter(active.test);
  return (
    <>
      <PageHeader
        title="Manual outreach"
        description={MANUAL_TEAM ? "Send the message yourself, then mark it as sent to update the shared list." : "Reach leads by hand with messages that are already written: check or find the contact, send the message, then mark it as sent. Leads with no contact you can find go to the trash."}
        actions={data ? <p className="tabular text-sm text-muted-foreground">{data.length} waiting</p> : null}
      />
      {isError ? (
        <ErrorState error={error} onRetry={() => refetch()} />
      ) : isLoading ? (
        <CardsSkeleton count={3} />
      ) : !data?.length ? (
        <EmptyState icon={Inbox} title="Nothing to send by hand" description="Leads reached through a post, profile, contact form or a contact you still have to find appear here." />
      ) : (
        <>
          <div role="group" aria-label="Filter" className="mb-4 flex flex-wrap gap-2">
            {FILTERS.map((f) => (
              <button
                key={f.key}
                type="button"
                aria-pressed={filter === f.key}
                onClick={() => {
                  setFilter(f.key);
                  setShown(PAGE);
                }}
                className={cn(
                  "cursor-pointer rounded-full border px-3 py-1.5 text-sm transition-colors focus-visible:outline-2 focus-visible:outline-primary",
                  filter === f.key ? "border-primary bg-primary text-primary-foreground" : "hover:bg-muted",
                )}
              >
                {f.label} <span className="tabular opacity-70">{data.filter(f.test).length}</span>
              </button>
            ))}
          </div>
          {items.length === 0 ? (
            <p className="text-sm text-muted-foreground">Nothing in this group right now.</p>
          ) : (
            <div className="grid gap-4">{items.slice(0, shown).map((item) => <DraftCard key={item.id} item={item} />)}</div>
          )}
          {items.length > shown && (
            <div className="mt-6 flex justify-center">
              <Button variant="outline" onClick={() => setShown((n) => n + PAGE)}>
                Show more ({items.length - shown} left)
              </Button>
            </div>
          )}
        </>
      )}
    </>
  );
}
