// Staff-side formatting. The team works in Sri Lanka: times are shown in Sri Lanka time,
// and internal costs in Sri Lankan rupees with the usual thousands separators.
const SL_TIME = new Intl.DateTimeFormat("en-GB", {
  day: "numeric",
  month: "short",
  year: "numeric",
  hour: "2-digit",
  minute: "2-digit",
  timeZone: "Asia/Colombo",
});

export function formatSriLankaTime(iso: string): string {
  const value = new Date(iso);
  return Number.isNaN(value.getTime()) ? iso : `${SL_TIME.format(value)} SLT`;
}

const GROUPED = new Intl.NumberFormat("en-GB", { maximumFractionDigits: 2 });

/** "LKR 9,000" or "USD 120" from the API's exact decimal strings. */
export function formatMoney(currency: string, amount: string): string {
  const value = Number(amount);
  return Number.isFinite(value) ? `${currency} ${GROUPED.format(value)}` : `${currency} ${amount}`;
}
