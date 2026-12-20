import { Activity, AlertTriangle, ArrowRight, Boxes, CalendarClock, Flag, Package, ShieldAlert } from "lucide-react";
import { Link } from "react-router-dom";

import { Badge, DataTable, EmptyState, InlineError, InlineLoading, KpiCard, Section } from "@/components/data";
import { FlagAction, FlagOutcome, FlagStatusBadge } from "@/components/flags";
import { useFlagging } from "@/components/flags/useFlagging";
import { PageHeader } from "@/components/layout/PageHeader";
import { ActivityList, ActivityState, useActivity } from "@/components/staff/ActivityFeed";
import { getFlags, reasonLabel } from "@/lib/flags-api";
import { fmtInt, fmtNum } from "@/lib/format";
import { getExpiringSoon, getInventorySummary, getLowStock, getPrices } from "@/lib/manager-api";
import { useApi } from "@/lib/useApi";
import { AT_RISK_DEFAULT, ExpiryBadge, LINK } from "@/pages/staff/shared";

export function StaffDashboard() {
  const inv = useApi((s) => getInventorySummary(s));
  const expiring = useApi((s) => getExpiringSoon(s));
  const low = useApi((s) => getLowStock(s));
  const sellable = useApi((s) => getPrices({}, s));
  const mine = useApi((s) => getFlags({ mine: true, limit: 5 }, s));
  const activity = useActivity();
  const flagging = useFlagging(() => {
    mine.reload();
    activity.reload();
  });

  const atRisk = (sellable.data?.data ?? [])
    .filter((p) => p.risk_score >= AT_RISK_DEFAULT)
    .sort((a, b) => b.risk_score - a.risk_score || (a.days_to_expiry ?? 99) - (b.days_to_expiry ?? 99));
  const openAll = flagging.openFlags.data?.count;
  const openMine = (flagging.openFlags.data?.data ?? []).filter((f) => mine.data?.data.some((m) => m.flag_id === f.flag_id)).length;

  return (
    <>
      <PageHeader title="Staff dashboard" description="Live stock from the store database. Flag batches that need the manager's attention." />
      {flagging.notice && <div className="mb-5">{flagging.notice}</div>}

      <div className="grid grid-cols-2 gap-3 sm:gap-4 xl:grid-cols-3" data-testid="staff-kpis">
        <KpiCard testId="skpi-available" label="Units available" icon={Package} loading={inv.loading} unavailable={inv.error?.message}
          value={fmtInt(inv.data?.summary.units_available)} hint={inv.data && `${fmtInt(inv.data.summary.units_reserved)} reserved for donations`} />
        <KpiCard testId="skpi-sellable" label="Sellable batches" icon={Boxes} loading={sellable.loading} unavailable={sellable.error?.message}
          value={fmtInt(sellable.data?.count)} hint="Active or low stock, unexpired, stock left" />
        <KpiCard testId="skpi-expiring" label="Expiring within 7 days" icon={CalendarClock} tone="warning" loading={expiring.loading} unavailable={expiring.error?.message}
          value={fmtInt(expiring.data?.count)} hint="Batches" />
        <KpiCard testId="skpi-atrisk" label="At-risk batches" icon={ShieldAlert} tone="danger" loading={sellable.loading} unavailable={sellable.error?.message}
          value={fmtInt(sellable.data ? atRisk.length : undefined)} hint={`Operational risk score ≥ ${AT_RISK_DEFAULT.toFixed(2)}`} />
        <KpiCard testId="skpi-lowstock" label="Low-stock products" icon={AlertTriangle} tone="warning" loading={low.loading} unavailable={low.error?.message}
          value={fmtInt(low.data?.count)} hint="Below reorder level" />
        <KpiCard testId="skpi-review" label="Awaiting manager review" icon={Flag} tone="accent" loading={flagging.openFlags.loading} unavailable={flagging.openFlags.error?.message}
          value={fmtInt(openAll)} hint={mine.data ? `${openMine} raised by you` : "Open flags"} />
      </div>

      <div className="mt-6 grid gap-6 xl:grid-cols-2">
        <Section title="Expiring soon" description="Batches expiring within 7 days (store report)." testId="sdash-expiring"
          actions={<Link to="/staff/inventory" className={LINK}>Inventory <ArrowRight className="size-4" /></Link>}>
          {expiring.error ? <InlineError error={expiring.error} onRetry={expiring.reload} /> : expiring.loading ? <InlineLoading /> : (
            <DataTable
              dense
              testId="sdash-expiring-table"
              rows={expiring.data!.data}
              rowKey={(r) => r.batch_id}
              empty={<EmptyState title="Nothing expiring this week" />}
              columns={[
                { key: "p", header: "Product", cell: (r) => <span className="font-medium">{r.product_name}</span> },
                { key: "b", header: "Batch", cell: (r) => `#${r.batch_id}` },
                { key: "q", header: "Qty", align: "right", cell: (r) => fmtInt(r.qty_remaining) },
                { key: "e", header: "Expires", cell: (r) => <ExpiryBadge days={r.days_to_expiry} date={r.expiry_date} /> },
                { key: "f", header: "", align: "right", cell: (r) => <FlagAction batch={r} openFlag={flagging.byBatch.get(r.batch_id)} onFlag={flagging.start} /> },
              ]}
            />
          )}
        </Section>

        <Section title="At-risk stock" description={`Sellable batches with an operational risk score ≥ ${AT_RISK_DEFAULT.toFixed(2)} (stored in the store database).`} testId="sdash-atrisk"
          actions={<Link to="/staff/at-risk" className={LINK}>At-risk stock <ArrowRight className="size-4" /></Link>}>
          {sellable.error ? <InlineError error={sellable.error} onRetry={sellable.reload} /> : sellable.loading ? <InlineLoading /> : (
            <DataTable
              dense
              testId="sdash-atrisk-table"
              rows={atRisk.slice(0, 6)}
              rowKey={(r) => r.batch_id}
              empty={<EmptyState icon={ShieldAlert} title="No high-risk stock" />}
              columns={[
                { key: "p", header: "Product", cell: (r) => <span className="font-medium">{r.product_name}</span> },
                { key: "b", header: "Batch", cell: (r) => `#${r.batch_id}` },
                { key: "r", header: "Risk", align: "right", cell: (r) => <Badge tone="danger">{fmtNum(r.risk_score)}</Badge> },
                { key: "e", header: "Expires", cell: (r) => <ExpiryBadge days={r.days_to_expiry} date={r.expiry_date} /> },
                { key: "f", header: "", align: "right", cell: (r) => <FlagAction batch={r} openFlag={flagging.byBatch.get(r.batch_id)} onFlag={flagging.start} /> },
              ]}
            />
          )}
        </Section>

        <Section title="My review flags" description="The latest batches you flagged and what has happened since." testId="sdash-myflags"
          actions={<Link to="/staff/flags" className={LINK}>All flags <ArrowRight className="size-4" /></Link>}>
          {mine.error ? <InlineError error={mine.error} onRetry={mine.reload} /> : mine.loading && !mine.data ? <InlineLoading /> : (
            <DataTable
              dense
              testId="sdash-myflags-table"
              rows={mine.data!.data}
              rowKey={(r) => r.flag_id}
              empty={<EmptyState icon={Flag} title="You have not flagged any batch" message="Use “Flag” on an expiring or at-risk batch." />}
              columns={[
                { key: "b", header: "Batch", cell: (r) => <span className="flex flex-col"><span className="font-medium">#{r.batch_id} · {r.product_name}</span><span className="text-xs text-muted-foreground">{reasonLabel(r.reason)}</span></span> },
                { key: "s", header: "Status", cell: (r) => <FlagStatusBadge flag={r} /> },
                { key: "o", header: "Since flag", cell: (r) => <FlagOutcome flag={r} /> },
              ]}
            />
          )}
        </Section>

        <Section title="Low stock" description="Products whose unexpired available stock is below the reorder level." testId="sdash-lowstock">
          {low.error ? <InlineError error={low.error} onRetry={low.reload} /> : low.loading ? <InlineLoading /> : (
            <DataTable
              dense
              rows={low.data!.data}
              rowKey={(r) => r.product_id}
              empty={<EmptyState title="No low-stock products" />}
              columns={[
                { key: "p", header: "Product", cell: (r) => <span className="font-medium">{r.product_name}</span> },
                { key: "c", header: "Category", cell: (r) => r.category_name },
                { key: "a", header: "Available", align: "right", cell: (r) => fmtInt(r.total_available_stock) },
                { key: "r", header: "Reorder at", align: "right", cell: (r) => fmtInt(r.reorder_level) },
              ]}
            />
          )}
        </Section>

        <Section title="Recent activity" className="xl:col-span-2" testId="sdash-activity"
          description="Flags, price changes, sales and receipts recorded in the database."
          actions={<Link to="/staff/activity" className={LINK}><Activity className="size-4" /> Activity</Link>}>
          <ActivityState state={activity}>{(events) => <ActivityList events={events} limit={6} />}</ActivityState>
        </Section>
      </div>
      {flagging.dialog}
    </>
  );
}
