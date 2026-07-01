import { C, RISK_ARC, RISK_COLOR, fmtMin } from "../theme.js";
import { STANDDOWN_MINUTES, CAUTION_MINUTES } from "../config.js";

// ─── ARC GAUGE ────────────────────────────────────────────────────────────────
// The arc position is a legitimate display MAPPING of news_risk_level (LOW→low …
// CRITICAL→full) — NOT a fabricated numeric score. The centre shows the one
// meaningful number we actually have: minutes to the next Tier 1 (fmtMin), or "—".
function RiskGauge({ level, minutes }) {
  const R = 52;
  const CX = 64;
  const CY = 64;
  const startAngle = 210;
  const sweepAngle = 120;
  const pct = RISK_ARC[level] ?? 0;
  const color = RISK_COLOR[level] || C.muted;

  const toRad = (d) => (d * Math.PI) / 180;
  const arc = (cx, cy, r, startDeg, endDeg) => {
    const s = toRad(startDeg);
    const e = toRad(endDeg);
    const large = Math.abs(endDeg - startDeg) > 180 ? 1 : 0;
    return `M ${cx + r * Math.cos(s)} ${cy + r * Math.sin(s)} A ${r} ${r} 0 ${large} 1 ${cx + r * Math.cos(e)} ${cy + r * Math.sin(e)}`;
  };
  const fillEnd = startAngle + sweepAngle * pct;
  const nx = CX + (R - 12) * Math.cos(toRad(fillEnd));
  const ny = CY + (R - 12) * Math.sin(toRad(fillEnd));
  const centre = fmtMin(minutes);

  return (
    <svg viewBox="0 0 128 80" width="128" height="80">
      <defs>
        <linearGradient id="gtrack" x1="0%" y1="0%" x2="100%" y2="0%">
          <stop offset="0%" stopColor={C.green} stopOpacity="0.3" />
          <stop offset="50%" stopColor={C.amber} stopOpacity="0.3" />
          <stop offset="100%" stopColor={C.red} stopOpacity="0.3" />
        </linearGradient>
      </defs>
      <path d={arc(CX, CY, R, startAngle, startAngle + sweepAngle)} fill="none" stroke="url(#gtrack)" strokeWidth="8" strokeLinecap="round" />
      <path d={arc(CX, CY, R, startAngle, fillEnd)} fill="none" stroke={color} strokeWidth="8" strokeLinecap="round" />
      <line x1={CX} y1={CY} x2={nx} y2={ny} stroke={color} strokeWidth="2.5" strokeLinecap="round" />
      <circle cx={CX} cy={CY} r="4" fill={color} />
      <text x={CX} y={CY - 14} textAnchor="middle" fill={color} fontSize="13" fontWeight="700" fontFamily="monospace">
        {centre}
      </text>
      <text x={CX} y={CY - 3} textAnchor="middle" fill={C.muted} fontSize="7" fontFamily="monospace">
        {minutes == null ? "NO EVENT" : "TO EVENT"}
      </text>
    </svg>
  );
}

// ─── NEWS RISK METER (from NewsRiskPanel + RiskGauge) ─────────────────────────
export default function NewsRiskMeter({ level, nextEvent, nextEventMinutes }) {
  const labelColor = RISK_COLOR[level] || C.muted;
  const m = nextEventMinutes;
  const hasEvent = nextEvent != null;

  // Comparisons use <= / > to match the backend exactly: brain.decide_stance and
  // compute_news_risk_level fire STANDDOWN/CAUTIOUS at minutes <= 30 / <= 90 (inclusive).
  // Strict < here made the rule dots contradict the stance banner at exactly 30 or 90.
  const rows = [
    { label: `${STANDDOWN_MINUTES} min before Tier 1`, triggered: hasEvent && typeof m === "number" && m <= STANDDOWN_MINUTES },
    { label: `${CAUTION_MINUTES} min — reduce size`, triggered: hasEvent && typeof m === "number" && m <= CAUTION_MINUTES },
    { label: "Clean window", triggered: !hasEvent || typeof m !== "number" || m > CAUTION_MINUTES },
  ];

  return (
    <div style={{ background: C.card, border: `1px solid ${C.border}`, borderRadius: 10, padding: "16px 18px" }}>
      <div style={{ fontSize: 9, color: C.muted, fontFamily: "monospace", letterSpacing: 2, marginBottom: 10 }}>NEWS RISK</div>
      <div style={{ display: "flex", flexDirection: "column", alignItems: "center", gap: 8 }}>
        <RiskGauge level={level} minutes={typeof m === "number" ? m : null} />

        {/* Big level label + honest sublabel (next event, or "no Tier 1 scheduled"). */}
        <div style={{ textAlign: "center", width: "100%" }}>
          <div style={{ fontSize: 14, fontWeight: 800, color: labelColor, fontFamily: "monospace", letterSpacing: 2 }}>
            {level || "—"}
          </div>
          <div style={{ fontSize: 9, color: C.muted, marginTop: 2, lineHeight: 1.4 }}>
            {hasEvent ? `Next: ${nextEvent} in ${fmtMin(m)}` : "No Tier 1 event scheduled"}
          </div>
        </div>

        <div style={{ width: "100%", marginTop: 4 }}>
          <div style={{ fontSize: 9, color: C.muted, fontFamily: "monospace", letterSpacing: 1.5, marginBottom: 6 }}>
            STANDDOWN RULE
          </div>
          {rows.map((r) => (
            <div key={r.label} style={{ display: "flex", alignItems: "center", gap: 6, marginBottom: 4 }}>
              <div style={{ width: 5, height: 5, borderRadius: "50%", flexShrink: 0, background: r.triggered ? C.red : C.dim }} />
              <span style={{ fontSize: 9, color: r.triggered ? C.text : C.muted }}>{r.label}</span>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
