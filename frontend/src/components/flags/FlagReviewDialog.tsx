import { CheckCircle2, CircleSlash, Loader2, Sparkles } from "lucide-react";
import { useState } from "react";

import { Badge, InlineError, InlineLoading, Notice, StatusBadge } from "@/components/data";
import { DetailDialog, Facts } from "@/components/data/DetailDialog";
import { WorkflowTimeline } from "@/components/workflow/WorkflowTimeline";
import { Button } from "@/components/ui/button";
import { ApiError } from "@/lib/api";
import { reasonLabel, type ReviewFlag } from "@/lib/flags-api";
import { fmtDate, fmtDateTime, fmtInt, fmtNum } from "@/lib/format";
import type { Donation } from "@/lib/manager-api";
import { useApi } from "@/lib/useApi";
import { getEligibility, matchBatch } from "@/lib/workflow-api";
import { cn } from "@/lib/utils";

/**
 * Manager review of one staff flag (Phase 5.5): the database's eligibility verdict for the batch,
 * single-batch matching through the existing procedure (no rule can be overridden), and the flag's
 * audit trail. Approval of the resulting recommendation stays in the existing review dialog.
 */
export function FlagReviewDialog({ flag, onClose, onMatched, onResolve }: {
  flag: ReviewFlag | null; onClose: () => void;
  onMatched: (d: Donation) => void; onResolve: (flag: ReviewFlag, preset: { outcome?: "DONATION_OFFERED" | "NOT_ELIGIBLE"; donation_id?: number }) => void;
}) {
  const open = flag != null;
  return (
    <DetailDialog open={open} onClose={onClose} title={open ? `Review flag #${flag.flag_id}` : ""} testId="flag-review"
      subtitle={open ? `Batch #${flag.batch_id} · ${flag.product_name} · ${reasonLabel(flag.reason)}` : undefined}>
      {open && <Body flag={flag} onMatched={onMatched} onResolve={onResolve} />}
    </DetailDialog>
  );
}

function Body({ flag, onMatched, onResolve }: {
  flag: ReviewFlag; onMatched: (d: Donation) => void;
  onResolve: (flag: ReviewFlag, preset: { outcome?: "DONATION_OFFERED" | "NOT_ELIGIBLE"; donation_id?: number }) => void;
}) {
  const elig = useApi((s) => getEligibility(flag.batch_id, s), [flag.batch_id]);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<{ tone: "success" | "danger"; text: string; donation?: Donation } | null>(null);
  const [historyKey, setHistoryKey] = useState(0);

  async function match() {
    if (busy) return;
    setBusy(true);
    try {
      const { data } = await matchBatch(flag.batch_id);
      setResult({ tone: "success", donation: data.donation,
        text: `Donation #${data.donation.donation_id} created for ${data.donation.ngo_name} (${fmtInt(data.donation.qty)} units, pending approval). Approve it under “Needs approval”; stock is reserved only on approval.` });
      onMatched(data.donation);
    } catch (e) {
      setResult({ tone: "danger", text: e instanceof ApiError ? e.message : "Matching failed." });
    } finally {
      setBusy(false);
      elig.reload();
      setHistoryKey((k) => k + 1);
    }
  }

  const e = elig.data?.data;
  const notInstalled = elig.error?.status === 503;
  // An open donation is the only failing rule: the batch is already in the donation lifecycle.
  const inProgress = !!e && !e.eligible && !!e.open_donation && e.rules.every((r) => r.passed || r.rule === "no_open_donation");
  const linkedDonation = result?.donation?.donation_id ?? e?.open_donation?.donation_id;
  return (
    <div className="grid gap-x-10 gap-y-6 md:grid-cols-[1.25fr_1fr]">
      <section className="flex flex-col gap-4">
        <Facts
          items={[
            ["Flagged", `${fmtDateTime(flag.flagged_at)} · ${flag.flagged_by}`],
            ["Note", flag.note ?? "—"],
            ["Batch status", <StatusBadge key="s" status={flag.batch_status} />],
            ["Expiry", flag.expiry_date ? `${fmtDate(flag.expiry_date)} · ${flag.days_to_expiry} d` : "—"],
            ["Available / reserved", `${fmtInt(flag.qty_available)} / ${fmtInt(flag.qty_reserved)}`],
          ]}
        />

        <div className="rounded-2xl bg-surface-muted p-4" data-testid="eligibility">
          <h3 className="mb-2 flex flex-wrap items-center gap-2 text-sm font-bold text-foreground">
            Donation eligibility
            {e && (e.eligible ? <Badge tone="success">Eligible</Badge> : inProgress ? <Badge tone="info">Donation in progress</Badge> : <Badge tone="danger">Not eligible</Badge>)}
          </h3>
          {notInstalled ? <p className="text-sm text-muted-foreground">Eligibility checks need the Phase 5.5 workflow migration on this database.</p>
            : elig.error ? <InlineError error={elig.error} onRetry={elig.reload} />
            : !e ? <InlineLoading /> : (
              <>
                <ul className="flex flex-col gap-1.5" data-testid="eligibility-rules">
                  {e.rules.map((r) => (
                    <li key={r.rule} data-rule={r.rule} data-passed={r.passed} className="flex items-start gap-2 text-sm">
                      {r.passed ? <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-success" aria-hidden /> : <CircleSlash className="mt-0.5 size-4 shrink-0 text-danger" aria-hidden />}
                      <span className={cn(!r.passed && "font-semibold text-danger")}>
                        {r.description}
                        {r.value != null && <span className="text-muted-foreground"> — {typeof r.value === "number" ? fmtNum(r.value) : r.value}</span>}
                      </span>
                    </li>
                  ))}
                </ul>
                {e.open_donation && (
                  <p className="mt-2 text-sm text-muted-foreground">Open donation #{e.open_donation.donation_id} to {e.open_donation.ngo_name}: <StatusBadge status={e.open_donation.status} /></p>
                )}
                <p className="mt-2 text-xs text-muted-foreground">Decided by the database rules ({e.decided_by}). {e.note}</p>
              </>
            )}
        </div>

        {result && <Notice tone={result.tone} testId="match-result">{result.text}</Notice>}

        <div className="flex flex-wrap justify-end gap-2">
          {e && !e.eligible && !e.open_donation && (
            <Button variant="outline" onClick={() => onResolve(flag, { outcome: "NOT_ELIGIBLE" })} data-testid="resolve-not-eligible">
              Resolve as not eligible
            </Button>
          )}
          {linkedDonation && (
            <Button variant="outline" onClick={() => onResolve(flag, { outcome: "DONATION_OFFERED", donation_id: linkedDonation })} data-testid="resolve-donated">
              Resolve flag
            </Button>
          )}
          <Button variant="navy" onClick={match} disabled={!e?.eligible || busy} data-testid="match-batch"
            title={e && !e.eligible ? "The batch does not meet the donation rules" : undefined}>
            {busy ? <Loader2 className="animate-spin" aria-hidden /> : <Sparkles aria-hidden />} Match this batch
          </Button>
        </div>
      </section>

      <section>
        <h3 className="mb-3 text-sm font-bold uppercase tracking-wide text-muted-foreground">History</h3>
        <WorkflowTimeline key={historyKey} query={{ flag_id: flag.flag_id }} viewer="MANAGER" testId="flag-review-timeline" />
      </section>
    </div>
  );
}
