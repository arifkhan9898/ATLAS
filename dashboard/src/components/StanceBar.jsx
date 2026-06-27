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
        boxShadow: `0 0 24px ${cfg.glow}`,
        flexWrap: "wrap",
      }}
    >
      {/* pulse dot */}
      <div style={{ position: "relative", width: 12, height: 12, flexShrink: 0 }}>
        <div style={{ width: 12, height: 12, borderRadius: "50%", background: cfg.color }} />
        <div
          style={{
            position: "absolute",
            inset: -4,
            borderRadius: "50%",
            background: cfg.color,
            opacity: tick ? 0.3 : 0,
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
