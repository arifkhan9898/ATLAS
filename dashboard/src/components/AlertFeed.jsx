import { C, ALERT_COLOR, ALERT_ICON } from "../theme.js";

// AlertFeed — the live §5 active_alerts feed (brain's contextual alerts AND the
// breaking-news alerts merged in Session 7). Live alerts carry {type, time, msg}
// but no icon, so the icon is derived from the type. Empty → a quiet placeholder.
export default function AlertFeed({ alerts }) {
  const list = Array.isArray(alerts) ? alerts : [];
  return (
    <div
      style={{
        background: C.card,
        border: `1px solid ${C.border}`,
        borderRadius: 10,
        padding: "16px 18px",
        display: "flex",
        flexDirection: "column",
        height: "100%",
      }}
    >
      <div style={{ fontSize: 9, color: C.muted, fontFamily: "monospace", letterSpacing: 2, marginBottom: 14 }}>
        ACTIVE ALERTS
      </div>
      <div style={{ display: "flex", flexDirection: "column", gap: 6, flex: 1, overflowY: "auto" }}>
        {list.length === 0 ? (
          <div style={{ fontSize: 10, color: C.muted, padding: "4px 0" }}>No active alerts.</div>
        ) : (
          list.map((a, i) => {
            const col = ALERT_COLOR[a.type] || C.muted;
            const icon = ALERT_ICON[a.type] || "◈";
            return (
              <div
                key={`${a.time}-${i}`}
                style={{
                  display: "flex",
                  gap: 10,
                  background: `${col}0C`,
                  border: `1px solid ${col}22`,
                  borderRadius: 6,
                  padding: "8px 10px",
                }}
              >
                <span style={{ fontSize: 12, color: col, flexShrink: 0, marginTop: 1 }}>{icon}</span>
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div style={{ fontSize: 10, color: C.text, lineHeight: 1.45 }}>{a.msg}</div>
                  <div style={{ fontSize: 9, color: C.muted, fontFamily: "monospace", marginTop: 3 }}>{a.time}</div>
                </div>
              </div>
            );
          })
        )}
      </div>
    </div>
  );
}
