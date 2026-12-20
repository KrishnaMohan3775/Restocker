import { CalendarX2, Check, CheckCircle2, CircleSlash, Info, PackageCheck, Search, Sparkles, TrendingUp, X } from "lucide-react";
import { useMemo, useState } from "react";

import { Badge, ConfirmDialog, DataTable, EmptyState, InlineError, InlineLoading, Notice, Section, StatusBadge } from "@/components/data";
import { DetailDialog, Facts } from "@/components/data/DetailDialog";
import { StaffFlagsPanel } from "@/components/flags/StaffFlagsPanel";
import { OfferEscalationPanel, offerTermsText } from "@/components/manager/OfferEscalation";
import { WorkflowTimeline } from "@/components/workflow/WorkflowTimeline";
import { PageHeader } from "@/components/layout/PageHeader";
import { Button } from "@/components/ui/button";
import { ApiError } from "@/lib/api";
import { fmtDate, fmtDateTime, fmtInt, fmtMoney, fmtNum } from "@/lib/format";
import {
  approveDonation, cancelDonation, confirmPickup, expireDonations, getBatchRecommendations, getDonation, getDonations, getNgo, runMatching,
  type Donation, type DonationStatus,
} from "@/lib/manager-api";
import { useApi } from "@/lib/useApi";
import { cn } from "@/lib/utils";
import { getEligibility } from "@/lib/workflow-api";

type Tab = "pending" | "offered" | "accepted" | "completed" | "closed";
const TABS: { value: Tab; label: string; statuses: DonationStatus[] }[] = [
  { value: "pending", label: "Needs approval", statuses: ["PENDING_APPROVAL"] },
  { value: "offered", label: "Offered to NGO", statuses: ["OFFERED"] },
  { value: "accepted", label: "Awaiting pickup", statuses: ["ACCEPTED"] },
  { value: "completed", label: "Picked up", statuses: ["PICKED_UP"] },
  { value: "closed", label: "Rejected / cancelled / expired", statuses: ["REJECTED", "CANCELLED", "EXPIRED"] },
];

type Pending = { kind: "match" } | { kind: "expire" } | { kind: "cancel"; donation: Donation } | { kind: "pickup"; donation: Donation };

export function DonationsPage() {
  const all = useApi((s) => getDonations({}, s));
  const [tab, setTab] = useState<Tab>("pending");
  const [review, setReview] = useState<Donation | null>(null);
  const [detail, setDetail] = useState<number | null>(null);
  const [escalating, setEscalating] = useState<Donation | null>(null);
  const [pending, setPending] = useState<Pending | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<{ tone: "success" | "danger" | "info"; text: string } | null>(null);

  const donations = all.data?.data ?? [];
  const counts = useMemo(() => Object.fromEntries(TABS.map((t) => [t.value, donations.filter((d) => t.statuses.includes(d.status)).length])), [donations]);
  const rows = donations.filter((d) => TABS.find((t) => t.value === tab)!.statuses.includes(d.status));

  // Phase 6: the staff-flags panel re-reads after manager actions only (a counter), not on the first load.
  const [flagsVersion, setFlagsVersion] = useState(0);
  const refresh = () => {
    all.reload();
    setFlagsVersion((v) => v + 1);
  };

  async function act(fn: () => Promise<string>) {
    setBusy(true);
    try {
      setNotice({ tone: "success", text: await fn() });
      refresh();
    } catch (e) {
      setNotice({ tone: "danger", text: e instanceof ApiError ? e.message : "The action failed." });
      refresh();
    } finally {
      setBusy(false);
      setPending(null);
    }
  }

  /** After a confirmed escalation: close the dialogs, show the server's result, open the offered tab. */
  function escalated(text: string) {
    setEscalating(null);
    setDetail(null);
    setNotice({ tone: "success", text });
    setTab("offered");
    refresh();
  }

  function confirmPending() {
    if (!pending) return;
    if (pending.kind === "match") {
      act(async () => {
        const r = await runMatching();
        setTab("pending");
        return r.data.donations_created
          ? `Matching created ${r.data.donations_created} new recommendation(s). Review them below.`
          : "Matching ran: no new eligible batch/NGO pairs (the database rules were not met by any batch).";
      });
    } else if (pending.kind === "expire") {
      act(async () => {
        const { data } = await expireDonations();
        return data.expired_donations
          ? `Expired ${data.expired_donations} overdue donation(s); ${data.units_released} reserved units released.`
          : "Expiry check complete: nothing was overdue.";
      });
    } else if (pending.kind === "cancel") {
      const d = pending.donation;
      act(async () => { await cancelDonation(d.donation_id); return `Donation #${d.donation_id} cancelled; any reserved stock was released.`; });
    } else {
      const d = pending.donation;
      act(async () => { await confirmPickup(d.donation_id, d.qty); return `Pickup of donation #${d.donation_id} confirmed; ${d.qty} units deducted from batch #${d.batch_id}.`; });
    }
  }

  return (
    <>
      <PageHeader
        title="Donations"
        description="Match surplus stock with NGOs, review and approve offers, and track pickups. Every step runs a database procedure."
        actions={
          <>
            <Button variant="outline" onClick={() => setPending({ kind: "expire" })} data-testid="run-expire"><CalendarX2 /> Expire overdue</Button>
            <Button variant="navy" onClick={() => setPending({ kind: "match" })} data-testid="run-matching"><Sparkles /> Run matching</Button>
          </>
        }
      />
      {notice && <div className="mb-5"><Notice tone={notice.tone} onClose={() => setNotice(null)} testId="donation-notice">{notice.text}</Notice></div>}

      <div className="mb-6"><StaffFlagsPanel refreshKey={flagsVersion} onChanged={all.reload} /></div>

      <div className="mb-5 flex flex-wrap gap-2" role="tablist" aria-label="Donation status">
        {TABS.map((t) => (
          <button
            key={t.value}
            type="button"
            role="tab"
            aria-selected={tab === t.value}
            data-testid={`tab-${t.value}`}
            onClick={() => setTab(t.value)}
            className={cn(
              "inline-flex cursor-pointer items-center gap-2 rounded-xl border px-3.5 py-2 text-sm font-semibold transition-colors",
              tab === t.value ? "border-teal bg-teal/15 text-foreground" : "border-border bg-surface text-muted-foreground hover:text-foreground",
            )}
          >
            {t.label}
            <span className="rounded-md bg-surface-muted px-1.5 text-xs text-foreground" data-testid={`count-${t.value}`}>{all.data ? counts[t.value] : "…"}</span>
          </button>
        ))}
      </div>

      <Section title={TABS.find((t) => t.value === tab)!.label} testId="donations-section"
        description={tab === "pending" ? "Recommendations created by sp_match_donations. Review each one, then approve (reserves stock) or reject (cancels)." : undefined}>
        {all.error ? <InlineError error={all.error} onRetry={all.reload} /> : all.loading && !all.data ? <InlineLoading /> : (
          <DataTable
            testId="donations-table"
            rows={rows}
            rowKey={(r) => r.donation_id}
            onRowClick={(r) => setDetail(r.donation_id)}
            empty={<EmptyState title="No donations here" message={tab === "pending" ? "Run matching to look for eligible batches." : undefined} />}
            columns={[
              { key: "id", header: "Donation", cell: (r) => <span className="font-semibold">#{r.donation_id}</span> },
              { key: "b", header: "Batch", cell: (r) => `#${r.batch_id}` },
              { key: "p", header: "Product", cell: (r) => r.product_name },
              { key: "n", header: "NGO", cell: (r) => r.ngo_name },
              { key: "q", header: "Qty", align: "right", cell: (r) => fmtInt(r.qty) },
              { key: "kg", header: "Weight", align: "right", cell: (r) => (r.weight_kg == null ? "—" : `${fmtNum(r.weight_kg)} kg`) },
              { key: "pb", header: "Pickup by", cell: (r) => fmtDate(r.pickup_by) },
              {
                key: "o", header: "Offer", cell: (r) => (
                  <span className="flex flex-col gap-0.5" data-testid={`offer-terms-${r.donation_id}`}>
                    <span className="whitespace-nowrap">{offerTermsText(r)}</span>
                    {r.offer_round != null && (
                      <span className="text-xs text-muted-foreground">
                        Round {r.offer_round}{r.superseded_by_donation_id ? ` · replaced by #${r.superseded_by_donation_id}` : ""}
                      </span>
                    )}
                  </span>
                ),
              },
              { key: "s", header: "Status", cell: (r) => <StatusBadge status={r.status} /> },
              {
                key: "a", header: "", align: "right", cell: (r) => (
                  <span className="flex justify-end gap-2" onClick={(e) => e.stopPropagation()}>
                    {r.status === "PENDING_APPROVAL" && <Button size="sm" variant="primary" onClick={() => setReview(r)} data-testid={`review-${r.donation_id}`}><Search /> Review</Button>}
                    {r.status === "OFFERED" && <Button size="sm" variant="outline" onClick={() => setPending({ kind: "cancel", donation: r })} data-testid={`cancel-${r.donation_id}`}><CircleSlash /> Cancel</Button>}
                    {r.status === "ACCEPTED" && <Button size="sm" variant="primary" onClick={() => setPending({ kind: "pickup", donation: r })} data-testid={`pickup-${r.donation_id}`}><PackageCheck /> Confirm pickup</Button>}
                    {/* Display hint only: the escalation panel shows the server's verdict and reasons. */}
                    {(r.status === "REJECTED" || r.status === "EXPIRED") && r.offer_discount_percent != null && r.offer_discount_percent < 70 && r.offered_at && !r.superseded_by_donation_id && (
                      <Button size="sm" variant="outline" onClick={() => setEscalating(r)} data-testid={`escalate-${r.donation_id}`}><TrendingUp /> Discount</Button>
                    )}
                  </span>
                ),
              },
            ]}
          />
        )}
      </Section>

      <ReviewDialog
        donation={review}
        onClose={() => setReview(null)}
        onDone={(text, tone) => {
          setReview(null);
          setNotice({ tone, text });
          refresh();
        }}
      />
      <DonationDetail donationId={detail} onClose={() => setDetail(null)} onEscalated={escalated} />
      <DetailDialog open={escalating != null} onClose={() => setEscalating(null)} testId="escalation-dialog"
        title={escalating ? `Escalate discount · donation #${escalating.donation_id}` : ""}
        subtitle={escalating ? `${escalating.product_name} · batch #${escalating.batch_id} · ${escalating.ngo_name}` : undefined}>
        {escalating && <OfferEscalationPanel donationId={escalating.donation_id} onEscalated={(_, text) => escalated(text)} />}
      </DetailDialog>
      <ConfirmDialog
        open={pending != null}
        busy={busy}
        title={
          pending?.kind === "match" ? "Run donation matching?" : pending?.kind === "expire" ? "Expire overdue donations?"
            : pending?.kind === "cancel" ? `Cancel donation #${pending.donation.donation_id}?` : pending ? `Confirm pickup of donation #${pending.donation.donation_id}?` : ""
        }
        confirmLabel={pending?.kind === "match" ? "Run matching" : pending?.kind === "expire" ? "Expire overdue" : pending?.kind === "cancel" ? "Cancel donation" : "Confirm pickup"}
        confirmTone={pending?.kind === "cancel" ? "danger" : "navy"}
        onConfirm={confirmPending}
        onCancel={() => setPending(null)}
      >
        {pending?.kind === "match" && "sp_match_donations creates PENDING_APPROVAL recommendations for eligible batches (≥ 2 days to expiry, operational risk ≥ 0.70, unreserved stock) with verified NGOs that accept the category and have capacity. No stock is reserved yet."}
        {pending?.kind === "expire" && "Open donations whose pickup date has passed are marked EXPIRED and their reservations are released."}
        {pending?.kind === "cancel" && "The offer is withdrawn and the reserved stock is released back to sale."}
        {pending?.kind === "pickup" && `${pending.donation.qty} units (the full offered quantity) are deducted from batch #${pending.donation.batch_id} and the reservation is cleared.`}
      </ConfirmDialog>
    </>
  );
}

/** One server-evaluated rule (pass/fail decided by v_donation_batch_eligibility), or — with ok
 *  undefined — a neutral fact the procedure used. Nothing is evaluated here. */
function Reason({ ok, rule, children }: { ok?: boolean; rule?: string; children: React.ReactNode }) {
  return (
    <li className="flex items-start gap-2 text-sm" data-rule={rule} data-passed={ok === undefined ? undefined : String(ok)}>
      {ok === undefined ? <Info className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-hidden />
        : ok ? <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-success" aria-hidden /> : <X className="mt-0.5 size-4 shrink-0 text-danger" aria-hidden />}
      <span className="text-foreground">{children}</span>
    </li>
  );
}

/** Review of one recommendation: the batch inputs and NGO data the matching procedure used, then approve or reject. */
function ReviewDialog({ donation, onClose, onDone }: { donation: Donation | null; onClose: () => void; onDone: (text: string, tone: "success" | "danger") => void }) {
  const open = donation != null;
  return (
    <DetailDialog open={open} onClose={onClose} testId="review-dialog"
      title={open ? `Review recommendation #${donation.donation_id}` : ""}
      subtitle={open ? `${donation.product_name} → ${donation.ngo_name}` : undefined}>
      {open && <ReviewBody donation={donation} onDone={onDone} onClose={onClose} />}
    </DetailDialog>
  );
}

function ReviewBody({ donation, onDone, onClose }: { donation: Donation; onDone: (text: string, tone: "success" | "danger") => void; onClose: () => void }) {
  const rec = useApi((s) => getBatchRecommendations(donation.batch_id, s), [donation.batch_id]);
  const ngo = useApi((s) => getNgo(donation.ngo_id, s), [donation.ngo_id]);
  // Phase 6: the batch rules come from the server (the view the matching procedure uses), not from React.
  const elig = useApi((s) => getEligibility(donation.batch_id, s), [donation.batch_id]);
  const [busy, setBusy] = useState<"approve" | "reject" | null>(null);

  async function decide(kind: "approve" | "reject") {
    setBusy(kind);
    try {
      if (kind === "approve") {
        await approveDonation(donation.donation_id);
        onDone(`Donation #${donation.donation_id} approved: ${donation.qty} units of batch #${donation.batch_id} reserved and offered to ${donation.ngo_name}.`, "success");
      } else {
        await cancelDonation(donation.donation_id);
        onDone(`Recommendation #${donation.donation_id} rejected (cancelled). No stock was reserved.`, "success");
      }
    } catch (e) {
      onDone(e instanceof ApiError ? e.message : "The action failed.", "danger");
    } finally {
      setBusy(null);
    }
  }

  if (rec.loading || ngo.loading || elig.loading) return <InlineLoading />;
  if (rec.error) return <InlineError error={rec.error} onRetry={rec.reload} />;
  const b = rec.data!.data.batch;
  const n = ngo.data?.data;
  const slot = n?.capacity_by_pickup_date.find((s) => s.pickup_by === donation.pickup_by);
  const e = elig.data?.data;

  return (
    <div className="flex flex-col gap-6">
      <div className="grid gap-6 md:grid-cols-2">
        <section>
          <h3 className="mb-3 text-sm font-bold uppercase tracking-wide text-muted-foreground">Batch #{b.batch_id}</h3>
          <Facts items={[
            ["Product", `${b.product_name} (${b.category})`],
            ["Status", <StatusBadge key="s" status={b.status} />],
            ["Expiry", `${fmtDate(b.expiry_date)} · ${b.days_to_expiry ?? "—"} days left`],
            ["Remaining / reserved", `${fmtInt(b.qty_remaining)} / ${fmtInt(b.qty_reserved)}`],
            ["Unreserved", fmtInt(b.qty_unreserved)],
            ["Original price", fmtMoney(b.original_price)],
          ]} />
        </section>
        <section>
          <h3 className="mb-3 text-sm font-bold uppercase tracking-wide text-muted-foreground">Offer</h3>
          <Facts items={[
            ["NGO", donation.ngo_name],
            ["Quantity", `${fmtInt(donation.qty)} units${donation.weight_kg != null ? ` · ${fmtNum(donation.weight_kg)} kg` : ""}`],
            ["Offer price", offerTermsText(donation)],
            ["Pickup by", fmtDate(donation.pickup_by)],
            ["NGO location", n?.has_valid_coordinates ? `${n.lat}, ${n.lng}` : "No stored coordinates"],
          ]} />
        </section>
      </div>

      <section className="rounded-2xl bg-surface-muted p-4" data-testid="match-reasons">
        <h3 className="mb-3 text-sm font-bold text-foreground">Why this match</h3>
        <ul className="flex flex-col gap-2">
          {e ? e.rules.map((r) => (
            r.rule === "no_open_donation" && e.open_donation?.donation_id === donation.donation_id
              ? <Reason key={r.rule} rule={r.rule}>This recommendation is the batch&apos;s open donation</Reason>
              : <Reason key={r.rule} ok={r.passed} rule={r.rule}>{r.description}{r.value != null ? ` — ${typeof r.value === "number" ? fmtNum(r.value) : r.value}` : ""}</Reason>
          )) : (
            <Reason>{elig.error?.status === 503 ? "Rule-by-rule eligibility needs the Phase 5.5 workflow migration on this database." : "Eligibility could not be loaded."}</Reason>
          )}
          {n && <Reason>NGO is {n.is_verified ? "verified" : "not verified"}</Reason>}
          {n && <Reason>NGO accepts {n.accepts_categories == null ? "all categories" : n.accepts_categories.join(", ")}</Reason>}
          {n && (
            <Reason>
              Capacity {fmtNum(n.capacity_kg_per_day)} kg/day
              {slot ? ` · ${fmtNum(slot.booked_kg)} kg booked and ${fmtNum(slot.remaining_kg)} kg free on ${fmtDate(slot.pickup_by)} (this offer included)` : ""}
            </Reason>
          )}
          <Reason>{rec.data!.data.offer_price_rule}</Reason>
        </ul>
        <p className="mt-3 text-xs text-muted-foreground">Decided by {rec.data!.data.decided_by}{e ? `; batch rules evaluated by ${e.decided_by}` : ""}. This view only explains the procedure's inputs.</p>
      </section>

      <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
        <Button variant="outline" onClick={onClose} disabled={busy != null}>Close</Button>
        <Button variant="outline" onClick={() => decide("reject")} disabled={busy != null} data-testid="reject-recommendation"
          className="border-danger/40 text-danger hover:bg-danger-soft">
          <X /> {busy === "reject" ? "Rejecting…" : "Reject"}
        </Button>
        <Button variant="navy" onClick={() => decide("approve")} disabled={busy != null} data-testid="approve-recommendation">
          <Check /> {busy === "approve" ? "Approving…" : "Approve & reserve stock"}
        </Button>
      </div>
    </div>
  );
}

function DonationDetail({ donationId, onClose, onEscalated }: { donationId: number | null; onClose: () => void; onEscalated: (text: string) => void }) {
  const open = donationId != null;
  return (
    <DetailDialog open={open} onClose={onClose} title={open ? `Donation #${donationId}` : ""} testId="donation-detail">
      {open && <DonationDetailBody id={donationId} onEscalated={onEscalated} />}
    </DetailDialog>
  );
}

function DonationDetailBody({ id, onEscalated }: { id: number; onEscalated: (text: string) => void }) {
  const d = useApi((s) => getDonation(id, s), [id]);
  if (d.loading) return <InlineLoading />;
  if (d.error) return <InlineError error={d.error} onRetry={d.reload} />;
  const x = d.data!.data;
  const rounds = x.offer_round != null;
  return (
    <div className="grid gap-6 md:grid-cols-2">
      <div className="flex flex-col gap-6">
      <Facts items={[
        ["Status", <StatusBadge key="s" status={x.status} />],
        ["Batch / product", `#${x.batch_id} · ${x.product_name}`],
        ["NGO", x.ngo_name],
        ["Quantity", `${fmtInt(x.qty)}${x.weight_kg != null ? ` · ${fmtNum(x.weight_kg)} kg` : ""}`],
        ["Offer price", offerTermsText(x)],
        ...(rounds ? [
          ["Original price", fmtMoney(x.offer_original_price)] as [string, string],
          ["Offer round", `Round ${x.offer_round}${x.previous_donation_id ? ` · replaces #${x.previous_donation_id}` : ""}${x.superseded_by_donation_id ? ` · replaced by #${x.superseded_by_donation_id} (round ${x.superseded_by_round})` : ""}`] as [string, string],
        ] : []),
        ["Pickup by", fmtDate(x.pickup_by)],
        ["Picked up", x.picked_up_at ? `${fmtInt(x.picked_up_qty)} units · ${fmtDateTime(x.picked_up_at)}` : "—"],
        ...(x.rejection_reason ? [["Rejection reason", x.rejection_reason] as [string, string]] : []),
      ]} />
      {rounds && x.status !== "PENDING_APPROVAL" && <OfferEscalationPanel donationId={x.donation_id} onEscalated={(_, text) => onEscalated(text)} />}
      </div>
      <section>
        <h3 className="mb-3 text-sm font-bold uppercase tracking-wide text-muted-foreground">Timeline</h3>
        {/* Phase 5.5: the recorded audit trail; the timeline rebuilt from timestamps is the fallback
            (database without the migration, or a donation older than it). */}
        <WorkflowTimeline
          query={{ donation_id: x.donation_id }}
          viewer="MANAGER"
          testId="donation-timeline"
          fallback={
            <ol className="relative flex flex-col gap-4 border-l-2 border-border pl-5" data-testid="donation-timeline" data-source="timestamps">
              {x.timeline.map((e, i) => (
                <li key={i} className="relative">
                  <span className="absolute -left-[27px] top-1 size-3 rounded-full border-2 border-surface bg-teal" aria-hidden />
                  <p className="text-sm font-semibold text-foreground">{e.event.replace(/_/g, " ").toLowerCase().replace(/^\w/, (c) => c.toUpperCase())}</p>
                  <p className="text-xs text-muted-foreground">{e.at ? fmtDateTime(e.at) : "time not recorded"}{e.by ? ` · ${e.by}` : ""}</p>
                </li>
              ))}
            </ol>
          }
        />
        {x.status === "OFFERED" && <Badge tone="info" className="mt-4">Waiting for the NGO to accept or reject</Badge>}
        {x.status === "ACCEPTED" && <Badge tone="accent" className="mt-4">Accepted by the NGO — awaiting pickup</Badge>}
      </section>
    </div>
  );
}
