import { C, QUALITY_COLOR } from "../theme.js";

// SessionTimeline — the 10 Dhaka windows from state.day_schedule (the Step-1
// enrichment). Colour comes from display_quality (weekend-capped, Session 1);
// status (done/active/upcoming) drives dimming + the "NOW" badge. The active
// window auto-advances every rebuild cycle.
export default function SessionTimeline({ schedule }) {
  const windows = Array.isArray(schedule) ? schedule : [];
  return (
    <div style={{ background: C.card, border: `1px solid ${C.border}`, borderRadius: 10, padding: "16px 18px" }}>
      <div style={{ fontSize: 9, color: C.muted, fontFamily: "monospace", letterSpacing: 2, marginBottom: 14 }}>
        SESSION WINDOWS · DHAKA (UTC+6)
      </div>
      <div style={{ display: "flex", flexDirection: "column", gap: 5 }}>
        {windows.map((s) => {
          const col = QUALITY_COLOR[s.display_quality] || C.muted;
          const isActive = s.status === "active";
          const isDone = s.status === "done";
          return (
            <div
              key={s.name}
              style={{
                display: "flex",
                alignItems: "center",
                gap: 10,
                background: isActive ? `${col}14` : "transparent",
                border: isActive ? `1px solid ${col}44` : "1px solid transparent",
                borderRadius: 6,
                padding: "5px 8px",
                opacity: isDone ? 0.45 : 1,
              }}
            >
              <div
                style={{
                  width: 6,
                  height: 6,
                  borderRadius: "50%",
                  background: col,
                  flexShrink: 0,
                  boxShadow: isActive ? `0 0 6px ${col}` : "none",
                }}
              />
              <div style={{ flex: 1 }}>
                <div style={{ fontSize: 10, color: isActive ? C.text : C.muted, fontWeight: isActive ? 600 : 400 }}>
                  {s.name}
                </div>
              </div>
              <div style={{ fontSize: 9, color: C.muted, fontFamily: "monospace" }}>
                {s.start}–{s.end}
              </div>
              {isDone && <div style={{ fontSize: 8, color: C.dim, fontFamily: "monospace" }}>✓</div>}
              {isActive && <div style={{ fontSize: 8, color: col, fontFamily: "monospace", fontWeight: 700 }}>NOW</div>}
            </div>
          );
        })}
      </div>
    </div>
  );
}
