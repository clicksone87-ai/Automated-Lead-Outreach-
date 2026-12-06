"use client";

import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { call } from "./outreach";

/** Completed leads (what was sent, when, how) and the trash (restorable for 15 days). */

export interface SentItem {
  kind: "email" | "manual";
  sent_at: string;
  to: string | null;
  channel: string;
  subject: string | null;
  text: string | null;
  follow_up_number: number;
  by: string | null;
}

export interface ReplyItem {
  received_at: string;
  from_email: string;
  subject: string | null;
  classification: string | null;
  text: string | null;
}

export interface CompletedRow {
  id: string;
  title: string | null;
  business_name: string | null;
  source: string;
  source_url: string;
  country: string | null;
  service_needed: string[];
  status: string;
  first_sent_at: string | null;
  last_sent_at: string | null;
  sent: SentItem[];
  replies: ReplyItem[];
}

export interface CompletedPage {
  items: CompletedRow[];
  total: number;
  page: number;
  page_size: number;
}

export interface TrashRow {
  id: string;
  title: string | null;
  business_name: string | null;
  source: string;
  source_url: string;
  country: string | null;
  service_needed: string[];
  reason: string | null;
  trashed_at: string;
  purge_at: string;
  restores_to: string | null;
}

export function useCompleted(filters: { q?: string; page: number; page_size: number }) {
  const params = new URLSearchParams({ page: String(filters.page), page_size: String(filters.page_size) });
  if (filters.q) params.set("q", filters.q);
  return useQuery({
    queryKey: ["completed", filters],
    queryFn: () => call<CompletedPage>(`/api/completed?${params.toString()}`),
    placeholderData: keepPreviousData,
    refetchInterval: 30_000,
  });
}

export function useTrash() {
  return useQuery({
    queryKey: ["trash"],
    queryFn: () => call<{ items: TrashRow[]; total: number; days: number }>("/api/trash"),
    refetchInterval: 30_000,
  });
}

function useRefresh() {
  const qc = useQueryClient();
  return () => ["trash", "leads", "manual-outreach", "overview", "lead"].forEach((k) => qc.invalidateQueries({ queryKey: [k] }));
}

export function useRestoreLead() {
  const refresh = useRefresh();
  return useMutation({
    mutationFn: (id: string) => call<{ id: string; status: string }>(`/api/trash/${id}/restore`, { method: "POST", body: JSON.stringify({ done_by: "dashboard" }) }),
    onSuccess: () => {
      toast.success("Lead restored");
      refresh();
    },
    onError: (e: Error) => toast.error("Could not restore the lead", { description: e.message }),
  });
}

export function usePermanentlyDeleteTrashedLead() {
  const refresh = useRefresh();
  return useMutation({
    mutationFn: (id: string) => call<void>(`/api/trash/${id}`, { method: "DELETE" }),
    onSuccess: () => {
      toast.success("Lead permanently deleted");
      refresh();
    },
    onError: (e: Error) => toast.error("Could not permanently delete the lead", { description: e.message }),
  });
}

export function useTrashLead() {
  const refresh = useRefresh();
  return useMutation({
    mutationFn: ({ id, reason }: { id: string; reason: string }) =>
      call<{ id: string; status: string }>(`/api/leads/${id}/trash`, { method: "POST", body: JSON.stringify({ reason, done_by: "dashboard" }) }),
    onSuccess: () => {
      toast.success("Moved to Trash. You can restore it there for 15 days.");
      refresh();
    },
    onError: (e: Error) => toast.error("Could not delete the lead", { description: e.message }),
  });
}
