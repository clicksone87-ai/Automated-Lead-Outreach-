"use client";

import {
  Bot,
  CheckCircle2,
  Clock,
  ExternalLink,
  FileText,
  Globe,
  Image as ImageIcon,
  Mail,
  MessageSquare,
  Palette,
  RotateCcw,
  RotateCw,
  Shield,
  PackagePlus,
  ShieldAlert,
  Trash2,
  XCircle,
} from "lucide-react";
import { ConfirmDialog } from "@/components/common/confirm-dialog";
import { Panel, PanelHeader } from "@/components/common/panel";
import { EmptyState, ErrorState, RowsSkeleton } from "@/components/common/states";
import { LogoGrid, PreviewCard } from "@/components/deliverables/deliverables";
import { StatusPill } from "@/components/common/status-pill";
import { Button } from "@/components/ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { fileUrl, type LeadDetail } from "@/lib/api";
import { ago, countryName, dateTime, languageName, titleCase } from "@/lib/format";
import { duration } from "@/components/overview/lane-speed";
import { useRestoreLead, useTrashLead } from "@/lib/lifecycle";
import { useGenerateAssets, useLead, useRerunLead } from "@/lib/queries";
import { AGENT_LABELS, TRIGGERS } from "@/lib/status";
import { cn } from "@/lib/utils";
import { AuditSummaryCard, BriefView } from "./brief-view";
import { latestTrackB, ManualDrafts } from "./manual-drafts";
import { IntentBar, LeadStatusPill, ServiceChips } from "./lead-bits";

function Fact({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="min-w-0">
      <dt className="text-xs font-medium uppercase tracking-wide text-muted-foreground">{label}</dt>
      <dd className="mt-0.5 truncate text-sm">{children}</dd>
    </div>
  );
}

function SafeLink({ href, children }: { href: string; children: React.ReactNode }) {
  const ok = /^https?:\/\//i.test(href);
  return ok ? (
    <a href={href} target="_blank" rel="noopener noreferrer nofollow" className="inline-flex items-center gap-1 text-primary hover:underline">
      {children} <ExternalLink className="size-3" aria-hidden />
    </a>
  ) : (
    <span>{children}</span>
  );
}

function Timeline({ detail }: { detail: LeadDetail }) {
  type Item = { at: string; icon: typeof Bot; tone: string; title: string; body?: string };
  const items: Item[] = [
    ...detail.agent_runs.map((r) => ({
      at: r.started_at ?? r.finished_at ?? "",
      icon: r.status === "failed" ? XCircle : r.status === "succeeded" ? CheckCircle2 : Bot,
      tone:
        r.status === "failed"
          ? "bg-danger-soft text-danger-soft-foreground"
          : r.status === "succeeded"
            ? "bg-success-soft text-success-soft-foreground"
            : "bg-muted text-muted-foreground",
      title: `${AGENT_LABELS[r.agent] ?? r.agent} — ${r.status}${r.attempts > 1 ? ` (attempt ${r.attempts})` : ""}`,
      body: (r.output?.reason as string | undefined) ?? r.error?.split("\n").filter(Boolean).at(-1),
    })),
    ...detail.policy_decisions.map((d) => ({
      at: d.created_at,
      icon: d.allowed ? Shield : ShieldAlert,
      tone: d.allowed ? "bg-info-soft text-info-soft-foreground" : "bg-warning-soft text-warning-soft-foreground",
      title: `Policy · ${titleCase(d.check)} — ${d.allowed ? "allowed" : "blocked"}`,
      body: d.reason,
    })),
    {
      at: detail.lead.created_at,
      icon: Globe,
      tone: "bg-primary-soft text-primary-soft-foreground",
      title: `Discovered via ${titleCase(detail.lead.source)}`,
      body: TRIGGERS[detail.lead.trigger_type],
    },
  ].sort((a, b) => (a.at < b.at ? 1 : -1));

  return (
    <ol className="relative space-y-4 before:absolute before:left-3 before:top-1 before:bottom-1 before:w-px before:bg-border">
      {items.map((item, i) => (
        <li key={i} className="relative flex gap-3 pl-0">
          <span className={cn("relative z-10 flex size-6 shrink-0 items-center justify-center rounded-full ring-4 ring-card", item.tone)}>
            <item.icon className="size-3.5" aria-hidden />
          </span>
          <div className="min-w-0 flex-1 pb-1">
            <div className="flex flex-wrap items-baseline justify-between gap-x-3">
              <p className="text-sm font-medium">{item.title}</p>
              <time className="text-xs text-muted-foreground" dateTime={item.at}>
                {dateTime(item.at)}
              </time>
            </div>
            {item.body && <p className="mt-0.5 break-words text-xs text-muted-foreground">{item.body}</p>}
          </div>
        </li>
      ))}
    </ol>
  );
}

type LaneEntry = { queued?: string; started?: string; finished?: string | null; seconds?: number | null; deferred?: string | null; stopped_at?: string | null };

function laneEntry(timings: Record<string, unknown> | undefined, lane: string): LaneEntry | undefined {
  const value = timings?.[lane];
  return value && typeof value === "object" ? (value as LaneEntry) : undefined;
}

function heavyRunning(timings: Record<string, unknown> | undefined): boolean {
  const heavy = laneEntry(timings, "heavy");
  return Boolean(heavy?.queued && !heavy.finished && !heavy.deferred);
}

/** One line: which lane the lead is in and how long each lane took. */
function LaneLine({ lead }: { lead: LeadDetail["lead"] }) {
  const fast = laneEntry(lead.lane_timings, "fast");
  const heavy = laneEntry(lead.lane_timings, "heavy");
  if (!fast && !heavy && !lead.prefilter_reason) return null;
  const part = (label: string, e: LaneEntry | undefined) => {
    if (!e) return null;
    const state = e.deferred
      ? `waiting: ${e.deferred}`
      : e.seconds !== null && e.seconds !== undefined
        ? duration(e.seconds)
        : e.started
          ? "running"
          : "queued";
    return (
      <span>
        <span className="font-medium text-foreground">{label}</span> {state}
      </span>
    );
  };
  return (
    <p className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground">
      {part("Fast lane", fast)}
      {part("Heavy lane", heavy)}
      {lead.prefilter_reason && (
        <span>
          <span className="font-medium text-foreground">Prefilter</span> {lead.prefilter_reason}
        </span>
      )}
    </p>
  );
}

/** Heavy-lane marker written by the backend (`lanes.STATE_KEY`). */
function heavyLane(state: LeadDetail["pipeline_state"]): { status: string } | null {
  const h = (state as Record<string, unknown> | undefined)?.heavy;
  if (!h || typeof h !== "object") return null;
  const status = (h as Record<string, unknown>).status;
  return typeof status === "string" ? { status } : null;
}

function NotYet({ icon, title, description }: { icon: typeof Bot; title: string; description: string }) {
  return <EmptyState icon={icon} title={title} description={description} className="py-10" />;
}

export function LeadDetailView({ id, compact = false }: { id: string; compact?: boolean }) {
  const { data, isLoading, isError, error, refetch } = useLead(id);
  const rerun = useRerunLead();
  const assets = useGenerateAssets();
  const trash = useTrashLead();
  const restore = useRestoreLead();

  if (isLoading) return <RowsSkeleton rows={8} />;
  if (isError || !data) return <ErrorState error={error} onRetry={() => refetch()} />;
  const { lead, business } = data;
  const trackB = latestTrackB(data.proposals);
  const heavy = heavyLane(data.pipeline_state);
  const heavyBusy = heavy?.status === "queued" || heavy?.status === "running" || heavyRunning(lead.lane_timings);

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 space-y-1.5">
          <div className="flex flex-wrap items-center gap-2">
            <LeadStatusPill status={lead.status} />
            <span className="text-xs text-muted-foreground">found {ago(lead.created_at)}</span>
          </div>
          <h2 className={cn("font-semibold tracking-tight", compact ? "text-lg" : "text-2xl")}>
            {business?.name ?? lead.title ?? "Untitled lead"}
          </h2>
          {business?.name && lead.title && <p className="text-sm text-muted-foreground">{lead.title}</p>}
          {lead.status_reason && (
            <p className="rounded-md bg-muted px-2 py-1 text-xs text-muted-foreground">{lead.status_reason}</p>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {!data.preview && (
            <Button
              variant="outline"
              size="sm"
              onClick={() => assets.mutate(lead.id)}
              disabled={assets.isPending || heavyBusy || !data.brief}
              title={!data.brief ? "Available once the Requirements agent has written a brief" : "Logo concepts, a website preview and the full audit (heavy lane)"}
            >
              <PackagePlus className="size-3.5" />
              {heavyBusy ? "Generating assets…" : "Generate assets"}
            </Button>
          )}
          <Button variant="outline" size="sm" onClick={() => rerun.mutate(lead.id)} disabled={rerun.isPending}>
            <RotateCw className={cn("size-3.5", rerun.isPending && "animate-spin")} /> Re-run pipeline
          </Button>
          {lead.status === "trashed" ? (
            <Button variant="outline" size="sm" onClick={() => restore.mutate(lead.id)} disabled={restore.isPending}>
              <RotateCcw className="size-3.5" /> Restore
            </Button>
          ) : (
            <ConfirmDialog
              trigger={
                <Button variant="ghost" size="sm" className="text-muted-foreground hover:text-destructive" disabled={trash.isPending}>
                  <Trash2 className="size-3.5" /> Move to trash
                </Button>
              }
              title="Move this lead to the trash?"
              description="It leaves every list straight away. You can restore it from Trash for 15 days; after that it is removed for good."
              confirmLabel="Move to trash"
              destructive
              onConfirm={() => trash.mutate({ id: lead.id, reason: "deleted from the lead page" })}
            />
          )}
        </div>
      </div>

      <LaneLine lead={lead} />

      <dl className="grid grid-cols-2 gap-4 rounded-xl border bg-surface-sunken/50 p-4 sm:grid-cols-4">
        <Fact label="Country">{countryName(lead.country)}</Fact>
        <Fact label="Language">{languageName(lead.language)}</Fact>
        <Fact label="Time zone">{lead.timezone ?? "Unknown"}</Fact>
        <Fact label="Intent">
          <IntentBar score={lead.intent_score} />
        </Fact>
        <Fact label="Trigger">{TRIGGERS[lead.trigger_type] ?? lead.trigger_type}</Fact>
        <Fact label="Services">
          <ServiceChips services={lead.service_needed} />
        </Fact>
        <Fact label="Website">
          {business?.domain ? <SafeLink href={`https://${business.domain}`}>{business.domain}</SafeLink> : business?.has_website === false ? "None found" : "—"}
        </Fact>
        <Fact label="Source">
          <SafeLink href={lead.source_url}>{titleCase(lead.source)}</SafeLink>
        </Fact>
        <Fact label="Lane">{heavy ? `Heavy · ${titleCase(heavy.status)}` : "Fast"}</Fact>
      </dl>

      <Tabs defaultValue="timeline">
        <TabsList className="flex w-full flex-wrap justify-start">
          <TabsTrigger value="timeline">Timeline</TabsTrigger>
          <TabsTrigger value="evidence">Evidence ({data.evidence.length})</TabsTrigger>
          <TabsTrigger value="brief">Brief</TabsTrigger>
          <TabsTrigger value="contact">Contact ({data.contacts.length})</TabsTrigger>
          <TabsTrigger value="drafts">Drafts{trackB ? " · manual" : ""}</TabsTrigger>
          <TabsTrigger value="emails">Emails ({data.messages.length})</TabsTrigger>
        </TabsList>

        <TabsContent value="timeline" className="pt-4">
          <Timeline detail={data} />
        </TabsContent>

        <TabsContent value="evidence" className="space-y-3 pt-4">
          {data.raw_text && (
            <Panel as="div" className="p-4">
              <p className="mb-1 text-xs font-medium uppercase tracking-wide text-muted-foreground">Original text</p>
              <p className="whitespace-pre-wrap text-sm leading-relaxed">{data.raw_text}</p>
            </Panel>
          )}
          {data.evidence.map((e) => (
            <Panel key={e.id} as="div" className="space-y-2 p-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <StatusPill tone="info" dot={false}>
                  <FileText className="size-3" aria-hidden /> {titleCase(e.kind)}
                </StatusPill>
                <span className="text-xs text-muted-foreground">captured {dateTime(e.captured_at)}</span>
              </div>
              {e.url && <SafeLink href={e.url}><span className="break-all text-xs">{e.url}</span></SafeLink>}
              {e.excerpt && <p className="line-clamp-4 text-xs text-muted-foreground">{e.excerpt}</p>}
              {e.file_path && e.kind === "screenshot" && (
                // eslint-disable-next-line @next/next/no-img-element
                <img src={fileUrl(e.file_path) ?? ""} alt="Evidence screenshot" className="max-h-64 rounded-lg border" />
              )}
            </Panel>
          ))}
        </TabsContent>

        <TabsContent value="brief" className="pt-4">
          {data.brief ? (
            <BriefView brief={data.brief} />
          ) : (
            <NotYet icon={FileText} title="No data yet" description="The Requirements agent writes a structured brief once it qualifies this lead." />
          )}
        </TabsContent>

        <TabsContent value="contact" className="space-y-2 pt-4">
          {data.contacts.length ? (
            data.contacts.map((c) => (
              <div key={c.id} className="flex flex-wrap items-center justify-between gap-2 rounded-lg border p-3">
                <div className="min-w-0">
                  <p className="truncate text-sm font-medium">{c.value}</p>
                  <p className="text-xs text-muted-foreground">
                    {titleCase(c.type)} · source <SafeLink href={c.source_url}>page</SafeLink>
                  </p>
                </div>
                <StatusPill tone={c.verification_status === "valid" ? "success" : c.verification_status === "invalid" ? "danger" : "neutral"}>
                  {titleCase(c.verification_status)}
                </StatusPill>
              </div>
            ))
          ) : (
            <NotYet icon={Mail} title="No data yet" description="Contact Enrichment finds a verified route (with its source page) before any drafts are made." />
          )}
        </TabsContent>

        <TabsContent value="drafts" className="grid gap-4 pt-4">
          {trackB && <ManualDrafts trackB={trackB} />}
          <Panel as="div">
            <PanelHeader title="Audit" />
            {data.audit ? (
              <AuditSummaryCard audit={data.audit} leadId={lead.id} />
            ) : (
              <NotYet icon={Globe} title="No data yet" description="Runs for qualified leads with a website and a verified contact." />
            )}
          </Panel>
          <Panel as="div">
            <PanelHeader title="Logo concepts" />
            {data.logos.length ? (
              <div className="p-4">
                <LogoGrid logos={data.logos} />
              </div>
            ) : (
              <NotYet icon={Palette} title="No data yet" description="Created only after qualification and a verified contact route." />
            )}
          </Panel>
          <Panel as="div">
            <PanelHeader title="Website preview" />
            {data.preview ? (
              <div className="p-4">
                <PreviewCard preview={data.preview} />
              </div>
            ) : (
              <NotYet icon={ImageIcon} title="No data yet" description="Built from a template after branding, then quality-checked." />
            )}
          </Panel>
        </TabsContent>

        <TabsContent value="emails" className="pt-4">
          {data.messages.length ? (
            <ul className="space-y-2">
              {data.messages.map((m) => (
                <li key={String(m.id)} className="flex items-center justify-between rounded-lg border p-3 text-sm">
                  <span>{String(m.to_email)}</span>
                  <StatusPill tone="info">{titleCase(String(m.delivery_status))}</StatusPill>
                </li>
              ))}
            </ul>
          ) : (
            <NotYet icon={MessageSquare} title="No data yet" description="Proposals appear here after drafting and (at Stage 1) your approval." />
          )}
        </TabsContent>
      </Tabs>

      <p className="flex items-center gap-1 text-xs text-muted-foreground">
        <Clock className="size-3" aria-hidden /> Updated {ago(lead.updated_at)} · ID <span className="font-mono">{lead.id}</span>
      </p>
    </div>
  );
}
