import { X } from "lucide-react";
import { useEffect, useRef, type ReactNode } from "react";

/** Large modal for record details (batch, donation, NGO). Native <dialog>: focus trap + Esc. */
export function DetailDialog({ open, title, subtitle, onClose, children, testId }: {
  open: boolean; title: ReactNode; subtitle?: ReactNode; onClose: () => void; children: ReactNode; testId?: string;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    if (open && !d.open) d.showModal();
    if (!open && d.open) d.close();
  }, [open]);
  return (
    <dialog
      ref={ref}
      data-testid={testId}
      onCancel={(e) => {
        e.preventDefault();
        onClose();
      }}
      onClick={(e) => {
        if (e.target === ref.current) onClose(); // click on the backdrop
      }}
      className="m-auto max-h-[90vh] w-[min(96vw,56rem)] overflow-hidden rounded-2xl border border-border bg-surface p-0 text-foreground shadow-float backdrop:bg-black/45"
    >
      {open && (
        <div className="flex max-h-[90vh] flex-col">
          <div className="flex items-start justify-between gap-4 border-b border-border p-5">
            <div className="min-w-0">
              <h2 className="text-lg font-bold">{title}</h2>
              {subtitle && <div className="mt-1 text-sm text-muted-foreground">{subtitle}</div>}
            </div>
            <button type="button" onClick={onClose} aria-label="Close" className="flex size-9 shrink-0 cursor-pointer items-center justify-center rounded-xl hover:bg-surface-muted">
              <X className="size-5" aria-hidden />
            </button>
          </div>
          <div className="overflow-y-auto p-5">{children}</div>
        </div>
      )}
    </dialog>
  );
}

/** Two-column definition list used inside detail dialogs. */
export function Facts({ items }: { items: [ReactNode, ReactNode][] }) {
  return (
    <dl className="grid grid-cols-[auto_1fr] gap-x-6 gap-y-2 text-sm">
      {items.map(([k, v], i) => (
        <div key={i} className="contents">
          <dt className="text-muted-foreground">{k}</dt>
          <dd className="min-w-0 font-medium text-foreground">{v}</dd>
        </div>
      ))}
    </dl>
  );
}
