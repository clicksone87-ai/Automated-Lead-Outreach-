"use client";

import { ExternalLink, RotateCcw, Trash2 } from "lucide-react";
import Link from "next/link";
import { PageHeader } from "@/components/common/page-header";
import { Panel } from "@/components/common/panel";
import { EmptyState, ErrorState, RowsSkeleton } from "@/components/common/states";
import { ServiceChips } from "@/components/leads/lead-bits";
import { Button } from "@/components/ui/button";
import { ago, countryName, dateTime, titleCase } from "@/lib/format";
import { usePermanentlyDeleteTrashedLead, useRestoreLead, useTrash } from "@/lib/lifecycle";
import { leadStatus } from "@/lib/status";

function safeHref(url: string): string | null {
  try {
    const parsed = new URL(url);
    return parsed.protocol === "http:" || parsed.protocol === "https:" ? parsed.toString() : null;
  } catch {
    return null;
  }
}

function daysLeft(purgeAt: string): number {
  return Math.max(0, Math.ceil((new Date(purgeAt).getTime() - Date.now()) / 86_400_000));
}

export default function TrashPage() {
  const { data, isLoading, isError, error, refetch } = useTrash();
  const restore = useRestoreLead();
  const permanentlyDelete = usePermanentlyDeleteTrashedLead();

  return (
    <>
      <PageHeader
        title="Trash"
        description={`Deleted leads stay here for ${data?.days ?? 15} days so you can restore them, then they are removed for good.`}
      />
      {isError ? (
        <ErrorState error={error} onRetry={() => refetch()} />
      ) : isLoading || !data ? (
        <RowsSkeleton rows={6} />
      ) : data.items.length === 0 ? (
        <EmptyState icon={Trash2} title="Trash is empty" description="Leads you delete, for example when no contact can be found, wait here before they are removed." />
      ) : (
        <Panel>
          <table className="w-full text-sm">
            <caption className="sr-only">Deleted leads</caption>
            <thead className="border-b text-left text-xs text-muted-foreground">
              <tr>
                <th scope="col" className="px-4 py-3 font-medium">Lead</th>
                <th scope="col" className="px-4 py-3 font-medium">Why it was deleted</th>
                <th scope="col" className="hidden px-4 py-3 font-medium md:table-cell">Needs</th>
                <th scope="col" className="px-4 py-3 font-medium">Removed in</th>
                <th scope="col" className="px-4 py-3"><span className="sr-only">Actions</span></th>
              </tr>
            </thead>
            <tbody>
              {data.items.map((row) => {
                const href = safeHref(row.source_url);
                const left = daysLeft(row.purge_at);
                return (
                  <tr key={row.id} className="border-b last:border-0 transition-colors hover:bg-surface-sunken">
                    <td className="max-w-[280px] px-4 py-3">
                      <Link href={`/leads/${row.id}`} className="block truncate font-medium hover:underline">
                        {row.business_name ?? row.title ?? "Untitled lead"}
                      </Link>
                      <div className="flex items-center gap-2 text-xs text-muted-foreground">
                        <span>{countryName(row.country)} · {titleCase(row.source)}</span>
                        {href && (
                          <a href={href} target="_blank" rel="noopener noreferrer nofollow" className="hover:text-foreground" aria-label="Open the source">
                            <ExternalLink className="size-3" />
                          </a>
                        )}
                      </div>
                    </td>
                    <td className="max-w-[320px] px-4 py-3">
                      <div className="truncate" title={row.reason ?? undefined}>{row.reason ?? "No reason recorded"}</div>
                      <div className="text-xs text-muted-foreground" title={dateTime(row.trashed_at)}>Deleted {ago(row.trashed_at)}</div>
                    </td>
                    <td className="hidden px-4 py-3 md:table-cell"><ServiceChips services={row.service_needed} /></td>
                    <td className="tabular whitespace-nowrap px-4 py-3" title={dateTime(row.purge_at)}>
                      {left === 0 ? "Today" : `${left} ${left === 1 ? "day" : "days"}`}
                    </td>
                    <td className="px-4 py-3 text-right">
                      <div className="flex justify-end gap-2">
                      <Button
                        variant="outline"
                        size="sm"
                        onClick={() => restore.mutate(row.id)}
                        disabled={restore.isPending && restore.variables === row.id}
                        aria-label={`Restore ${row.business_name ?? row.title ?? "lead"}${row.restores_to ? ` to ${leadStatus(row.restores_to).label}` : ""}`}
                      >
                        <RotateCcw className="size-4" aria-hidden /> Restore
                      </Button>
                      <Button
                        variant="destructive"
                        size="sm"
                        onClick={() => {
                          if (window.confirm("Permanently delete this trashed lead? This cannot be undone.")) {
                            permanentlyDelete.mutate(row.id);
                          }
                        }}
                        disabled={permanentlyDelete.isPending && permanentlyDelete.variables === row.id}
                        aria-label={`Permanently delete ${row.business_name ?? row.title ?? "lead"}`}
                      >
                        <Trash2 className="size-4" aria-hidden /> Delete permanently
                      </Button>
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </Panel>
      )}
    </>
  );
}
