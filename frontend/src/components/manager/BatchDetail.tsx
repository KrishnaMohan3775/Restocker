import { Database, FlaskConical } from "lucide-react";

import { DataTable, InlineError, InlineLoading, StatusBadge, SyntheticBadge } from "@/components/data";
import { DetailDialog, Facts } from "@/components/data/DetailDialog";
import { fmtDate, fmtDateTime, fmtInt, fmtMoney, fmtNum, fmtPct, fmtProb } from "@/lib/format";
import { getFlags, reasonLabel } from "@/lib/flags-api";
import { getBatch, getDonations, getPriceChanges, getRisk } from "@/lib/manager-api";
import { useApi } from "@/lib/useApi";

/** Everything about one batch: operational state (MySQL), price history, donations, and — clearly
 *  separated — any synthetic ML risk prediction for the same batch id. Reusable by later portals. */
/** showDonations=false for staff: /api/donations is manager/NGO only. */
export function BatchDetailDialog({ batchId, onClose, showDonations = true }: { batchId: number | null; onClose: () => void; showDonations?: boolean }) {
  const open = batchId != null;
  return (
    <DetailDialog open={open} onClose={onClose} title={open ? `Batch #${batchId}` : ""} testId="batch-detail">
      {open && <BatchDetailBody batchId={batchId} showDonations={showDonations} />}
    </DetailDialog>
  );
}

function BatchDetailBody({ batchId, showDonations }: { batchId: number; showDonations: boolean }) {
  const batch = useApi((s) => getBatch(batchId, s), [batchId]);
  const prices = useApi((s) => getPriceChanges({ batch_id: batchId }, s), [batchId]);
  const donations = useApi((s) => (showDonations ? getDonations({ batch_id: batchId }, s) : Promise.resolve(null)), [batchId, showDonations]);
  const flags = useApi((s) => getFlags({ batch_id: batchId }, s), [batchId]);
  const riskCurrent = useApi((s) => getRisk({ set: "current", batch_id: batchId }, s), [batchId]);
  const riskEval = useApi((s) => getRisk({ set: "evaluation", batch_id: batchId }, s), [batchId]);

  if (batch.loading) return <InlineLoading />;
  if (batch.error) return <InlineError error={batch.error} onRetry={batch.reload} />;
  const b = batch.data!.data;
  const ml = [...(riskCurrent.data?.data ?? []), ...(riskEval.data?.data ?? [])];

  return (
    <div className="flex flex-col gap-6">
      <section>
        <h3 className="mb-3 flex items-center gap-2 text-sm font-bold uppercase tracking-wide text-muted-foreground">
          <Database className="size-4" aria-hidden /> Operational record (MySQL)
        </h3>
        <div className="grid gap-x-10 gap-y-4 md:grid-cols-2">
          <Facts
            items={[
              ["Product", `${b.product_name} (#${b.product_id})`],
              ["Status", <StatusBadge key="s" status={b.status} />],
              ["Received", fmtDate(b.received_date)],
              ["Expiry", fmtDate(b.expiry_date)],
            ]}
          />
          <Facts
            items={[
              ["Remaining / reserved", `${fmtInt(b.qty_remaining)} / ${fmtInt(b.qty_reserved)}`],
              ["Available to sell", <span key="a" data-testid="batch-available">{fmtInt(b.qty_available)}</span>],
              ["Price (original → current)", `${fmtMoney(b.original_price)} → ${fmtMoney(b.current_price)}`],
              ["Operational risk score", fmtNum(b.risk_score)],
            ]}
          />
        </div>
      </section>

      <section>
        <h3 className="mb-2 text-sm font-bold uppercase tracking-wide text-muted-foreground">Price history</h3>
        {prices.error ? <InlineError error={prices.error} /> : prices.loading ? <InlineLoading /> : (
          <DataTable
            dense
            rows={prices.data!.data}
            rowKey={(r) => r.change_id}
            empty={<p className="text-sm text-muted-foreground">No price changes recorded for this batch.</p>}
            columns={[
              { key: "at", header: "Changed", cell: (r) => fmtDateTime(r.changed_at) },
              { key: "old", header: "Old", align: "right", cell: (r) => fmtMoney(r.old_price) },
              { key: "new", header: "New", align: "right", cell: (r) => fmtMoney(r.new_price) },
              { key: "d", header: "Discount", align: "right", cell: (r) => fmtPct(r.discount_percent, 2) },
              { key: "why", header: "Reason", cell: (r) => r.reason },
            ]}
          />
        )}
      </section>

      <section>
        <h3 className="mb-2 text-sm font-bold uppercase tracking-wide text-muted-foreground">Staff review flags</h3>
        {flags.error ? <InlineError error={flags.error} /> : flags.loading ? <InlineLoading /> : (
          <DataTable
            dense
            testId="batch-flags"
            rows={flags.data!.data}
            rowKey={(r) => r.flag_id}
            empty={<p className="text-sm text-muted-foreground">No review flags for this batch.</p>}
            columns={[
              { key: "id", header: "Flag", cell: (r) => `#${r.flag_id}` },
              { key: "r", header: "Reason", cell: (r) => reasonLabel(r.reason) + (r.note ? ` — ${r.note}` : "") },
              { key: "by", header: "Flagged", cell: (r) => `${fmtDateTime(r.flagged_at)} · ${r.flagged_by}` },
              { key: "s", header: "Status", cell: (r) => <StatusBadge status={r.status === "OPEN" ? "FLAG_OPEN" : "FLAG_RESOLVED"} /> },
            ]}
          />
        )}
      </section>

      {showDonations && <section>
        <h3 className="mb-2 text-sm font-bold uppercase tracking-wide text-muted-foreground">Donations</h3>
        {donations.error ? <InlineError error={donations.error} /> : donations.loading || !donations.data ? <InlineLoading /> : (
          <DataTable
            dense
            rows={donations.data.data}
            rowKey={(r) => r.donation_id}
            empty={<p className="text-sm text-muted-foreground">No donations for this batch.</p>}
            columns={[
              { key: "id", header: "Donation", cell: (r) => `#${r.donation_id}` },
              { key: "ngo", header: "NGO", cell: (r) => r.ngo_name },
              { key: "qty", header: "Qty", align: "right", cell: (r) => fmtInt(r.qty) },
              { key: "st", header: "Status", cell: (r) => <StatusBadge status={r.status} /> },
              { key: "pb", header: "Pickup by", cell: (r) => fmtDate(r.pickup_by) },
            ]}
          />
        )}
      </section>}

      <section className="rounded-2xl border border-dashed border-lavender p-4" data-testid="batch-ml">
        <h3 className="mb-2 flex flex-wrap items-center gap-2 text-sm font-bold uppercase tracking-wide text-muted-foreground">
          <FlaskConical className="size-4" aria-hidden /> Synthetic ML risk <SyntheticBadge />
        </h3>
        {riskCurrent.loading || riskEval.loading ? <InlineLoading /> : ml.length ? (
          <Facts
            items={ml.flatMap((r) => [
              ["Unsold probability", `${fmtProb(r.risk_probability)} (${r.prediction_set === "current_open_batches" ? "current" : "historical evaluation"})`],
              ["Predicted unsold", r.predicted_unsold == null ? "—" : r.predicted_unsold ? "Yes" : "No"],
              ["Model / predicted at", `${r.model_version} · ${fmtDateTime(r.prediction_at)}`],
            ] as [string, string][])}
          />
        ) : (
          <p className="text-sm text-muted-foreground">No ML prediction exists for this batch (predictions cover the synthetic history only).</p>
        )}
        <p className="mt-3 text-xs text-muted-foreground">Advisory only — never written to the operational risk score and never used for eligibility.</p>
      </section>
    </div>
  );
}
