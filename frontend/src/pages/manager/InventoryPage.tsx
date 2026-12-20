import { ChevronLeft, ChevronRight, Search } from "lucide-react";
import { useMemo, useState } from "react";

import { Badge, DataTable, EmptyState, InlineError, InlineLoading, Section, Segmented, Select, StatusBadge } from "@/components/data";
import { BatchDetailDialog } from "@/components/manager/BatchDetail";
import { PageHeader } from "@/components/layout/PageHeader";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { fmtDate, fmtInt, fmtMoney, fmtNum } from "@/lib/format";
import { getBatches, getCategories, getExpiringSoon, getLowStock, getProducts, type BatchStatus } from "@/lib/manager-api";
import { useApi } from "@/lib/useApi";

type View = "batches" | "products" | "expiring" | "low";
const PAGE = 25;
const STATUSES: BatchStatus[] = ["ACTIVE", "LOW_STOCK", "EXPIRED", "DEPLETED", "DONATED"];

export function InventoryPage() {
  const [view, setView] = useState<View>("batches");
  const [batchId, setBatchId] = useState<number | null>(null);
  return (
    <>
      <PageHeader title="Inventory" description="Products and batches from the operational (demo) database." />
      <div className="mb-5">
        <Segmented
          label="Inventory view"
          value={view}
          onChange={setView}
          options={[
            { value: "batches", label: "Batches" },
            { value: "products", label: "Products" },
            { value: "expiring", label: "Expiring soon" },
            { value: "low", label: "Low stock" },
          ]}
        />
      </div>
      {view === "batches" && <BatchesView onOpen={setBatchId} />}
      {view === "products" && <ProductsView />}
      {view === "expiring" && <ExpiringView onOpen={setBatchId} />}
      {view === "low" && <LowStockView />}
      <BatchDetailDialog batchId={batchId} onClose={() => setBatchId(null)} />
    </>
  );
}

function BatchesView({ onOpen }: { onOpen: (id: number) => void }) {
  const products = useApi(getProducts);
  const [status, setStatus] = useState<BatchStatus | "">("ACTIVE");
  const [product, setProduct] = useState<number | "">("");
  const [within, setWithin] = useState<number | "">("");
  const [page, setPage] = useState(0);
  const batches = useApi(
    (s) => getBatches({ status: status || undefined, product_id: product || undefined, expiring_within_days: within === "" ? undefined : within, limit: PAGE, offset: page * PAGE }, s),
    [status, product, within, page],
  );
  const total = batches.data?.pagination?.total ?? 0;
  const reset = () => setPage(0);

  return (
    <Section
      title="Batches"
      testId="batches"
      description="Remaining, reserved (held for approved donations) and available quantities per batch. Click a row for details."
    >
      <div className="mb-4 grid gap-3 sm:grid-cols-3">
        <Select label="Status" value={status} onChange={(e) => { setStatus(e.target.value as BatchStatus | ""); reset(); }} data-testid="filter-status">
          <option value="">All statuses</option>
          {STATUSES.map((s) => <option key={s} value={s}>{s.replace("_", " ").toLowerCase()}</option>)}
        </Select>
        <Select label="Product" value={product} onChange={(e) => { setProduct(e.target.value ? Number(e.target.value) : ""); reset(); }} data-testid="filter-product">
          <option value="">All products</option>
          {products.data?.data.map((p) => <option key={p.product_id} value={p.product_id}>{p.name}</option>)}
        </Select>
        <Select label="Expiry" value={within} onChange={(e) => { setWithin(e.target.value === "" ? "" : Number(e.target.value)); reset(); }} data-testid="filter-expiry">
          <option value="">Any expiry date</option>
          <option value="2">Expiring within 2 days</option>
          <option value="7">Expiring within 7 days</option>
          <option value="30">Expiring within 30 days</option>
        </Select>
      </div>
      {batches.error ? <InlineError error={batches.error} onRetry={batches.reload} /> : batches.loading && !batches.data ? <InlineLoading /> : (
        <>
          <DataTable
            testId="batches-table"
            rows={batches.data!.data}
            rowKey={(r) => r.batch_id}
            onRowClick={(r) => onOpen(r.batch_id)}
            empty={<EmptyState title="No batches match these filters" />}
            columns={[
              { key: "id", header: "Batch", cell: (r) => <span className="font-semibold">#{r.batch_id}</span> },
              { key: "p", header: "Product", cell: (r) => r.product_name },
              { key: "rec", header: "Received", cell: (r) => fmtDate(r.received_date) },
              { key: "exp", header: "Expiry", cell: (r) => fmtDate(r.expiry_date) },
              { key: "rem", header: "Remaining", align: "right", cell: (r) => fmtInt(r.qty_remaining) },
              { key: "res", header: "Reserved", align: "right", cell: (r) => (r.qty_reserved ? <Badge tone="accent">{fmtInt(r.qty_reserved)}</Badge> : "0") },
              { key: "av", header: "Available", align: "right", cell: (r) => <span className="font-semibold">{fmtInt(r.qty_available)}</span> },
              { key: "pr", header: "Price", align: "right", cell: (r) => fmtMoney(r.current_price) },
              { key: "rk", header: "Risk", align: "right", cell: (r) => fmtNum(r.risk_score) },
              { key: "st", header: "Status", cell: (r) => <StatusBadge status={r.status} /> },
            ]}
          />
          <div className="mt-4 flex items-center justify-between gap-3 text-sm text-muted-foreground">
            <span data-testid="batches-total">{fmtInt(total)} batches</span>
            <div className="flex items-center gap-2">
              <Button size="sm" variant="outline" disabled={page === 0} onClick={() => setPage((p) => p - 1)} aria-label="Previous page"><ChevronLeft /></Button>
              <span>Page {page + 1} of {Math.max(1, Math.ceil(total / PAGE))}</span>
              <Button size="sm" variant="outline" disabled={(page + 1) * PAGE >= total} onClick={() => setPage((p) => p + 1)} aria-label="Next page"><ChevronRight /></Button>
            </div>
          </div>
        </>
      )}
    </Section>
  );
}

function ProductsView() {
  const products = useApi(getProducts);
  const categories = useApi(getCategories);
  const [q, setQ] = useState("");
  const [cat, setCat] = useState<number | "">("");
  const rows = useMemo(
    () => (products.data?.data ?? []).filter((p) => (!cat || p.category_id === cat) && p.name.toLowerCase().includes(q.trim().toLowerCase())),
    [products.data, q, cat],
  );
  return (
    <Section title="Products" testId="products" description="Catalogue with category, supplier and reorder level.">
      <div className="mb-4 grid gap-3 sm:grid-cols-2">
        <label className="flex flex-col gap-1.5 text-xs font-semibold text-muted-foreground">
          Search
          <span className="relative">
            <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden />
            <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Product name" className="h-10 pl-9" data-testid="product-search" />
          </span>
        </label>
        <Select label="Category" value={cat} onChange={(e) => setCat(e.target.value ? Number(e.target.value) : "")}>
          <option value="">All categories</option>
          {categories.data?.data.map((c) => <option key={c.category_id} value={c.category_id}>{c.name}</option>)}
        </Select>
      </div>
      {products.error ? <InlineError error={products.error} onRetry={products.reload} /> : products.loading ? <InlineLoading /> : (
        <DataTable
          testId="products-table"
          rows={rows}
          rowKey={(r) => r.product_id}
          empty={<EmptyState title="No products match" />}
          columns={[
            { key: "n", header: "Product", cell: (r) => <span className="font-semibold">{r.name}</span> },
            { key: "c", header: "Category", cell: (r) => r.category_name },
            { key: "s", header: "Supplier", cell: (r) => r.supplier_name },
            { key: "bp", header: "List price", align: "right", cell: (r) => fmtMoney(r.base_price) },
            { key: "uc", header: "Unit cost", align: "right", cell: (r) => fmtMoney(r.unit_cost) },
            { key: "ro", header: "Reorder at", align: "right", cell: (r) => fmtInt(r.reorder_level) },
            { key: "w", header: "Unit weight", align: "right", cell: (r) => (r.unit_weight_kg == null ? "—" : `${fmtNum(r.unit_weight_kg)} kg`) },
          ]}
        />
      )}
    </Section>
  );
}

function ExpiringView({ onOpen }: { onOpen: (id: number) => void }) {
  const rows = useApi(getExpiringSoon);
  return (
    <Section title="Expiring within 7 days" testId="expiring" description="From the v_expiring_soon view (operational).">
      {rows.error ? <InlineError error={rows.error} onRetry={rows.reload} /> : rows.loading ? <InlineLoading /> : (
        <DataTable
          testId="expiring-table"
          rows={rows.data!.data}
          rowKey={(r) => r.batch_id}
          onRowClick={(r) => onOpen(r.batch_id)}
          empty={<EmptyState title="Nothing expires within 7 days" />}
          columns={[
            { key: "b", header: "Batch", cell: (r) => <span className="font-semibold">#{r.batch_id}</span> },
            { key: "p", header: "Product", cell: (r) => r.product_name },
            { key: "c", header: "Category", cell: (r) => r.category_name },
            { key: "q", header: "Remaining", align: "right", cell: (r) => fmtInt(r.qty_remaining) },
            { key: "e", header: "Expires", cell: (r) => <Badge tone={r.days_to_expiry <= 2 ? "danger" : "warning"}>{r.days_to_expiry} d · {fmtDate(r.expiry_date)}</Badge> },
            { key: "pr", header: "Price", align: "right", cell: (r) => fmtMoney(r.current_price) },
            { key: "rk", header: "Risk", align: "right", cell: (r) => fmtNum(r.risk_score) },
          ]}
        />
      )}
    </Section>
  );
}

function LowStockView() {
  const rows = useApi(getLowStock);
  return (
    <Section title="Low stock" testId="lowstock" description="Products whose available, unexpired stock is below the reorder level (v_low_stock).">
      {rows.error ? <InlineError error={rows.error} onRetry={rows.reload} /> : rows.loading ? <InlineLoading /> : (
        <DataTable
          testId="lowstock-table"
          rows={rows.data!.data}
          rowKey={(r) => r.product_id}
          empty={<EmptyState title="No low-stock products" />}
          columns={[
            { key: "p", header: "Product", cell: (r) => <span className="font-semibold">{r.product_name}</span> },
            { key: "c", header: "Category", cell: (r) => r.category_name },
            { key: "a", header: "Available", align: "right", cell: (r) => fmtInt(r.total_available_stock) },
            { key: "r", header: "Reorder level", align: "right", cell: (r) => fmtInt(r.reorder_level) },
            { key: "g", header: "Shortfall", align: "right", cell: (r) => <Badge tone="warning">{fmtInt(r.reorder_level - r.total_available_stock)}</Badge> },
          ]}
        />
      )}
    </Section>
  );
}
