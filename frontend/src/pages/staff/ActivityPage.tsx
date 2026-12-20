import { RefreshCw } from "lucide-react";
import { useState } from "react";

import { Section } from "@/components/data";
import { PageHeader } from "@/components/layout/PageHeader";
import { ACTIVITY_KINDS, ActivityList, ActivityState, useActivity, type ActivityKind } from "@/components/staff/ActivityFeed";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

export function ActivityPage() {
  const activity = useActivity();
  const [kinds, setKinds] = useState<Set<ActivityKind>>(() => new Set(ACTIVITY_KINDS.map((k) => k.value)));
  const toggle = (k: ActivityKind) => setKinds((s) => {
    const n = new Set(s);
    if (n.has(k)) n.delete(k); else n.add(k);
    return n;
  });

  return (
    <>
      <PageHeader
        title="Activity"
        description="Recent events recorded in the store database. Only review flags record which user acted; sales, receipts and price changes do not store a user."
        actions={<Button variant="outline" onClick={activity.reload} disabled={activity.loading}><RefreshCw className={activity.loading ? "animate-spin" : undefined} /> Refresh</Button>}
      />
      <div className="mb-5 flex flex-wrap gap-2" role="group" aria-label="Event types">
        {ACTIVITY_KINDS.map((k) => {
          const on = kinds.has(k.value);
          const n = activity.data?.filter((e) => e.kind === k.value).length;
          return (
            <button
              key={k.value}
              type="button"
              aria-pressed={on}
              data-testid={`kind-${k.value}`}
              onClick={() => toggle(k.value)}
              className={cn(
                "inline-flex cursor-pointer items-center gap-2 rounded-xl border px-3 py-1.5 text-sm font-semibold transition-colors",
                on ? "border-teal bg-teal/15 text-foreground" : "border-border bg-surface text-muted-foreground hover:text-foreground",
              )}
            >
              <k.icon className="size-4" aria-hidden /> {k.label}
              {n != null && <span className="rounded-md bg-surface-muted px-1.5 text-xs">{n}</span>}
            </button>
          );
        })}
      </div>
      <Section title="Timeline" testId="activity-section" description="Up to the 25 most recent records of each type, newest first.">
        <ActivityState state={activity}>{(events) => <ActivityList events={events.filter((e) => kinds.has(e.kind))} />}</ActivityState>
      </Section>
    </>
  );
}
