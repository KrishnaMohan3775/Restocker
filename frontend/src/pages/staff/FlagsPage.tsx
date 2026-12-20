import { Flag } from "lucide-react";
import { useState } from "react";

import { Badge, DataTable, EmptyState, InlineError, InlineLoading, Section, Segmented } from "@/components/data";
import { FlagDetailDialog, FlagOutcome, FlagStatusBadge } from "@/components/flags";
import { PageHeader } from "@/components/layout/PageHeader";
import { getFlags, reasonLabel, type FlagStatus } from "@/lib/flags-api";
import { fmtDateTime, fmtInt } from "@/lib/format";
import { useApi } from "@/lib/useApi";
import { ExpiryBadge, LINK } from "@/pages/staff/shared";
import { Link } from "react-router-dom";

type StatusFilter = "ALL" | FlagStatus;

export function FlagsPage() {
  const [status, setStatus] = useState<StatusFilter>("OPEN");
  const [scope, setScope] = useState<"mine" | "all">("mine");
  const [detail, setDetail] = useState<number | null>(null);
  const flags = useApi(
    (s) => getFlags({ status: status === "ALL" ? undefined : status, mine: scope === "mine" ? true : undefined }, s),
    [status, scope],
  );

  return (
    <>
      <PageHeader
        title="Review flags"
        description="Batches flagged for the manager, and what has happened to them since. Flags are stored in the database and update when the manager acts."
        actions={<Link to="/staff/at-risk" className={LINK}><Flag className="size-4" /> Flag more stock</Link>}
      />
      <div className="mb-5 flex flex-wrap gap-3">
        <Segmented label="Flag status" value={status} onChange={setStatus} options={[{ value: "OPEN", label: "Awaiting manager" }, { value: "RESOLVED", label: "Resolved" }, { value: "ALL", label: "All" }]} />
        <Segmented label="Raised by" value={scope} onChange={setScope} options={[{ value: "mine", label: "Mine" }, { value: "all", label: "All staff" }]} />
      </div>
      <Section
        title={scope === "mine" ? "My flags" : "All staff flags"}
        testId="flags-section"
        badge={<Badge><span data-testid="flags-count">{flags.data ? fmtInt(flags.data.count) : "…"}</span></Badge>}
        description="“Since flag” lists price changes logged after the flag and the latest donation on the batch, as recorded by the database."
      >
        {flags.error ? <InlineError error={flags.error} onRetry={flags.reload} /> : flags.loading && !flags.data ? <InlineLoading /> : (
          <DataTable
            testId="flags-table"
            rows={flags.data!.data}
            rowKey={(r) => r.flag_id}
            onRowClick={(r) => setDetail(r.flag_id)}
            empty={<EmptyState icon={Flag} title="No flags here" message="Flag a batch from Inventory or At-risk stock." />}
            columns={[
              { key: "id", header: "Flag", cell: (r) => <span className="font-semibold">#{r.flag_id}</span> },
              { key: "b", header: "Batch", cell: (r) => <span className="flex flex-col"><span className="font-medium">#{r.batch_id} · {r.product_name}</span><span className="text-xs text-muted-foreground">{fmtInt(r.qty_available)} available now</span></span> },
              { key: "r", header: "Reason", cell: (r) => <span className="flex flex-col"><span>{reasonLabel(r.reason)}</span>{r.note && <span className="max-w-56 truncate text-xs text-muted-foreground" title={r.note}>{r.note}</span>}</span> },
              { key: "at", header: "Flagged", cell: (r) => <span className="flex flex-col text-xs"><span>{fmtDateTime(r.flagged_at)}</span>{scope === "all" && <span className="text-muted-foreground">{r.flagged_by}</span>}</span> },
              { key: "e", header: "Expiry", cell: (r) => <ExpiryBadge days={r.days_to_expiry} date={r.expiry_date} /> },
              { key: "s", header: "Status", cell: (r) => <span className="flex flex-col gap-1"><FlagStatusBadge flag={r} />{r.resolved_at && <span className="text-xs text-muted-foreground">{fmtDateTime(r.resolved_at)}</span>}</span> },
              { key: "o", header: "Since flag", cell: (r) => <FlagOutcome flag={r} /> },
            ]}
          />
        )}
      </Section>
      <FlagDetailDialog flagId={detail} onClose={() => setDetail(null)} />
    </>
  );
}
