import { Percent, Play } from "lucide-react";
import { useState } from "react";

import { Badge, ConfirmDialog, DataTable, EmptyState, InlineError, InlineLoading, Notice, Section } from "@/components/data";
import { BatchDetailDialog } from "@/components/manager/BatchDetail";
import { PageHeader } from "@/components/layout/PageHeader";
import { Button } from "@/components/ui/button";
import { ApiError } from "@/lib/api";
import { fmtDate, fmtDateTime, fmtInt, fmtMoney, fmtNum, fmtPct } from "@/lib/format";
import { getPriceChanges, getPrices, runMarkdowns } from "@/lib/manager-api";
import { useApi } from "@/lib/useApi";

/** Display window only; the procedure decides (tiers are documented in backend/README.md). */
const WINDOW = 3;

export function MarkdownsPage() {
  const sellable = useApi((s) => getPrices({}, s));
  const changes = useApi((s) => getPriceChanges({ limit: 15 }, s));
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<{ tone: "success" | "danger"; text: string } | null>(null);
  const [batchId, setBatchId] = useState<number | null>(null);

  const rows = sellable.data?.data ?? [];
  const candidates = rows.filter((p) => p.days_to_expiry != null && p.days_to_expiry <= WINDOW).sort((a, b) => (a.days_to_expiry ?? 0) - (b.days_to_expiry ?? 0));
  const discounted = rows.filter((p) => p.discount_percent > 0);

  async function run() {
    setBusy(true);
    try {
      const r = await runMarkdowns();
      setResult({ tone: "success", text: `Markdown run complete: ${r.data.batches_marked_down} batch(es) re-priced by the database rules.` });
      sellable.reload();
      changes.reload();
    } catch (e) {
      setResult({ tone: "danger", text: e instanceof ApiError ? e.message : "Markdown run failed." });
    } finally {
      setBusy(false);
      setConfirm(false);
    }
  }

  return (
    <>
      <PageHeader
        title="Markdowns"
        description="Expiry-based price reductions applied by the database procedure sp_apply_markdowns."
        actions={<Button variant="navy" onClick={() => setConfirm(true)} data-testid="run-markdowns"><Play /> Run markdowns</Button>}
      />
      {result && <div className="mb-5"><Notice tone={result.tone} onClose={() => setResult(null)} testId="markdown-result">{result.text}</Notice></div>}

      <Section title="Markdown rules" description="Prices are recomputed from the original price (never compounded). Batches with reserved stock or an open donation are skipped." className="mb-6">
        <div className="grid gap-3 sm:grid-cols-3">
          {[["≤ 1 day to expiry", "risk ≥ 0.60", "50% of original"], ["≤ 2 days", "risk ≥ 0.50", "65% of original"], ["≤ 3 days", "risk ≥ 0.40", "80% of original"]].map(([d, r, p]) => (
            <div key={d} className="rounded-xl bg-surface-muted p-4">
              <p className="text-sm font-semibold text-foreground">{d}</p>
              <p className="text-xs text-muted-foreground">Operational {r}</p>
              <p className="mt-2 inline-flex items-center gap-1 text-lg font-extrabold text-foreground"><Percent className="size-4 text-orange" aria-hidden />{p}</p>
            </div>
          ))}
        </div>
      </Section>

      <div className="grid gap-6 xl:grid-cols-2">
        <Section title={`Within ${WINDOW} days of expiry`} testId="md-candidates" description="Sellable batches in the markdown window. Whether a price changes is decided by the procedure (risk score, reservations, open donations).">
          {sellable.error ? <InlineError error={sellable.error} onRetry={sellable.reload} /> : sellable.loading && !sellable.data ? <InlineLoading /> : (
            <DataTable
              testId="md-candidates-table"
              rows={candidates}
              rowKey={(r) => r.batch_id}
              onRowClick={(r) => setBatchId(r.batch_id)}
              empty={<EmptyState title="No sellable stock within the markdown window" />}
              columns={[
                { key: "b", header: "Batch", cell: (r) => <span className="font-semibold">#{r.batch_id}</span> },
                { key: "p", header: "Product", cell: (r) => r.product_name },
                { key: "d", header: "Expires", cell: (r) => <Badge tone={(r.days_to_expiry ?? 9) <= 1 ? "danger" : "warning"}>{r.days_to_expiry} d · {fmtDate(r.expiry_date)}</Badge> },
                { key: "rk", header: "Risk", align: "right", cell: (r) => fmtNum(r.risk_score) },
                { key: "pr", header: "Price", align: "right", cell: (r) => (r.discount_percent > 0 ? <span><s className="text-muted-foreground">{fmtMoney(r.original_price)}</s> {fmtMoney(r.current_price)}</span> : fmtMoney(r.current_price)) },
                { key: "a", header: "Available", align: "right", cell: (r) => fmtInt(r.qty_available) },
              ]}
            />
          )}
        </Section>

        <Section title="Currently discounted" testId="md-discounted" description="Sellable batches priced below their original price.">
          {sellable.error ? <InlineError error={sellable.error} /> : sellable.loading && !sellable.data ? <InlineLoading /> : (
            <DataTable
              testId="md-discounted-table"
              rows={discounted}
              rowKey={(r) => r.batch_id}
              onRowClick={(r) => setBatchId(r.batch_id)}
              empty={<EmptyState title="No discounted batches" message="Run markdowns to apply the rules to near-expiry stock." />}
              columns={[
                { key: "b", header: "Batch", cell: (r) => <span className="font-semibold">#{r.batch_id}</span> },
                { key: "p", header: "Product", cell: (r) => r.product_name },
                { key: "o", header: "Original", align: "right", cell: (r) => fmtMoney(r.original_price) },
                { key: "c", header: "Current", align: "right", cell: (r) => <span className="font-semibold">{fmtMoney(r.current_price)}</span> },
                { key: "d", header: "Discount", align: "right", cell: (r) => <Badge tone="warning">{fmtPct(r.discount_percent)}</Badge> },
              ]}
            />
          )}
        </Section>
      </div>

      <Section className="mt-6" title="Recent price changes" testId="md-changes" description="Logged by the price-change trigger.">
        {changes.error ? <InlineError error={changes.error} onRetry={changes.reload} /> : changes.loading && !changes.data ? <InlineLoading /> : (
          <DataTable
            dense
            testId="md-changes-table"
            rows={changes.data!.data}
            rowKey={(r) => r.change_id}
            columns={[
              { key: "t", header: "Changed", cell: (r) => fmtDateTime(r.changed_at) },
              { key: "b", header: "Batch", cell: (r) => `#${r.batch_id}` },
              { key: "p", header: "Product", cell: (r) => r.product_name },
              { key: "o", header: "Old", align: "right", cell: (r) => fmtMoney(r.old_price) },
              { key: "n", header: "New", align: "right", cell: (r) => fmtMoney(r.new_price) },
              { key: "d", header: "Discount", align: "right", cell: (r) => fmtPct(r.discount_percent, 2) },
            ]}
          />
        )}
      </Section>

      <ConfirmDialog open={confirm} title="Run markdowns now?" confirmLabel="Run markdowns" busy={busy} onConfirm={run} onCancel={() => setConfirm(false)}>
        The database applies the markdown tiers to all eligible batches and logs every price change. Reserved stock and batches with open donations are skipped.
      </ConfirmDialog>
      <BatchDetailDialog batchId={batchId} onClose={() => setBatchId(null)} />
    </>
  );
}
