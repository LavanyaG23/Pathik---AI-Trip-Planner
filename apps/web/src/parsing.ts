/** Parses an amount like "₹5000", "5k" or "budget 12,000"; ignores values under ₹500. */
export function parseBudget(text: string): number | null {
  const patterns = [
    /(?:₹|rs\.?\s*|inr\s*)\s*(\d[\d,]*(?:\.\d+)?)\s*(k|thousand)?/i,
    /(\d+(?:\.\d+)?)\s*(k|thousand)\b/i,
    /budget\D{0,15}(\d[\d,]*)\s*(k)?/i,
  ];
  for (const pattern of patterns) {
    const match = text.match(pattern);
    if (!match) continue;
    const base = Number(match[1].replace(/,/g, ""));
    if (Number.isNaN(base)) continue;
    const value = match[2] ? base * 1000 : base;
    if (value >= 500) return Math.round(value);
  }
  return null;
}
