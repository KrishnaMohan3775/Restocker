/**
 * Flat RESTOCKER illustrations (inline SVG, brand palette): inventory shelves with expiry tags,
 * demand analytics, food donation and an expiry calendar. Decorative: aria-hidden.
 */

const NAVY = "#193B5A";
const TEAL = "#55BEC5";
const ORANGE = "#F4773D";
const LAVENDER = "#C4A7F5";
const CYAN = "#BCEEF0";
const GREEN = "#22C55E";
const AMBER = "#F59E0B";
const RED = "#EF4444";

export function ShelfScene({ className }: { className?: string }) {
  const tag = (x: number, y: number, c: string) => <circle cx={x} cy={y} r="4.5" fill={c} stroke="#fff" strokeWidth="2" />;
  return (
    <svg viewBox="0 0 240 170" className={className} aria-hidden>
      <rect x="18" y="10" width="204" height="150" rx="10" fill="#F4F6F8" />
      {[58, 106, 154].map((y) => (
        <rect key={y} x="26" y={y} width="188" height="6" rx="3" fill={NAVY} opacity="0.85" />
      ))}
      {/* top shelf: cartons */}
      <rect x="36" y="22" width="30" height="36" rx="4" fill={TEAL} />
      <rect x="40" y="30" width="22" height="6" rx="2" fill="#fff" opacity="0.7" />
      <rect x="72" y="28" width="26" height="30" rx="4" fill={LAVENDER} />
      <rect x="104" y="18" width="20" height="40" rx="6" fill={CYAN} stroke={TEAL} strokeWidth="2" />
      <rect x="130" y="26" width="34" height="32" rx="4" fill={ORANGE} opacity="0.9" />
      <rect x="170" y="32" width="36" height="26" rx="4" fill={TEAL} opacity="0.75" />
      {tag(62, 24, GREEN)}
      {tag(160, 28, AMBER)}
      {/* middle shelf: produce + bottles */}
      <circle cx="46" cy="94" r="11" fill={RED} opacity="0.85" />
      <circle cx="64" cy="96" r="9" fill={ORANGE} />
      <rect x="82" y="72" width="14" height="34" rx="6" fill={TEAL} />
      <rect x="100" y="76" width="14" height="30" rx="6" fill={LAVENDER} />
      <rect x="122" y="80" width="40" height="26" rx="5" fill={CYAN} stroke={TEAL} strokeWidth="2" />
      <rect x="168" y="70" width="38" height="36" rx="5" fill={NAVY} opacity="0.8" />
      <rect x="174" y="78" width="26" height="5" rx="2" fill={CYAN} />
      {tag(96, 72, RED)}
      {tag(202, 70, GREEN)}
      {/* bottom shelf: boxes */}
      <rect x="36" y="120" width="44" height="34" rx="5" fill={LAVENDER} opacity="0.9" />
      <path d="M36 132h44" stroke="#fff" strokeWidth="2" opacity="0.6" />
      <rect x="86" y="126" width="36" height="28" rx="5" fill={TEAL} opacity="0.85" />
      <rect x="128" y="118" width="38" height="36" rx="5" fill={ORANGE} opacity="0.85" />
      <rect x="172" y="128" width="34" height="26" rx="5" fill={CYAN} stroke={TEAL} strokeWidth="2" />
      {tag(122, 124, AMBER)}
    </svg>
  );
}

export function AnalyticsScene({ className }: { className?: string }) {
  const bars = [38, 52, 44, 66, 58, 78, 70];
  return (
    <svg viewBox="0 0 240 150" className={className} aria-hidden>
      <rect x="14" y="10" width="212" height="130" rx="10" fill="#fff" />
      <rect x="28" y="22" width="60" height="8" rx="4" fill={NAVY} opacity="0.8" />
      <rect x="28" y="36" width="36" height="6" rx="3" fill={TEAL} opacity="0.6" />
      {bars.map((h, i) => (
        <rect key={i} x={34 + i * 26} y={126 - h} width="16" height={h} rx="4" fill={i === bars.length - 1 ? ORANGE : TEAL} opacity={i === bars.length - 1 ? 1 : 0.8} />
      ))}
      <polyline points="42,92 68,78 94,84 120,62 146,68 172,48 198,54" fill="none" stroke={NAVY} strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" />
      <polyline points="198,54 214,40" fill="none" stroke={LAVENDER} strokeWidth="3" strokeDasharray="5 5" strokeLinecap="round" />
      <circle cx="214" cy="40" r="5" fill={LAVENDER} stroke={NAVY} strokeWidth="2" />
    </svg>
  );
}

export function DonationScene({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 200 160" className={className} aria-hidden>
      <ellipse cx="100" cy="146" rx="76" ry="8" fill={NAVY} opacity="0.12" />
      <path d="M44 70h112v64a8 8 0 0 1-8 8H52a8 8 0 0 1-8-8z" fill={ORANGE} />
      <path d="M36 56h128v18H36z" fill="#F99B6D" />
      <rect x="92" y="56" width="16" height="86" fill="#fff" opacity="0.35" />
      {/* produce peeking out */}
      <circle cx="70" cy="50" r="12" fill={GREEN} />
      <circle cx="92" cy="44" r="13" fill={RED} opacity="0.9" />
      <rect x="112" y="24" width="16" height="34" rx="7" fill={TEAL} />
      <rect x="132" y="34" width="18" height="24" rx="4" fill={LAVENDER} />
      {/* heart */}
      <path d="M100 118c-14-9-22-16-22-25a11 11 0 0 1 22-3 11 11 0 0 1 22 3c0 9-8 16-22 25z" fill="#fff" />
    </svg>
  );
}

export function ExpiryScene({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 120 120" className={className} aria-hidden>
      <rect x="14" y="20" width="92" height="86" rx="12" fill="#fff" stroke={NAVY} strokeWidth="3" />
      <rect x="14" y="20" width="92" height="24" rx="12" fill={NAVY} />
      <rect x="14" y="34" width="92" height="10" fill={NAVY} />
      <rect x="34" y="12" width="8" height="18" rx="4" fill={TEAL} />
      <rect x="78" y="12" width="8" height="18" rx="4" fill={TEAL} />
      {[0, 1, 2].map((r) =>
        [0, 1, 2, 3].map((c) => (
          <rect key={`${r}${c}`} x={26 + c * 18} y={54 + r * 16} width="12" height="10" rx="3"
            fill={r === 1 && c === 2 ? ORANGE : r === 2 && c === 3 ? RED : CYAN} />
        )),
      )}
    </svg>
  );
}
