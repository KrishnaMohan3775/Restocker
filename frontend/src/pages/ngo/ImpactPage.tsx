import { CheckCircle2, IndianRupee, PackageCheck, Scale } from "lucide-react";
import { useMemo } from "react";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

import { EmptyState, InlineError, InlineLoading, KpiCard, Section } from "@/components/data";
import { axisProps, CHART, tip, tooltipStyle } from "@/components/charts/theme";
import { PageHeader } from "@/components/layout/PageHeader";
import { useMyDonations } from "@/components/ngo";
import { fmtInt, fmtMoney, fmtNum } from "@/lib/format";
import { ngoStats } from "@/pages/ngo/stats";

export function ImpactPage() {
  const donations = useMyDonations();
  const all = donations.data?.data ?? [];
  const s = useMemo(() => ngoStats(all), [all]);
  const picked = all.filter((d) => d.status === "PICKED_UP");

  const byCategory = useMemo(() => {
    const m = new Map<string, number>();
    for (const d of picked) m.set(d.category_name, (m.get(d.category_name) ?? 0) + d.picked_up_qty);
    return [...m].map(([category, units]) => ({ category, units })).sort((a, b) => b.units - a.units);
  }, [picked]);
  const byMonth = useMemo(() => {
    const m = new Map<string, number>();
    for (const d of picked) if (d.picked_up_at) m.set(d.picked_up_at.slice(0, 7), (m.get(d.picked_up_at.slice(0, 7)) ?? 0) + d.picked_up_qty);
    return [...m].sort(([a], [b]) => a.localeCompare(b)).map(([month, units]) => ({ month, units }));
  }, [picked]);

  const k = (v: number) => (donations.data ? v : undefined);
  return (
    <>
      <PageHeader title="Impact" description="What your NGO has received, computed from the completed pickups recorded by the store. Accepted donations count only once they are picked up." />
      <div className="grid grid-cols-2 gap-3 sm:gap-4 xl:grid-cols-4" data-testid="impact-kpis">
        <KpiCard testId="imp-pickups" label="Completed pickups" icon={CheckCircle2} tone="success" loading={donations.loading} unavailable={donations.error?.message} value={fmtInt(k(s.pickedUp))} />
        <KpiCard testId="imp-units" label="Units received" icon={PackageCheck} tone="success" loading={donations.loading} unavailable={donations.error?.message} value={fmtInt(k(s.unitsReceived))} />
        <KpiCard testId="imp-kg" label="Food received" icon={Scale} loading={donations.loading} unavailable={donations.error?.message} value={donations.data ? `${fmtNum(s.kgReceived)} kg` : undefined} hint="Units × product unit weight" />
        <KpiCard testId="imp-value" label="Retail value received" icon={IndianRupee} tone="accent" loading={donations.loading} unavailable={donations.error?.message} value={donations.data ? fmtMoney(s.retailValueReceived) : undefined} hint="At the batches' original prices" />
      </div>
      <p className="mt-3 text-sm text-muted-foreground" data-testid="impact-accepted-note">
        Not yet counted: {fmtInt(s.accepted)} accepted donation(s), {fmtInt(s.acceptedUnits)} units, awaiting pickup.
      </p>

      {donations.error ? <div className="mt-6"><InlineError error={donations.error} onRetry={donations.reload} /></div> : donations.loading && !donations.data ? <InlineLoading /> : !picked.length ? (
        <Section title="Received over time" className="mt-6"><EmptyState title="No completed pickups yet" message="Impact appears after the store records your first pickup." /></Section>
      ) : (
        <div className="mt-6 grid gap-6 xl:grid-cols-2">
          <Section title="Units received by month" description="Months with at least one completed pickup." testId="imp-month">
            <div className="h-64">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={byMonth}>
                  <CartesianGrid stroke={CHART.grid} vertical={false} />
                  <XAxis dataKey="month" {...axisProps} />
                  <YAxis {...axisProps} allowDecimals={false} />
                  <Tooltip {...tooltipStyle} formatter={tip(fmtInt, "Units")} />
                  <Bar dataKey="units" fill={CHART.primaryLine} radius={[6, 6, 0, 0]} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          </Section>
          <Section title="Units received by category" testId="imp-category">
            <div className="h-64">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={byCategory} layout="vertical" margin={{ left: 24 }}>
                  <CartesianGrid stroke={CHART.grid} horizontal={false} />
                  <XAxis type="number" {...axisProps} allowDecimals={false} />
                  <YAxis type="category" dataKey="category" {...axisProps} width={110} />
                  <Tooltip {...tooltipStyle} formatter={tip(fmtInt, "Units")} />
                  <Bar dataKey="units" fill={CHART.teal} radius={[0, 6, 6, 0]} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          </Section>
        </div>
      )}
    </>
  );
}
