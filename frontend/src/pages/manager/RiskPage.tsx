import { Database, FlaskConical } from "lucide-react";
import { useMemo, useState } from "react";

import { Badge, DataTable, EmptyState, InlineError, InlineLoading, Notice, Section, Segmented, StatusBadge, SyntheticBadge } from "@/components/data";
import { Facts } from "@/components/data/DetailDialog";
import { BatchDetailDialog } from "@/components/manager/BatchDetail";
import { PageHeader } from "@/components/layout/PageHeader";
import { fmtDate, fmtDateTime, fmtInt, fmtNum, fmtProb } from "@/lib/format";
import { getBatch, getProducts, getRisk, type Batch, type RiskRow } from "@/lib/manager-api";
import { useApi } from "@/lib/useApi";

type SetName = "current" | "evaluation";

function ProbabilityBar({ value, threshold }: { value: number; threshold: number | null }) {
  return (
    <span className="flex items-center justify-end gap-2">
      <span className="relative h-2 w-20 overflow-hidden rounded-full bg-surface-muted" aria-hidden>
        <span className="absolute inset-y-0 left-0 rounded-full" style={{ width: `${value * 100}%`, background: value >= (threshold ?? 0.5) ? "var(--danger)" : "#55BEC5" }} />
      </span>
      <span className="w-14 text-right font-semibold tabular-nums">{fmtProb(value)}</span>
    </span>
  );
}

export function RiskPage() {
  const [set, setSet] = useState<SetName>("current");
  const [batchId, setBatchId] = useState<number | null>(null);
  const risk = useApi((s) => getRisk({ set }, s), [set]);
  const products = useApi(getProducts);
  const names = useMemo(() => new Map((products.data?.data ?? []).map((p) => [p.product_id, p.name])), [products.data]);

  // Current predictions refer to open batches: show their operational record side by side (separate columns).
  const currentIds = set === "current" ? (risk.data?.data ?? []).map((r) => r.batch_id) : [];
  const ops = useApi(
    async (s) => {
      const out = new Map<number, Batch | null>();
      await Promise.all(currentIds.map((id) => getBatch(id, s).then((b) => out.set(id, b.data)).catch(() => out.set(id, null))));
      return out;
    },
    [currentIds.join(",")],
  );

  return (
    <>
      <PageHeader title="Batch unsold risk" description="Synthetic ML predictions of whether a batch will fully sell, shown next to the operational record." />
      <Notice tone="info">
        <strong>Two different signals.</strong> The <em>ML unsold probability</em> is an advisory, synthetic-data model output (Phase 4E). The
        <em> operational risk score</em> is the store's own heuristic stored in MySQL and used by the markdown and donation rules. ML predictions are
        never written to the operational score and never change eligibility.
      </Notice>

      <div className="mt-5">
        <Segmented
          label="Prediction set"
          value={set}
          onChange={setSet}
          options={[{ value: "current", label: "Current open batches" }, { value: "evaluation", label: "Historical evaluation" }]}
        />
      </div>

      {risk.error ? <div className="mt-5"><InlineError error={risk.error} onRetry={risk.reload} /></div> : risk.loading && !risk.data ? <InlineLoading /> : (
        <div className="mt-5 grid gap-6 xl:grid-cols-3">
          <Section
            className="xl:col-span-2"
            title={set === "current" ? "Current open-batch predictions" : "Historical out-of-time evaluation"}
            badge={<SyntheticBadge />}
            testId="risk-table-section"
            description={
              set === "current"
                ? `Model ${risk.data!.selection.model_version}. Superseded predictions (${risk.data!.selection.superseded_runs.length} run) are never shown as current.`
                : "Predictions made for already-finished batches, used to measure the model. Not current advice."
            }
          >
            <DataTable
              testId="risk-table"
              rows={risk.data!.data}
              rowKey={(r: RiskRow) => `${r.batch_id}-${r.prediction_set}`}
              onRowClick={(r) => setBatchId(r.batch_id)}
              empty={<EmptyState title="No predictions" message={risk.data!.message} />}
              columns={[
                { key: "b", header: "Batch", cell: (r) => <span className="font-semibold">#{r.batch_id}</span> },
                { key: "p", header: "Product", cell: (r) => names.get(r.product_id) ?? `#${r.product_id}` },
                { key: "at", header: "Predicted at", cell: (r) => fmtDateTime(r.prediction_at) },
                { key: "pr", header: <span className="inline-flex items-center gap-1"><FlaskConical className="size-3.5" aria-hidden /> ML probability</span>, align: "right", cell: (r) => <ProbabilityBar value={r.risk_probability} threshold={r.decision_threshold} /> },
                { key: "pu", header: "Predicted unsold", cell: (r) => (r.predicted_unsold == null ? "—" : r.predicted_unsold ? <Badge tone="danger">Yes</Badge> : <Badge tone="success">No</Badge>) },
                ...(set === "current"
                  ? [
                      { key: "os", header: <span className="inline-flex items-center gap-1"><Database className="size-3.5" aria-hidden /> Operational status</span>, cell: (r: RiskRow) => { const b = ops.data?.get(r.batch_id); return b ? <StatusBadge status={b.status} /> : "—"; } },
                      { key: "or", header: "Operational risk", align: "right" as const, cell: (r: RiskRow) => fmtNum(ops.data?.get(r.batch_id)?.risk_score) },
                      { key: "oe", header: "Expiry", cell: (r: RiskRow) => fmtDate(ops.data?.get(r.batch_id)?.expiry_date) },
                    ]
                  : []),
              ]}
            />
          </Section>

          <Section title="Model and data" testId="risk-provenance">
            <Facts
              items={[
                ["Risk run", <code key="r" className="text-xs">{risk.data!.selection.risk_run_id}</code>],
                ["Model version", risk.data!.selection.model_version],
                ["Current-version rule", risk.data!.selection.current_open_version_rule],
                ["Dataset", `${risk.data!.dataset.etl_db} · ETL ${risk.data!.dataset.etl_version}`],
                ["Records", fmtInt(risk.data!.count)],
                ["Target", "Batch not fully sold to customers"],
              ]}
            />
            <p className="mt-4 text-xs text-muted-foreground">
              In the demo, synthetic batch IDs coincide with the demo database because it is a copy of the same synthetic dataset.
            </p>
          </Section>
        </div>
      )}
      <BatchDetailDialog batchId={batchId} onClose={() => setBatchId(null)} />
    </>
  );
}
