import { useEffect, useState } from "react";
import { C } from "./theme.js";
import { useAtlasState } from "./hooks/useAtlasState.js";
import ConnectionStatus from "./components/ConnectionStatus.jsx";
import MacroStrip from "./components/MacroStrip.jsx";
import StanceBar from "./components/StanceBar.jsx";
import AssetPanel from "./components/AssetPanel.jsx";
import NewsRiskMeter from "./components/NewsRiskMeter.jsx";
import SessionTimeline from "./components/SessionTimeline.jsx";
import EventTimeline from "./components/EventTimeline.jsx";
import AlertFeed from "./components/AlertFeed.jsx";
import SourceHealth from "./components/SourceHealth.jsx";
import AggressiveChecklist from "./components/AggressiveChecklist.jsx";
import JournalPanel from "./components/JournalPanel.jsx";

// Live Dhaka clock (display tz is always Asia/Dhaka — CLAUDE.md §2).
function useDhakaTime() {
  const [t, setT] = useState(new Date());
  useEffect(() => {
    const id = setInterval(() => setT(new Date()), 1000);
    return () => clearInterval(id);
  }, []);
  return new Date(t.toLocaleString("en-US", { timeZone: "Asia/Dhaka" }));
}

export default function App() {
  const now = useDhakaTime();
  const { state, status, isStale, secondsSinceUpdate } = useAtlasState();

  const timeStr = now.toLocaleTimeString("en-US", {
    hour12: false,
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
  const dateStr = now.toLocaleDateString("en-US", {
    weekday: "short",
    day: "2-digit",
    month: "short",
    year: "numeric",
  });

  // When the feed isn't genuinely live (reconnecting/disconnected/connecting) OR
  // is connected-but-stale, mark the price + bias areas not-current so a frozen
  // number is never mistaken for a live one. The numbers stay visible (last-known
  // is useful) but visibly desaturated.
  const dimmed = status !== "live" || isStale;
  // Audit D4.2/AD6-5: extend the desaturation treatment to the DERIVED panels (news
  // meter, timelines, alert feed) too — not just the price panels — so no frozen
  // readout renders as if it were live.
  const dimStyle = dimmed
    ? { filter: "grayscale(0.8)", opacity: 0.6, transition: "filter 0.3s ease, opacity 0.3s ease" }
    : null;

  const btc = state?.btc || {};
  const xau = state?.xau || {};

  return (
    <div style={{ background: C.bg, minHeight: "100vh", fontFamily: "'Inter', 'Segoe UI', sans-serif", color: C.text }}>
      {/* ── TOP HEADER ── */}
      <div
        style={{
          padding: "10px 20px",
          borderBottom: `1px solid ${C.border}`,
          display: "flex",
          alignItems: "center",
          gap: 16,
          background: C.surface,
          flexWrap: "wrap",
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <div
            style={{
              width: 28,
              height: 28,
              borderRadius: 6,
              background: `linear-gradient(135deg, ${C.amber}, ${C.orange})`,
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
              fontSize: 13,
              fontWeight: 800,
              color: "#000",
            }}
          >
            A
          </div>
          <div>
            <div style={{ fontSize: 13, fontWeight: 700, color: C.text, letterSpacing: 3, fontFamily: "monospace" }}>
              ATLAS
            </div>
            <div style={{ fontSize: 8, color: C.muted, letterSpacing: 2 }}>TRADING INTELLIGENCE</div>
          </div>
        </div>
        <div style={{ width: 1, height: 28, background: C.border, margin: "0 4px" }} />
        <div style={{ fontSize: 9, color: C.muted, fontFamily: "monospace", letterSpacing: 1 }}>BTCUSDT · XAUUSD</div>

        {/* connection honesty pill — always visible */}
        <ConnectionStatus status={status} isStale={isStale} secondsSinceUpdate={secondsSinceUpdate} />

        <div style={{ marginLeft: "auto", textAlign: "right" }}>
          <div style={{ fontSize: 14, fontWeight: 700, color: C.text, fontFamily: "monospace", letterSpacing: 1 }}>
            {timeStr}
          </div>
          <div style={{ fontSize: 8, color: C.muted, fontFamily: "monospace" }}>DHAKA UTC+6 · {dateStr}</div>
        </div>
      </div>

      {/* ── MACRO STRIP ── */}
      <MacroStrip
        dxy={state?.dxy}
        us10y={state?.us10y}
        macroAsOf={state?.macro_as_of}
        dxyTrend={state?.xau?.dxy_trend}
        cvd={btc.cvd}
        xauCvd={xau.cvd}
        sessionQuality={state?.session_quality}
        newsRiskLevel={state?.news_risk_level}
        status={status}
        isStale={isStale}
      />

      {/* ── MAIN CONTENT ── */}
      {state === null ? (
        <div
          style={{
            padding: "80px 20px",
            display: "flex",
            flexDirection: "column",
            alignItems: "center",
            gap: 14,
            color: C.muted,
          }}
        >
          <div style={{ fontSize: 13, fontFamily: "monospace", letterSpacing: 2 }}>
            {status === "disconnected"
              ? "ATLAS backend unreachable — start the service (python -m src.main)"
              : "Connecting to ATLAS… waiting for the first state"}
          </div>
          <ConnectionStatus status={status} isStale={isStale} secondsSinceUpdate={secondsSinceUpdate} />
        </div>
      ) : (
        <div style={{ padding: "16px 20px", display: "flex", flexDirection: "column", gap: 14 }}>
          {/* Stance Banner — desaturates + freezes its pulse when the feed is
              stale/reconnecting (audit D4.2/AD6-5), matching the price panels. */}
          <StanceBar
            stance={state.stance}
            reason={state.stance_reason}
            sessionName={state.session_name}
            sessionQuality={state.session_quality}
            nextEvent={state.next_event_name}
            nextEventMinutes={state.next_event_minutes}
            dimmed={dimmed}
          />

          {/* Which AGGRESSIVE conditions are met (accuracy #11) — advisory only. */}
          <AggressiveChecklist checklist={state.aggressive_checklist} stance={state.stance} dimmed={dimmed} />

          {/* Per-source health — calendar / news feeds / Telegram deliverability
              (audit A1/AD6-2/D4.1): make a fallback calendar, feeds-down, or an
              undeliverable Telegram visible where the trader actually looks. */}
          <SourceHealth health={state.source_health} />

          {/* Asset Panels + News Risk */}
          <div style={{ display: "flex", gap: 14, flexWrap: "wrap" }}>
            <AssetPanel
              label="BTC / USDT · BINANCE"
              snap={btc}
              accent={C.blue}
              bias={state.btc_bias}
              biasStrength={state.btc_bias_strength}
              biasReason={state.btc_bias_reason}
              dimmed={dimmed}
            />
            <AssetPanel
              label="XAU / USD · via PAXG"
              snap={xau}
              accent={C.gold}
              bias={state.xau_bias}
              biasStrength={state.xau_bias_strength}
              biasReason={state.xau_bias_reason}
              dimmed={dimmed}
              liquidity={state.xau_liquidity}
              market={state.xau_market}
            />
            <div style={{ display: "flex", flexDirection: "column", gap: 14, width: 200, flexShrink: 0, ...dimStyle }}>
              <NewsRiskMeter
                level={state.news_risk_level}
                nextEvent={state.next_event_name}
                nextEventMinutes={state.next_event_minutes}
              />
            </div>
          </div>

          {/* Bottom Row — desaturated with the rest when the feed isn't live */}
          <div style={{ display: "flex", gap: 14, flexWrap: "wrap", ...dimStyle }}>
            <div style={{ flex: "1.1 1 280px" }}>
              <SessionTimeline schedule={state.day_schedule} />
            </div>
            <div style={{ flex: "1 1 280px" }}>
              <EventTimeline
                events={state.today_events}
                nextEventMinutes={state.next_event_minutes}
                reactions={state.event_reactions}
              />
            </div>
            <div style={{ flex: "1.2 1 280px" }}>
              <AlertFeed alerts={state.active_alerts} />
            </div>
          </div>

          {/* Trade journal — the trader's own trades vs ATLAS at entry. Not dimmed:
              it reads the journal over HTTP, and its live P&L already refuses a
              stale feed on its own. */}
          <JournalPanel state={state} live={!dimmed} />
        </div>
      )}

      {/* ── FOOTER ── */}
      <div
        style={{
          padding: "8px 20px",
          borderTop: `1px solid ${C.border}`,
          display: "flex",
          justifyContent: "space-between",
          background: C.surface,
          flexWrap: "wrap",
          gap: 8,
        }}
      >
        <span style={{ fontSize: 8, color: C.dim, fontFamily: "monospace" }}>
          ATLAS v1.0 · FOR MANUAL TRADING REFERENCE ONLY
        </span>
        <span style={{ fontSize: 8, color: C.dim, fontFamily: "monospace" }}>
          {state?.last_updated ? `STATE: ${state.last_updated}` : "LIVE WEBSOCKET · ~30s HEARTBEAT"}
        </span>
      </div>
    </div>
  );
}
