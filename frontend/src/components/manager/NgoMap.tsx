import L from "leaflet";
import "leaflet/dist/leaflet.css";
import { useEffect, useRef } from "react";

export interface MapNgo {
  ngo_id: number;
  name: string;
  lat: number | null;
  lng: number | null;
  is_verified: boolean;
  capacity_kg_per_day: number;
  remaining_capacity_kg_today: number;
  accepts_categories: string[] | null;
}

function escapeHtml(s: string) {
  return s.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]!);
}

/**
 * Leaflet map of NGOs. Markers are placed ONLY at coordinates stored in MySQL (ngo.lat/lng, from
 * GET /api/ngos/map); nothing is geocoded or invented. Base map: OpenStreetMap tiles (needs internet).
 */
export function NgoMap({ ngos, onSelect }: { ngos: MapNgo[]; onSelect?: (id: number) => void }) {
  const el = useRef<HTMLDivElement>(null);
  const map = useRef<L.Map | null>(null);
  const layer = useRef<L.LayerGroup | null>(null);
  const select = useRef(onSelect);
  select.current = onSelect;

  useEffect(() => {
    if (!el.current || map.current) return;
    map.current = L.map(el.current, { scrollWheelZoom: false, attributionControl: true }).setView([20.6, 78.9], 4);
    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 18,
      attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
    }).addTo(map.current);
    layer.current = L.layerGroup().addTo(map.current);
    return () => {
      map.current?.remove();
      map.current = null;
    };
  }, []);

  useEffect(() => {
    const m = map.current;
    const g = layer.current;
    if (!m || !g) return;
    g.clearLayers();
    const placed = ngos.filter((n) => n.lat != null && n.lng != null);
    for (const n of placed) {
      const marker = L.circleMarker([n.lat!, n.lng!], {
        radius: 9,
        weight: 2,
        color: "#193B5A",
        fillColor: n.is_verified ? "#55BEC5" : "#F4773D",
        fillOpacity: 0.95,
      });
      marker.bindTooltip(
        `<strong>${escapeHtml(n.name)}</strong><br/>${n.is_verified ? "Verified" : "Not verified"} · ${n.capacity_kg_per_day} kg/day<br/>` +
          `Accepts: ${escapeHtml(n.accepts_categories?.join(", ") ?? "all categories")}`,
      );
      marker.on("click", () => select.current?.(n.ngo_id));
      marker.addTo(g);
      marker.getElement()?.setAttribute("data-ngo-id", String(n.ngo_id));
    }
    if (placed.length) m.fitBounds(L.latLngBounds(placed.map((n) => [n.lat!, n.lng!] as [number, number])).pad(0.2), { maxZoom: 13 });
  }, [ngos]);

  return <div ref={el} className="h-[420px] w-full overflow-hidden rounded-xl border border-border" data-testid="ngo-map" role="region" aria-label="NGO map" />;
}
