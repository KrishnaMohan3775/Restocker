import { CalendarClock, Gift, Info, Tag } from "lucide-react";
import { useState } from "react";

import { EmptyState, InlineError, InlineLoading, StatusBadge } from "@/components/data";
import { PageHeader } from "@/components/layout/PageHeader";
import { DeadlineBadge, NgoDonationDialog, OfferButtons, OfferRoundBadge, Prices, useMyDonations, useOfferActions, Weight } from "@/components/ngo";
import { Card } from "@/components/ui/card";
import { fmtDate } from "@/lib/format";

export function OffersPage() {
  const donations = useMyDonations();
  const actions = useOfferActions(() => donations.reload());
  const [detail, setDetail] = useState<number | null>(null);
  const offers = (donations.data?.data ?? []).filter((d) => d.status === "OFFERED")
    .sort((a, b) => (a.days_to_pickup_deadline ?? 0) - (b.days_to_pickup_deadline ?? 0));

  return (
    <>
      <PageHeader title="Donation offers" description="Offers the store has approved for your NGO. Each one reserves stock for you until you respond or the pickup deadline passes." />
      {actions.notice && <div className="mb-5">{actions.notice}</div>}
      {donations.error ? <InlineError error={donations.error} onRetry={donations.reload} /> : donations.loading && !donations.data ? <InlineLoading label="Loading offers…" /> : !offers.length ? (
        <Card><EmptyState icon={Gift} title="No open offers right now" message="When the store approves a donation for your NGO it appears here." /></Card>
      ) : (
        <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3" data-testid="offer-cards">
          {offers.map((d) => (
            <Card key={d.donation_id} data-testid={`offer-${d.donation_id}`} className="flex flex-col gap-4 p-5">
              <div className="flex items-start justify-between gap-3">
                <div className="min-w-0">
                  <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">{d.category_name} · donation #{d.donation_id}</p>
                  <h3 className="mt-1 text-lg font-bold text-foreground">{d.product_name}</h3>
                  <div className="mt-1"><OfferRoundBadge d={d} /></div>
                </div>
                <StatusBadge status={d.status} />
              </div>
              <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-2 text-sm">
                <dt className="text-muted-foreground">Quantity</dt><dd><Weight d={d} /></dd>
                <dt className="flex items-center gap-1 text-muted-foreground"><Tag className="size-3.5" aria-hidden /> Price</dt><dd><Prices d={d} /></dd>
                <dt className="text-muted-foreground">Batch expiry</dt><dd>{fmtDate(d.expiry_date)}</dd>
                <dt className="flex items-center gap-1 text-muted-foreground"><CalendarClock className="size-3.5" aria-hidden /> Pickup by</dt><dd><DeadlineBadge d={d} /></dd>
              </dl>
              <div className="mt-auto flex flex-wrap items-center justify-between gap-2 border-t border-border pt-4">
                <button type="button" onClick={() => setDetail(d.donation_id)} className="inline-flex cursor-pointer items-center gap-1 text-sm font-semibold text-foreground underline-offset-4 hover:underline" data-testid={`details-${d.donation_id}`}>
                  <Info className="size-4" aria-hidden /> Details
                </button>
                <OfferButtons d={d} actions={actions} />
              </div>
            </Card>
          ))}
        </div>
      )}
      <NgoDonationDialog id={detail} onClose={() => setDetail(null)} actions={actions} />
      {actions.dialogs}
    </>
  );
}
