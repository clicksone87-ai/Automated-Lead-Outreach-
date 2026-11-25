import { TriangleAlert } from "lucide-react";

/** Shown while the sender identity is a placeholder: approved emails wait, no Gmail draft is
 * created and nothing is sent; drafting resumes by itself once real values are set. */
export function SenderIdentityBanner({ missing }: { missing: string[] | undefined }) {
  if (!missing?.length) return null;
  return (
    <div role="alert" className="mb-4 flex gap-3 rounded-lg border border-warning/40 bg-warning-soft p-3 text-sm text-warning-soft-foreground">
      <TriangleAlert className="mt-0.5 size-4 shrink-0" aria-hidden />
      <div>
        <p className="font-medium">Sender identity missing: no Gmail drafts are created and nothing is sent.</p>
        <p className="mt-0.5">
          Still empty or a placeholder in <code className="font-mono text-xs">.env</code>: {missing.join(", ")}. Approved emails wait and are
          drafted automatically once real values are set (restart api, worker and scheduler). The postal address is optional.
        </p>
      </div>
    </div>
  );
}
