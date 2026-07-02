import { useEffect, useState } from "react";
import { C, STANCE_CFG, QUALITY_COLOR, fmtMin } from "../theme.js";

// StanceBar (from the mock's StanceBanner) — the single most important readout:
// AGGRESSIVE / CAUTIOUS / STANDDOWN, the binding reason, the current session, and
// the next high-impact event. Wired to live §5 fields.
export default function StanceBar({
  stance,
  reason,
  sessionName,
  sessionQuality,
  nextEvent,
  nextEventMinutes,
  dimmed = false,
}) {
  const cfg = STANCE_CFG[stance] || STANCE_CFG.CAUTIOUS;
  const qualityColor = QUALITY_COLOR[sessionQuality] || C.muted;
  const [tick, setTick] = useState(true);
  useEffect(() => {
    const id = setInterval(() => setTick((t) => !t), 1200);
    return () => clearInterval(id);
  }, []);

  return (
    <div
      style={{
        background: `linear-gradient(135deg, ${cfg.glow.replace("0.25", "0.12")} 0%, transparent 60%)`,
        border: `1px solid ${cfg.color}33`,
        borderRadius: 10,
        padding: "14px 20px",
        display: "flex",
        alignItems: "center",
        gap: 20,
        boxShadow: dimmed ? "none" : `0 0 24px ${cfg.glow}`,
        flexWrap: "wrap",
        // Audit D4.2/AD6-5: the headline verdict — "the single most important readout"
        // — must NOT render full-confidence when the feed is stale/reconnecting. When
        // dimmed, desaturate + fade so a frozen stance visibly matches the desaturated
        // price panels, and drop the glow so it doesn't look live.
        filter: dimmed ? "grayscale(0.8)" : "none",
        opacity: dimmed ? 0.6 : 1,
        transition: "filter 0.3s ease, opacity 0.3s ease",
      }}
    >
      {/* pulse dot — the pulse animation freezes when dimmed (never a live-looking beat) */}
      <div style={{ position: "relative", width: 12, height: 12, flexShrink: 0 }}>
        <div style={{ width: 12, height: 12, borderRadius: "50%", background: cfg.color }} />
        <div
          style={{
            position: "absolute",
            inset: -4,
            borderRadius: "50%",
            background: cfg.color,
            opacity: dimmed ? 0 : tick ? 0.3 : 0,
            transition: "opacity 0.6s ease",
          }}
        />
      </div>

      {/* main label */}
      <div style={{ minWidth: 0 }}>
        <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
          <span style={{ fontSize: 18, fontWeight: 800, color: cfg.color, fontFamily: "monospace", letterSpacing: 3 }}>
            {cfg.label}
          </span>
          {dimmed && (
            <span style={{ fontSize: 9, color: C.amber, fontFamily: "monospace", letterSpacing: 1, fontWeight: 700 }}>
              LAST KNOWN
            </span>
          )}
          <span style={{ fontSize: 10, color: C.muted, fontFamily: "monospace" }}>·</span>
          <span style={{ fontSize: 10, color: C.muted, fontFamily: "monospace" }}>
            {sessionName || "—"} Session
          </span>
          <div
            style={{
              width: 6,
              height: 6,
              borderRadius: "50%",
              background: qualityColor,
              boxShadow: `0 0 5px ${qualityColor}`,
            }}
          />
        </div>
        <div style={{ fontSize: 11, color: C.muted, marginTop: 3, maxWidth: 640 }}>{reason || "—"}</div>
      </div>

      {/* right — next event */}
      <div style={{ marginLeft: "auto", textAlign: "right", flexShrink: 0 }}>
        <div style={{ fontSize: 8, color: C.muted, fontFamily: "monospace", letterSpacing: 1.5, marginBottom: 3 }}>
          NEXT HIGH IMPACT
        </div>
        {nextEvent ? (
          <>
            <div style={{ fontSize: 13, fontWeight: 700, color: C.red, fontFamily: "monospace" }}>{nextEvent}</div>
            <div style={{ fontSize: 10, color: C.muted, fontFamily: "monospace" }}>in {fmtMin(nextEventMinutes)}</div>
          </>
        ) : (
          <>
            <div style={{ fontSize: 13, fontWeight: 700, color: C.green, fontFamily: "monospace" }}>None scheduled</div>
            <div style={{ fontSize: 10, color: C.muted, fontFamily: "monospace" }}>no Tier 1 ahead</div>
          </>
        )}
      </div>
    </div>
  );
}
