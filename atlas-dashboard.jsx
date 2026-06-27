import { useState, useEffect, useRef } from "react";

// ─── MOCK DATA ────────────────────────────────────────────────────────────────
const MOCK_STATE = {
  stance: "CAUTIOUS",
  stanceReason: "CPI release in 1h 42m — good session but reduce size & flatten before 6:00 PM",
  session: { name: "London Core", quality: "GREEN", icon: "◆" },
  newsRisk: { level: "MEDIUM", score: 58, nextEvent: "US CPI", minutesUntil: 102, tier: 1 },
  btc: {
    price: 67240.5, change1h: -0.42, change24h: 1.87,
    bias: "BULLISH", biasStrength: 68,
    biasReason: "Above VWAP · momentum intact · no immediate headwind",
    atrPct: 62, vwap: 67180, aboveVwap: true,
    spark: [66800,66950,67100,66980,67050,67180,67240,67310,67280,67240],
  },
  xau: {
    price: 3318.4, change1h: 0.18, change24h: -0.31,
    bias: "NEUTRAL", biasStrength: 41,
    biasReason: "DXY flat · US10Y stable · no geopolitical trigger active",
    atrPct: 44, vwap: 3312.8, aboveVwap: true,
    spark: [3305,3308,3312,3310,3315,3318,3316,3319,3318,3318],
  },
  dxy: 104.32, us10y: 4.41,
  sessions: [
    { name: "Dead Zone",      start: "00:00", end: "06:00", quality: "RED",    done: true  },
    { name: "Asia Open",      start: "06:00", end: "09:00", quality: "YELLOW", done: true  },
    { name: "Asia Momentum",  start: "09:00", end: "11:00", quality: "GREEN",  done: true  },
    { name: "Asia Close",     start: "11:00", end: "13:00", quality: "YELLOW", done: true  },
    { name: "Pre-London",     start: "13:00", end: "15:00", quality: "YELLOW", done: true  },
    { name: "London Open",    start: "15:00", end: "17:30", quality: "GREEN",  done: true  },
    { name: "London Core",    start: "17:30", end: "19:30", quality: "GREEN",  done: false, active: true },
    { name: "LN/NY Overlap",  start: "19:30", end: "21:30", quality: "GREEN",  done: false },
    { name: "NY Core",        start: "21:30", end: "23:00", quality: "YELLOW", done: false },
    { name: "NY Close",       start: "23:00", end: "00:00", quality: "RED",    done: false },
  ],
  events: [
    { name: "Asia PMI",        time: "09:00", tier: 3, status: "done",    btcImpact: "low",    xauImpact: "low"    },
    { name: "London Fix",      time: "17:00", tier: 2, status: "done",    btcImpact: "medium", xauImpact: "medium" },
    { name: "US CPI",          time: "18:30", tier: 1, status: "pending", btcImpact: "high",   xauImpact: "high"   },
    { name: "PCE Data",        time: "18:30", tier: 1, status: "tomorrow",btcImpact: "high",   xauImpact: "high"   },
  ],
  alerts: [
    { id:1, type:"WARNING", time:"17:23", msg:"US CPI in 1h 42m — no new trades after 17:45 PM",   icon:"⚠" },
    { id:2, type:"INFO",    time:"17:18", msg:"BTC ATR at 62nd percentile — clean price structure",  icon:"◈" },
    { id:3, type:"INFO",    time:"17:05", msg:"DXY flat at 104.32 — no USD headwind for XAU",        icon:"◈" },
    { id:4, type:"SUCCESS", time:"16:41", msg:"London Open confirmed bullish — BTC broke above VWAP",icon:"◆" },
    { id:5, type:"WARNING", time:"15:30", msg:"Quarterly BTC options expiry in 2 days — check Coinglass max pain", icon:"⚠" },
  ],
};

const SESSIONS_DHK = MOCK_STATE.sessions;

// ─── HELPERS ─────────────────────────────────────────────────────────────────
function useDhakaTime() {
  const [t, setT] = useState(new Date());
  useEffect(() => { const id = setInterval(() => setT(new Date()), 1000); return () => clearInterval(id); }, []);
  return new Date(t.toLocaleString("en-US", { timeZone: "Asia/Dhaka" }));
}

function fmt(n, dec = 2) {
  return n.toLocaleString("en-US", { minimumFractionDigits: dec, maximumFractionDigits: dec });
}

function fmtMin(min) {
  if (min < 60) return `${min}m`;
  const h = Math.floor(min / 60), m = min % 60;
  return m ? `${h}h ${m}m` : `${h}h`;
}

// ─── DESIGN TOKENS ───────────────────────────────────────────────────────────
const C = {
  bg:      "#07090F",
  surface: "#0C1118",
  card:    "#0F1520",
  border:  "#182030",
  border2: "#1E2C42",
  text:    "#D1D9E6",
  muted:   "#4A5A72",
  dim:     "#2A3A50",
  green:   "#10B981",
  red:     "#EF4444",
  amber:   "#F59E0B",
  blue:    "#3B82F6",
  teal:    "#06B6D4",
  gold:    "#FBBF24",
  orange:  "#F97316",
  violet:  "#8B5CF6",
};

const QUALITY_COLOR = { GREEN: C.green, YELLOW: C.amber, RED: C.red };
const BIAS_COLOR    = { BULLISH: C.green, BEARISH: C.red, NEUTRAL: C.muted };
const STANCE_CFG = {
  AGGRESSIVE: { color: C.green,  glow: "rgba(16,185,129,0.25)", label: "AGGRESSIVE", sub: "All systems go" },
  CAUTIOUS:   { color: C.amber,  glow: "rgba(245,158,11,0.20)", label: "CAUTIOUS",   sub: "Trade carefully" },
  STANDDOWN:  { color: C.red,    glow: "rgba(239,68,68,0.25)",  label: "STAND DOWN", sub: "Avoid new entries" },
};
const TIER_COLOR = { 1: C.red, 2: C.amber, 3: C.muted };
const ALERT_COLOR = { WARNING: C.amber, INFO: C.teal, SUCCESS: C.green, DANGER: C.red };

// ─── SPARKLINE ────────────────────────────────────────────────────────────────
function Spark({ data, color }) {
  const min = Math.min(...data), max = Math.max(...data), range = max - min || 1;
  const W = 80, H = 28;
  const pts = data.map((v, i) => `${(i / (data.length - 1)) * W},${H - ((v - min) / range) * H}`).join(" ");
  return (
    <svg width={W} height={H} style={{ overflow: "visible" }}>
      <polyline points={pts} fill="none" stroke={color} strokeWidth="1.5" strokeLinejoin="round" opacity="0.85" />
    </svg>
  );
}

// ─── ARC GAUGE ────────────────────────────────────────────────────────────────
function RiskGauge({ score, level }) {
  const R = 52, CX = 64, CY = 64;
  const startAngle = 210, sweepAngle = 120;
  const pct = score / 100;
  const toRad = d => (d * Math.PI) / 180;
  const arc = (cx, cy, r, startDeg, endDeg) => {
    const s = toRad(startDeg), e = toRad(endDeg);
    return `M ${cx + r * Math.cos(s)} ${cy + r * Math.sin(s)} A ${r} ${r} 0 ${Math.abs(endDeg - startDeg) > 180 ? 1 : 0} 1 ${cx + r * Math.cos(e)} ${cy + r * Math.sin(e)}`;
  };
  const fillEnd = startAngle + sweepAngle * pct;
  const needleAngle = startAngle + sweepAngle * pct;
  const nx = CX + (R - 12) * Math.cos(toRad(needleAngle));
  const ny = CY + (R - 12) * Math.sin(toRad(needleAngle));
  const gaugeColor = score < 35 ? C.green : score < 65 ? C.amber : C.red;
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
      <path d={arc(CX, CY, R, startAngle, fillEnd)} fill="none" stroke={gaugeColor} strokeWidth="8" strokeLinecap="round" />
      <line x1={CX} y1={CY} x2={nx} y2={ny} stroke={gaugeColor} strokeWidth="2.5" strokeLinecap="round" />
      <circle cx={CX} cy={CY} r="4" fill={gaugeColor} />
      <text x={CX} y={CY - 16} textAnchor="middle" fill={gaugeColor} fontSize="15" fontWeight="700" fontFamily="monospace">{score}</text>
      <text x={CX} y={CY - 4} textAnchor="middle" fill={C.muted} fontSize="7.5" fontFamily="monospace">{level}</text>
    </svg>
  );
}

// ─── BIAS BAR ─────────────────────────────────────────────────────────────────
function BiasBar({ strength, bias }) {
  const color = BIAS_COLOR[bias];
  return (
    <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
      <div style={{ flex: 1, height: 4, background: C.border2, borderRadius: 2, overflow: "hidden" }}>
        <div style={{ width: `${strength}%`, height: "100%", background: color, borderRadius: 2, transition: "width 0.6s ease" }} />
      </div>
      <span style={{ fontSize: 10, color, fontFamily: "monospace", minWidth: 28 }}>{strength}%</span>
    </div>
  );
}

// ─── ASSET CARD ───────────────────────────────────────────────────────────────
function AssetCard({ symbol, label, data, accent }) {
  const biasColor = BIAS_COLOR[data.bias];
  const chgColor  = n => n >= 0 ? C.green : C.red;
  return (
    <div style={{ background: C.card, border: `1px solid ${C.border}`, borderRadius: 10, padding: "16px 18px", flex: 1 }}>
      {/* Header */}
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", marginBottom: 12 }}>
        <div>
          <div style={{ fontSize: 10, color: C.muted, fontFamily: "monospace", letterSpacing: 2, marginBottom: 3 }}>{label}</div>
          <div style={{ fontSize: 22, fontWeight: 700, color: C.text, fontFamily: "monospace", letterSpacing: -0.5 }}>
            {symbol === "BTCUSDT" ? "$" : "$"}{fmt(data.price)}
          </div>
        </div>
        <div style={{ textAlign: "right" }}>
          <div style={{ fontSize: 10, color: chgColor(data.change1h), fontFamily: "monospace", marginBottom: 2 }}>
            {data.change1h >= 0 ? "▲" : "▼"} {Math.abs(data.change1h)}% 1H
          </div>
          <div style={{ fontSize: 10, color: chgColor(data.change24h), fontFamily: "monospace" }}>
            {data.change24h >= 0 ? "▲" : "▼"} {Math.abs(data.change24h)}% 24H
          </div>
        </div>
      </div>

      {/* Sparkline */}
      <div style={{ marginBottom: 14 }}>
        <Spark data={data.spark} color={accent} />
      </div>

      {/* Bias */}
      <div style={{ marginBottom: 10 }}>
        <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 5 }}>
          <span style={{ fontSize: 9, color: C.muted, fontFamily: "monospace", letterSpacing: 1.5 }}>BIAS</span>
          <span style={{ fontSize: 9, fontWeight: 700, color: biasColor, fontFamily: "monospace", letterSpacing: 2 }}>{data.bias}</span>
        </div>
        <BiasBar strength={data.biasStrength} bias={data.bias} />
      </div>

      {/* Reason */}
      <div style={{ fontSize: 10, color: C.muted, lineHeight: 1.5, marginBottom: 12, minHeight: 30 }}>{data.biasReason}</div>

      {/* Stats row */}
      <div style={{ display: "flex", gap: 8 }}>
        {[
          { label: "VWAP", val: `$${fmt(data.vwap)}`, ok: data.aboveVwap },
          { label: "ATR%", val: `${data.atrPct}th`, ok: data.atrPct < 75 },
        ].map(s => (
          <div key={s.label} style={{ flex: 1, background: C.surface, borderRadius: 6, padding: "6px 8px" }}>
            <div style={{ fontSize: 8, color: C.muted, fontFamily: "monospace", letterSpacing: 1.5, marginBottom: 3 }}>{s.label}</div>
            <div style={{ fontSize: 11, fontWeight: 600, color: s.ok ? C.green : C.red, fontFamily: "monospace" }}>{s.val}</div>
          </div>
        ))}
        <div style={{ flex: 1, background: C.surface, borderRadius: 6, padding: "6px 8px" }}>
          <div style={{ fontSize: 8, color: C.muted, fontFamily: "monospace", letterSpacing: 1.5, marginBottom: 3 }}>VWAP POS</div>
          <div style={{ fontSize: 11, fontWeight: 600, color: data.aboveVwap ? C.green : C.red, fontFamily: "monospace" }}>
            {data.aboveVwap ? "ABOVE ▲" : "BELOW ▼"}
          </div>
        </div>
      </div>
    </div>
  );
}

// ─── SESSION TIMELINE ────────────────────────────────────────────────────────
function SessionTimeline({ sessions }) {
  return (
    <div style={{ background: C.card, border: `1px solid ${C.border}`, borderRadius: 10, padding: "16px 18px" }}>
      <div style={{ fontSize: 9, color: C.muted, fontFamily: "monospace", letterSpacing: 2, marginBottom: 14 }}>SESSION WINDOWS · DHAKA (UTC+6)</div>
      <div style={{ display: "flex", flexDirection: "column", gap: 5 }}>
        {sessions.map(s => {
          const col = QUALITY_COLOR[s.quality];
          const alpha = s.done ? "44" : "FF";
          return (
            <div key={s.name} style={{
              display: "flex", alignItems: "center", gap: 10,
              background: s.active ? `${col}14` : "transparent",
              border: s.active ? `1px solid ${col}44` : "1px solid transparent",
              borderRadius: 6, padding: "5px 8px",
              opacity: s.done ? 0.45 : 1,
            }}>
              <div style={{ width: 6, height: 6, borderRadius: "50%", background: col, flexShrink: 0,
                boxShadow: s.active ? `0 0 6px ${col}` : "none" }} />
              <div style={{ flex: 1 }}>
                <div style={{ fontSize: 10, color: s.active ? C.text : C.muted, fontWeight: s.active ? 600 : 400 }}>{s.name}</div>
              </div>
              <div style={{ fontSize: 9, color: C.muted, fontFamily: "monospace" }}>{s.start}–{s.end}</div>
              {s.done && <div style={{ fontSize: 8, color: C.dim, fontFamily: "monospace" }}>✓</div>}
              {s.active && <div style={{ fontSize: 8, color: col, fontFamily: "monospace", fontWeight: 700 }}>NOW</div>}
            </div>
          );
        })}
      </div>
    </div>
  );
}

// ─── EVENT TIMELINE ───────────────────────────────────────────────────────────
function EventTimeline({ events, minutesUntilNext }) {
  const IMPACT_BADGE = {
    high:   { label: "HIGH",   color: C.red   },
    medium: { label: "MED",    color: C.amber },
    low:    { label: "LOW",    color: C.muted },
  };
  return (
    <div style={{ background: C.card, border: `1px solid ${C.border}`, borderRadius: 10, padding: "16px 18px" }}>
      <div style={{ fontSize: 9, color: C.muted, fontFamily: "monospace", letterSpacing: 2, marginBottom: 14 }}>EVENT CALENDAR · TODAY</div>
      <div style={{ display: "flex", flexDirection: "column", gap: 0 }}>
        {events.map((ev, i) => {
          const tierCol = TIER_COLOR[ev.tier];
          const isPending = ev.status === "pending";
          const isDone    = ev.status === "done";
          const isTmrw    = ev.status === "tomorrow";
          const btcB  = IMPACT_BADGE[ev.btcImpact];
          const xauB  = IMPACT_BADGE[ev.xauImpact];
          return (
            <div key={i} style={{ display: "flex", gap: 10, opacity: isDone ? 0.4 : isTmrw ? 0.5 : 1 }}>
              {/* timeline track */}
              <div style={{ display: "flex", flexDirection: "column", alignItems: "center", width: 16 }}>
                <div style={{ width: 8, height: 8, borderRadius: "50%", background: isDone ? C.dim : tierCol, marginTop: 6, flexShrink: 0,
                  boxShadow: isPending ? `0 0 8px ${tierCol}` : "none", border: isPending ? `1px solid ${tierCol}` : "none" }} />
                {i < events.length - 1 && <div style={{ width: 1, flex: 1, background: C.border2, margin: "2px 0" }} />}
              </div>
              {/* content */}
              <div style={{ flex: 1, paddingBottom: 12 }}>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                  <div style={{ fontSize: 11, fontWeight: isPending ? 600 : 400, color: isDone ? C.muted : C.text }}>{ev.name}</div>
                  <div style={{ fontSize: 9, color: C.muted, fontFamily: "monospace" }}>
                    {isTmrw ? "TOMORROW" : ev.time}
                  </div>
                </div>
                <div style={{ display: "flex", gap: 4, marginTop: 4 }}>
                  <span style={{ fontSize: 8, fontFamily: "monospace", color: tierCol, border: `1px solid ${tierCol}44`, borderRadius: 3, padding: "1px 4px" }}>
                    T{ev.tier}
                  </span>
                  <span style={{ fontSize: 8, fontFamily: "monospace", color: btcB.color, border: `1px solid ${btcB.color}44`, borderRadius: 3, padding: "1px 4px" }}>
                    BTC {btcB.label}
                  </span>
                  <span style={{ fontSize: 8, fontFamily: "monospace", color: xauB.color, border: `1px solid ${xauB.color}44`, borderRadius: 3, padding: "1px 4px" }}>
                    XAU {xauB.label}
                  </span>
                  {isDone && <span style={{ fontSize: 8, color: C.dim, fontFamily: "monospace" }}>RELEASED</span>}
                  {isPending && <span style={{ fontSize: 8, color: tierCol, fontFamily: "monospace", fontWeight: 700 }}>
                    IN {fmtMin(minutesUntilNext)}
                  </span>}
                </div>
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}

// ─── ALERT FEED ───────────────────────────────────────────────────────────────
function AlertFeed({ alerts }) {
  return (
    <div style={{ background: C.card, border: `1px solid ${C.border}`, borderRadius: 10, padding: "16px 18px", display: "flex", flexDirection: "column" }}>
      <div style={{ fontSize: 9, color: C.muted, fontFamily: "monospace", letterSpacing: 2, marginBottom: 14 }}>ACTIVE ALERTS</div>
      <div style={{ display: "flex", flexDirection: "column", gap: 6, flex: 1, overflowY: "auto" }}>
        {alerts.map(a => {
          const col = ALERT_COLOR[a.type];
          return (
            <div key={a.id} style={{ display: "flex", gap: 10, background: `${col}0C`, border: `1px solid ${col}22`, borderRadius: 6, padding: "8px 10px" }}>
              <span style={{ fontSize: 12, color: col, flexShrink: 0, marginTop: 1 }}>{a.icon}</span>
              <div style={{ flex: 1 }}>
                <div style={{ fontSize: 10, color: C.text, lineHeight: 1.45 }}>{a.msg}</div>
                <div style={{ fontSize: 9, color: C.muted, fontFamily: "monospace", marginTop: 3 }}>{a.time}</div>
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}

// ─── MACRO STRIP ─────────────────────────────────────────────────────────────
function MacroStrip({ dxy, us10y }) {
  const items = [
    { label: "DXY",   val: fmt(dxy),   color: C.muted },
    { label: "US10Y", val: `${fmt(us10y)}%`, color: C.muted },
    { label: "BTC DOMINANCE", val: "54.2%", color: C.muted },
    { label: "FEAR & GREED", val: "62 · GREED", color: C.amber },
    { label: "FUNDING RATE", val: "0.0082%", color: C.green },
  ];
  return (
    <div style={{ display: "flex", gap: 0, borderTop: `1px solid ${C.border}`, borderBottom: `1px solid ${C.border}`, background: C.surface }}>
      {items.map((it, i) => (
        <div key={i} style={{ flex: 1, padding: "7px 14px", borderRight: i < items.length - 1 ? `1px solid ${C.border}` : "none" }}>
          <div style={{ fontSize: 8, color: C.dim, fontFamily: "monospace", letterSpacing: 1.5, marginBottom: 2 }}>{it.label}</div>
          <div style={{ fontSize: 11, color: it.color, fontFamily: "monospace", fontWeight: 600 }}>{it.val}</div>
        </div>
      ))}
    </div>
  );
}

// ─── STANCE BANNER ────────────────────────────────────────────────────────────
function StanceBanner({ stance, reason, session, minutesUntil, nextEvent }) {
  const cfg = STANCE_CFG[stance];
  const [tick, setTick] = useState(true);
  useEffect(() => { const id = setInterval(() => setTick(t => !t), 1200); return () => clearInterval(id); }, []);
  return (
    <div style={{
      background: `linear-gradient(135deg, ${cfg.glow.replace("0.25","0.12")} 0%, transparent 60%)`,
      border: `1px solid ${cfg.color}33`,
      borderRadius: 10, padding: "14px 20px",
      display: "flex", alignItems: "center", gap: 20,
      boxShadow: `0 0 24px ${cfg.glow}`,
    }}>
      {/* pulse dot */}
      <div style={{ position: "relative", width: 12, height: 12, flexShrink: 0 }}>
        <div style={{ width: 12, height: 12, borderRadius: "50%", background: cfg.color }} />
        <div style={{ position: "absolute", inset: -4, borderRadius: "50%", background: cfg.color,
          opacity: tick ? 0.3 : 0, transition: "opacity 0.6s ease" }} />
      </div>
      {/* main label */}
      <div>
        <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
          <span style={{ fontSize: 18, fontWeight: 800, color: cfg.color, fontFamily: "monospace", letterSpacing: 3 }}>{cfg.label}</span>
          <span style={{ fontSize: 10, color: C.muted, fontFamily: "monospace" }}>·</span>
          <span style={{ fontSize: 10, color: C.muted, fontFamily: "monospace" }}>{session.name} Session</span>
          <div style={{ width: 6, height: 6, borderRadius: "50%", background: QUALITY_COLOR[session.quality],
            boxShadow: `0 0 5px ${QUALITY_COLOR[session.quality]}` }} />
        </div>
        <div style={{ fontSize: 11, color: C.muted, marginTop: 3, maxWidth: 600 }}>{reason}</div>
      </div>
      {/* right — next event */}
      <div style={{ marginLeft: "auto", textAlign: "right", flexShrink: 0 }}>
        <div style={{ fontSize: 8, color: C.muted, fontFamily: "monospace", letterSpacing: 1.5, marginBottom: 3 }}>NEXT HIGH IMPACT</div>
        <div style={{ fontSize: 13, fontWeight: 700, color: C.red, fontFamily: "monospace" }}>{nextEvent}</div>
        <div style={{ fontSize: 10, color: C.muted, fontFamily: "monospace" }}>in {fmtMin(minutesUntil)}</div>
      </div>
    </div>
  );
}

// ─── NEWS RISK PANEL ──────────────────────────────────────────────────────────
function NewsRiskPanel({ risk }) {
  const riskLabelColor = { LOW: C.green, MEDIUM: C.amber, HIGH: C.red, CRITICAL: C.red }[risk.level];
  return (
    <div style={{ background: C.card, border: `1px solid ${C.border}`, borderRadius: 10, padding: "16px 18px" }}>
      <div style={{ fontSize: 9, color: C.muted, fontFamily: "monospace", letterSpacing: 2, marginBottom: 10 }}>NEWS RISK</div>
      <div style={{ display: "flex", flexDirection: "column", alignItems: "center", gap: 8 }}>
        <RiskGauge score={risk.score} level={risk.level} />
        <div style={{ width: "100%" }}>
          <div style={{ fontSize: 9, color: C.muted, fontFamily: "monospace", letterSpacing: 1.5, marginBottom: 6 }}>STANDDOWN RULE</div>
          {[
            { label: "30 min before Tier 1", triggered: risk.minutesUntil < 30 },
            { label: "90 min — reduce size",  triggered: risk.minutesUntil < 90 },
            { label: "Clean window",           triggered: risk.minutesUntil > 90 },
          ].map(r => (
            <div key={r.label} style={{ display: "flex", alignItems: "center", gap: 6, marginBottom: 4 }}>
              <div style={{ width: 5, height: 5, borderRadius: "50%", flexShrink: 0,
                background: r.triggered ? C.red : C.dim }} />
              <span style={{ fontSize: 9, color: r.triggered ? C.text : C.muted }}>{r.label}</span>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}

// ─── MAIN APP ─────────────────────────────────────────────────────────────────
export default function App() {
  const now = useDhakaTime();
  const [state] = useState(MOCK_STATE);
  const timeStr = now.toLocaleTimeString("en-US", { hour12: false, hour: "2-digit", minute: "2-digit", second: "2-digit" });
  const dateStr = now.toLocaleDateString("en-US", { weekday: "short", day: "2-digit", month: "short", year: "numeric" });

  return (
    <div style={{ background: C.bg, minHeight: "100vh", fontFamily: "'Inter', 'Segoe UI', sans-serif", color: C.text }}>

      {/* ── TOP HEADER ── */}
      <div style={{ padding: "10px 20px", borderBottom: `1px solid ${C.border}`, display: "flex", alignItems: "center", gap: 16, background: C.surface }}>
        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <div style={{ width: 28, height: 28, borderRadius: 6, background: `linear-gradient(135deg, ${C.amber}, ${C.orange})`,
            display: "flex", alignItems: "center", justifyContent: "center", fontSize: 13, fontWeight: 800, color: "#000" }}>A</div>
          <div>
            <div style={{ fontSize: 13, fontWeight: 700, color: C.text, letterSpacing: 3, fontFamily: "monospace" }}>ATLAS</div>
            <div style={{ fontSize: 8, color: C.muted, letterSpacing: 2 }}>TRADING INTELLIGENCE</div>
          </div>
        </div>
        <div style={{ width: 1, height: 28, background: C.border, margin: "0 4px" }} />
        <div style={{ fontSize: 9, color: C.muted, fontFamily: "monospace", letterSpacing: 1 }}>BTCUSDT · XAUUSD</div>
        <div style={{ marginLeft: "auto", textAlign: "right" }}>
          <div style={{ fontSize: 14, fontWeight: 700, color: C.text, fontFamily: "monospace", letterSpacing: 1 }}>{timeStr}</div>
          <div style={{ fontSize: 8, color: C.muted, fontFamily: "monospace" }}>DHAKA UTC+6 · {dateStr}</div>
        </div>
      </div>

      {/* ── MACRO STRIP ── */}
      <MacroStrip dxy={state.dxy} us10y={state.us10y} />

      {/* ── MAIN CONTENT ── */}
      <div style={{ padding: "16px 20px", display: "flex", flexDirection: "column", gap: 14 }}>

        {/* Stance Banner */}
        <StanceBanner
          stance={state.stance}
          reason={state.stanceReason}
          session={state.session}
          minutesUntil={state.newsRisk.minutesUntil}
          nextEvent={state.newsRisk.nextEvent}
        />

        {/* Asset Cards + News Risk */}
        <div style={{ display: "flex", gap: 14 }}>
          <AssetCard symbol="BTCUSDT" label="BTC / USDT · BINANCE" data={state.btc} accent={C.blue} />
          <AssetCard symbol="XAUUSD"  label="XAU / USD · GOLD SPOT" data={state.xau} accent={C.gold} />
          <div style={{ display: "flex", flexDirection: "column", gap: 14, width: 180, flexShrink: 0 }}>
            <NewsRiskPanel risk={state.newsRisk} />
          </div>
        </div>

        {/* Bottom Row */}
        <div style={{ display: "flex", gap: 14 }}>
          <div style={{ flex: 1.1 }}>
            <SessionTimeline sessions={state.sessions} />
          </div>
          <div style={{ flex: 1 }}>
            <EventTimeline events={state.events} minutesUntilNext={state.newsRisk.minutesUntil} />
          </div>
          <div style={{ flex: 1.2 }}>
            <AlertFeed alerts={state.alerts} />
          </div>
        </div>

      </div>

      {/* ── FOOTER ── */}
      <div style={{ padding: "8px 20px", borderTop: `1px solid ${C.border}`, display: "flex", justifyContent: "space-between", background: C.surface }}>
        <span style={{ fontSize: 8, color: C.dim, fontFamily: "monospace" }}>ATLAS v1.0 · FOR MANUAL TRADING REFERENCE ONLY</span>
        <span style={{ fontSize: 8, color: C.dim, fontFamily: "monospace" }}>REFRESHES EVERY 30s · LIVE IN PRODUCTION MODE</span>
      </div>
    </div>
  );
}
