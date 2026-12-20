import { useMemo, useState } from "react";
import { Bar, BarChart, CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

import { axisProps, CHART, tip, tooltipStyle } from "@/components/charts/theme";
import { DataTable, EmptyState, InlineError, InlineLoading, Notice, Section, Segmented, Select, SyntheticBadge } from "@/components/data";
import { Facts } from "@/components/data/DetailDialog";
import { PageHeader } from "@/components/layout/PageHeader";
import { fmtDate, fmtDateTime, fmtNum, fmtShortDate } from "@/lib/format";
import { getForecasts, getProducts } from "@/lib/manager-api";
import { useApi } from "@/lib/useApi";

type Model = "hgb_poisson" | "all";

export function ForecastsPage() {
  const products = useApi(getProducts);
  const [product, setProduct] = useState<number | "">("");
  const [model, setModel] = useState<Model>("hgb_poisson");
  const fc = useApi((s) => getForecasts({ product_id: product || undefined, model }, s), [product, model]);

  const rows = fc.data?.data ?? [];
  const perDay = useMemo(() => {
    const m = new Map<string, { date: string; primary?: number; baseline?: number }>();
    for (const r of rows) {
      const e = m.get(r.forecast_date) ?? { date: r.forecast_date };
      if (r.model_id === "hgb_poisson") e.primary = (e.primary ?? 0) + r.predicted_demand;
      else e.baseline = (e.baseline ?? 0) + r.predicted_demand;
      m.set(r.forecast_date, e);
    }
    return [...m.values()].sort((a, b) => a.date.localeCompare(b.date));
  }, [rows]);
  const perProduct = useMemo(() => {
    const m = new Map<number, { product_id: number; name: string; total: number; days: number }>();
    for (const r of rows.filter((x) => x.model_id === "hgb_poisson")) {
      const e = m.get(r.product_id) ?? { product_id: r.product_id, name: r.product_name ?? `#${r.product_id}`, total: 0, days: 0 };
      e.total += r.predicted_demand;
      e.days += 1;
      m.set(r.product_id, e);
    }
    return [...m.values()].sort((a, b) => b.total - a.total);
  }, [rows]);

  return (
    <>
      <PageHeader title="Demand forecasts" description="Product-level daily demand for the 7 days after the synthetic history ends." />
      <Notice tone="info">
        <strong>Synthetic ML output.</strong> Forecasts come from a model trained on generated data (Phase 4D) and are advisory. They are not
        operational sales and were not validated on real store data. {fc.data?.disclaimer}
      </Notice>

      <div className="mt-5 flex flex-col gap-3 sm:flex-row sm:items-end">
        <div className="sm:w-72">
          <Select label="Product" value={product} onChange={(e) => setProduct(e.target.value ? Number(e.target.value) : "")} data-testid="forecast-product">
            <option value="">All products</option>
            {products.data?.data.map((p) => <option key={p.product_id} value={p.product_id}>{p.name}</option>)}
          </Select>
        </div>
        <Segmented label="Model" value={model} onChange={setModel} options={[{ value: "hgb_poisson", label: "Primary model" }, { value: "all", label: "Compare with baseline" }]} />
      </div>

      {fc.error ? <div className="mt-5"><InlineError error={fc.error} onRetry={fc.reload} /></div> : fc.loading && !fc.data ? <InlineLoading /> : (
        <div className="mt-5 grid gap-6 xl:grid-cols-3">
          <Section className="xl:col-span-2" title={product ? "Daily forecast" : "Daily forecast · all products"} badge={<SyntheticBadge />} testId="forecast-chart">
            {perDay.length ? (
              <div className="h-80">
                <ResponsiveContainer>
                  <LineChart data={perDay} margin={{ left: 0, right: 16, top: 8 }}>
                    <CartesianGrid stroke={CHART.grid} vertical={false} />
                    <XAxis dataKey="date" tickFormatter={fmtShortDate} {...axisProps} />
                    <YAxis {...axisProps} />
                    <Tooltip {...tooltipStyle} labelFormatter={(l) => fmtDate(String(l))} formatter={tip(fmtNum)} />
                    <Legend />
                    <Line type="monotone" dataKey="primary" name="Primary model (hgb_poisson)" stroke={CHART.teal} strokeWidth={3} dot={{ r: 3 }} />
                    {model === "all" && <Line type="monotone" dataKey="baseline" name="Seasonal-naive baseline" stroke={CHART.orange} strokeWidth={2} strokeDasharray="6 4" dot={false} />}
                  </LineChart>
                </ResponsiveContainer>
              </div>
            ) : <EmptyState title="No forecast for this selection" message={fc.data?.message} />}
          </Section>

          <Section title="Forecast run" testId="forecast-provenance" description="Provenance of the predictions shown.">
            {fc.data && (
              <Facts
                items={[
                  ["Run", <code key="r" className="text-xs">{fc.data.forecast_run.run_id}</code>],
                  ["Model", fc.data.forecast_run.model_version],
                  ["Baseline", fc.data.forecast_run.baseline_version],
                  ["Forecast from", fmtDate(fc.data.forecast_run.origin_date)],
                  ["Generated", fmtDateTime(fc.data.forecast_run.generated_at)],
                  ["Dataset", `${fc.data.forecast_run.dataset.etl_db} · ETL ${fc.data.forecast_run.dataset.etl_version}`],
                  ["Target", "Latent daily demand (units)"],
                ]}
              />
            )}
          </Section>

          {!product && (
            <Section className="xl:col-span-3" title="7-day demand by product" badge={<SyntheticBadge />} testId="forecast-products">
              <div className="grid gap-6 lg:grid-cols-2">
                <div className="h-96">
                  <ResponsiveContainer>
                    <BarChart data={perProduct.slice(0, 12)} layout="vertical" margin={{ left: 8, right: 16 }}>
                      <CartesianGrid horizontal={false} stroke={CHART.grid} />
                      <XAxis type="number" {...axisProps} />
                      <YAxis type="category" dataKey="name" width={140} {...axisProps} />
                      <Tooltip {...tooltipStyle} cursor={{ fill: "var(--surface-muted)" }} formatter={tip(fmtNum, "Units (7 days)")} />
                      <Bar dataKey="total" fill={CHART.teal} radius={[0, 6, 6, 0]} />
                    </BarChart>
                  </ResponsiveContainer>
                </div>
                <DataTable
                  dense
                  testId="forecast-table"
                  rows={perProduct}
                  rowKey={(r) => r.product_id}
                  onRowClick={(r) => setProduct(r.product_id)}
                  columns={[
                    { key: "n", header: "Product", cell: (r) => <span className="font-semibold">{r.name}</span> },
                    { key: "t", header: "7-day total", align: "right", cell: (r) => fmtNum(r.total) },
                    { key: "a", header: "Daily avg", align: "right", cell: (r) => fmtNum(r.total / r.days) },
                  ]}
                />
              </div>
            </Section>
          )}

          {product !== "" && (
            <Section className="xl:col-span-3" title="Forecast values" testId="forecast-values">
              <DataTable
                dense
                rows={rows}
                rowKey={(r) => `${r.forecast_date}-${r.model_id}`}
                columns={[
                  { key: "d", header: "Date", cell: (r) => fmtDate(r.forecast_date) },
                  { key: "h", header: "Horizon", align: "right", cell: (r) => `${r.horizon_days} d` },
                  { key: "m", header: "Model", cell: (r) => r.model_id },
                  { key: "v", header: "Predicted units", align: "right", cell: (r) => fmtNum(r.predicted_demand) },
                ]}
              />
            </Section>
          )}
        </div>
      )}
    </>
  );
}
