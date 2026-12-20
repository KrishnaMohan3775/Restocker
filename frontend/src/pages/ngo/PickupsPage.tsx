import { CheckCircle2, Info, MapPin, PackageCheck } from "lucide-react";
import { useState } from "react";

import { useAuth } from "@/auth/AuthProvider";
import { DataTable, EmptyState, InlineError, InlineLoading, Notice, Section } from "@/components/data";
import { PageHeader } from "@/components/layout/PageHeader";
import { DeadlineBadge, NgoDonationDialog, useMyDonations, useOfferActions, Weight } from "@/components/ngo";
import { fmtDate, fmtDateTime, fmtInt, fmtNum } from "@/lib/format";
import { getNgo } from "@/lib/manager-api";
import { useApi } from "@/lib/useApi";

export function PickupsPage() {
  const { user } = useAuth();
  const ngo = useApi((s) => getNgo(user!.ngo_id!, s), [user?.ngo_id]);
  const donations = useMyDonations();
  const actions = useOfferActions(() => donations.reload());
  const [detail, setDetail] = useState<number | null>(null);
  const all = donations.data?.data ?? [];
  const accepted = all.filter((d) => d.status === "ACCEPTED").sort((a, b) => a.pickup_by.localeCompare(b.pickup_by));
  const picked = all.filter((d) => d.status === "PICKED_UP")
    .sort((a, b) => (b.picked_up_at ?? "").localeCompare(a.picked_up_at ?? ""));
  const n = ngo.data?.data;

  return (
    <>
      <PageHeader title="Pickups" description="Donations you accepted and collections the store has recorded." />
      <div className="mb-5">
        <Notice tone="info" testId="pickup-info">
          Pickup completion is recorded by the store when you collect the goods; the stock is deducted at that moment.
          The system has no pickup scheduling or time slots — collect before the pickup deadline shown for each donation.
        </Notice>
      </div>

      <Section title="Accepted · awaiting pickup" testId="pickups-accepted"
        description={n ? <span className="flex items-center gap-1"><MapPin className="size-4" aria-hidden /> Your registered location: {n.lat != null && n.lng != null ? `${fmtNum(n.lat)}, ${fmtNum(n.lng)}` : "not recorded"}</span> : undefined}>
        {donations.error ? <InlineError error={donations.error} onRetry={donations.reload} /> : donations.loading && !donations.data ? <InlineLoading /> : (
          <DataTable
            testId="pickups-accepted-table"
            rows={accepted}
            rowKey={(r) => r.donation_id}
            onRowClick={(r) => setDetail(r.donation_id)}
            empty={<EmptyState icon={PackageCheck} title="Nothing waiting for pickup" message="Accepted offers appear here until the store records the pickup." />}
            columns={[
              { key: "id", header: "Donation", cell: (r) => <span className="font-semibold">#{r.donation_id}</span> },
              { key: "p", header: "Product", cell: (r) => <span className="flex flex-col"><span className="font-medium">{r.product_name}</span><span className="text-xs text-muted-foreground">{r.category_name}</span></span> },
              { key: "q", header: "Quantity", cell: (r) => <Weight d={r} /> },
              { key: "acc", header: "Accepted", cell: (r) => fmtDateTime(r.responded_at) },
              { key: "pb", header: "Collect by", cell: (r) => <DeadlineBadge d={r} /> },
              { key: "e", header: "Batch expiry", cell: (r) => fmtDate(r.expiry_date) },
              { key: "i", header: "", align: "right", cell: () => <Info className="ml-auto size-4 text-muted-foreground" aria-label="Details" /> },
            ]}
          />
        )}
      </Section>

      <Section title="Completed pickups" className="mt-6" testId="pickups-done"
        badge={donations.data ? <span className="text-sm font-normal text-muted-foreground">{fmtInt(picked.length)}</span> : undefined}>
        {donations.loading && !donations.data ? <InlineLoading /> : (
          <DataTable
            dense
            testId="pickups-done-table"
            rows={picked}
            rowKey={(r) => r.donation_id}
            onRowClick={(r) => setDetail(r.donation_id)}
            empty={<EmptyState icon={CheckCircle2} title="No completed pickups yet" />}
            columns={[
              { key: "id", header: "Donation", cell: (r) => `#${r.donation_id}` },
              { key: "p", header: "Product", cell: (r) => r.product_name },
              { key: "q", header: "Received", align: "right", cell: (r) => `${fmtInt(r.picked_up_qty)} units` },
              { key: "at", header: "Picked up", cell: (r) => fmtDateTime(r.picked_up_at) },
            ]}
          />
        )}
      </Section>
      <NgoDonationDialog id={detail} onClose={() => setDetail(null)} actions={actions} />
      {actions.dialogs}
    </>
  );
}
