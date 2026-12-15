import { C, TIER_COLOR, DIR_ARROW, DIR_COLOR, fmtMin } from "../theme.js";

// EventTimeline — today's events from state.today_events (the Step-1 enrichment).
// tier → dot/badge colour; btc_dir/xau_dir → §8 arrows; status drives emphasis:
// "next" is highlighted (it's the Tier-1 the brain counts down to), "done" dimmed.
// `reactions` (T4 follow-up) = state.event_reactions — the graded actual-vs-forecast
// read of a just-released event, marked on its row (HOT/COLD + conviction level).
export default function EventTimeline({ events, nextEventMinutes, reactions }) {
  const list = Array.isArray(events) ? events : [];
  const reactionFor = (ev) =>
    (Array.isArray(reactions) ? reactions : []).find((r) => r.name === ev.name && r.time === ev.time);

  if (list.length === 0) {
    return (
      <div style={{ background: C.card, border: `1px solid ${C.border}`, borderRadius: 10, padding: "16px 18px" }}>
        <div style={{ fontSize: 9, color: C.muted, fontFamily: "monospace", letterSpacing: 2, marginBottom: 14 }}>
          EVENT CALENDAR · TODAY
        </div>
        <div style={{ fontSize: 10, color: C.muted, padding: "8px 0" }}>No events scheduled today.</div>
      </div>
    );
  }

  const dirBadge = (assetLabel, dir) => {
    const col = DIR_COLOR[dir] || C.muted;
    const arrow = DIR_ARROW[dir] || "↔";
    return (
      <span
        style={{
          fontSize: 8,
          fontFamily: "monospace",
          color: col,
          border: `1px solid ${col}44`,
          borderRadius: 3,
          padding: "1px 4px",
        }}
      >
        {assetLabel} {arrow}
      </span>
    );
  };

  return (
    <div style={{ background: C.card, border: `1px solid ${C.border}`, borderRadius: 10, padding: "16px 18px" }}>
      <div style={{ fontSize: 9, color: C.muted, fontFamily: "monospace", letterSpacing: 2, marginBottom: 14 }}>
        EVENT CALENDAR · TODAY
      </div>
      <div style={{ display: "flex", flexDirection: "column", gap: 0 }}>
        {list.map((ev, i) => {
          const tierCol = TIER_COLOR[ev.tier] || C.muted;
          const isNext = ev.status === "next";
          const isDone = ev.status === "done";
          return (
            <div key={`${ev.name}-${ev.time}-${i}`} style={{ display: "flex", gap: 10, opacity: isDone && !reactionFor(ev) ? 0.4 : 1 }}>
              {/* timeline track */}
              <div style={{ display: "flex", flexDirection: "column", alignItems: "center", width: 16 }}>
                <div
                  style={{
                    width: 8,
                    height: 8,
                    borderRadius: "50%",
                    background: isDone ? C.dim : tierCol,
                    marginTop: 6,
                    flexShrink: 0,
                    boxShadow: isNext ? `0 0 8px ${tierCol}` : "none",
                    border: isNext ? `1px solid ${tierCol}` : "none",
                  }}
                />
                {i < list.length - 1 && <div style={{ width: 1, flex: 1, background: C.border2, margin: "2px 0" }} />}
              </div>
              {/* content */}
              <div style={{ flex: 1, paddingBottom: 12 }}>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                  <div style={{ fontSize: 11, fontWeight: isNext ? 600 : 400, color: isDone ? C.muted : C.text }}>
                    {ev.name}
                  </div>
                  <div style={{ fontSize: 9, color: C.muted, fontFamily: "monospace" }}>{ev.time}</div>
                </div>
                <div style={{ display: "flex", gap: 4, marginTop: 4, flexWrap: "wrap" }}>
                  <span
                    style={{
                      fontSize: 8,
                      fontFamily: "monospace",
                      color: tierCol,
                      border: `1px solid ${tierCol}44`,
                      borderRadius: 3,
                      padding: "1px 4px",
                    }}
                  >
                    T{ev.tier ?? "?"}
                  </span>
                  {dirBadge("BTC", ev.btc_dir)}
                  {dirBadge("XAU", ev.xau_dir)}
                  {isDone && <span style={{ fontSize: 8, color: C.dim, fontFamily: "monospace" }}>RELEASED</span>}
                  {(() => {
                    const r = reactionFor(ev);
                    if (!r) return null;
                    const col = r.level === "SHOCK" ? C.red : C.amber;
                    return (
                      <span
                        title={r.phrase}
                        style={{
                          fontSize: 8,
                          fontFamily: "monospace",
                          fontWeight: 700,
                          color: col,
                          border: `1px solid ${col}88`,
                          borderRadius: 3,
                          padding: "1px 4px",
                        }}
                      >
                        {r.hot_cold} · {r.level}
                        {r.divergence ? " · DIVERGENCE" : ""}
                      </span>
                    );
                  })()}
                  {isNext && (
                    <span style={{ fontSize: 8, color: tierCol, fontFamily: "monospace", fontWeight: 700 }}>
                      NEXT · IN {fmtMin(nextEventMinutes)}
                    </span>
                  )}
                </div>
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}
