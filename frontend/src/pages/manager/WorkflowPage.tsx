import { CheckCircle2, Clock, Flag, PackageCheck, Search, Send, ShieldCheck } from "lucide-react";
import { useState } from "react";

import { Badge, DataTable, EmptyState, InlineError, InlineLoading, KpiCard, Notice, Section, StatusBadge } from "@/components/data";
import { FlagReviewDialog } from "@/components/flags/FlagReviewDialog";
import { ResolveDialog, type Preset } from "@/components/flags/StaffFlagsPanel";
import { PageHeader } from "@/components/layout/PageHeader";
import { Button } from "@/components/ui/button";
import { getFlag, reasonLabel, type FlagReason, type ReviewFlag } from "@/lib/flags-api";
import { fmtDateTime, fmtInt, fmtNum } from "@/lib/format";
import { useApi } from "@/lib/useApi";
import { getWorkflowSummary } from "@/lib/workflow-api";

const ACTION_LABEL: Record<string, string> = {
  FLAG_RAISED: "Flagged by staff", FLAG_RESOLVED: "Flag resolved", DONATION_MATCHED: "Matched",
  DONATION_OFFERED: "Approved and offered", DONATION_ACCEPTED: "Accepted by NGO", DONATION_REJECTED: "Rejected by NGO",
  DONATION_PICKED_UP: "Picked up", DONATION_CANCELLED: "Cancelled", DONATION_EXPIRED: "Expired",
};

/** Cross-role pipeline (Phase 5.5): staff flag -> eligibility -> match -> approve -> NGO -> pickup. */
export function WorkflowPage() {
  const summary = useApi((s) => getWorkflowSummary(s));
  const [reviewing, setReviewing] = useState<ReviewFlag | null>(null);
  const [resolving, setResolving] = useState<{ flag: ReviewFlag; preset: Preset } | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [opening, setOpening] = useState<number | null>(null);

  async function openReview(flagId: number) {
    setOpening(flagId);
    try {
      setReviewing((await getFlag(flagId)).data);
    } finally {
      setOpening(null);
    }
  }

  if (summary.error?.status === 503) {
    return (
      <>
        <PageHeader title="Workflow" description="Cross-role pipeline from staff flags to completed pickups." />
        <Notice tone="info">The workflow monitor needs the Phase 5.5 migration on this database (demo/apply_phase5_5.py). Existing donation and flag pages keep working.</Notice>
      </>
    );
  }
  const d = summary.data?.data;
  const by = d?.donations_by_status ?? {};
  const kpi = (v: number | undefined) => (d ? fmtInt(v ?? 0) : undefined);

  return (
    <>
      <PageHeader title="Workflow" description="Staff flag → eligibility check → match → approval → NGO response → pickup. Every step is recorded with who did it and when." />
      {notice && <div className="mb-5"><Notice tone="success" onClose={() => setNotice(null)} testId="workflow-notice">{notice}</Notice></div>}

      <div className="grid grid-cols-2 gap-3 sm:gap-4 xl:grid-cols-5" data-testid="workflow-kpis">
        <KpiCard testId="wf-open-flags" label="Open staff flags" icon={Flag} tone="warning" loading={summary.loading} value={kpi(d?.flags_by_status?.OPEN)}
          hint={d ? `${d.open_flags.filter((f) => f.eligible).length} eligible for donation` : undefined} />
        <KpiCard testId="wf-pending" label="Needs approval" icon={Clock} tone="warning" loading={summary.loading} value={kpi(by.PENDING_APPROVAL)} />
        <KpiCard testId="wf-offered" label="Offered · awaiting NGO" icon={Send} loading={summary.loading} value={kpi(by.OFFERED)} />
        <KpiCard testId="wf-accepted" label="Accepted · awaiting pickup" icon={PackageCheck} tone="accent" loading={summary.loading} value={kpi(by.ACCEPTED)} />
        <KpiCard testId="wf-picked" label="Picked up" icon={CheckCircle2} tone="success" loading={summary.loading} value={kpi(by.PICKED_UP)} />
      </div>

      <Section className="mt-6" title="Open staff flags" testId="wf-flags"
        description="Eligibility is the database's verdict (the same rules matching uses; risk score must be at least 0.70). Review a flag to match an eligible batch or close it.">
        {summary.error ? <InlineError error={summary.error} onRetry={summary.reload} /> : !d ? <InlineLoading /> : (
          <DataTable
            testId="wf-flags-table"
            rows={d.open_flags}
            rowKey={(r) => r.flag_id}
            empty={<EmptyState icon={Flag} title="No open staff flags" />}
            columns={[
              { key: "f", header: "Flag", cell: (r) => <span className="font-semibold">#{r.flag_id}</span> },
              { key: "b", header: "Batch", cell: (r) => <span className="flex flex-col"><span className="font-medium">#{r.batch_id} · {r.product_name}</span><span className="text-xs text-muted-foreground">{reasonLabel(r.reason as FlagReason)} · {fmtDateTime(r.flagged_at)}</span></span> },
              { key: "r", header: "Risk", align: "right", cell: (r) => fmtNum(r.risk_score) },
              { key: "e", header: "Eligibility", cell: (r) => r.eligible
                ? <Badge tone="success"><ShieldCheck className="size-3" aria-hidden /> Eligible</Badge>
                : <span className="flex flex-col gap-1"><Badge tone="danger">Not eligible</Badge><span className="max-w-64 text-xs text-muted-foreground">{r.failed_rules.join("; ")}</span></span> },
              { key: "d", header: "Donation", cell: (r) => (r.latest_donation_status ? <span className="flex items-center gap-1 text-xs">#{r.latest_donation_id} <StatusBadge status={r.latest_donation_status} /></span> : <span className="text-xs text-muted-foreground">none</span>) },
              { key: "a", header: "", align: "right", cell: (r) => (
                <Button size="sm" variant="primary" disabled={opening === r.flag_id} onClick={() => void openReview(r.flag_id)} data-testid={`wf-review-${r.flag_id}`}>
                  <Search /> Review
                </Button>
              ) },
            ]}
          />
        )}
      </Section>

      <Section className="mt-6" title="Recent workflow events" testId="wf-events" description="The audit trail: every recorded transition, newest first.">
        {!d ? <InlineLoading /> : (
          <DataTable
            dense
            testId="wf-events-table"
            rows={d.recent_events}
            rowKey={(r) => r.event_id}
            empty={<EmptyState title="No events recorded yet" />}
            columns={[
              { key: "t", header: "When", cell: (r) => <span className="whitespace-nowrap text-xs">{fmtDateTime(r.occurred_at)}</span> },
              { key: "a", header: "Event", cell: (r) => <span className="font-medium">{ACTION_LABEL[r.action] ?? r.action}</span> },
              { key: "s", header: "Status", cell: (r) => <span className="text-xs">{r.from_status ? `${r.from_status} → ` : ""}{r.to_status}</span> },
              { key: "b", header: "Batch / donation", cell: (r) => <span className="text-xs">#{r.batch_id} · {r.product_name}{r.donation_id ? ` · donation #${r.donation_id}` : ""}{r.flag_id ? ` · flag #${r.flag_id}` : ""}</span> },
              { key: "u", header: "By", cell: (r) => <span className="text-xs">{r.actor_email ?? r.actor_label}</span> },
            ]}
          />
        )}
      </Section>

      <FlagReviewDialog
        flag={reviewing}
        onClose={() => { setReviewing(null); summary.reload(); }}
        onMatched={() => summary.reload()}
        onResolve={(f, preset) => { setReviewing(null); setResolving({ flag: f, preset }); }}
      />
      <ResolveDialog
        flag={resolving?.flag ?? null}
        preset={resolving?.preset ?? {}}
        onClose={() => setResolving(null)}
        onResolved={(f) => { setResolving(null); setNotice(`Flag #${f.flag_id} resolved.`); summary.reload(); }}
      />
    </>
  );
}
