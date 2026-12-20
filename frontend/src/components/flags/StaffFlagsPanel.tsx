import { CheckCircle2, Flag, Loader2, Search } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { Badge, DataTable, EmptyState, InlineError, InlineLoading, Notice, Section, Segmented } from "@/components/data";
import { FlagOutcome, FlagStatusBadge } from "@/components/flags";
import { FlagReviewDialog } from "@/components/flags/FlagReviewDialog";
import { BatchDetailDialog } from "@/components/manager/BatchDetail";
import { Button } from "@/components/ui/button";
import { ApiError } from "@/lib/api";
import {
  FLAG_OUTCOMES, getFlags, outcomeLabel, reasonLabel, resolveFlag,
  type FlagOutcome as OutcomeCode, type FlagStatus, type ReviewFlag,
} from "@/lib/flags-api";
import { fmtDate, fmtDateTime, fmtInt } from "@/lib/format";
import { useApi } from "@/lib/useApi";

export type Preset = { outcome?: OutcomeCode; donation_id?: number };

/** Manager view of batches staff flagged for review (Phase 5.3). Phase 5.5 adds "Review": the
 *  database's eligibility verdict, single-batch matching and the flag's history. Resolving only
 *  closes the flag (optionally recording the outcome); stock actions stay in the existing procedures.
 *  onChanged lets the page reload its donations after a match. */
export function StaffFlagsPanel({ refreshKey, onChanged }: { refreshKey?: unknown; onChanged?: () => void }) {
  const [status, setStatus] = useState<FlagStatus>("OPEN");
  // refreshKey: changes after a manager action on the page; a new value re-reads the flags' outcome.
  const flags = useApi((s) => getFlags({ status }, s), [status, refreshKey]);
  const [batchId, setBatchId] = useState<number | null>(null);
  const [resolving, setResolving] = useState<{ flag: ReviewFlag; preset: Preset } | null>(null);
  const [reviewing, setReviewing] = useState<ReviewFlag | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  return (
    <Section
      title="Staff review flags"
      testId="staff-flags"
      badge={flags.data && status === "OPEN" ? <Badge tone={flags.data.count ? "warning" : "neutral"}><span data-testid="staff-flags-count">{flags.data.count}</span> open</Badge> : undefined}
      description="Batches staff asked you to look at. Act with markdowns or matching as usual, then resolve the flag."
      actions={<Segmented label="Flag status" value={status} onChange={setStatus} options={[{ value: "OPEN", label: "Open" }, { value: "RESOLVED", label: "Resolved" }]} />}
    >
      {notice && <div className="mb-4"><Notice tone="success" onClose={() => setNotice(null)} testId="staff-flags-notice">{notice}</Notice></div>}
      {flags.error ? <InlineError error={flags.error} onRetry={flags.reload} /> : flags.loading && !flags.data ? <InlineLoading /> : (
        <DataTable
          dense
          testId="staff-flags-table"
          rows={flags.data!.data}
          rowKey={(r) => r.flag_id}
          onRowClick={(r) => setBatchId(r.batch_id)}
          empty={<EmptyState icon={Flag} title={status === "OPEN" ? "No open flags" : "No resolved flags"} message={status === "OPEN" ? "Staff have not flagged any batch for review." : undefined} />}
          columns={[
            { key: "f", header: "Flag", cell: (r) => <span className="font-semibold">#{r.flag_id}</span> },
            { key: "b", header: "Batch", cell: (r) => <span>#{r.batch_id} · {r.product_name}</span> },
            { key: "r", header: "Reason", cell: (r) => (
              <span className="flex flex-col">
                <span className="font-medium">{reasonLabel(r.reason)}</span>
                {r.note && <span className="max-w-64 truncate text-xs text-muted-foreground" title={r.note}>{r.note}</span>}
              </span>
            ) },
            { key: "by", header: "Flagged", cell: (r) => <span className="flex flex-col text-xs"><span>{fmtDateTime(r.flagged_at)}</span><span className="text-muted-foreground">{r.flagged_by}</span></span> },
            { key: "e", header: "Expiry", className: "whitespace-nowrap", cell: (r) => (r.expiry_date ? `${fmtDate(r.expiry_date)}${r.days_to_expiry != null ? ` (${r.days_to_expiry} d)` : ""}` : "—") },
            { key: "q", header: "Available", align: "right", cell: (r) => fmtInt(r.qty_available) },
            { key: "o", header: "Since flag", cell: (r) => <FlagOutcome flag={r} /> },
            status === "OPEN"
              ? { key: "a", header: "", align: "right", cell: (r) => (
                  <span className="flex justify-end gap-2" onClick={(e) => e.stopPropagation()}>
                    <Button size="sm" variant="primary" data-testid={`review-flag-${r.flag_id}`} onClick={() => setReviewing(r)}>
                      <Search /> Review
                    </Button>
                    <Button size="sm" variant="outline" data-testid={`resolve-${r.flag_id}`} onClick={() => setResolving({ flag: r, preset: {} })}>
                      <CheckCircle2 /> Resolve
                    </Button>
                  </span>
                ) }
              : { key: "res", header: "Resolved", cell: (r) => (
                  <span className="flex flex-col text-xs"><FlagStatusBadge flag={r} />{r.resolution_outcome && <span className="mt-1 font-semibold" data-testid={`outcome-${r.flag_id}`}>{outcomeLabel(r.resolution_outcome)}{r.resolution_donation_id ? ` · donation #${r.resolution_donation_id}` : ""}</span>}<span className="mt-1 text-muted-foreground">{r.resolved_by} · {fmtDateTime(r.resolved_at)}</span>{r.resolution_note && <span>{r.resolution_note}</span>}</span>
                ) },
          ]}
        />
      )}
      <BatchDetailDialog batchId={batchId} onClose={() => setBatchId(null)} />
      <FlagReviewDialog
        flag={reviewing}
        onClose={() => setReviewing(null)}
        onMatched={() => { flags.reload(); onChanged?.(); }}
        onResolve={(f, preset) => { setReviewing(null); setResolving({ flag: f, preset }); }}
      />
      <ResolveDialog
        flag={resolving?.flag ?? null}
        preset={resolving?.preset ?? {}}
        onClose={() => setResolving(null)}
        onResolved={(f) => {
          setResolving(null);
          setNotice(`Flag #${f.flag_id} on batch #${f.batch_id} resolved.`);
          flags.reload();
        }}
      />
    </Section>
  );
}

export function ResolveDialog({ flag, preset, onClose, onResolved }: {
  flag: ReviewFlag | null; preset: Preset; onClose: () => void; onResolved: (f: ReviewFlag) => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const [note, setNote] = useState("");
  const [outcome, setOutcome] = useState<OutcomeCode | "">("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const open = flag != null;
  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    if (open && !d.open) {
      setNote("");
      setOutcome(preset.outcome ?? "");
      setError(null);
      d.showModal();
    }
    if (!open && d.open) d.close();
  }, [open, preset.outcome]);

  async function submit() {
    if (!flag || busy) return;
    setBusy(true);
    setError(null);
    try {
      const { data } = await resolveFlag(flag.flag_id, {
        note: note.trim() || undefined,
        outcome: outcome || undefined,
        donation_id: outcome === "DONATION_OFFERED" ? preset.donation_id : undefined,
      });
      onResolved(data);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "The flag could not be resolved.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <dialog
      ref={ref}
      data-testid="resolve-dialog"
      onCancel={(e) => { e.preventDefault(); if (!busy) onClose(); }}
      aria-labelledby="resolve-title"
      className="m-auto w-[min(92vw,28rem)] rounded-2xl border border-border bg-surface p-0 text-foreground shadow-float backdrop:bg-black/40"
    >
      {flag && (
        <form className="p-6" onSubmit={(e) => { e.preventDefault(); void submit(); }}>
          <h2 id="resolve-title" className="text-lg font-bold">Resolve flag #{flag.flag_id}?</h2>
          <p className="mt-2 text-sm text-muted-foreground">
            Batch #{flag.batch_id} · {flag.product_name} — {reasonLabel(flag.reason)}. Resolving closes the flag only; it does not change stock.
          </p>
          <label className="mt-4 flex flex-col gap-1.5 text-sm font-semibold">
            Outcome <span className="text-xs font-normal text-muted-foreground">optional, shown to staff</span>
            <select
              value={outcome}
              onChange={(e) => setOutcome(e.target.value as OutcomeCode | "")}
              data-testid="resolve-outcome"
              className="h-10 rounded-xl border border-border bg-surface px-3 text-sm font-medium text-foreground"
            >
              <option value="">Not recorded</option>
              {FLAG_OUTCOMES.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
            </select>
            {outcome === "DONATION_OFFERED" && preset.donation_id && (
              <span className="text-xs font-normal text-muted-foreground">Linked to donation #{preset.donation_id}</span>
            )}
          </label>
          <label className="mt-4 flex flex-col gap-1.5 text-sm font-semibold">
            Note for staff <span className="text-xs font-normal text-muted-foreground">optional</span>
            <textarea
              value={note}
              onChange={(e) => setNote(e.target.value)}
              maxLength={255}
              rows={2}
              data-testid="resolve-note"
              placeholder="e.g. Marked down; offered to NGO"
              className="rounded-xl border border-border bg-surface px-3 py-2 text-sm font-normal text-foreground placeholder:text-muted-foreground focus-visible:border-teal focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-teal/40"
            />
          </label>
          {error && <div className="mt-3"><Notice tone="danger">{error}</Notice></div>}
          <div className="mt-5 flex justify-end gap-2">
            <Button variant="outline" onClick={onClose} disabled={busy}>Cancel</Button>
            <Button variant="navy" type="submit" disabled={busy} data-testid="confirm-resolve">
              {busy ? <Loader2 className="animate-spin" aria-hidden /> : <CheckCircle2 aria-hidden />} Resolve
            </Button>
          </div>
        </form>
      )}
    </dialog>
  );
}
