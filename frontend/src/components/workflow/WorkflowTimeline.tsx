import type { ReactNode } from "react";

import { InlineError, InlineLoading } from "@/components/data";
import { reasonLabel, outcomeLabel, type FlagOutcome, type FlagReason } from "@/lib/flags-api";
import { fmtDateTime } from "@/lib/format";
import { useApi } from "@/lib/useApi";
import { getEvents, type EventQuery, type WorkflowEvent } from "@/lib/workflow-api";

export type Viewer = "MANAGER" | "STAFF" | "NGO";

const LABELS: Record<Viewer, Record<string, string>> = {
  MANAGER: {
    FLAG_RAISED: "Flagged by staff", FLAG_RESOLVED: "Flag resolved",
    DONATION_MATCHED: "Matched", DONATION_ESCALATED: "Discount escalated and re-offered", DONATION_OFFERED: "Approved and offered", DONATION_ACCEPTED: "Accepted by NGO",
    DONATION_REJECTED: "Rejected by NGO", DONATION_PICKED_UP: "Picked up", DONATION_CANCELLED: "Cancelled",
    DONATION_EXPIRED: "Expired",
  },
  STAFF: {
    FLAG_RAISED: "Flagged for review", FLAG_RESOLVED: "Review closed by the manager",
    DONATION_MATCHED: "Matched to an NGO", DONATION_ESCALATED: "Re-offered at a higher discount", DONATION_OFFERED: "Offered to the NGO", DONATION_ACCEPTED: "Accepted by the NGO",
    DONATION_REJECTED: "Rejected by the NGO", DONATION_PICKED_UP: "Picked up by the NGO", DONATION_CANCELLED: "Donation cancelled",
    DONATION_EXPIRED: "Donation expired",
  },
  NGO: {
    DONATION_ESCALATED: "Revised offer from the store", DONATION_OFFERED: "Offered by the store", DONATION_ACCEPTED: "Accepted by you", DONATION_REJECTED: "Rejected by you",
    DONATION_PICKED_UP: "Pickup completed", DONATION_CANCELLED: "Cancelled by the store", DONATION_EXPIRED: "Expired (pickup deadline passed)",
  },
};

function detailText(e: WorkflowEvent): string | null {
  if (!e.detail) return null;
  if (e.action === "FLAG_RAISED") return reasonLabel(e.detail as FlagReason);
  if (e.action === "FLAG_RESOLVED") return outcomeLabel(e.detail as FlagOutcome) ?? e.detail;
  return e.detail;
}

/**
 * Recorded workflow events (Phase 5.5 audit trail), labelled for the viewer. When the trail is not
 * available (migration absent -> 503) or has no events (records older than the migration), the
 * caller's `fallback` is shown instead, e.g. the timeline rebuilt from the donation timestamps.
 */
export function WorkflowTimeline({ query, viewer, fallback, testId = "workflow-timeline" }: {
  query: EventQuery; viewer: Viewer; fallback?: ReactNode; testId?: string;
}) {
  const key = JSON.stringify(query);
  const q = useApi((s) => getEvents(query, s), [key]);
  if (q.loading && !q.data) return <InlineLoading label="Loading history…" />;
  if (q.error) {
    if (q.error.status === 503) return <>{fallback ?? <p className="text-sm text-muted-foreground">Workflow history is not available on this database.</p>}</>;
    return <InlineError error={q.error} onRetry={q.reload} />;
  }
  const events = q.data!.data;
  if (!events.length) return <>{fallback ?? <p className="text-sm text-muted-foreground">No recorded events yet.</p>}</>;
  return (
    <ol className="relative flex flex-col gap-4 border-l-2 border-border pl-5" data-testid={testId} data-source="events">
      {events.map((e) => {
        const detail = detailText(e);
        return (
          <li key={e.event_id} className="relative" data-action={e.action}>
            <span className="absolute -left-[27px] top-1 size-3 rounded-full border-2 border-surface bg-teal" aria-hidden />
            <p className="text-sm font-semibold text-foreground">{LABELS[viewer][e.action] ?? e.action}</p>
            <p className="text-xs text-muted-foreground">
              {fmtDateTime(e.occurred_at)} · {viewer === "MANAGER" && e.actor_email ? e.actor_email : e.actor_label}
              {e.from_status && e.to_status && viewer === "MANAGER" ? ` · ${e.from_status} → ${e.to_status}` : ""}
            </p>
            {detail && <p className="mt-0.5 text-xs text-foreground">{detail}</p>}
          </li>
        );
      })}
    </ol>
  );
}
