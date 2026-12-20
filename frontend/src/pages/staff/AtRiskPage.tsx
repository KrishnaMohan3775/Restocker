import { FlaskConical, ShieldAlert } from "lucide-react";
import { useMemo, useState } from "react";

import { Badge, DataTable, EmptyState, InlineError, InlineLoading, Section, Segmented, StatusBadge, SyntheticBadge } from "@/components/data";
import { FlagAction } from "@/components/flags";
import { useFlagging } from "@/components/flags/useFlagging";
import { PageHeader } from "@/components/layout/PageHeader";
import { BatchDetailDialog } from "@/components/manager/BatchDetail";
import { fmtInt, fmtMoney, fmtNum, fmtProb } from "@/lib/format";
import { getPrices, getProducts, getRisk } from "@/lib/manager-api";
import { useApi } from "@/lib/useApi";
import { ExpiryBadge, RISK_THRESHOLDS } from "@/pages/staff/shared";

type Threshold = (typeof RISK_THRESHOLDS)[number]["value"];

export function AtRiskPage() {
  const [threshold, setThreshold] = useState<Threshold>("0.70");
  const [detail, setDetail] = useState<number | null>(null);
  const sellable = useApi((s) => getPrices({}, s));
  const products = useApi((s) => getProducts(s));
  const ml = useApi((s) => getRisk({ set: "current", predicted_unsold: true }, s));
  const flagging = useFlagging(() => sellable.reload());

  const min = Number(threshold);
  const rows = useMemo(
    () => (sellable.data?.data ?? [])
      .filter((p) => p.risk_score >= min)
      .sort((a, b) => b.risk_score - a.risk_score || (a.days_to_expiry ?? 99) - (b.days_to_expiry ?? 99)),
    [sellable.data, min],
  );
  const names = useMemo(() => new Map((products.data?.data ?? []).map((p) => [p.product_id, p.name])), [products.data]);
  const hint = RISK_THRESHOLDS.find((t) => t.value === threshold)!.hint;

  return (
    <>
      <PageHeader title="At-risk stock" description="Sellable batches with a high operational risk score. Flag the ones the manager should act on." />
      {flagging.notice && <div className="mb-5">{flagging.notice}</div>}

      <Section
        title="Operational risk"
        testId="atrisk-section"
        badge={<Badge tone="danger"><span data-testid="atrisk-count">{sellable.data ? rows.length : "…"}</span> batches</Badge>}
        description={<>Risk score stored on each batch in the store database (<code>inventory_batch.risk_score</code>), filtered at {threshold} — {hint}. Only sellable stock is listed.</>}
        actions={<Segmented label="Minimum risk score" value={threshold} onChange={setThreshold} options={RISK_THRESHOLDS.map((t) => ({ value: t.value, label: t.label }))} />}
      >
        {sellable.error ? <InlineError error={sellable.error} onRetry={sellable.reload} /> : sellable.loading && !sellable.data ? <InlineLoading /> : (
          <DataTable
            testId="atrisk-table"
            rows={rows}
            rowKey={(r) => r.batch_id}
            onRowClick={(r) => setDetail(r.batch_id)}
            empty={<EmptyState icon={ShieldAlert} title="No sellable batch at this risk level" />}
            columns={[
              { key: "id", header: "Batch", cell: (r) => <span className="font-semibold">#{r.batch_id}</span> },
              { key: "p", header: "Product", cell: (r) => <span className="font-medium">{r.product_name}</span> },
              { key: "r", header: "Risk score", cell: (r) => (
                <span className="flex items-center gap-2">
                  <span className="h-2 w-20 overflow-hidden rounded-full bg-surface-muted" aria-hidden>
                    <span className="block h-full rounded-full bg-danger" style={{ width: `${Math.min(100, r.risk_score * 100)}%` }} />
                  </span>
                  <span className="tabular-nums font-semibold">{fmtNum(r.risk_score)}</span>
                </span>
              ) },
              { key: "e", header: "Expiry", cell: (r) => <ExpiryBadge days={r.days_to_expiry} date={r.expiry_date} /> },
              { key: "s", header: "Status", cell: (r) => <StatusBadge status={r.status} /> },
              { key: "a", header: "Available", align: "right", cell: (r) => fmtInt(r.qty_available) },
              { key: "pr", header: "Price", align: "right", cell: (r) => (r.discount_percent > 0 ? <span>{fmtMoney(r.current_price)} <span className="text-xs text-muted-foreground">(−{fmtNum(r.discount_percent)}%)</span></span> : fmtMoney(r.current_price)) },
              { key: "f", header: "", align: "right", cell: (r) => <FlagAction batch={r} openFlag={flagging.byBatch.get(r.batch_id)} onFlag={flagging.start} /> },
            ]}
          />
        )}
      </Section>

      <Section
        className="mt-6 border-dashed"
        title="Model predictions"
        testId="atrisk-ml"
        badge={<SyntheticBadge />}
        description="Batches the synthetic unsold-risk model predicts will not sell fully. These are predictions on the synthetic training history — not the operational risk score above, and not used for flagging or eligibility."
      >
        {ml.error ? <InlineError error={ml.error} onRetry={ml.reload} /> : ml.loading ? <InlineLoading /> : (
          <>
            <p className="mb-3 flex items-center gap-2 text-xs text-muted-foreground">
              <FlaskConical className="size-4" aria-hidden /> Model {ml.data!.selection.model_version} · {ml.data!.count} predicted unsold
            </p>
            <DataTable
              dense
              testId="atrisk-ml-table"
              rows={ml.data!.data.slice().sort((a, b) => b.risk_probability - a.risk_probability).slice(0, 10)}
              rowKey={(r) => `${r.batch_id}-${r.run_id}`}
              empty={<EmptyState title="No predicted-unsold batches" />}
              columns={[
                { key: "b", header: "Batch (synthetic id)", cell: (r) => `#${r.batch_id}` },
                { key: "p", header: "Product", cell: (r) => names.get(r.product_id) ?? `#${r.product_id}` },
                { key: "pr", header: "Unsold probability", align: "right", cell: (r) => fmtProb(r.risk_probability) },
              ]}
            />
          </>
        )}
      </Section>

      <BatchDetailDialog batchId={detail} onClose={() => setDetail(null)} showDonations={false} />
      {flagging.dialog}
    </>
  );
}
