/** Display formatting only (no business logic). */

const number = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 0 });
const decimal = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 2 });
const money = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 2 });
const compactMoney = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", notation: "compact", maximumFractionDigits: 1 });

export const fmtInt = (v: number | null | undefined) => (v == null ? "—" : number.format(v));
export const fmtNum = (v: number | null | undefined) => (v == null ? "—" : decimal.format(v));
/** Store currency as stored in the database (2 decimals); INR assumed for the demo catalogue. */
export const fmtMoney = (v: number | null | undefined) => (v == null ? "—" : money.format(v));
export const fmtMoneyCompact = (v: number | null | undefined) => (v == null ? "—" : compactMoney.format(v));
export const fmtPct = (v: number | null | undefined, digits = 0) => (v == null ? "—" : `${v.toFixed(digits)}%`);
export const fmtProb = (v: number | null | undefined) => (v == null ? "—" : `${(v * 100).toFixed(1)}%`);

/** Dates from the API: "YYYY-MM-DD" (calendar dates) or naive ISO datetimes (server local time). */
export function fmtDate(v: string | null | undefined): string {
  if (!v) return "—";
  const [y, m, d] = v.slice(0, 10).split("-").map(Number);
  return new Date(y, m - 1, d).toLocaleDateString("en-GB", { day: "2-digit", month: "short", year: "numeric" });
}
export function fmtDateTime(v: string | null | undefined): string {
  if (!v) return "—";
  const d = new Date(v);
  return Number.isNaN(d.getTime()) ? v : d.toLocaleString("en-GB", { day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });
}
export const fmtShortDate = (v: string) => {
  const [y, m, d] = v.slice(0, 10).split("-").map(Number);
  return new Date(y, m - 1, d).toLocaleDateString("en-GB", { day: "2-digit", month: "short" });
};
