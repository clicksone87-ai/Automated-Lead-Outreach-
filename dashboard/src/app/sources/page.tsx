"use client";

import { Radar } from "lucide-react";
import { PageHeader } from "@/components/common/page-header";
import { CardsSkeleton, EmptyState, ErrorState } from "@/components/common/states";
import { PlatformReport } from "@/components/sources/platform-report";
import { ProviderRoutesPanel } from "@/components/sources/provider-routes-panel";
import { SourceCard } from "@/components/sources/source-card";
import { UsagePanel } from "@/components/sources/usage-panel";
import { useSources } from "@/lib/queries";

export default function SourcesPage() {
  const { data, isLoading, isError, error, refetch } = useSources();
  const enabled = data?.filter((s) => s.enabled).length ?? 0;
  const live = data?.filter((s) => s.enabled && s.integration?.state === "ready").length ?? 0;
  const degraded = data?.filter((s) => s.last_status === "degraded").length ?? 0;

  return (
    <>
      <PageHeader
        title="Sources"
        description="Where leads come from. Each source runs on its own schedule through the safe fetcher; platform rules are enforced in code."
        actions={
          data && (
            <p className="tabular text-sm text-muted-foreground">
              {live} of {enabled} running
              {degraded > 0 && <span className="text-warning-soft-foreground"> · {degraded} need attention</span>}
            </p>
          )
        }
      />
      <PlatformReport />
      <UsagePanel />
      <ProviderRoutesPanel />
      {isError ? (
        <ErrorState error={error} onRetry={() => refetch()} />
      ) : isLoading || !data ? (
        <CardsSkeleton count={6} className="xl:grid-cols-3" />
      ) : data.length === 0 ? (
        <EmptyState icon={Radar} title="No data yet" description="Run `.\\make.ps1 seed` to register the discovery sources." />
      ) : (
        <div className="grid gap-4 lg:grid-cols-2 2xl:grid-cols-3">
          {data.map((source, i) => (
            <SourceCard key={source.key} source={source} index={i} />
          ))}
        </div>
      )}
    </>
  );
}
