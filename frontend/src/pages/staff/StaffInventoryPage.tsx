import { ChevronLeft, ChevronRight, Search } from "lucide-react";
import { useEffect, useMemo, useState } from "react";

import { Badge, DataTable, EmptyState, InlineError, InlineLoading, Section, Segmented, Select, StatusBadge } from "@/components/data";
import { FlagAction } from "@/components/flags";
import { useFlagging } from "@/components/flags/useFlagging";
import { PageHeader } from "@/components/layout/PageHeader";
import { BatchDetailDialog } from "@/components/manager/BatchDetail";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { fmtDate, fmtInt, fmtMoney, fmtNum } from "@/lib/format";
import { getBatches, getCategories, getLowStock, getPrices, getProducts, type Batch, type ListResponse } from "@/lib/manager-api";
import { useApi } from "@/lib/useApi";
import { ExpiryBadge } from "@/pages/staff/shared";

type View = "batches" | "products";
type Scope = "in_stock" | "ACTIVE" | "LOW_STOCK" | "EXPIRED" | "DEPLETED";
type Sort = "expiry_asc" | "expiry_desc" | "available_desc" | "risk_desc" | "batch_desc";

const SCOPES: { value: Scope; label: string }[] = [
  { value: "in_stock", label: "In stock (active + low stock)" },
  { value: "ACTIVE", label: "Active" },
  { value: "LOW_STOCK", label: "Low stock" },
  { value: "EXPIRED", label: "Expired" },
  { value: "DEPLETED", label: "Depleted (paged)" },
];
const PAGE = 25;

/** All batches of the given statuses (the in-stock and expired sets are small: one request each). */
async function loadBatches(scope: Scope, offset: number, signal: AbortSignal): Promise<ListResponse<Batch>> {
  if (scope === "DEPLETED") return getBatches({ status: "DEPLETED", limit: PAGE, offset }, signal);
  const statuses = scope === "in_stock" ? (["ACTIVE", "LOW_STOCK"] as const) : ([scope] as const);
  const parts = await Promise.all(statuses.map((s) => getBatches({ status: s }, signal)));
  const data = parts.flatMap((p) => p.data);
  return { data, count: data.length };
}

export function StaffInventoryPage() {
  const [view, setView] = useState<View>("batches");
  const [scope, setScope] = useState<Scope>("in_stock");
  const [offset, setOffset] = useState(0);
  const [productId, setProductId] = useState("");
  const [categoryId, setCategoryId] = useState("");
  const [expiry, setExpiry] = useState("");
  const [search, setSearch] = useState("");
  const [sort, setSort] = useState<Sort>("expiry_asc");
  const [detail, setDetail] = useState<number | null>(null);

  const products = useApi((s) => getProducts(s));
  const categories = useApi((s) => getCategories(s));
  const lowStock = useApi((s) => getLowStock(s));
  const sellable = useApi((s) => getPrices({}, s)); // server-side days_to_expiry for sellable batches
  const batches = useApi((s) => loadBatches(scope, offset, s), [scope, offset]);
  const flagging = useFlagging(() => batches.reload());

  useEffect(() => setOffset(0), [scope]);

  const productById = useMemo(() => new Map((products.data?.data ?? []).map((p) => [p.product_id, p])), [products.data]);
  const daysById = useMemo(() => new Map((sellable.data?.data ?? []).map((p) => [p.batch_id, p.days_to_expiry])), [sellable.data]);
  const lowIds = useMemo(() => new Set((lowStock.data?.data ?? []).map((r) => r.product_id)), [lowStock.data]);

  const rows = useMemo(() => {
    const q = search.trim().toLowerCase();
    const list = (batches.data?.data ?? []).filter((b) => {
      if (productId && b.product_id !== Number(productId)) return false;
      if (categoryId && productById.get(b.product_id)?.category_id !== Number(categoryId)) return false;
      if (expiry) {
        const d = daysById.get(b.batch_id);
        if (d == null || d > Number(expiry)) return false;
      }
      if (q && !b.product_name.toLowerCase().includes(q) && !String(b.batch_id).includes(q.replace("#", ""))) return false;
      return true;
    });
    const exp = (b: Batch) => (b.expiry_date ? Date.parse(b.expiry_date) : Number.MAX_SAFE_INTEGER);
    const cmp: Record<Sort, (a: Batch, b: Batch) => number> = {
      expiry_asc: (a, b) => exp(a) - exp(b),
      expiry_desc: (a, b) => exp(b) - exp(a),
      available_desc: (a, b) => b.qty_available - a.qty_available,
      risk_desc: (a, b) => b.risk_score - a.risk_score,
      batch_desc: (a, b) => b.batch_id - a.batch_id,
    };
    return [...list].sort((a, b) => cmp[sort](a, b) || a.batch_id - b.batch_id);
  }, [batches.data, productId, categoryId, expiry, search, sort, productById, daysById]);

  const totals = useMemo(() => rows.reduce((t, b) => ({ remaining: t.remaining + b.qty_remaining, reserved: t.reserved + b.qty_reserved, available: t.available + b.qty_available }), { remaining: 0, reserved: 0, available: 0 }), [rows]);

  // Products view: catalogue + stock aggregated from the in-stock batches (display sums only).
  // The products view needs the in-stock set: reuse the batches request when it already is that set
  // (Phase 6: removes a duplicate fetch), and load it separately only for other status scopes.
  const showingInStock = scope === "in_stock";
  const inStockOwn = useApi((s) => (showingInStock ? Promise.resolve(null) : loadBatches("in_stock", 0, s)), [showingInStock]);
  const inStock = showingInStock
    ? { data: batches.data, loading: batches.loading && !batches.data }
    : { data: inStockOwn.data, loading: inStockOwn.loading };
  const productRows = useMemo(() => {
    const q = search.trim().toLowerCase();
    const byProduct = new Map<number, { batches: number; available: number; reserved: number; nextExpiry: string | null }>();
    for (const b of inStock.data?.data ?? []) {
      const e = byProduct.get(b.product_id) ?? { batches: 0, available: 0, reserved: 0, nextExpiry: null };
      e.batches += 1;
      e.available += b.qty_available;
      e.reserved += b.qty_reserved;
      if (b.expiry_date && (!e.nextExpiry || b.expiry_date < e.nextExpiry)) e.nextExpiry = b.expiry_date;
      byProduct.set(b.product_id, e);
    }
    return (products.data?.data ?? [])
      .filter((p) => (!q || p.name.toLowerCase().includes(q)) && (!categoryId || p.category_id === Number(categoryId)))
      .map((p) => ({ ...p, stock: byProduct.get(p.product_id) ?? { batches: 0, available: 0, reserved: 0, nextExpiry: null } }));
  }, [products.data, inStock.data, search, categoryId]);

  const paged = scope === "DEPLETED";
  const total = paged ? batches.data?.pagination?.total ?? 0 : rows.length;

  return (
    <>
      <PageHeader title="Inventory" description="Products and their batches, straight from the store database. Click a batch for its full record." />
      {flagging.notice && <div className="mb-5">{flagging.notice}</div>}

      <div className="mb-5 flex flex-wrap items-center justify-between gap-3">
        <Segmented label="Inventory view" value={view} onChange={setView} options={[{ value: "batches", label: "Batches" }, { value: "products", label: "Products" }]} />
        <label className="relative w-full sm:w-72">
          <span className="sr-only">Search</span>
          <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden />
          <Input data-testid="inv-search" value={search} onChange={(e) => setSearch(e.target.value)} placeholder={view === "batches" ? "Product or batch #" : "Product name"} className="h-10 pl-9" />
        </label>
      </div>

      {view === "batches" ? (
        <>
          <div className="mb-5 grid grid-cols-2 gap-3 lg:grid-cols-5">
            <Select label="Status" value={scope} onChange={(e) => setScope(e.target.value as Scope)} data-testid="inv-scope">
              {SCOPES.map((s) => <option key={s.value} value={s.value}>{s.label}</option>)}
            </Select>
            <Select label="Product" value={productId} onChange={(e) => setProductId(e.target.value)} data-testid="inv-product">
              <option value="">All products</option>
              {(products.data?.data ?? []).map((p) => <option key={p.product_id} value={p.product_id}>{p.name}</option>)}
            </Select>
            <Select label="Category" value={categoryId} onChange={(e) => setCategoryId(e.target.value)} data-testid="inv-category">
              <option value="">All categories</option>
              {(categories.data?.data ?? []).map((c) => <option key={c.category_id} value={c.category_id}>{c.name}</option>)}
            </Select>
            <Select label="Expires within" value={expiry} onChange={(e) => setExpiry(e.target.value)} data-testid="inv-expiry" disabled={scope === "EXPIRED" || scope === "DEPLETED"}>
              <option value="">Any time</option>
              <option value="2">2 days</option>
              <option value="3">3 days</option>
              <option value="7">7 days</option>
              <option value="14">14 days</option>
            </Select>
            <Select label="Sort by" value={sort} onChange={(e) => setSort(e.target.value as Sort)} data-testid="inv-sort">
              <option value="expiry_asc">Expiry: soonest first</option>
              <option value="expiry_desc">Expiry: latest first</option>
              <option value="available_desc">Available: most first</option>
              <option value="risk_desc">Risk score: highest first</option>
              <option value="batch_desc">Batch #: newest first</option>
            </Select>
          </div>

          <Section
            title="Batches"
            testId="inv-batches"
            badge={<Badge><span data-testid="inv-count">{batches.loading && !batches.data ? "…" : `${fmtInt(paged ? total : rows.length)} batches`}</span></Badge>}
            description={paged
              ? "Depleted batches are paged (25 per page); search and sorting apply within the page."
              : <span data-testid="inv-totals">{fmtInt(totals.remaining)} units remaining · {fmtInt(totals.reserved)} reserved for donations · {fmtInt(totals.available)} available</span>}
            actions={paged && batches.data ? (
              <div className="flex items-center gap-2 text-sm">
                <Button size="sm" variant="outline" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))} aria-label="Previous page"><ChevronLeft /></Button>
                <span className="tabular-nums">{offset + 1}–{Math.min(offset + PAGE, total)} of {fmtInt(total)}</span>
                <Button size="sm" variant="outline" disabled={offset + PAGE >= total} onClick={() => setOffset(offset + PAGE)} aria-label="Next page"><ChevronRight /></Button>
              </div>
            ) : undefined}
          >
            {batches.error ? <InlineError error={batches.error} onRetry={batches.reload} /> : batches.loading && !batches.data ? <InlineLoading /> : (
              <DataTable
                testId="inv-batches-table"
                rows={rows}
                rowKey={(r) => r.batch_id}
                onRowClick={(r) => setDetail(r.batch_id)}
                empty={<EmptyState title="No batches match" message="Change the filters or the search." />}
                columns={[
                  { key: "id", header: "Batch", cell: (r) => <span className="font-semibold">#{r.batch_id}</span> },
                  { key: "p", header: "Product", cell: (r) => (
                    <span className="flex flex-col"><span className="font-medium">{r.product_name}</span><span className="text-xs text-muted-foreground">{productById.get(r.product_id)?.category_name ?? ""}</span></span>
                  ) },
                  { key: "s", header: "Status", cell: (r) => <StatusBadge status={r.status} /> },
                  { key: "rem", header: "Remaining", align: "right", cell: (r) => fmtInt(r.qty_remaining) },
                  { key: "res", header: "Reserved", align: "right", cell: (r) => (r.qty_reserved ? <Badge tone="accent">{fmtInt(r.qty_reserved)}</Badge> : "0") },
                  { key: "av", header: "Available", align: "right", cell: (r) => <span className="font-semibold">{fmtInt(r.qty_available)}</span> },
                  { key: "e", header: "Expiry", cell: (r) => (daysById.has(r.batch_id) ? <ExpiryBadge days={daysById.get(r.batch_id)} date={r.expiry_date} /> : <span className="text-sm">{fmtDate(r.expiry_date)}</span>) },
                  { key: "pr", header: "Price", align: "right", cell: (r) => (
                    r.current_price < r.original_price
                      ? <span className="flex flex-col items-end"><span className="text-xs text-muted-foreground line-through">{fmtMoney(r.original_price)}</span><span className="font-semibold">{fmtMoney(r.current_price)}</span></span>
                      : fmtMoney(r.current_price)
                  ) },
                  { key: "rk", header: "Risk", align: "right", cell: (r) => fmtNum(r.risk_score) },
                  { key: "f", header: "", align: "right", cell: (r) => <FlagAction batch={r} openFlag={flagging.byBatch.get(r.batch_id)} onFlag={flagging.start} /> },
                ]}
              />
            )}
          </Section>
        </>
      ) : (
        <Section title="Products" testId="inv-products" description="Catalogue with stock from in-stock batches. Click a product to see its batches.">
          <div className="mb-4 max-w-xs">
            <Select label="Category" value={categoryId} onChange={(e) => setCategoryId(e.target.value)} data-testid="prod-category">
              <option value="">All categories</option>
              {(categories.data?.data ?? []).map((c) => <option key={c.category_id} value={c.category_id}>{c.name}</option>)}
            </Select>
          </div>
          {products.error ? <InlineError error={products.error} onRetry={products.reload} /> : products.loading || inStock.loading ? <InlineLoading /> : (
            <DataTable
              testId="inv-products-table"
              rows={productRows}
              rowKey={(r) => r.product_id}
              onRowClick={(r) => {
                setProductId(String(r.product_id));
                setSearch("");
                setScope("in_stock");
                setView("batches");
              }}
              empty={<EmptyState title="No products match" />}
              columns={[
                { key: "n", header: "Product", cell: (r) => <span className="flex items-center gap-2 font-medium">{r.name}{lowIds.has(r.product_id) && <Badge tone="warning">Low stock</Badge>}</span> },
                { key: "c", header: "Category", cell: (r) => r.category_name },
                { key: "b", header: "Batches in stock", align: "right", cell: (r) => fmtInt(r.stock.batches) },
                { key: "a", header: "Available", align: "right", cell: (r) => <span className="font-semibold">{fmtInt(r.stock.available)}</span> },
                { key: "rs", header: "Reserved", align: "right", cell: (r) => fmtInt(r.stock.reserved) },
                { key: "ro", header: "Reorder at", align: "right", cell: (r) => fmtInt(r.reorder_level) },
                { key: "ne", header: "Next expiry", cell: (r) => fmtDate(r.stock.nextExpiry) },
                { key: "bp", header: "Base price", align: "right", cell: (r) => fmtMoney(r.base_price) },
              ]}
            />
          )}
        </Section>
      )}

      <BatchDetailDialog batchId={detail} onClose={() => setDetail(null)} showDonations={false} />
      {flagging.dialog}
    </>
  );
}
