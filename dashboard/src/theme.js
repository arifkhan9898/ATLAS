// ATLAS dashboard — shared design tokens + formatting helpers (Session 8).
// Lifted verbatim from the original atlas-dashboard.jsx mock so the live UI keeps
// the exact look. The only additions are honesty-safe formatters: a missing /
// non-numeric value renders "—", never a fabricated number (CLAUDE.md discipline).

// ─── DESIGN TOKENS ───────────────────────────────────────────────────────────
export const C = {
  bg:      "#07090F",
  surface: "#0C1118",
  card:    "#0F1520",
  border:  "#182030",
  border2: "#1E2C42",
  text:    "#D1D9E6",
  // muted/dim lightened from the original mock (#4A5A72 / #2A3A50) for legibility:
  // the originals sat at ~2.6:1 and ~1.6:1 on the card background — below WCAG AA.
  // These hit ~5.5:1 (muted, secondary text) and ~3.1:1 (dim, footer/markers/"—")
  // while preserving the text > muted > dim hierarchy.
  muted:   "#828FA8",
  dim:     "#566576",
  green:   "#10B981",
  red:     "#EF4444",
  amber:   "#F59E0B",
  blue:    "#3B82F6",
  teal:    "#06B6D4",
  gold:    "#FBBF24",
  orange:  "#F97316",
  violet:  "#8B5CF6",
};

export const QUALITY_COLOR = { GREEN: C.green, YELLOW: C.amber, RED: C.red };
export const BIAS_COLOR    = { BULLISH: C.green, BEARISH: C.red, NEUTRAL: C.muted };
export const STANCE_CFG = {
  AGGRESSIVE: { color: C.green, glow: "rgba(16,185,129,0.25)", label: "AGGRESSIVE", sub: "All systems go" },
  CAUTIOUS:   { color: C.amber, glow: "rgba(245,158,11,0.20)", label: "CAUTIOUS",   sub: "Trade carefully" },
  STANDDOWN:  { color: C.red,   glow: "rgba(239,68,68,0.25)",  label: "STAND DOWN", sub: "Avoid new entries" },
};
export const TIER_COLOR = { 1: C.red, 2: C.amber, 3: C.muted };
export const ALERT_COLOR = { WARNING: C.amber, INFO: C.teal, SUCCESS: C.green, DANGER: C.red };

// Alert icons derived from the §5 alert type (live alerts carry no icon field).
export const ALERT_ICON = { WARNING: "⚠", INFO: "◈", SUCCESS: "◆", DANGER: "⛔" };

// Risk level → gauge arc fraction (0..1) and colour. The arc position is a
// legitimate display MAPPING of news_risk_level — NOT a fabricated numeric score.
export const RISK_ARC = { LOW: 0.16, MEDIUM: 0.5, HIGH: 0.8, CRITICAL: 0.97 };
export const RISK_COLOR = { LOW: C.green, MEDIUM: C.amber, HIGH: C.red, CRITICAL: C.red };

// §8 directional reaction → arrow + colour for the event calendar.
export const DIR_ARROW = { bullish: "↑", bearish: "↓", mixed: "↔" };
export const DIR_COLOR = { bullish: C.green, bearish: C.red, mixed: C.muted };

// ─── HELPERS (placeholder-safe) ──────────────────────────────────────────────
const PLACEHOLDER = "—";

function isNum(n) {
  return typeof n === "number" && Number.isFinite(n);
}

// fmt: a number with fixed decimals, or "—" when the value is missing / non-numeric.
export function fmt(n, dec = 2) {
  if (!isNum(n)) return PLACEHOLDER;
  return n.toLocaleString("en-US", { minimumFractionDigits: dec, maximumFractionDigits: dec });
}

// fmtMin: minutes → "1h 42m" / "42m", or "—" when null/undefined.
export function fmtMin(min) {
  if (!isNum(min)) return PLACEHOLDER;
  const m = Math.max(0, Math.round(min));
  if (m < 60) return `${m}m`;
  const h = Math.floor(m / 60);
  const r = m % 60;
  return r ? `${h}h ${r}m` : `${h}h`;
}

// fmtSigned: a signed, compact number (CVD-style). 1234 → "+1.2k", -340 → "-340".
export function fmtSigned(n, dec = 0) {
  if (!isNum(n)) return PLACEHOLDER;
  const sign = n > 0 ? "+" : n < 0 ? "-" : "";
  const abs = Math.abs(n);
  if (abs >= 1_000_000) return `${sign}${(abs / 1_000_000).toFixed(1)}M`;
  if (abs >= 1_000) return `${sign}${(abs / 1_000).toFixed(1)}k`;
  return `${sign}${abs.toLocaleString("en-US", { minimumFractionDigits: dec, maximumFractionDigits: dec })}`;
}
