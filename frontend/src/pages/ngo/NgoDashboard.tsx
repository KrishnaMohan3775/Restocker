import { ArrowRight, BadgeCheck, CheckCircle2, Clock, Gift, Inbox, PackageCheck, Scale, XCircle } from "lucide-react";
import { useMemo, useState } from "react";
import { Link } from "react-router-dom";

import { useAuth } from "@/auth/AuthProvider";
import { Badge, DataTable, EmptyState, InlineError, InlineLoading, KpiCard, Section, StatusBadge } from "@/components/data";
import { PageHeader } from "@/components/layout/PageHeader";
import { DeadlineBadge, NgoDonationDialog, OfferButtons, useMyDonations, useOfferActions, Weight } from "@/components/ngo";
import { fmtInt, fmtNum } from "@/lib/format";
import { getNgo } from "@/lib/manager-api";
import { deadlinePassed } from "@/lib/ngo-api";
import { useApi } from "@/lib/useApi";
import { LINK } from "@/pages/staff/shared";
import { ngoStats } from "@/pages/ngo/stats";

export function NgoDashboard() {
  const { user } = useAuth();
  const ngo = useApi((s) => getNgo(user!.ngo_id!, s), [user?.ngo_id]);
  const donations = useMyDonations();
  const actions = useOfferActions(() => donations.reload());
  const [detail, setDetail] = useState<number | null>(null);
  const all = donations.data?.data ?? [];
  const s = useMemo(() => ngoStats(all), [all]);
  const offers = all.filter((d) => d.status === "OFFERED");
  const accepted = all.filter((d) => d.status === "ACCEPTED");
  const k = (v: number) => (donations.data ? fmtInt(v) : undefined);

  return (
    <>
      <PageHeader
        title="NGO dashboard"
        description={
          <span data-testid="ngo-identity" className="flex flex-wrap items-center gap-2">
            {ngo.data ? (
              <>
                {ngo.data.data.name} · NGO #{ngo.data.data.ngo_id}
                {ngo.data.data.is_verified ? <Badge tone="success"><BadgeCheck className="size-3" aria-hidden /> Verified</Badge> : <Badge tone="warning">Not verified</Badge>}
                <span>· capacity {fmtNum(ngo.data.data.capacity_kg_per_day)} kg/day</span>
              </>
            ) : ngo.error ? "NGO details unavailable" : "Loading your NGO…"}
          </span>
        }
      />
      {actions.notice && <div className="mb-5">{actions.notice}</div>}

      <div className="grid grid-cols-2 gap-3 sm:gap-4 xl:grid-cols-3" data-testid="ngo-kpis">
        <KpiCard testId="nkpi-available" label="Available offers" icon={Gift} loading={donations.loading} unavailable={donations.error?.message}
          value={k(s.available)} hint="Offered to you, deadline not passed" />
        <KpiCard testId="nkpi-pending" label="Awaiting your response" icon={Clock} tone="warning" loading={donations.loading} unavailable={donations.error?.message}
          value={k(s.offered)} hint={s.offered - s.available ? `${s.offered - s.available} past the pickup deadline` : "All offers in OFFERED status"} />
        <KpiCard testId="nkpi-accepted" label="Accepted · awaiting pickup" icon={PackageCheck} tone="accent" loading={donations.loading} unavailable={donations.error?.message}
          value={k(s.accepted)} hint={`${fmtInt(s.acceptedUnits)} units not collected yet`} />
        <KpiCard testId="nkpi-completed" label="Completed pickups" icon={CheckCircle2} tone="success" loading={donations.loading} unavailable={donations.error?.message}
          value={k(s.pickedUp)} hint="Recorded by the store" />
        <KpiCard testId="nkpi-received" label="Units received" icon={Scale} tone="success" loading={donations.loading} unavailable={donations.error?.message}
          value={k(s.unitsReceived)} hint={`${fmtNum(s.kgReceived)} kg from completed pickups`} />
        <KpiCard testId="nkpi-rejected" label="Rejected by you" icon={XCircle} tone="danger" loading={donations.loading} unavailable={donations.error?.message}
          value={k(s.rejected)} hint={`${fmtInt(s.cancelled + s.expired)} cancelled or expired`} />
      </div>

      <div className="mt-6 grid gap-6 xl:grid-cols-2">
        <Section title="Offers awaiting your response" testId="ndash-offers" className="xl:col-span-2"
          description="Stock the store has reserved for you. Accept to commit to the pickup, or reject to release it."
          actions={<Link to="/ngo/offers" className={LINK}>All offers <ArrowRight className="size-4" /></Link>}>
          {donations.error ? <InlineError error={donations.error} onRetry={donations.reload} /> : donations.loading && !donations.data ? <InlineLoading /> : (
            <DataTable
              testId="ndash-offers-table"
              rows={offers}
              rowKey={(r) => r.donation_id}
              onRowClick={(r) => setDetail(r.donation_id)}
              empty={<EmptyState icon={Inbox} title="No open offers" message="New offers appear here when the store approves a donation for your NGO." />}
              columns={[
                { key: "p", header: "Product", cell: (r) => <span className="flex flex-col"><span className="font-medium">{r.product_name}</span><span className="text-xs text-muted-foreground">{r.category_name}</span></span> },
                { key: "q", header: "Quantity", cell: (r) => <Weight d={r} /> },
                { key: "pb", header: "Pickup by", cell: (r) => <DeadlineBadge d={r} /> },
                { key: "a", header: "", align: "right", cell: (r) => <OfferButtons d={r} actions={actions} /> },
              ]}
            />
          )}
        </Section>

        <Section title="Accepted · awaiting pickup" testId="ndash-accepted"
          actions={<Link to="/ngo/pickups" className={LINK}>Pickups <ArrowRight className="size-4" /></Link>}>
          {donations.loading && !donations.data ? <InlineLoading /> : (
            <DataTable
              dense
              rows={accepted}
              rowKey={(r) => r.donation_id}
              onRowClick={(r) => setDetail(r.donation_id)}
              empty={<EmptyState icon={PackageCheck} title="Nothing to collect" />}
              columns={[
                { key: "p", header: "Product", cell: (r) => r.product_name },
                { key: "q", header: "Qty", align: "right", cell: (r) => fmtInt(r.qty) },
                { key: "pb", header: "Collect by", cell: (r) => <DeadlineBadge d={r} /> },
              ]}
            />
          )}
        </Section>

        <Section title="Recent history" testId="ndash-history"
          actions={<Link to="/ngo/history" className={LINK}>History <ArrowRight className="size-4" /></Link>}>
          {donations.loading && !donations.data ? <InlineLoading /> : (
            <DataTable
              dense
              rows={all.filter((d) => d.status !== "OFFERED").slice(0, 6)}
              rowKey={(r) => r.donation_id}
              onRowClick={(r) => setDetail(r.donation_id)}
              empty={<EmptyState title="No past donations" />}
              columns={[
                { key: "id", header: "Donation", cell: (r) => `#${r.donation_id}` },
                { key: "p", header: "Product", cell: (r) => r.product_name },
                { key: "q", header: "Qty", align: "right", cell: (r) => fmtInt(r.qty) },
                { key: "s", header: "Status", cell: (r) => <StatusBadge status={r.status} /> },
              ]}
            />
          )}
        </Section>
      </div>

      {offers.some(deadlinePassed) && (
        <p className="mt-4 text-xs text-muted-foreground">Offers past their pickup deadline can no longer be accepted; the store expires them.</p>
      )}
      <NgoDonationDialog id={detail} onClose={() => setDetail(null)} actions={actions} />
      {actions.dialogs}
    </>
  );
}
