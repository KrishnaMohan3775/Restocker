import { ArrowRight, CheckCircle2, Loader2, Lock, TrendingUp, X } from "lucide-react";
import { useState } from "react";

import { Badge, InlineError, InlineLoading, Notice, StatusBadge } from "@/components/data";
import { Button } from "@/components/ui/button";
import { ApiError } from "@/lib/api";
import { fmtMoney } from "@/lib/format";
import { escalateDonation, getEscalation, type Donation, type EscalationInfo } from "@/lib/manager-api";
import { useApi } from "@/lib/useApi";
import { cn } from "@/lib/utils";

/** "55% off · ₹45.00 / unit" for a donation's recorded offer terms (display only). */
export function offerTermsText(d: Pick<Donation, "offer_discount_percent" | "offer_unit_price">): string {
  return d.offer_discount_percent != null ? `${d.offer_discount_percent}% off · ${fmtMoney(d.offer_unit_price)} / unit` : `${fmtMoney(d.offer_unit_price)} / unit`;
}

/**
 * Manager discount escalation for one donation offer round. Everything that decides (eligibility,
 * the next allowed level, the prices) comes from GET /api/donations/<id>/escalation; the slider only
 * lets the manager pick among the server's levels, and sp_escalate_donation_offer re-checks every
 * rule when the escalation is confirmed.
 */
export function OfferEscalationPanel({ donationId, onEscalated }: {
  donationId: number; onEscalated: (result: { previous: Donation; donation: Donation }, text: string) => void;
}) {
  const q = useApi((s) => getEscalation(donationId, s), [donationId]);
  if (q.loading && !q.data) return <InlineLoading label="Loading offer terms…" />;
  if (q.error) {
    return q.error.status === 503
      ? <p className="text-sm text-muted-foreground" data-testid="escalation-unavailable">Discount escalation needs the Phase 8 offer-round migration on this database.</p>
      : <InlineError error={q.error} onRetry={q.reload} />;
  }
  // Remount the slider when the server state changes (e.g. after a failed attempt and reload).
  const info = q.data!.data;
  return <EscalationBody key={`${info.donation_id}-${info.current_discount_percent}-${String(info.eligible)}`} info={info} onEscalated={onEscalated} reload={q.reload} />;
}

function EscalationBody({ info, onEscalated, reload }: {
  info: EscalationInfo; onEscalated: (result: { previous: Donation; donation: Donation }, text: string) => void; reload: () => void;
}) {
  const current = info.current_discount_percent;
  const [selected, setSelected] = useState<number>(current ?? info.min_discount_percent);
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const level = info.levels.find((l) => l.discount_percent === selected);
  const canConfirm = info.eligible && !!level?.selectable && selected === info.next_discount_percent;
  const atMax = current != null && current >= info.max_discount_percent;

  let hint: string;
  if (current != null && selected <= current) hint = `Choose a discount above the current ${current}%.`;
  else if (info.next_discount_percent != null && selected > info.next_discount_percent)
    hint = `Escalation goes one step at a time: the next allowed level is ${info.next_discount_percent}%.`;
  else hint = `${selected}% off the original price: ${fmtMoney(level?.offer_unit_price)} per unit.`;

  async function confirm() {
    if (!canConfirm || busy) return;
    setBusy(true);
    setError(null);
    try {
      const res = await escalateDonation(info.donation_id, selected);
      const d = res.data.donation;
      onEscalated(res.data, `Offer escalated to ${d.offer_discount_percent}% off (${fmtMoney(d.offer_unit_price)} per unit): donation #${d.donation_id}, round ${d.offer_round}, offered to ${d.ngo_name} with ${d.qty} units reserved. Donation #${info.donation_id} keeps its original terms.`);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "The escalation failed.");
      setConfirming(false);
      reload();
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="rounded-2xl border border-border p-4" data-testid="escalation-panel" data-eligible={String(info.eligible)}>
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <h3 className="flex items-center gap-2 text-sm font-bold text-foreground"><TrendingUp className="size-4" aria-hidden /> NGO offer discount</h3>
        {info.eligible ? <Badge tone="success">Escalation available</Badge>
          : atMax ? <Badge tone="warning">Maximum reached</Badge>
          : <Badge tone="neutral"><Lock className="size-3" aria-hidden /> Escalation not available</Badge>}
      </div>

      <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 text-sm" data-testid="escalation-current">
        <dt className="text-muted-foreground">Offer status</dt><dd><StatusBadge status={info.status} /> <span className="text-xs text-muted-foreground">round {info.offer_round}</span></dd>
        <dt className="text-muted-foreground">Original price</dt><dd>{fmtMoney(info.original_price)} <span className="text-xs text-muted-foreground">/ unit (basis for every round)</span></dd>
        <dt className="text-muted-foreground">Current discount</dt><dd data-testid="current-discount">{current != null ? `${current}%` : "not recorded"}</dd>
        <dt className="text-muted-foreground">Current offer price</dt><dd data-testid="current-price">{fmtMoney(info.current_offer_unit_price)} / unit</dd>
        <dt className="text-muted-foreground">Maximum</dt><dd>{info.max_discount_percent}% off, in {info.step_percent}% steps</dd>
      </dl>

      {!info.eligible && (
        <ul className="mt-3 flex flex-col gap-1.5" data-testid="escalation-reasons">
          {info.reasons.map((r) => (
            <li key={r} className="flex items-start gap-2 text-sm"><X className="mt-0.5 size-4 shrink-0 text-danger" aria-hidden />{r}</li>
          ))}
        </ul>
      )}

      {info.eligible && (
        <div className="mt-4" data-testid="escalation-slider-block">
          <label htmlFor={`discount-${info.donation_id}`} className="text-sm font-semibold">
            New discount: <span data-testid="selected-discount">{selected}%</span>
          </label>
          <input
            id={`discount-${info.donation_id}`}
            type="range"
            min={info.min_discount_percent}
            max={info.max_discount_percent}
            step={info.step_percent}
            value={selected}
            disabled={busy || confirming}
            onChange={(e) => { setSelected(Number(e.target.value)); setError(null); }}
            className="mt-2 w-full accent-teal"
            data-testid="discount-slider"
            aria-valuetext={`${selected}% off, ${fmtMoney(level?.offer_unit_price)} per unit`}
          />
          <ol className="mt-1 grid grid-cols-5 text-center text-xs" aria-hidden>
            {info.levels.map((l) => (
              <li key={l.discount_percent} className={cn("flex flex-col", l.discount_percent === selected ? "font-bold text-foreground" : "text-muted-foreground")}>
                <span>{l.discount_percent}%{l.is_current ? " · now" : ""}</span>
                <span>{fmtMoney(l.offer_unit_price)}</span>
              </li>
            ))}
          </ol>
          <p className={cn("mt-3 text-sm", canConfirm ? "text-foreground" : "text-muted-foreground")} data-testid="escalation-hint">{hint}</p>

          {!confirming ? (
            <div className="mt-3 flex justify-end">
              <Button variant="navy" disabled={!canConfirm || busy} onClick={() => setConfirming(true)} data-testid="review-escalation">
                Review escalation <ArrowRight />
              </Button>
            </div>
          ) : (
            <div className="mt-3 rounded-xl bg-surface-muted p-3" data-testid="escalation-confirm" role="group" aria-label="Confirm escalation">
              <p className="text-sm text-foreground">
                Offer {info.product_name} again at <strong>{selected}% off</strong>: <strong>{fmtMoney(level?.offer_unit_price)}</strong> per unit
                (was {current}% off, {fmtMoney(info.current_offer_unit_price)}). A new offer round is created and offered to the NGO chosen by the
                matching rules; its quantity is reserved until the NGO responds. Donation #{info.donation_id} keeps its original terms.
              </p>
              <div className="mt-3 flex justify-end gap-2">
                <Button variant="outline" onClick={() => setConfirming(false)} disabled={busy}>Back</Button>
                <Button variant="navy" onClick={confirm} disabled={busy} data-testid="confirm-escalation">
                  {busy ? <Loader2 className="animate-spin" aria-hidden /> : <CheckCircle2 aria-hidden />} Confirm {selected}% off
                </Button>
              </div>
            </div>
          )}
        </div>
      )}

      {error && <div className="mt-3"><Notice tone="danger" testId="escalation-error">{error}</Notice></div>}
      <p className="mt-3 text-xs text-muted-foreground">Prices use the {info.price_basis}. {info.note}</p>
    </section>
  );
}
