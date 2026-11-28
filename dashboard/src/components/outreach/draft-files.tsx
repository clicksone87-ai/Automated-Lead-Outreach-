import { Download, FileText, Info } from "lucide-react";
import { Button } from "@/components/ui/button";
import { API_URL } from "@/lib/api";

export type DraftFile = { kind?: string | null; filename?: string | null; url: string };

const IMAGE = /\.(png|jpe?g|webp|gif)$/i;

/** The files drafted for a lead: images shown large enough to judge (logos, screenshots),
 * every file downloadable, and all of them in one zip for a message sent by hand. */
export function DraftFiles({ leadId, files, note }: { leadId: string; files: DraftFile[]; note: string }) {
  if (files.length === 0) return null;
  const images = files.filter((f) => IMAGE.test(f.filename ?? f.url));
  const others = files.filter((f) => !IMAGE.test(f.filename ?? f.url));
  return (
    <section aria-label="Files to send" className="mb-3 grid gap-3 rounded-lg border bg-surface-raised p-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h4 className="text-sm font-semibold">Files to send ({files.length})</h4>
        <Button asChild size="sm">
          {/* files are served by the API, not the dashboard */}
          <a href={`${API_URL}/api/leads/${leadId}/files.zip`} download>
            <Download className="size-4" aria-hidden /> Download all (.zip)
          </a>
        </Button>
      </div>
      <p className="flex items-start gap-2 rounded-md bg-warning-soft px-3 py-2 text-sm text-warning-soft-foreground">
        <Info className="mt-0.5 size-4 shrink-0" aria-hidden />
        <span>{note}</span>
      </p>
      {images.length > 0 && (
        <ul className="grid grid-cols-2 gap-3 sm:grid-cols-3">
          {images.map((f) => (
            <li key={f.url}>
              <a
                href={`${API_URL}${f.url}`}
                target="_blank"
                rel="noopener noreferrer"
                className="group block overflow-hidden rounded-md border bg-white transition-colors hover:border-primary focus-visible:outline-2 focus-visible:outline-primary"
              >
                {/* eslint-disable-next-line @next/next/no-img-element -- API-served files, not optimisable */}
                <img src={`${API_URL}${f.url}`} alt="" loading="lazy" className="h-32 w-full object-contain p-2" />
                <span className="block truncate border-t bg-surface-raised px-2 py-1 text-xs text-muted-foreground group-hover:text-foreground">
                  {f.filename ?? f.kind}
                </span>
              </a>
            </li>
          ))}
        </ul>
      )}
      {others.length > 0 && (
        <ul className="flex flex-wrap gap-2 text-sm">
          {others.map((f) => (
            <li key={f.url}>
              <a href={`${API_URL}${f.url}`} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1.5 rounded-md border px-2.5 py-1.5 transition-colors hover:bg-muted">
                <FileText className="size-4 text-muted-foreground" aria-hidden /> {f.filename ?? f.kind ?? "file"}
              </a>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
