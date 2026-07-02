import { C } from "../theme.js";

// Per-source freshness row (audit A1 / AD6-2 / D4.1). The cockpit consumes ONLY the
// WS AtlasState and never reads /api/health, so calendar/news/Telegram failures used
// to be invisible behind a green "LIVE" pill. This renders the additive
// `state.source_health` field so each source's health is visible where the trader
// looks — a fallback calendar, feeds down, or an undeliverable Telegram all show.
const OK = C.green;
const WARN = C.amber;
const BAD = C.red;
const DIM = C.dim;

function Chip({ label, value, color }) {
  return (
    <div
      style={{
        display: "flex",
        alignItems: "center",
        gap: 6,
        padding: "4px 10px",
        background: C.card,
        border: `1px solid ${C.border}`,
        borderRadius: 6,
      }}
    >
      <span style={{ width: 7, height: 7, borderRadius: "50%", background: color, flexShrink: 0 }} />
      <span style={{ fontSize: 8, color: C.muted, letterSpacing: 1, fontFamily: "monospace" }}>{label}</span>
      <span style={{ fontSize: 10, color, fontWeight: 700, fontFamily: "monospace" }}>{value}</span>
    </div>
  );
}

export default function SourceHealth({ health }) {
  // Additive field — older backends won't send it. Render nothing rather than fabricate.
  if (!health) return null;

  const cal = health.calendar;
  const calColor = cal === "live" ? OK : cal === "fallback" ? WARN : BAD;
  const calText = cal ? String(cal).toUpperCase() : "—";

  const total = typeof health.news_feeds_total === "number" ? health.news_feeds_total : 0;
  const down = typeof health.news_feeds_down === "number" ? health.news_feeds_down : 0;
  const newsColor = total === 0 ? DIM : down === 0 ? OK : down >= total ? BAD : WARN;
  const newsText = total === 0 ? "—" : down === 0 ? `${total}/${total} OK` : `${down}/${total} DOWN`;

  const tg = health.telegram_deliverable;
  const tgColor = tg === true ? OK : tg === false ? BAD : DIM;
  const tgText = tg === true ? "DELIVERABLE" : tg === false ? "UNDELIVERABLE" : "UNCHECKED";

  // Mirror channel (§9: every alert goes to BOTH) — webhook shape checked at startup.
  const dc = health.discord_configured;
  const dcColor = dc === true ? OK : dc === false ? BAD : DIM;
  const dcText = dc === true ? "CONFIGURED" : dc === false ? "MISCONFIGURED" : "UNCHECKED";

  return (
    <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
      <span style={{ fontSize: 8, color: C.dim, letterSpacing: 2, fontFamily: "monospace" }}>SOURCES</span>
      <Chip label="CALENDAR" value={calText} color={calColor} />
      <Chip label="NEWS" value={newsText} color={newsColor} />
      <Chip label="TELEGRAM" value={tgText} color={tgColor} />
      <Chip label="DISCORD" value={dcText} color={dcColor} />
    </div>
  );
}
