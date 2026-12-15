import { C, QUALITY_COLOR, RISK_COLOR, fmt, fmtSigned } from "../theme.js";

// MacroStrip — RECONCILED to honest data (Session 8). The mock invented BTC
// dominance, Fear & Greed, and a funding rate; those are NOT produced by the
// backend, so they're replaced with real fields. Every cell shows a real value or
// "—" — never a fabricated number.
//   DXY / US10Y : optional enrichment (Yahoo / FRED DGS10). The backend drops a value
//                 to None once its last good fetch is too old → "—", never frozen.
//                 Hover shows the as-of stamp (US10Y is a daily close).
//   BTC/XAU CVD : real per-asset order flow from the Session 2 collector (XAU = PAXG).
//                 Both series are tracked independently and session-anchored.
//   SESSION     : session_quality      NEWS RISK : news_risk_level
//   CONNECTION  : the live socket status (honesty, same as the banner)
export default function MacroStrip({ dxy, us10y, macroAsOf, dxyTrend, cvd, xauCvd, sessionQuality, newsRiskLevel, status, isStale }) {
  let connColor = C.muted;
  let connText = "CONNECTING";
  if (status === "disconnected") {
    connColor = C.red;
    connText = "DISCONNECTED";
  } else if (status === "reconnecting") {
    connColor = C.amber;
    connText = "RECONNECTING";
  } else if (status === "live" && isStale) {
    connColor = C.amber;
    connText = "STALE";
  } else if (status === "live") {
    connColor = C.green;
    connText = "LIVE";
  }

  const cvdColor = typeof cvd === "number" ? (cvd >= 0 ? C.green : C.red) : C.muted;
  const xauCvdColor = typeof xauCvd === "number" ? (xauCvd >= 0 ? C.green : C.red) : C.muted;

  const items = [
    { label: "DXY", title: macroAsOf?.dxy ? `as of ${macroAsOf.dxy}${dxyTrend ? ` · ${dxyTrend.change_pct}% over ${dxyTrend.lookback_minutes}m (gold usually moves the other way)` : ""}` : "unavailable", val: typeof dxy === "number" ? `${fmt(dxy)}${dxyTrend && dxyTrend.label !== "FLAT" ? (dxyTrend.label === "UP" ? " ↑" : " ↓") : ""}` : "—", color: typeof dxy === "number" ? C.text : C.dim },
    { label: "US10Y", title: macroAsOf?.us10y ? `daily close ${macroAsOf.us10y}` : "unavailable (needs FRED_API_KEY)", val: typeof us10y === "number" ? `${fmt(us10y)}%` : "—", color: typeof us10y === "number" ? C.text : C.dim },
    { label: "BTC CVD", val: fmtSigned(cvd), color: cvdColor },
    { label: "XAU CVD", val: fmtSigned(xauCvd), color: xauCvdColor },
    { label: "SESSION", val: sessionQuality || "—", color: QUALITY_COLOR[sessionQuality] || C.muted },
    { label: "NEWS RISK", val: newsRiskLevel || "—", color: RISK_COLOR[newsRiskLevel] || C.muted },
    { label: "CONNECTION", val: connText, color: connColor },
  ];

  return (
    <div
      style={{
        display: "flex",
        gap: 0,
        borderTop: `1px solid ${C.border}`,
        borderBottom: `1px solid ${C.border}`,
        background: C.surface,
        flexWrap: "wrap",
      }}
    >
      {items.map((it, i) => (
        <div
          key={it.label}
          title={it.title}
          style={{
            flex: "1 1 120px",
            padding: "7px 14px",
            borderRight: i < items.length - 1 ? `1px solid ${C.border}` : "none",
          }}
        >
          <div style={{ fontSize: 8, color: C.dim, fontFamily: "monospace", letterSpacing: 1.5, marginBottom: 2 }}>
            {it.label}
          </div>
          <div style={{ fontSize: 11, color: it.color, fontFamily: "monospace", fontWeight: 600 }}>{it.val}</div>
        </div>
      ))}
    </div>
  );
}
