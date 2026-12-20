import { Check, Loader2, X } from "lucide-react";
import { useEffect, useRef, useState, type ReactNode } from "react";

import { Badge, ConfirmDialog, InlineError, InlineLoading, Notice, StatusBadge } from "@/components/data";
import { DetailDialog, Facts } from "@/components/data/DetailDialog";
import { Button } from "@/components/ui/button";
import { WorkflowTimeline } from "@/components/workflow/WorkflowTimeline";
import { ApiError } from "@/lib/api";
import { fmtDate, fmtDateTime, fmtInt, fmtMoney, fmtNum } from "@/lib/format";
import type { TimelineEvent } from "@/lib/manager-api";
import { acceptDonation, deadlinePassed, getMyDonation, getMyDonations, rejectDonation, type NgoDonation } from "@/lib/ngo-api";
import { useApi } from "@/lib/useApi";

/** All donations offered to the signed-in NGO (the backend scopes the list to its ngo_id). */
export function useMyDonations() {
  return useApi((s) => getMyDonations({}, s));
}

// ------------------------------------------------------------------ small display pieces

/** Pickup deadline from the server's days_to_pickup_deadline. */
export function DeadlineBadge({ d }: { d: NgoDonation }) {
  const days = d.days_to_pickup_deadline;
  const open = d.status === "OFFERED" || d.status === "ACCEPTED";
  if (!open || days == null) return <span className="text-sm">{fmtDate(d.pickup_by)}</span>;
  const tone = days < 0 ? "danger" : days <= 1 ? "warning" : "neutral";
  const label = days < 0 ? "deadline passed" : days === 0 ? "today" : days === 1 ? "tomorrow" : `in ${days} d`;
  return <Badge tone={tone}>{label} · {fmtDate(d.pickup_by)}</Badge>;
}

export function Weight({ d }: { d: NgoDonation }) {
  return <>{fmtInt(d.qty)} units{d.weight_kg != null && <span className="text-muted-foreground"> · {fmtNum(d.weight_kg)} kg</span>}</>;
}

export function Prices({ d }: { d: NgoDonation }) {
  return (
    <span data-testid={`ngo-price-${d.donation_id}`}>
      {d.offer_discount_percent != null && <strong className="mr-1.5 text-foreground">{d.offer_discount_percent}% off</strong>}
      {fmtMoney(d.offer_unit_price)} <span className="text-xs text-muted-foreground">/ unit · original {fmtMoney(d.offer_original_price ?? d.original_price)}</span>
    </span>
  );
}

/** Which offer round this is: the current (possibly revised) offer, or one a newer round replaced. */
export function OfferRoundBadge({ d }: { d: NgoDonation }) {
  if (d.superseded_by_round != null) {
    return <span data-testid={`round-${d.donation_id}`}><Badge tone="neutral">Superseded by revised offer (round {d.superseded_by_round})</Badge></span>;
  }
  if (d.offer_round != null && d.offer_round > 1) {
    return <span data-testid={`round-${d.donation_id}`}><Badge tone="info">Revised offer · round {d.offer_round}</Badge></span>;
  }
  return null;
}

const EVENT_LABEL: Record<string, string> = {
  MATCHED: "Matched to your NGO", APPROVED_OFFERED: "Offered by the store", ACCEPTED: "Accepted by you",
  REJECTED: "Rejected by you", PICKED_UP: "Pickup completed", CANCELLED: "Cancelled by the store", EXPIRED: "Expired (pickup deadline passed)",
};

export function Timeline({ events }: { events: TimelineEvent[] }) {
  return (
    <ol className="relative flex flex-col gap-4 border-l-2 border-border pl-5" data-testid="ngo-timeline">
      {events.map((e, i) => (
        <li key={i} className="relative">
          <span className="absolute -left-[27px] top-1 size-3 rounded-full border-2 border-surface bg-teal" aria-hidden />
          <p className="text-sm font-semibold text-foreground">{EVENT_LABEL[e.event] ?? e.event}</p>
          <p className="text-xs text-muted-foreground">{e.at ? fmtDateTime(e.at) : "time not recorded"}</p>
        </li>
      ))}
    </ol>
  );
}

// ------------------------------------------------------------------ accept / reject workflow

/**
 * Accept and reject through the backend procedures. One action at a time (busy), confirmation
 * first, the backend's answer shown afterwards (including 409 when the offer is no longer open),
 * and `onDone` reloads the caller's data in every case.
 */
export function useOfferActions(onDone: () => void) {
  const [accepting, setAccepting] = useState<NgoDonation | null>(null);
  const [rejecting, setRejecting] = useState<NgoDonation | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<{ tone: "success" | "danger"; text: string } | null>(null);

  async function run(fn: () => Promise<string>) {
    if (busy) return;
    setBusy(true);
    try {
      setNotice({ tone: "success", text: await fn() });
    } catch (e) {
      setNotice({ tone: "danger", text: e instanceof ApiError ? `${e.message}. The list has been refreshed.` : "The action failed." });
    } finally {
      setBusy(false);
      setAccepting(null);
      setRejecting(null);
      onDone();
    }
  }

  const noticeEl = notice && (
    <Notice tone={notice.tone} onClose={() => setNotice(null)} testId="ngo-notice">{notice.text}</Notice>
  );
  const dialogs = (
    <>
      <ConfirmDialog
        open={accepting != null}
        title={accepting ? `Accept donation #${accepting.donation_id}?` : ""}
        confirmLabel="Accept offer"
        busy={busy}
        onCancel={() => setAccepting(null)}
        onConfirm={() => {
          const d = accepting!;
          void run(async () => {
            await acceptDonation(d.donation_id);
            return `Donation #${d.donation_id} accepted. Collect ${fmtInt(d.qty)} × ${d.product_name} by ${fmtDate(d.pickup_by)}; the store confirms the pickup.`;
          });
        }}
      >
        {accepting && (
          <>
            You commit to collect <strong className="text-foreground">{fmtInt(accepting.qty)} × {accepting.product_name}</strong> by{" "}
            <strong className="text-foreground">{fmtDate(accepting.pickup_by)}</strong>. The stock stays reserved for you; it is
            deducted only when the store confirms the pickup.
          </>
        )}
      </ConfirmDialog>
      <RejectDialog
        donation={rejecting}
        busy={busy}
        onCancel={() => setRejecting(null)}
        onConfirm={(reason) => {
          const d = rejecting!;
          void run(async () => {
            await rejectDonation(d.donation_id, reason);
            return `Donation #${d.donation_id} rejected. The reserved stock has been returned to the store.`;
          });
        }}
      />
    </>
  );
  return { accept: setAccepting, reject: setRejecting, busy, notice: noticeEl, dialogs };
}

export type OfferActions = ReturnType<typeof useOfferActions>;

/** Buttons for an OFFERED donation. After the deadline the backend refuses acceptance, so the
 *  button says so; rejecting stays possible (the procedure allows it). */
export function OfferButtons({ d, actions, size = "sm" }: { d: NgoDonation; actions: OfferActions; size?: "sm" | "md" }) {
  if (d.status !== "OFFERED") return null;
  const late = deadlinePassed(d);
  return (
    <span className="flex flex-wrap justify-end gap-2" onClick={(e) => e.stopPropagation()}>
      <Button size={size} variant="outline" disabled={actions.busy} onClick={() => actions.reject(d)} data-testid={`reject-${d.donation_id}`}
        className="text-danger hover:text-danger">
        <X /> Reject
      </Button>
      <Button size={size} variant="navy" disabled={actions.busy || late} onClick={() => actions.accept(d)} data-testid={`accept-${d.donation_id}`}
        title={late ? "The pickup deadline has passed; the offer can no longer be accepted" : undefined}>
        <Check /> {late ? "Deadline passed" : "Accept"}
      </Button>
    </span>
  );
}

function RejectDialog({ donation, busy, onCancel, onConfirm }: {
  donation: NgoDonation | null; busy: boolean; onCancel: () => void; onConfirm: (reason?: string) => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const [reason, setReason] = useState("");
  const open = donation != null;
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    if (open && !el.open) {
      setReason("");
      el.showModal();
    }
    if (!open && el.open) el.close();
  }, [open]);
  return (
    <dialog
      ref={ref}
      data-testid="reject-dialog"
      aria-labelledby="reject-title"
      onCancel={(e) => { e.preventDefault(); if (!busy) onCancel(); }}
      className="m-auto w-[min(92vw,28rem)] rounded-2xl border border-border bg-surface p-0 text-foreground shadow-float backdrop:bg-black/40"
    >
      {donation && (
        <form className="p-6" onSubmit={(e) => { e.preventDefault(); if (!busy) onConfirm(reason.trim() || undefined); }}>
          <h2 id="reject-title" className="text-lg font-bold">Reject donation #{donation.donation_id}?</h2>
          <p className="mt-2 text-sm text-muted-foreground">
            {fmtInt(donation.qty)} × {donation.product_name}. The reserved stock goes back to the store. This cannot be undone.
          </p>
          <label className="mt-4 flex flex-col gap-1.5 text-sm font-semibold">
            Reason <span className="text-xs font-normal text-muted-foreground">optional, shared with the store</span>
            <textarea
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              maxLength={255}
              rows={2}
              data-testid="reject-reason"
              placeholder="e.g. No cold storage this week"
              className="rounded-xl border border-border bg-surface px-3 py-2 text-sm font-normal text-foreground placeholder:text-muted-foreground focus-visible:border-teal focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-teal/40"
            />
          </label>
          <div className="mt-5 flex justify-end gap-2">
            <Button variant="outline" onClick={onCancel} disabled={busy}>Cancel</Button>
            <Button type="submit" variant="navy" disabled={busy} data-testid="confirm-reject"
              className="bg-[#B91C1C] text-white hover:bg-[#991B1B] dark:bg-[#DC2626] dark:text-white">
              {busy ? <Loader2 className="animate-spin" aria-hidden /> : <X aria-hidden />} Reject offer
            </Button>
          </div>
        </form>
      )}
    </dialog>
  );
}

// ------------------------------------------------------------------ detail dialog

export function NgoDonationDialog({ id, onClose, actions }: { id: number | null; onClose: () => void; actions: OfferActions }) {
  const open = id != null;
  return (
    <DetailDialog open={open} onClose={onClose} title={open ? `Donation #${id}` : ""} testId="ngo-donation-detail">
      {open && <DetailBody id={id} actions={actions} onClose={onClose} />}
    </DetailDialog>
  );
}

function DetailBody({ id, actions, onClose }: { id: number; actions: OfferActions; onClose: () => void }) {
  const q = useApi((s) => getMyDonation(id, s), [id]);
  if (q.loading) return <InlineLoading />;
  if (q.error) return <InlineError error={q.error} onRetry={q.reload} />;
  const d = q.data!.data;
  const facts: [ReactNode, ReactNode][] = [
    ["Status", <StatusBadge key="s" status={d.status} />],
    ["Product", `${d.product_name} (${d.category_name})`],
    ["Batch", `#${d.batch_id}`],
    ["Quantity", <Weight key="w" d={d} />],
    ["Batch expiry", fmtDate(d.expiry_date)],
    ["Offer price", <Prices key="p" d={d} />],
    ...(d.offer_round != null ? [["Offer round", <span key="r" className="flex flex-wrap items-center gap-2">Round {d.offer_round} <OfferRoundBadge d={d} /></span>] as [ReactNode, ReactNode]] : []),
    ["Pickup deadline", <DeadlineBadge key="dl" d={d} />],
    ["Offered", fmtDateTime(d.offered_at)],
    ["Your response", d.responded_at ? fmtDateTime(d.responded_at) : "—"],
    ["Picked up", d.picked_up_at ? `${fmtInt(d.picked_up_qty)} units · ${fmtDateTime(d.picked_up_at)}` : "—"],
  ];
  if (d.rejection_reason) facts.push(["Rejection reason", d.rejection_reason]);
  if (d.cancelled_at) facts.push(["Cancelled", fmtDateTime(d.cancelled_at)]);
  return (
    <div className="grid gap-x-10 gap-y-6 md:grid-cols-[1.3fr_1fr]">
      <section>
        <Facts items={facts} />
        {d.status === "OFFERED" && (
          <div className="mt-5 flex flex-col gap-2 rounded-2xl bg-surface-muted p-4">
            <p className="text-sm text-muted-foreground">
              {deadlinePassed(d) ? "The pickup deadline has passed; this offer can no longer be accepted." : "Respond to this offer:"}
            </p>
            <OfferButtons d={d} actions={{ ...actions, accept: (x) => { onClose(); actions.accept(x); }, reject: (x) => { onClose(); actions.reject(x); } }} size="md" />
          </div>
        )}
        {d.status === "ACCEPTED" && (
          <p className="mt-5 rounded-2xl bg-surface-muted p-4 text-sm text-muted-foreground">
            Collect by {fmtDate(d.pickup_by)}. The store records the pickup; the stock is deducted at that moment.
            The accepted price is locked.
          </p>
        )}
        {d.superseded_by_round != null && (
          <p className="mt-5 rounded-2xl bg-surface-muted p-4 text-sm text-muted-foreground" data-testid="superseded-note">
            This offer is closed. The store replaced it with a revised offer (round {d.superseded_by_round}); if that offer was made to
            your NGO it is listed under Donation offers.
          </p>
        )}
      </section>
      <section>
        <h3 className="mb-3 text-sm font-bold uppercase tracking-wide text-muted-foreground">Timeline</h3>
        {/* Recorded audit trail (Phase 5.5); the timestamp-derived timeline is the fallback. */}
        <WorkflowTimeline query={{ donation_id: d.donation_id }} viewer="NGO" testId="ngo-timeline" fallback={<Timeline events={d.timeline} />} />
      </section>
    </div>
  );
}
