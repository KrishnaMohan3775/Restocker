import { useMemo, useState } from "react";

import { Notice } from "@/components/data";
import { FlagDialog, type FlaggableBatch } from "@/components/flags";
import { getFlags, reasonLabel, type ReviewFlag } from "@/lib/flags-api";
import { useApi } from "@/lib/useApi";

/**
 * Shared flag workflow for staff pages: open flags by batch (from the backend), the create dialog,
 * and the success notice shown after the API confirms the flag. `onChange` lets the page reload.
 */
export function useFlagging(onChange?: () => void) {
  const open = useApi((s) => getFlags({ status: "OPEN" }, s));
  const byBatch = useMemo(() => new Map((open.data?.data ?? []).map((f) => [f.batch_id, f] as const)), [open.data]);
  const [target, setTarget] = useState<FlaggableBatch | null>(null);
  const [created, setCreated] = useState<ReviewFlag | null>(null);

  const notice = created && (
    <Notice tone="success" testId="flag-notice" onClose={() => setCreated(null)}>
      Batch #{created.batch_id} ({created.product_name}) flagged for manager review — flag #{created.flag_id}, {reasonLabel(created.reason).toLowerCase()}.
      Track it under Review flags.
    </Notice>
  );
  const dialog = (
    <FlagDialog
      batch={target}
      onClose={() => setTarget(null)}
      onCreated={(f) => {
        setTarget(null);
        setCreated(f);
        open.reload();
        onChange?.();
      }}
    />
  );
  return { openFlags: open, byBatch, start: setTarget, notice, dialog };
}
