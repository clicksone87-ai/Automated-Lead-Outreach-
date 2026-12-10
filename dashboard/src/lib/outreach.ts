"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { API_URL } from "./api";

/** Approvals, inbox, deals, suppressions and autonomy endpoints. */

export interface Claim {
  text: string;
  evidence_id: string;
  source?: { title?: string; detail?: string; severity?: string };
}

export interface Attachment {
  kind: string;
  path: string;
  filename: string;
  content_type?: string;
}

export interface ProposalItem {
  id: string;
  lead_id: string;
  business_name: string | null;
  lead_status: string;
  country: string | null;
  language: string;
  version: number;
  subject: string;
  body_html: string;
  body_text: string;
  draft: Record<string, string | null>;
  claims: Claim[];
  attachments: Attachment[];
  to_email: string | null;
  approval_status: string;
  edited_by_human: boolean;
  created_at: string;
}

export interface InboxReply {
  id: string;
  from_email: string;
  subject: string | null;
  received_at: string;
  classification: string | null;
  reason: string | null;
  text: string;
}

export interface Deal {
  quote: Record<string, unknown>;
  contract_status: string;
  payment_status: string;
  delivery_status: string;
  notes: string | null;
}

export interface InboxItem {
  lead_id: string;
  business_name: string | null;
  lead_status: string;
  country: string | null;
  language: string | null;
  replies: InboxReply[];
  deal: Deal | null;
}

export interface SuppressionItem {
  id: string;
  email: string | null;
  domain: string | null;
  business_id: string | null;
  reason: string;
  created_at: string;
}

export type AssetKind = "logo" | "website";

/** What the person does next on a manual outreach item (set by the API). */
export type ManualStep =
  | "find_contact"
  | "confirm_contact"
  | "prepare_assets"
  | "preparing_assets"
  | "ready_to_send"
  | "assets_failed"
  | "sent"
  | "done"
  | "skipped";

export interface AssetsProgress {
  status: string;
  reason: string;
  steps: { step: string; state: "waiting" | "running" | "done" | "failed" | "skipped" }[];
}

export interface ManualOutreachItem {
  id: string;
  lead_id: string;
  business_name: string | null;
  lead_status: string;
  country: string | null;
  phone: string | null;
  /** Opens WhatsApp with the tailored message filled in; a person still presses Send. */
  whatsapp_url: string | null;
  services: string[];
  channel: string;
  /** Found on, or reached through, a social platform. */
  social?: boolean;
  post_link: string | null;
  comment: string;
  dm: string;
  contact_form: string;
  status: string;
  step: ManualStep;
  contact_confirmed_at: string | null;
  contact_confirmed_by: string | null;
  assets_suggested: AssetKind[];
  assets_requested: { kinds: AssetKind[]; steps: string[]; at: string; by: string } | null;
  assets_progress: AssetsProgress | null;
  attachments: { kind: string | null; filename: string | null; url: string }[];
  /** For a lead that had no contact: what the person found (an email or a link). */
  found_contact: string | null;
  /** When the found contact is an email: Gmail opens with the drafted email. */
  gmail_compose_url: string | null;
  sent_at: string | null;
  sent_by: string | null;
  done_at: string | null;
  done_by: string | null;
  created_at: string;
}

export interface ManualOutreachPage {
  items: ManualOutreachItem[];
  total: number;
  page: number;
  page_size: number;
}

export interface AutonomyCondition {
  key: string;
  label: string;
  met: boolean;
  value: string;
}

export interface AutonomyStatus {
  stage: number;
  can_move_up: boolean;
  next_stage: number | null;
  conditions: AutonomyCondition[];
}

export async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const token = process.env.NEXT_PUBLIC_API_TOKEN;
  const res = await fetch(`${API_URL}${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...(init?.headers ?? {}),
    },
  });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = (await res.json()) as { detail?: unknown };
      if (body.detail) detail = String(body.detail);
    } catch {
      /* keep statusText */
    }
    throw new Error(detail);
  }
  return (await res.json()) as T;
}

const LIVE = { refetchInterval: 15_000 };

export function useApprovals(state = "pending") {
  return useQuery({ queryKey: ["approvals", state], queryFn: () => call<ProposalItem[]>(`/api/approvals?state=${state}`), ...LIVE });
}

export function useInbox() {
  return useQuery({ queryKey: ["inbox"], queryFn: () => call<InboxItem[]>("/api/inbox"), ...LIVE });
}

export function useSuppressions() {
  return useQuery({ queryKey: ["suppressions"], queryFn: () => call<SuppressionItem[]>("/api/suppressions") });
}

export function useManualOutreach(status = "pending", page = 1, q = "") {
  const params = new URLSearchParams({ state: status, page: String(page), page_size: "25" });
  if (q) params.set("q", q);
  return useQuery({
    queryKey: ["manual-outreach", status, page, q],
    queryFn: () => call<ManualOutreachPage>(`/api/manual-outreach?${params.toString()}`),
  });
}

export function useManualOutreachSkip() {
  const done = useInvalidate([["manual-outreach"], ["overview"], ["leads"]]);
  return useMutation({
    mutationFn: (id: string) =>
      call<ManualOutreachItem>(`/api/manual-outreach/${id}/skip`, {
        method: "POST",
        body: JSON.stringify({ done_by: "dashboard" }),
      }),
    onSuccess: () => {
      toast.success("Manual outreach skipped");
      done();
    },
    onError: (e: Error) => toast.error("Could not update manual outreach", { description: e.message }),
  });
}

function useManualStep<V>(
  path: (vars: V) => string,
  body: (vars: V) => Record<string, unknown>,
  success: string | ((item: ManualOutreachItem & { queued_for_gmail?: boolean }) => string),
) {
  const done = useInvalidate([["manual-outreach"], ["overview"], ["leads"], ["trash"], ["completed"]]);
  return useMutation({
    mutationFn: (vars: V) =>
      call<ManualOutreachItem>(path(vars), {
        method: "POST",
        body: JSON.stringify({ done_by: "dashboard", ...body(vars) }),
      }),
    onSuccess: (item) => {
      toast.success(typeof success === "string" ? success : success(item));
      done();
    },
    onError: (e: Error) => toast.error("Could not update manual outreach", { description: e.message }),
  });
}

export function useConfirmContact() {
  return useManualStep((id: string) => `/api/manual-outreach/${id}/confirm-contact`, () => ({}), "Contact confirmed");
}

export function useContactFailed() {
  return useManualStep(
    (id: string) => `/api/manual-outreach/${id}/contact-failed`,
    () => ({}),
    "Moved to Trash. You can restore it there for 15 days.",
  );
}

export function useContactFound() {
  return useManualStep(
    ({ id }: { id: string; value: string }) => `/api/manual-outreach/${id}/contact-found`,
    ({ value }) => ({ value }),
    // An email hands the lead to Gmail: the drafted email is approved for that address.
    (item) =>
      item.status === "done"
        ? "Email saved. The drafted email is going to Gmail Drafts: send it from Gmail drafts."
        : "Contact saved. Send the message, then mark it as sent.",
  );
}

export function usePrepareAssets() {
  return useManualStep(
    ({ id }: { id: string; kinds: AssetKind[] }) => `/api/manual-outreach/${id}/prepare-assets`,
    ({ kinds }) => ({ logo: kinds.includes("logo"), website: kinds.includes("website") }),
    "Assets queued; the message is redrafted when they are ready",
  );
}

export function useManualMarkSent() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) =>
      call<{ id: string; status: string; sent_at: string }>(`/api/manual-outreach/${id}/mark-sent`, {
        method: "POST",
        body: JSON.stringify({ done_by: "dashboard" }),
      }),
    onMutate: async (id) => {
      const key = ["manual-outreach", "pending"];
      await qc.cancelQueries({ queryKey: key });
      const previous = qc.getQueriesData<ManualOutreachPage>({ queryKey: key });
      const shouldRefill = previous.some(([, page]) =>
        !!page && page.items.length === 1 && page.items[0]?.id === id && page.total > 1,
      );
      qc.setQueriesData<ManualOutreachPage>({ queryKey: key }, (page) => {
        if (!page?.items.some((item) => item.id === id)) return page;
        return {
          ...page,
          items: page.items.filter((item) => item.id !== id),
          total: Math.max(0, page.total - 1),
        };
      });
      return { previous, shouldRefill };
    },
    onSuccess: (_result, _id, context) => {
      toast.success("Marked as sent; the cooldown for this business has started");
      qc.invalidateQueries({ queryKey: ["overview"] });
      qc.invalidateQueries({ queryKey: ["leads"] });
      qc.invalidateQueries({ queryKey: ["completed"] });
      if (context?.shouldRefill) qc.invalidateQueries({ queryKey: ["manual-outreach", "pending"] });
    },
    onError: (error: Error, _id, context) => {
      context?.previous.forEach(([key, data]) => qc.setQueryData(key, data));
      toast.error("Could not mark as sent", { description: error.message });
      qc.invalidateQueries({ queryKey: ["manual-outreach", "pending"] });
    },
  });
}

export interface GmailOutboxItem {
  message_id: string;
  lead_id: string;
  business_name: string | null;
  country: string | null;
  to_email: string;
  subject: string | null;
  body_text: string | null;
  follow_up_number: number;
  created_at: string;
  kind: "draft" | "compose";
  open_url: string | null;
  attachments: { filename: string | null; url: string; bytes: number | null; note: string | null }[];
  /** Files that travel with this email and their total size (follow-ups carry none). */
  attachment_count: number;
  attachment_bytes: number;
  attachment_mb: number;
  /** What the size policy did to fit Gmail's 25 MB limit (compressed, merged, left out). */
  attachment_actions: string[];
}

export interface GmailOutbox {
  mode: string;
  sender: string;
  /** Sender fields still a placeholder: while any is left, no Gmail draft is made. */
  sender_identity_missing: string[];
  items: GmailOutboxItem[];
}

export function useGmailOutbox() {
  return useQuery({ queryKey: ["gmail-outbox"], queryFn: () => call<GmailOutbox>("/api/gmail/outbox"), ...LIVE });
}

export function useMarkSent() {
  const done = useInvalidate([["gmail-outbox"], ["overview"], ["leads"]]);
  return useMutation({
    mutationFn: (messageId: string) =>
      call<{ id: string; delivery_status: string }>(`/api/messages/${messageId}/mark-sent`, {
        method: "POST",
        body: JSON.stringify({ by: "dashboard" }),
      }),
    onSuccess: () => {
      toast.success("Marked as sent; the cooldown for this business has started");
      done();
    },
    onError: (e: Error) => toast.error("Could not mark as sent", { description: e.message }),
  });
}

export function useAutonomy() {
  return useQuery({ queryKey: ["autonomy"], queryFn: () => call<AutonomyStatus>("/api/autonomy"), ...LIVE });
}

function useInvalidate(keys: string[][]) {
  const qc = useQueryClient();
  return () => keys.forEach((k) => qc.invalidateQueries({ queryKey: k }));
}

export function useApprove() {
  const done = useInvalidate([["approvals"], ["overview"], ["leads"]]);
  return useMutation({
    mutationFn: (id: string) => call<ProposalItem & { queued_for_sending: boolean }>(`/api/proposals/${id}/approve`, { method: "POST", body: JSON.stringify({ approved_by: "dashboard" }) }),
    onSuccess: (p) => {
      toast.success(p.queued_for_sending ? "Approved: going to your Gmail Drafts" : "Approved");
      done();
    },
    onError: (e: Error) => toast.error(e.message),
  });
}

export function useReject() {
  const done = useInvalidate([["approvals"], ["overview"], ["leads"]]);
  return useMutation({
    mutationFn: ({ id, reason }: { id: string; reason: string }) => call<ProposalItem>(`/api/proposals/${id}/reject`, { method: "POST", body: JSON.stringify({ reason }) }),
    onSuccess: () => {
      toast.success("Rejected");
      done();
    },
    onError: (e: Error) => toast.error(e.message),
  });
}

export function useEditProposal() {
  const done = useInvalidate([["approvals"]]);
  return useMutation({
    mutationFn: ({ id, patch }: { id: string; patch: Record<string, string> }) => call<ProposalItem>(`/api/proposals/${id}`, { method: "PATCH", body: JSON.stringify(patch) }),
    onSuccess: () => {
      toast.success("Draft updated");
      done();
    },
    onError: (e: Error) => toast.error(e.message),
  });
}

export function usePatchDeal() {
  const done = useInvalidate([["inbox"]]);
  return useMutation({
    mutationFn: ({ leadId, patch }: { leadId: string; patch: Partial<Deal> }) => call<Deal>(`/api/deals/${leadId}`, { method: "PATCH", body: JSON.stringify(patch) }),
    onSuccess: () => {
      toast.success("Deal updated");
      done();
    },
    onError: (e: Error) => toast.error(e.message),
  });
}

export function useAddSuppression() {
  const done = useInvalidate([["suppressions"]]);
  return useMutation({
    mutationFn: (body: { email?: string; domain?: string; reason: string }) => call<SuppressionItem>("/api/suppressions", { method: "POST", body: JSON.stringify(body) }),
    onSuccess: () => {
      toast.success("Added to the suppression list (permanent)");
      done();
    },
    onError: (e: Error) => toast.error(e.message),
  });
}

export function useSetStage() {
  const done = useInvalidate([["autonomy"], ["overview"], ["settings"]]);
  return useMutation({
    mutationFn: (body: { stage: number; reason?: string }) => call<AutonomyStatus>("/api/autonomy", { method: "POST", body: JSON.stringify(body) }),
    onSuccess: (s) => {
      toast.success(`Autonomy is now stage ${s.stage}`);
      done();
    },
    onError: (e: Error) => toast.error(e.message),
  });
}

