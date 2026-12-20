import { useMemo, useState } from "react";
import { Area, AreaChart, Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

import { axisProps, CHART, tip, tooltipStyle } from "@/components/charts/theme";
import { DataTable, EmptyState, InlineError, InlineLoading, KpiCard, Notice, Section, Segmented } from "@/components/data";
import { PageHeader } from "@/components/layout/PageHeader";
import { fmtDate, fmtInt, fmtMoney, fmtMoneyCompact, fmtNum, fmtShortDate } from "@/lib/format";
import { getDonationsReport, getImpact, getInventorySummary, getSalesReport, getWaste } from "@/lib/manager-api";
import { useApi } from "@/lib/useApi";
import { HandHeart, Recycle, ShoppingBag, Trash2 } from "lucide-react";

type Range = "30" | "90" | "365" | "all";

export function AnalyticsPage() {
  const daily = useApi((s) => getSalesReport({ group_by: "day" }, s));
  const byCategory = useApi((s) => getSalesReport({ group_by: "category" }, s));
  const inventory = useApi(getInventorySummary);
  const waste = useApi(getWaste);
  const impact = useApi(getImpact);
  const donations = useApi(getDonationsReport);
  const [range, setRange] = useState<Range>("90");

  // Ranges are relative to the latest day that has sales (the synthetic history ends before "today").
  const series = useMemo(() => {
    const rows = (daily.data?.data ?? []).map((r) => ({ day: r.sale_day!, revenue: r.revenue, units: r.units_sold, markdown: r.markdown_amount }));
    if (range === "all" || !rows.length) return rows;
    return rows.slice(-Number(range));
  }, [daily.data, range]);
  const totals = series.reduce((a, r) => ({ revenue: a.revenue + r.revenue, units: a.units + r.units }), { revenue: 0, units: 0 });

  return (
    <>
      <PageHeader title="Analytics" description="Sales, inventory, waste and donation impact from the operational reporting endpoints." />

      <div className="grid grid-cols-2 gap-3 sm:gap-4 xl:grid-cols-4">
        <KpiCard testId="an-revenue" label={`Revenue (${range === "all" ? "all days" : `last ${range} sales days`})`} icon={ShoppingBag} tone="success"
          value={fmtMoneyCompact(totals.revenue)} hint={`${fmtInt(totals.units)} units sold`} loading={daily.loading} unavailable={daily.error?.message} />
        <KpiCard testId="an-waste" label="Expired unsold stock" icon={Trash2} tone="danger" value={fmtInt(waste.data?.summary.total_wasted_quantity)}
          hint={waste.data ? `≈ ${fmtMoney(waste.data.summary.total_estimated_waste_cost)} at unit cost` : undefined} loading={waste.loading} unavailable={waste.error?.message} />
        <KpiCard testId="an-donated" label="Units donated" icon={HandHeart} tone="accent" value={fmtInt(impact.data?.data.total_units_donated)}
          hint={impact.data ? `${fmtInt(impact.data.data.completed_donations)} completed pickups` : undefined} loading={impact.loading} unavailable={impact.error?.message} />
        <KpiCard testId="an-expired-batches" label="Expired batches with stock" icon={Recycle} tone="warning" value={fmtInt(impact.data?.data.expired_batches)}
          loading={impact.loading} unavailable={impact.error?.message} />
      </div>

      <Section className="mt-6" title="Sales trend" testId="an-sales-trend"
        description={daily.data?.data.length ? `Daily revenue and units sold up to ${fmtDate(daily.data.data[daily.data.data.length - 1].sale_day!)} (last recorded sales day).` : undefined}
        actions={<Segmented label="Range" value={range} onChange={setRange} options={[{ value: "30", label: "30 d" }, { value: "90", label: "90 d" }, { value: "365", label: "1 y" }, { value: "all", label: "All" }]} />}>
        {daily.error ? <InlineError error={daily.error} onRetry={daily.reload} /> : daily.loading ? <InlineLoading /> : series.length ? (
          <div className="h-80">
            <ResponsiveContainer>
              <AreaChart data={series} margin={{ left: 0, right: 16, top: 8 }}>
                <defs>
                  <linearGradient id="rev" x1="0" x2="0" y1="0" y2="1">
                    <stop offset="0%" stopColor={CHART.teal} stopOpacity={0.35} />
                    <stop offset="100%" stopColor={CHART.teal} stopOpacity={0} />
                  </linearGradient>
                </defs>
                <CartesianGrid stroke={CHART.grid} vertical={false} />
                <XAxis dataKey="day" tickFormatter={fmtShortDate} minTickGap={32} {...axisProps} />
                <YAxis yAxisId="r" tickFormatter={(v) => fmtMoneyCompact(v)} width={70} {...axisProps} />
                <YAxis yAxisId="u" orientation="right" width={50} {...axisProps} />
                <Tooltip {...tooltipStyle} labelFormatter={(l) => fmtDate(String(l))}
                  formatter={(v, n) => [n === "Revenue" ? fmtMoney(Number(v)) : fmtInt(Number(v)), String(n)]} />
                <Legend />
                <Area yAxisId="r" type="monotone" dataKey="revenue" name="Revenue" stroke={CHART.teal} strokeWidth={2} fill="url(#rev)" />
                <Area yAxisId="u" type="monotone" dataKey="units" name="Units sold" stroke={CHART.orange} strokeWidth={2} fill="none" />
              </AreaChart>
            </ResponsiveContainer>
          </div>
        ) : <EmptyState title="No sales recorded" />}
      </Section>

      <div className="mt-6 grid gap-6 xl:grid-cols-2">
        <Section title="Sales by category" testId="an-sales-category" description="All recorded sales.">
          {byCategory.error ? <InlineError error={byCategory.error} onRetry={byCategory.reload} /> : byCategory.loading ? <InlineLoading /> : (
            <div className="h-80">
              <ResponsiveContainer>
                <BarChart data={byCategory.data!.data} margin={{ left: 0, right: 8 }}>
                  <CartesianGrid stroke={CHART.grid} vertical={false} />
                  <XAxis dataKey="category_name" interval={0} angle={-25} textAnchor="end" height={70} {...axisProps} />
                  <YAxis tickFormatter={(v) => fmtMoneyCompact(v)} width={70} {...axisProps} />
                  <Tooltip {...tooltipStyle} cursor={{ fill: "var(--surface-muted)" }} formatter={tip(fmtMoney)} />
                  <Legend />
                  <Bar dataKey="revenue" name="Revenue" fill={CHART.teal} radius={[6, 6, 0, 0]} />
                  <Bar dataKey="markdown_amount" name="Markdown given" fill={CHART.orange} radius={[6, 6, 0, 0]} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          )}
        </Section>

        <Section title="Inventory by category" testId="an-inventory" description="Current stock on hand (units).">
          {inventory.error ? <InlineError error={inventory.error} onRetry={inventory.reload} /> : inventory.loading ? <InlineLoading /> : (
            <>
              <div className="h-80">
                <ResponsiveContainer>
                  <BarChart data={inventory.data!.data} margin={{ left: 0, right: 8 }}>
                    <CartesianGrid stroke={CHART.grid} vertical={false} />
                    <XAxis dataKey="category_name" interval={0} angle={-25} textAnchor="end" height={70} {...axisProps} />
                    <YAxis width={50} {...axisProps} />
                    <Tooltip {...tooltipStyle} cursor={{ fill: "var(--surface-muted)" }} formatter={tip(fmtInt)} />
                    <Legend />
                    <Bar dataKey="units_available" name="Available" stackId="a" fill={CHART.teal} />
                    <Bar dataKey="units_reserved" name="Reserved" stackId="a" fill={CHART.lavender} />
                    <Bar dataKey="units_expired" name="Expired" stackId="a" fill={CHART.orange} radius={[6, 6, 0, 0]} />
                  </BarChart>
                </ResponsiveContainer>
              </div>
              <p className="mt-2 text-xs text-muted-foreground">Inventory history over time is not available from the backend (only the current snapshot).</p>
            </>
          )}
        </Section>
      </div>

      <div className="mt-6 grid gap-6 xl:grid-cols-2">
        <Section title="Largest waste (expired, unreserved stock)" testId="an-waste-table">
          {waste.error ? <InlineError error={waste.error} onRetry={waste.reload} /> : waste.loading ? <InlineLoading /> : (
            <DataTable dense rows={[...waste.data!.data].sort((a, b) => b.estimated_waste_cost - a.estimated_waste_cost).slice(0, 10)} rowKey={(r) => r.batch_id}
              empty={<EmptyState title="No waste recorded" />}
              columns={[
                { key: "p", header: "Product", cell: (r) => r.product_name },
                { key: "b", header: "Batch", cell: (r) => `#${r.batch_id}` },
                { key: "e", header: "Expired", cell: (r) => fmtDate(r.expiry_date) },
                { key: "q", header: "Units", align: "right", cell: (r) => fmtInt(r.wasted_quantity) },
                { key: "c", header: "Cost", align: "right", cell: (r) => fmtMoney(r.estimated_waste_cost) },
              ]} />
          )}
        </Section>

        <Section title="Donation impact by NGO" testId="an-donations">
          {donations.error ? <InlineError error={donations.error} onRetry={donations.reload} /> : donations.loading ? <InlineLoading /> : (
            <>
              <Notice tone="info">
                {fmtInt(donations.data!.data.summary.donations)} donations in total · {fmtInt(donations.data!.data.summary.units_picked_up)} units picked up ·{" "}
                {fmtInt(donations.data!.data.summary.open_donations)} open
              </Notice>
              <div className="mt-3">
                <DataTable dense rows={donations.data!.data.by_ngo} rowKey={(r) => r.ngo_id} empty={<EmptyState title="No donations yet" />}
                  columns={[
                    { key: "n", header: "NGO", cell: (r) => r.ngo_name },
                    { key: "d", header: "Donations", align: "right", cell: (r) => fmtInt(r.donations) },
                    { key: "c", header: "Completed", align: "right", cell: (r) => fmtInt(r.completed_donations) },
                    { key: "o", header: "Open", align: "right", cell: (r) => fmtInt(r.open_donations) },
                    { key: "u", header: "Units donated", align: "right", cell: (r) => fmtNum(r.units_donated) },
                  ]} />
              </div>
            </>
          )}
        </Section>
      </div>
    </>
  );
}
