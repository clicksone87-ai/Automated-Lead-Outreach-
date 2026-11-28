"use client";

import { Check, CircleDashed, ExternalLink, Loader2, Mail, PackageCheck, Search, Send, ThumbsDown, ThumbsUp, Trash2, TriangleAlert, X } from "lucide-react";
import { useState } from "react";
import { StatusPill } from "@/components/common/status-pill";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { API_URL } from "@/lib/api";
import { cn } from "@/lib/utils";
import type { AssetKind, AssetsProgress, ManualOutreachItem } from "@/lib/outreach";

export const ASSET_LABELS: Record<AssetKind, string> = { logo: "Logo concepts", website: "Website preview" };

const STEP_LABELS: Record<string, string> = {
  audit: "Website audit",
  branding: "Logo concepts",
  website_builder: "Website preview",
  quality_check: "Quality check",
  proposal: "Final message",
};

const STATE_ICON = {
  done: <Check className="size-3.5 text-success" aria-hidden />,
  running: <Loader2 className="size-3.5 animate-spin text-primary" aria-hidden />,
  failed: <X className="size-3.5 text-destructive" aria-hidden />,
  skipped: <TriangleAlert className="size-3.5 text-warning" aria-hidden />,
  waiting: <CircleDashed className="size-3.5 text-muted-foreground" aria-hidden />,
} as const;

/** The order a person works an item in; the current one is highlighted. */
function track(item: ManualOutreachItem): { key: string; label: string }[] {
  return [
    { key: "confirm", label: item.channel === "find_contact" ? "Find a contact" : "Confirm contact" },
    { key: "assets", label: "Prepare assets" },
    { key: "send", label: "Send and mark as sent" },
  ];
}

function trackIndex(step: ManualOutreachItem["step"]): number {
  if (step === "confirm_contact" || step === "find_contact") return 0;
  if (step === "prepare_assets" || step === "preparing_assets" || step === "assets_failed") return 1;
  return 2;
}

export function AssetProgress({ progress }: { progress: AssetsProgress }) {
  return (
    <ol aria-label="Asset progress" className="flex flex-wrap gap-x-4 gap-y-1 text-xs">
      {progress.steps.map((s) => (
        <li key={s.step} className="flex items-center gap-1.5" data-state={s.state}>
          {STATE_ICON[s.state] ?? STATE_ICON.waiting}
          <span>{STEP_LABELS[s.step] ?? s.step}</span>
          <span className="sr-only">: {s.state}</span>
        </li>
      ))}
    </ol>
  );
}

/** Choose logo / website preview / both; the lead's own requirement is preselected. */
export function AssetChooser({ suggested, disabled, onPrepare }: {
  suggested: AssetKind[];
  disabled?: boolean;
  onPrepare: (kinds: AssetKind[]) => void;
}) {
  const [kinds, setKinds] = useState<AssetKind[]>(suggested.length ? suggested : ["website"]);
  const toggle = (kind: AssetKind, on: boolean) =>
    setKinds((current) => (on ? [...new Set([...current, kind])] : current.filter((k) => k !== kind)));
  return (
    <div className="flex flex-wrap items-center gap-4">
      {(Object.keys(ASSET_LABELS) as AssetKind[]).map((kind) => (
        <div key={kind} className="flex items-center gap-2">
          <Checkbox id={`asset-${kind}`} checked={kinds.includes(kind)} onCheckedChange={(v) => toggle(kind, v === true)} />
          <Label htmlFor={`asset-${kind}`} className="text-sm">
            {ASSET_LABELS[kind]}
            {suggested.includes(kind) && <span className="ml-1 text-xs text-muted-foreground">(asked for)</span>}
          </Label>
        </div>
      ))}
      <Button size="sm" disabled={disabled || kinds.length === 0} onClick={() => onPrepare(kinds)}>
        <PackageCheck className="size-3.5" /> Prepare assets
      </Button>
    </div>
  );
}

/** No contact was found automatically: the person searches, then records what they found. */
export function FindContact({ pending, onFound, onNotFound }: {
  pending?: boolean;
  onFound: (value: string) => void;
  onNotFound: () => void;
}) {
  const [value, setValue] = useState("");
  const trimmed = value.trim();
  const isEmail = /^[^\s@/]+@[^\s@/]+\.[^\s@/]+$/.test(trimmed);
  const valid = isEmail || /^https?:\/\/\S+$/i.test(trimmed);
  return (
    <form
      className="grid gap-2"
      onSubmit={(e) => {
        e.preventDefault();
        if (valid) onFound(trimmed);
      }}
    >
      <Label htmlFor="found-contact" className="text-sm text-muted-foreground">
        Search for their email, website contact page or social profile, then paste it here. An
        email puts the drafted email, with its files, in Gmail Drafts.
      </Label>
      <div className="flex flex-wrap gap-2">
        <Input
          id="found-contact"
          value={value}
          onChange={(e) => setValue(e.target.value)}
          placeholder="name@business.com or https://…"
          className="h-9 min-w-[240px] flex-1"
          aria-invalid={trimmed.length > 0 && !valid}
        />
        <Button type="submit" size="sm" className="h-9" disabled={pending || !valid}>
          {isEmail ? (
            <>
              <Mail className="size-4" aria-hidden /> Send to Gmail draft
            </>
          ) : (
            <>
              <Search className="size-4" aria-hidden /> Save contact
            </>
          )}
        </Button>
        <Button type="button" variant="ghost" size="sm" className="h-9 text-muted-foreground hover:text-destructive" disabled={pending} onClick={onNotFound}>
          <Trash2 className="size-4" aria-hidden /> Not found: move to trash
        </Button>
      </div>
      {trimmed.length > 0 && !valid && (
        <p className="text-xs text-destructive">Enter an email address or a link that starts with https://</p>
      )}
    </form>
  );
}

/** The person's steps on one manual outreach item. Callbacks keep it free of data fetching. */
export function ManualSteps({ item, pending, onConfirm, onContactFailed, onContactFound, onPrepare, onMarkSent }: {
  item: ManualOutreachItem;
  pending?: boolean;
  onConfirm: () => void;
  onContactFailed: () => void;
  onContactFound: (value: string) => void;
  onPrepare: (kinds: AssetKind[]) => void;
  onMarkSent: () => void;
}) {
  const TRACK = track(item);
  const current = trackIndex(item.step);
  const progress = item.assets_progress;
  return (
    <section aria-label="Steps" className="mt-4 rounded-lg border bg-surface-raised/50 p-3">
      <ol className="mb-3 flex flex-wrap gap-2 text-xs">
        {TRACK.map((t, i) => (
          <li
            key={t.key}
            aria-current={i === current ? "step" : undefined}
            className={cn(
              "rounded-full px-2.5 py-1",
              i < current ? "bg-success-soft text-success-soft-foreground" : i === current ? "bg-primary text-primary-foreground" : "bg-muted text-muted-foreground",
            )}
          >
            {i + 1}. {t.label}
          </li>
        ))}
      </ol>

      {item.step === "find_contact" && (
        <FindContact pending={pending} onFound={onContactFound} onNotFound={onContactFailed} />
      )}

      {item.found_contact && (
        <div className="mb-3 flex flex-wrap items-center gap-2 text-sm">
          <span className="text-muted-foreground">Contact found:</span>
          <span className="font-medium">{item.found_contact}</span>
          {item.gmail_compose_url && (
            <Button asChild variant="outline" size="sm">
              <a href={item.gmail_compose_url} target="_blank" rel="noopener noreferrer">
                <ExternalLink className="size-4" aria-hidden /> Open the email in Gmail
              </a>
            </Button>
          )}
        </div>
      )}

      {item.step === "confirm_contact" && (
        <div className="flex flex-wrap items-center gap-2">
          <p className="mr-auto text-sm text-muted-foreground">Open the post or profile and check you can reach them there.</p>
          <Button variant="ghost" size="sm" disabled={pending} onClick={onContactFailed}>
            <ThumbsDown className="size-3.5" /> Does not work: move to trash
          </Button>
          <Button size="sm" disabled={pending} onClick={onConfirm}>
            <ThumbsUp className="size-3.5" /> This contact works
          </Button>
        </div>
      )}

      {item.step === "prepare_assets" && (
        <div className="grid gap-2">
          <AssetChooser suggested={item.assets_suggested} disabled={pending} onPrepare={onPrepare} />
          <p className="text-xs text-muted-foreground">Or send the drafts above as they are and mark the message as sent.</p>
        </div>
      )}

      {progress && (item.step === "preparing_assets" || item.step === "assets_failed" || item.step === "ready_to_send") && (
        <div className="mb-3 grid gap-2">
          <div className="flex items-center gap-2">
            {item.step === "preparing_assets" && <StatusPill tone="info" pulse>Preparing assets</StatusPill>}
            {item.step === "ready_to_send" && <StatusPill tone="success">Assets ready</StatusPill>}
            {item.step === "assets_failed" && <StatusPill tone="danger">Assets stopped{progress.reason ? `: ${progress.reason}` : ""}</StatusPill>}
          </div>
          <AssetProgress progress={progress} />
          {item.step === "assets_failed" && (
            <AssetChooser suggested={item.assets_requested?.kinds ?? item.assets_suggested} disabled={pending} onPrepare={onPrepare} />
          )}
        </div>
      )}

      {item.attachments.length > 0 && (
        <ul aria-label="Assets to send" className="mb-3 flex flex-wrap gap-2 text-xs">
          {item.attachments.map((a) => (
            <li key={a.url}>
              {/* files are served by the API, not the dashboard: a bare /api/files/... link 404s */}
              <a href={`${API_URL}${a.url}`} target="_blank" rel="noopener noreferrer" className="rounded border px-2 py-1 hover:bg-muted">
                {a.filename ?? a.kind ?? "file"}
              </a>
            </li>
          ))}
        </ul>
      )}

      {item.step !== "confirm_contact" && item.step !== "find_contact" && item.step !== "sent" && item.status === "pending" && (
        <div className="flex justify-end">
          <Button size="sm" disabled={pending} onClick={onMarkSent}>
            <Send className="size-3.5" /> Mark as sent
          </Button>
        </div>
      )}
    </section>
  );
}
