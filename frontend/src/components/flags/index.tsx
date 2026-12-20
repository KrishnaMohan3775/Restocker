import { CheckCircle2, Flag, Loader2, Tag, X } from "lucide-react";
import { useEffect, useRef, useState, type ReactNode } from "react";

import { Badge, InlineError, InlineLoading, Notice, StatusBadge } from "@/components/data";
import { DetailDialog, Facts } from "@/components/data/DetailDialog";
import { Button } from "@/components/ui/button";
import { ApiError } from "@/lib/api";
import { createFlag, FLAG_REASONS, getFlag, outcomeLabel, reasonLabel, type FlagReason, type ReviewFlag } from "@/lib/flags-api";
import { fmtDate, fmtDateTime, fmtInt, fmtMoney, fmtNum } from "@/lib/format";
import { useApi } from "@/lib/useApi";
import { WorkflowTimeline, type Viewer } from "@/components/workflow/WorkflowTimeline";
import { cn } from "@/lib/utils";

/** What a row needs to be flagged (Batch, ExpiringRow and price rows all provide it). */
export interface FlaggableBatch {
  batch_id: number; product_name: string; status: string; expiry_date: string | null;
  qty_available?: number; risk_score?: number;
}

// ------------------------------------------------------------------ status + outcome

export function FlagStatusBadge({ flag }: { flag: Pick<ReviewFlag, "status"> }) {
  return flag.status === "OPEN"
    ? <Badge tone="warning"><Flag className="size-3" aria-hidden /> Awaiting manager</Badge>
    : <Badge tone="success"><CheckCircle2 className="size-3" aria-hidden /> Resolved</Badge>;
}

/** Read-only facts the backend reports about the batch since the flag (no causality implied). */
export function FlagOutcome({ flag }: { flag: ReviewFlag }) {
  const items: ReactNode[] = [];
  if (flag.price_changes_since_flag > 0) {
    items.push(<Badge key="p" tone="info"><Tag className="size-3" aria-hidden /> Re-priced {flag.price_changes_since_flag}× since flag</Badge>);
  }
  if (flag.latest_donation_status) {
    items.push(
      <span key="d" className="inline-flex items-center gap-1 text-xs text-muted-foreground">
        Donation #{flag.latest_donation_id}: <StatusBadge status={flag.latest_donation_status} />
      </span>,
    );
  }
  if (!items.length) return <span className="text-xs text-muted-foreground">No price change or donation recorded</span>;
  return <span className="flex flex-wrap items-center gap-1.5" data-testid={`flag-outcome-${flag.flag_id}`}>{items}</span>;
}

/** Row action: an open flag shows its state; otherwise a "Flag" button for sellable stock.
 *  The backend makes the final eligibility decision (409 explains a refusal). */
export function FlagAction({ batch, openFlag, onFlag }: { batch: FlaggableBatch; openFlag?: ReviewFlag; onFlag: (b: FlaggableBatch) => void }) {
  if (openFlag) {
    return <span data-testid={`flagged-${batch.batch_id}`}><Badge tone="warning"><Flag className="size-3" aria-hidden /> Flagged #{openFlag.flag_id}</Badge></span>;
  }
  const sellable = (batch.status === "ACTIVE" || batch.status === "LOW_STOCK") && (batch.qty_available ?? 1) > 0;
  if (!sellable) return <span className="text-xs text-muted-foreground">—</span>;
  return (
    <Button
      size="sm"
      variant="outline"
      data-testid={`flag-${batch.batch_id}`}
      onClick={(e) => {
        e.stopPropagation();
        onFlag(batch);
      }}
    >
      <Flag /> Flag
    </Button>
  );
}

// ------------------------------------------------------------------ create dialog

export function FlagDialog({ batch, onClose, onCreated }: {
  batch: FlaggableBatch | null; onClose: () => void; onCreated: (flag: ReviewFlag) => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const [reason, setReason] = useState<FlagReason | null>(null);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const open = batch != null;

  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    if (open && !d.open) {
      setReason(null);
      setNote("");
      setError(null);
      d.showModal();
    }
    if (!open && d.open) d.close();
  }, [open]);

  const noteMissing = reason === "OTHER" && !note.trim();
  async function submit() {
    if (!batch || !reason || noteMissing || busy) return; // single submission at a time
    setBusy(true);
    setError(null);
    try {
      const { data } = await createFlag(batch.batch_id, { reason, ...(note.trim() ? { note: note.trim() } : {}) });
      onCreated(data);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "The flag could not be saved.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <dialog
      ref={ref}
      data-testid="flag-dialog"
      onCancel={(e) => {
        e.preventDefault();
        if (!busy) onClose();
      }}
      aria-labelledby="flag-title"
      className="m-auto w-[min(94vw,32rem)] rounded-2xl border border-border bg-surface p-0 text-foreground shadow-float backdrop:bg-black/40"
    >
      {batch && (
        <form
          className="p-6"
          onSubmit={(e) => {
            e.preventDefault();
            void submit();
          }}
        >
          <div className="flex items-start justify-between gap-3">
            <div>
              <h2 id="flag-title" className="text-lg font-bold">Flag batch #{batch.batch_id} for review</h2>
              <p className="mt-1 text-sm text-muted-foreground">
                {batch.product_name} · expires {fmtDate(batch.expiry_date)}
                {batch.qty_available != null && <> · {fmtInt(batch.qty_available)} available</>}
                {batch.risk_score != null && <> · risk {fmtNum(batch.risk_score)}</>}
              </p>
            </div>
            <button type="button" onClick={onClose} disabled={busy} aria-label="Close" className="flex size-9 shrink-0 cursor-pointer items-center justify-center rounded-xl hover:bg-surface-muted">
              <X className="size-5" aria-hidden />
            </button>
          </div>

          <fieldset className="mt-5">
            <legend className="mb-2 text-sm font-semibold">Reason</legend>
            <div className="grid gap-2 sm:grid-cols-2" role="radiogroup" aria-label="Reason">
              {FLAG_REASONS.map((r) => (
                <label
                  key={r.value}
                  className={cn(
                    "flex cursor-pointer flex-col rounded-xl border px-3 py-2.5 text-sm transition-colors",
                    reason === r.value ? "border-teal bg-teal/10" : "border-border hover:bg-surface-muted",
                  )}
                >
                  <span className="flex items-center gap-2 font-semibold">
                    <input type="radio" name="reason" value={r.value} checked={reason === r.value} onChange={() => setReason(r.value)} className="accent-teal" data-testid={`reason-${r.value}`} />
                    {r.label}
                  </span>
                  <span className="ml-6 text-xs text-muted-foreground">{r.hint}</span>
                </label>
              ))}
            </div>
          </fieldset>

          <label className="mt-4 flex flex-col gap-1.5 text-sm font-semibold">
            Note {reason === "OTHER" ? <span className="text-xs font-normal text-danger">required for “Other”</span> : <span className="text-xs font-normal text-muted-foreground">optional</span>}
            <textarea
              value={note}
              onChange={(e) => setNote(e.target.value)}
              maxLength={255}
              rows={3}
              data-testid="flag-note"
              aria-invalid={noteMissing}
              placeholder="What should the manager know? e.g. shelf position, packaging, customer interest"
              className="rounded-xl border border-border bg-surface px-3 py-2 text-sm font-normal text-foreground placeholder:text-muted-foreground focus-visible:border-teal focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-teal/40 aria-[invalid=true]:border-danger"
            />
            <span className="self-end text-xs font-normal text-muted-foreground">{note.length}/255</span>
          </label>

          {error && <div className="mt-3"><Notice tone="danger" testId="flag-error">{error}</Notice></div>}

          <p className="mt-3 text-xs text-muted-foreground">
            A flag asks the manager to review this batch. It does not change stock, prices or donations, and it does not
            make the batch eligible for donation: the database&apos;s donation rules decide that.
          </p>
          <div className="mt-5 flex justify-end gap-2">
            <Button variant="outline" onClick={onClose} disabled={busy}>Cancel</Button>
            <Button variant="navy" type="submit" disabled={!reason || noteMissing || busy} data-testid="submit-flag">
              {busy ? <Loader2 className="animate-spin" aria-hidden /> : <Flag aria-hidden />} Flag for review
            </Button>
          </div>
        </form>
      )}
    </dialog>
  );
}

// ------------------------------------------------------------------ detail

export function FlagDetailDialog({ flagId, onClose, viewer = "STAFF" }: { flagId: number | null; onClose: () => void; viewer?: Viewer }) {
  const open = flagId != null;
  return (
    <DetailDialog open={open} onClose={onClose} title={open ? `Review flag #${flagId}` : ""} testId="flag-detail">
      {open && <FlagDetailBody flagId={flagId} viewer={viewer} />}
    </DetailDialog>
  );
}

function FlagDetailBody({ flagId, viewer }: { flagId: number; viewer: Viewer }) {
  const q = useApi((s) => getFlag(flagId, s), [flagId]);
  if (q.loading) return <InlineLoading />;
  if (q.error) return <InlineError error={q.error} onRetry={q.reload} />;
  const f = q.data!.data;
  return (
    <div className="grid gap-x-10 gap-y-6 md:grid-cols-2">
      <section>
        <h3 className="mb-3 text-sm font-bold uppercase tracking-wide text-muted-foreground">Flag</h3>
        <Facts
          items={[
            ["Status", <FlagStatusBadge key="s" flag={f} />],
            ["Reason", reasonLabel(f.reason)],
            ["Note", f.note ?? "—"],
            ["Flagged", `${fmtDateTime(f.flagged_at)} · ${f.flagged_by}`],
            ["Resolved", f.resolved_at ? `${fmtDateTime(f.resolved_at)} · ${f.resolved_by}` : "—"],
            ["Outcome", <span key="oc" data-testid="flag-outcome">{outcomeLabel(f.resolution_outcome) ?? "—"}</span>],
            ["Manager note", f.resolution_note ?? "—"],
          ]}
        />
      </section>
      <section>
        <h3 className="mb-3 text-sm font-bold uppercase tracking-wide text-muted-foreground">Batch #{f.batch_id} now</h3>
        <Facts
          items={[
            ["Product", `${f.product_name} (${f.category_name})`],
            ["Status", <StatusBadge key="b" status={f.batch_status} />],
            ["Expiry", f.expiry_date ? `${fmtDate(f.expiry_date)}${f.days_to_expiry != null ? ` · ${f.days_to_expiry} d` : ""}` : "—"],
            ["Remaining / reserved", `${fmtInt(f.qty_remaining)} / ${fmtInt(f.qty_reserved)}`],
            ["Price (original → current)", `${fmtMoney(f.original_price)} → ${fmtMoney(f.current_price)}`],
            ["Since the flag", <FlagOutcome key="o" flag={f} />],
          ]}
        />
      </section>
      <section className="md:col-span-2">
        <h3 className="mb-3 text-sm font-bold uppercase tracking-wide text-muted-foreground">History</h3>
        <WorkflowTimeline query={{ flag_id: f.flag_id }} viewer={viewer} testId="flag-timeline" />
      </section>
    </div>
  );
}
