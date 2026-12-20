import { Search } from "lucide-react";
import { useEffect, useState } from "react";

import { Badge, DataTable, EmptyState, InlineError, InlineLoading, Notice, Section, Select, StatusBadge } from "@/components/data";
import { DetailDialog, Facts } from "@/components/data/DetailDialog";
import { NgoMap } from "@/components/manager/NgoMap";
import { PageHeader } from "@/components/layout/PageHeader";
import { Input } from "@/components/ui/input";
import { fmtDate, fmtInt, fmtNum } from "@/lib/format";
import { getCategories, getDonations, getNgo, getNgoMap, getNgos, type NgoFilters } from "@/lib/manager-api";
import { useApi } from "@/lib/useApi";

export function NgoNetworkPage() {
  const categories = useApi(getCategories);
  const [verified, setVerified] = useState<"" | "true" | "false">("");
  const [eligible, setEligible] = useState<"" | "true">("");
  const [category, setCategory] = useState("");
  const [qInput, setQInput] = useState("");
  const [q, setQ] = useState("");
  const [selected, setSelected] = useState<number | null>(null);
  useEffect(() => {
    const t = window.setTimeout(() => setQ(qInput.trim()), 250); // debounce search
    return () => window.clearTimeout(t);
  }, [qInput]);

  const f: NgoFilters = { verified: verified === "" ? undefined : verified === "true", eligible: eligible ? true : undefined, category: category || undefined, q: q || undefined };
  const key = JSON.stringify(f);
  const ngos = useApi((s) => getNgos(f, s), [key]);
  const map = useApi((s) => getNgoMap(f, s), [key]);

  return (
    <>
      <PageHeader title="NGO network" description="Partner NGOs, what they accept and how much they can take. Locations are the coordinates stored in the database." />

      <div className="mb-5 grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <label className="flex flex-col gap-1.5 text-xs font-semibold text-muted-foreground">
          Search
          <span className="relative">
            <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden />
            <Input value={qInput} onChange={(e) => setQInput(e.target.value)} placeholder="NGO name" className="h-10 pl-9" data-testid="ngo-search" />
          </span>
        </label>
        <Select label="Accepted category" value={category} onChange={(e) => setCategory(e.target.value)} data-testid="ngo-category">
          <option value="">Any category</option>
          {categories.data?.data.map((c) => <option key={c.category_id} value={c.name}>{c.name}</option>)}
        </Select>
        <Select label="Verification" value={verified} onChange={(e) => setVerified(e.target.value as "" | "true" | "false")} data-testid="ngo-verified">
          <option value="">All NGOs</option>
          <option value="true">Verified only</option>
          <option value="false">Not verified</option>
        </Select>
        <Select label="Matching" value={eligible} onChange={(e) => setEligible(e.target.value as "" | "true")} data-testid="ngo-eligible">
          <option value="">Any</option>
          <option value="true">Eligible for matching</option>
        </Select>
      </div>

      <div className="grid gap-6 xl:grid-cols-5">
        <Section className="xl:col-span-3" title="Map" testId="ngo-map-section"
          description={map.data ? `${map.data.count} NGOs with stored coordinates · teal = verified, orange = not verified` : undefined}>
          {map.error ? <InlineError error={map.error} onRetry={map.reload} /> : map.loading && !map.data ? <InlineLoading /> : (
            <>
              <NgoMap ngos={map.data!.data} onSelect={setSelected} />
              {map.data!.without_coordinates.length > 0 && (
                <div className="mt-3">
                  <Notice tone="warning" testId="ngo-missing-coords">
                    Not on the map (no valid stored coordinates): {map.data!.without_coordinates.map((n) => n.name).join(", ")}
                  </Notice>
                </div>
              )}
            </>
          )}
        </Section>

        <Section className="xl:col-span-2" title="Directory" testId="ngo-directory" description={ngos.data ? `${ngos.data.count} NGOs` : undefined}>
          {ngos.error ? <InlineError error={ngos.error} onRetry={ngos.reload} /> : ngos.loading && !ngos.data ? <InlineLoading /> : (
            <DataTable
              dense
              testId="ngo-table"
              rows={ngos.data!.data}
              rowKey={(r) => r.ngo_id}
              onRowClick={(r) => setSelected(r.ngo_id)}
              empty={<EmptyState title="No NGOs match these filters" />}
              columns={[
                { key: "n", header: "NGO", cell: (r) => <span className="font-semibold">{r.name}</span> },
                { key: "v", header: "Status", cell: (r) => (r.is_verified ? <Badge tone="success">Verified</Badge> : <Badge tone="warning">Unverified</Badge>) },
                { key: "c", header: "Capacity", align: "right", cell: (r) => `${fmtNum(r.capacity_kg_per_day)} kg` },
                { key: "a", header: "Accepts", cell: (r) => <span className="text-xs">{r.accepts_categories?.join(", ") ?? "All"}</span> },
              ]}
            />
          )}
          {ngos.data && ngos.data.unavailable_fields.length > 0 && (
            <p className="mt-3 text-xs text-muted-foreground">Not stored in the database: {ngos.data.unavailable_fields.join(", ")}.</p>
          )}
        </Section>
      </div>

      <NgoDetail ngoId={selected} onClose={() => setSelected(null)} />
    </>
  );
}

function NgoDetail({ ngoId, onClose }: { ngoId: number | null; onClose: () => void }) {
  const open = ngoId != null;
  return (
    <DetailDialog open={open} onClose={onClose} title={open ? `NGO #${ngoId}` : ""} testId="ngo-detail">
      {open && <NgoDetailBody id={ngoId} />}
    </DetailDialog>
  );
}

function NgoDetailBody({ id }: { id: number }) {
  const ngo = useApi((s) => getNgo(id, s), [id]);
  const donations = useApi((s) => getDonations({ ngo_id: id }, s), [id]);
  if (ngo.loading) return <InlineLoading />;
  if (ngo.error) return <InlineError error={ngo.error} onRetry={ngo.reload} />;
  const n = ngo.data!.data;
  return (
    <div className="flex flex-col gap-6">
      <div className="grid gap-6 md:grid-cols-2">
        <Facts items={[
          ["Name", n.name],
          ["Verification", n.is_verified ? <Badge key="v" tone="success">Verified</Badge> : <Badge key="v" tone="warning">Not verified</Badge>],
          ["Eligible for matching", n.eligible_for_matching ? "Yes" : "No"],
          ["Accepts", n.accepts_categories?.join(", ") ?? "All categories"],
          ["Coordinates", n.has_valid_coordinates ? `${n.lat}, ${n.lng}` : `Missing (${n.coordinate_issue})`],
        ]} />
        <Facts items={[
          ["Daily capacity", `${fmtNum(n.capacity_kg_per_day)} kg per pickup day`],
          ["Booked today", `${fmtNum(n.booked_kg_today)} kg`],
          ["Remaining today", `${fmtNum(n.remaining_capacity_kg_today)} kg`],
          ["Open donations", `${fmtInt(n.open_donations)} · ${fmtNum(n.open_donation_kg)} kg`],
        ]} />
      </div>
      <section>
        <h3 className="mb-2 text-sm font-bold uppercase tracking-wide text-muted-foreground">Capacity by pickup date</h3>
        <DataTable dense rows={n.capacity_by_pickup_date} rowKey={(r) => r.pickup_by}
          empty={<p className="text-sm text-muted-foreground">No upcoming bookings.</p>}
          columns={[
            { key: "d", header: "Pickup date", cell: (r) => fmtDate(r.pickup_by) },
            { key: "b", header: "Booked", align: "right", cell: (r) => `${fmtNum(r.booked_kg)} kg` },
            { key: "r", header: "Remaining", align: "right", cell: (r) => `${fmtNum(r.remaining_kg)} kg` },
          ]} />
      </section>
      <section>
        <h3 className="mb-2 text-sm font-bold uppercase tracking-wide text-muted-foreground">Donations</h3>
        {donations.loading ? <InlineLoading /> : donations.error ? <InlineError error={donations.error} /> : (
          <DataTable dense rows={donations.data!.data} rowKey={(r) => r.donation_id}
            empty={<p className="text-sm text-muted-foreground">No donations with this NGO.</p>}
            columns={[
              { key: "i", header: "Donation", cell: (r) => `#${r.donation_id}` },
              { key: "p", header: "Product", cell: (r) => r.product_name },
              { key: "q", header: "Qty", align: "right", cell: (r) => fmtInt(r.qty) },
              { key: "s", header: "Status", cell: (r) => <StatusBadge status={r.status} /> },
              { key: "d", header: "Pickup by", cell: (r) => fmtDate(r.pickup_by) },
            ]} />
        )}
      </section>
    </div>
  );
}
