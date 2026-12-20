import { History, Search } from "lucide-react";
import { useMemo, useState } from "react";

import { Badge, DataTable, EmptyState, InlineError, InlineLoading, Section, StatusBadge } from "@/components/data";
import { PageHeader } from "@/components/layout/PageHeader";
import { NgoDonationDialog, OfferRoundBadge, Prices, useMyDonations, useOfferActions, Weight } from "@/components/ngo";
import { Input } from "@/components/ui/input";
import { fmtDate, fmtDateTime, fmtInt } from "@/lib/format";
import type { DonationStatus } from "@/lib/manager-api";
import { cn } from "@/lib/utils";

const FILTERS: { value: "ALL" | DonationStatus; label: string }[] = [
  { value: "ALL", label: "All" },
  { value: "OFFERED", label: "Offered" },
  { value: "ACCEPTED", label: "Accepted" },
  { value: "PICKED_UP", label: "Picked up" },
  { value: "REJECTED", label: "Rejected" },
  { value: "CANCELLED", label: "Cancelled" },
  { value: "EXPIRED", label: "Expired" },
];

/** When the donation last changed, from the recorded lifecycle timestamps. */
const lastEvent = (d: { picked_up_at: string | null; cancelled_at: string | null; responded_at: string | null; offered_at: string | null }) =>
  d.picked_up_at ?? d.cancelled_at ?? d.responded_at ?? d.offered_at;

export function HistoryPage() {
  const donations = useMyDonations();
  const actions = useOfferActions(() => donations.reload());
  const [filter, setFilter] = useState<"ALL" | DonationStatus>("ALL");
  const [q, setQ] = useState("");
  const [detail, setDetail] = useState<number | null>(null);
  const all = donations.data?.data ?? [];
  const counts = useMemo(() => Object.fromEntries(FILTERS.map((f) => [f.value, f.value === "ALL" ? all.length : all.filter((d) => d.status === f.value).length])), [all]);
  const rows = all.filter((d) => (filter === "ALL" || d.status === filter) && (!q.trim() || d.product_name.toLowerCase().includes(q.trim().toLowerCase())));

  return (
    <>
      <PageHeader title="Donation history" description="Every donation the store has offered to your NGO, newest first." />
      {actions.notice && <div className="mb-5">{actions.notice}</div>}
      <div className="mb-5 flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap gap-2" role="tablist" aria-label="Donation status">
          {FILTERS.map((f) => (
            <button
              key={f.value}
              type="button"
              role="tab"
              aria-selected={filter === f.value}
              data-testid={`hist-${f.value}`}
              onClick={() => setFilter(f.value)}
              className={cn(
                "inline-flex cursor-pointer items-center gap-2 rounded-xl border px-3 py-1.5 text-sm font-semibold transition-colors",
                filter === f.value ? "border-teal bg-teal/15 text-foreground" : "border-border bg-surface text-muted-foreground hover:text-foreground",
              )}
            >
              {f.label}
              <span className="rounded-md bg-surface-muted px-1.5 text-xs text-foreground" data-testid={`hist-count-${f.value}`}>{donations.data ? counts[f.value] : "…"}</span>
            </button>
          ))}
        </div>
        <label className="relative w-full sm:w-64">
          <span className="sr-only">Search product</span>
          <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden />
          <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Product" className="h-10 pl-9" data-testid="hist-search" />
        </label>
      </div>

      <Section title={FILTERS.find((f) => f.value === filter)!.label} testId="history-section"
        badge={<Badge><span data-testid="hist-shown">{fmtInt(rows.length)}</span></Badge>}>
        {donations.error ? <InlineError error={donations.error} onRetry={donations.reload} /> : donations.loading && !donations.data ? <InlineLoading /> : (
          <DataTable
            testId="history-table"
            rows={rows}
            rowKey={(r) => r.donation_id}
            onRowClick={(r) => setDetail(r.donation_id)}
            empty={<EmptyState icon={History} title="No donations here" />}
            columns={[
              { key: "id", header: "Donation", cell: (r) => <span className="font-semibold">#{r.donation_id}</span> },
              { key: "p", header: "Product", cell: (r) => <span className="flex flex-col"><span className="font-medium">{r.product_name}</span><span className="text-xs text-muted-foreground">{r.category_name}</span></span> },
              { key: "q", header: "Quantity", cell: (r) => <Weight d={r} /> },
              { key: "pr", header: "Offer", cell: (r) => <Prices d={r} /> },
              { key: "pb", header: "Pickup by", cell: (r) => fmtDate(r.pickup_by) },
              { key: "s", header: "Status", cell: (r) => (
                <span className="flex flex-col gap-1">
                  <StatusBadge status={r.status} />
                  <OfferRoundBadge d={r} />
                  {r.rejection_reason && <span className="max-w-48 truncate text-xs text-muted-foreground" title={r.rejection_reason}>{r.rejection_reason}</span>}
                </span>
              ) },
              { key: "u", header: "Last update", cell: (r) => <span className="text-xs">{fmtDateTime(lastEvent(r))}</span> },
            ]}
          />
        )}
      </Section>
      <NgoDonationDialog id={detail} onClose={() => setDetail(null)} actions={actions} />
      {actions.dialogs}
    </>
  );
}
