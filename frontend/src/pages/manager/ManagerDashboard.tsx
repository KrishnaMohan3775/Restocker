import {
  AlertTriangle, Boxes, CalendarClock, ClipboardCheck, HandHeart, IndianRupee, LineChart as LineIcon, Package, ShieldAlert, Tag,
} from "lucide-react";
import { Link } from "react-router-dom";
import { Bar, BarChart, CartesianGrid, Cell, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

import { axisProps, CHART, tip, tooltipStyle } from "@/components/charts/theme";
import { Badge, DataTable, EmptyState, InlineError, InlineLoading, KpiCard, Section, StatusBadge, SyntheticBadge } from "@/components/data";
import { PageHeader } from "@/components/layout/PageHeader";
import { buttonVariants } from "@/components/ui/button";
import { fmtDate, fmtInt, fmtMoneyCompact, fmtNum } from "@/lib/format";
import {
  getDonationsReport, getExpiringSoon, getForecasts, getInventorySummary, getLowStock, getPrices, getProducts, getRisk,
} from "@/lib/manager-api";
import { useApi } from "@/lib/useApi";

/** Operational risk threshold of the donation rule (sp_match_donations: risk_score >= 0.70), used for display only. */
const DONATION_RISK_THRESHOLD = 0.7;
/** The markdown tiers apply up to 3 days before expiry (sp_apply_markdowns); display filter only. */
const MARKDOWN_WINDOW_DAYS = 3;

export function ManagerDashboard() {
  const products = useApi(getProducts);
  const inventory = useApi(getInventorySummary);
  const expiring = useApi(getExpiringSoon);
  const lowStock = useApi(getLowStock);
  const prices = useApi((s) => getPrices({}, s));
  const donations = useApi(getDonationsReport);
  const forecast = useApi((s) => getForecasts({}, s));
  const mlRisk = useApi((s) => getRisk({ set: "current" }, s));

  const productNames = new Map((products.data?.data ?? []).map((p) => [p.product_id, p.name]));
  const byStatus = Object.fromEntries((donations.data?.data.by_status ?? []).map((r) => [r.status, r.donations]));
  const sellable = prices.data?.data ?? [];
  const highRisk = sellable.filter((p) => p.risk_score >= DONATION_RISK_THRESHOLD);
  const mdCandidates = sellable.filter((p) => p.days_to_expiry != null && p.days_to_expiry <= MARKDOWN_WINDOW_DAYS && p.discount_percent === 0);
  const discounted = sellable.filter((p) => p.discount_percent > 0);

  const fcTotals = Object.values(
    (forecast.data?.data ?? []).reduce<Record<number, { name: string; total: number }>>((acc, r) => {
      acc[r.product_id] ??= { name: r.product_name ?? `#${r.product_id}`, total: 0 };
      acc[r.product_id].total += r.predicted_demand;
      return acc;
    }, {}),
  ).sort((a, b) => b.total - a.total);
  const fcSum = fcTotals.reduce((s, r) => s + r.total, 0);

  const s = inventory.data?.summary;
  const unavailable = (st: { error: { message: string } | null }) => (st.error ? st.error.message : null);

  return (
    <>
      <PageHeader title="Manager dashboard" description="Live operational data from the demo database, with synthetic ML insights clearly marked." />

      <div className="grid grid-cols-2 gap-3 sm:gap-4 xl:grid-cols-4" data-testid="kpis">
        <KpiCard testId="kpi-products" label="Products" icon={Package} value={fmtInt(products.data?.count)} loading={products.loading} unavailable={unavailable(products)} hint="In the catalogue" />
        <KpiCard testId="kpi-available" label="Units available" icon={Boxes} value={fmtInt(s?.units_available)} loading={inventory.loading} unavailable={unavailable(inventory)}
          hint={s ? `${fmtInt(s.units_reserved)} reserved for donations` : undefined} />
        <KpiCard testId="kpi-value" label="Stock value (retail)" icon={IndianRupee} tone="success" value={fmtMoneyCompact(s?.retail_value)} loading={inventory.loading} unavailable={unavailable(inventory)}
          hint={s ? `Stock on hand at current prices · incl. ${fmtInt(s.units_expired)} expired units` : undefined} />
        <KpiCard testId="kpi-expiring" label="Expiring within 7 days" icon={CalendarClock} tone="warning" value={fmtInt(expiring.data?.count)} loading={expiring.loading} unavailable={unavailable(expiring)} hint="Batches" />
        <KpiCard testId="kpi-lowstock" label="Low-stock products" icon={AlertTriangle} tone="warning" value={fmtInt(lowStock.data?.count)} loading={lowStock.loading} unavailable={unavailable(lowStock)} hint="Below reorder level" />
        <KpiCard testId="kpi-highrisk" label="High-risk sellable batches" icon={ShieldAlert} tone="danger" value={fmtInt(highRisk.length)} loading={prices.loading} unavailable={unavailable(prices)}
          hint={`Operational risk score ≥ ${DONATION_RISK_THRESHOLD.toFixed(2)}`} />
        <KpiCard testId="kpi-pending" label="Pending donation approvals" icon={ClipboardCheck} tone="accent" value={fmtInt(byStatus.PENDING_APPROVAL ?? 0)} loading={donations.loading} unavailable={unavailable(donations)} />
        <KpiCard testId="kpi-offers" label="Active donation offers" icon={HandHeart} tone="success" value={fmtInt((byStatus.OFFERED ?? 0) + (byStatus.ACCEPTED ?? 0))} loading={donations.loading} unavailable={unavailable(donations)}
          hint={donations.data ? `${fmtInt(byStatus.OFFERED ?? 0)} offered · ${fmtInt(byStatus.ACCEPTED ?? 0)} accepted` : undefined} />
      </div>

      <div className="mt-6 grid gap-6 xl:grid-cols-3">
        <Section
          className="xl:col-span-2"
          title="Demand forecast · next 7 days"
          badge={<SyntheticBadge />}
          testId="dash-forecast"
          description={forecast.data ? `Primary model ${forecast.data.forecast_run.model_version} · ${fmtInt(fcSum)} units predicted across ${fcTotals.length} products (forecast from ${fmtDate(forecast.data.forecast_run.origin_date)})` : "Synthetic-data forecast; advisory only."}
          actions={<Link to="/manager/forecasts" className={buttonVariants({ variant: "outline", size: "sm" })}><LineIcon /> Forecasts</Link>}
        >
          {forecast.loading ? <InlineLoading /> : forecast.error ? <InlineError error={forecast.error} onRetry={forecast.reload} /> : (
            <div className="h-72">
              <ResponsiveContainer>
                <BarChart data={fcTotals.slice(0, 10)} layout="vertical" margin={{ left: 8, right: 16 }}>
                  <CartesianGrid horizontal={false} stroke={CHART.grid} />
                  <XAxis type="number" {...axisProps} />
                  <YAxis type="category" dataKey="name" width={130} {...axisProps} />
                  <Tooltip {...tooltipStyle} cursor={{ fill: "var(--surface-muted)" }} formatter={tip(fmtNum, "Units (7 days)")} />
                  <Bar dataKey="total" radius={[0, 6, 6, 0]}>
                    {fcTotals.slice(0, 10).map((_, i) => <Cell key={i} fill={i === 0 ? CHART.orange : CHART.teal} />)}
                  </Bar>
                </BarChart>
              </ResponsiveContainer>
            </div>
          )}
        </Section>

        <Section title="Markdown opportunities" testId="dash-markdowns"
          description={`Sellable, undiscounted batches within ${MARKDOWN_WINDOW_DAYS} days of expiry. Final eligibility is decided by the markdown procedure.`}
          actions={<Link to="/manager/markdowns" className={buttonVariants({ variant: "outline", size: "sm" })}><Tag /> Markdowns</Link>}
        >
          {prices.loading ? <InlineLoading /> : prices.error ? <InlineError error={prices.error} onRetry={prices.reload} /> : (
            <>
              <div className="mb-4 flex gap-3">
                <Badge tone="warning">{mdCandidates.length} candidates</Badge>
                <Badge tone="success">{discounted.length} discounted</Badge>
              </div>
              {mdCandidates.length ? (
                <ul className="flex flex-col divide-y divide-border">
                  {mdCandidates.slice(0, 5).map((p) => (
                    <li key={p.batch_id} className="flex items-center justify-between gap-3 py-2.5 text-sm">
                      <span className="min-w-0">
                        <span className="block truncate font-semibold text-foreground">{p.product_name}</span>
                        <span className="text-xs text-muted-foreground">Batch #{p.batch_id} · {fmtInt(p.qty_available)} available</span>
                      </span>
                      <Badge tone={p.days_to_expiry! <= 1 ? "danger" : "warning"}>{p.days_to_expiry} d left</Badge>
                    </li>
                  ))}
                </ul>
              ) : <EmptyState title="No near-expiry stock" message="Nothing is within the markdown window right now." />}
            </>
          )}
        </Section>
      </div>

      <div className="mt-6 grid gap-6 xl:grid-cols-2">
        <Section title="Expiring soon" testId="dash-expiring" description="Batches expiring within 7 days (operational).">
          {expiring.loading ? <InlineLoading /> : expiring.error ? <InlineError error={expiring.error} onRetry={expiring.reload} /> : (
            <DataTable
              dense
              rows={expiring.data!.data.slice(0, 8)}
              rowKey={(r) => r.batch_id}
              empty={<EmptyState title="Nothing expires within 7 days" />}
              columns={[
                { key: "p", header: "Product", cell: (r) => <span className="font-semibold">{r.product_name}</span> },
                { key: "b", header: "Batch", cell: (r) => `#${r.batch_id}` },
                { key: "q", header: "Qty", align: "right", cell: (r) => fmtInt(r.qty_remaining) },
                { key: "d", header: "Expires", cell: (r) => <Badge tone={r.days_to_expiry <= 2 ? "danger" : "warning"}>{r.days_to_expiry} d · {fmtDate(r.expiry_date)}</Badge> },
                { key: "r", header: "Risk", align: "right", cell: (r) => fmtNum(r.risk_score) },
              ]}
            />
          )}
        </Section>

        <Section title="Donation pipeline" testId="dash-donations" description="All donations by status."
          actions={<Link to="/manager/donations" className={buttonVariants({ variant: "outline", size: "sm" })}><HandHeart /> Donations</Link>}>
          {donations.loading ? <InlineLoading /> : donations.error ? <InlineError error={donations.error} onRetry={donations.reload} /> : (
            <ul className="grid grid-cols-2 gap-3 sm:grid-cols-3">
              {(["PENDING_APPROVAL", "OFFERED", "ACCEPTED", "PICKED_UP", "REJECTED", "CANCELLED", "EXPIRED"] as const).map((st) => (
                <li key={st} className="rounded-xl bg-surface-muted p-3">
                  <StatusBadge status={st} />
                  <p className="mt-2 text-2xl font-extrabold text-foreground" data-testid={`pipeline-${st}`}>{fmtInt(byStatus[st] ?? 0)}</p>
                </li>
              ))}
            </ul>
          )}
        </Section>
      </div>

      <div className="mt-6 grid gap-6 xl:grid-cols-2">
        <Section title="Low-stock products" testId="dash-lowstock" description="Available, unexpired stock below the reorder level.">
          {lowStock.loading ? <InlineLoading /> : lowStock.error ? <InlineError error={lowStock.error} onRetry={lowStock.reload} /> : (
            <DataTable
              dense
              rows={[...lowStock.data!.data].sort((a, b) => b.total_available_stock - a.total_available_stock).slice(0, 8)}
              rowKey={(r) => r.product_id}
              empty={<EmptyState title="No low-stock products" />}
              columns={[
                { key: "p", header: "Product", cell: (r) => <span className="font-semibold">{r.product_name}</span> },
                { key: "c", header: "Category", cell: (r) => r.category_name },
                { key: "a", header: "Available", align: "right", cell: (r) => fmtInt(r.total_available_stock) },
                { key: "r", header: "Reorder at", align: "right", cell: (r) => fmtInt(r.reorder_level) },
              ]}
            />
          )}
        </Section>

        <Section title="ML unsold-risk alerts" badge={<SyntheticBadge />} testId="dash-mlrisk"
          description={mlRisk.data ? `Open batches model ${mlRisk.data.selection.model_version} predicts will not sell fully. Advisory only.` : "Advisory only."}
          actions={<Link to="/manager/risk" className={buttonVariants({ variant: "outline", size: "sm" })}><ShieldAlert /> Batch risk</Link>}>
          {mlRisk.loading ? <InlineLoading /> : mlRisk.error ? <InlineError error={mlRisk.error} onRetry={mlRisk.reload} /> : (
            <DataTable
              dense
              rows={mlRisk.data!.data.filter((r) => r.predicted_unsold).slice(0, 8)}
              rowKey={(r) => r.batch_id}
              empty={<EmptyState title="No predicted-unsold batches" />}
              columns={[
                { key: "b", header: "Batch", cell: (r) => `#${r.batch_id}` },
                { key: "p", header: "Product", cell: (r) => productNames.get(r.product_id) ?? `#${r.product_id}` },
                { key: "pr", header: "Probability", align: "right", cell: (r) => `${(r.risk_probability * 100).toFixed(1)}%` },
              ]}
            />
          )}
        </Section>
      </div>
    </>
  );
}
