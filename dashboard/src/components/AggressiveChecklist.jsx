import { C } from "../theme.js";

// Path-to-AGGRESSIVE checklist (accuracy #11). Renders the additive
// `state.aggressive_checklist`: every condition the AGGRESSIVE stance needs, ticked or
// not, so "why am I only CAUTIOUS?" is answered at a glance. Advisory only — it never
// changes the stance. Hover a chip for the live detail.
export default function AggressiveChecklist({ checklist, stance, dimmed }) {
  if (!checklist || !Array.isArray(checklist.items)) return null;
  const title = stance === "AGGRESSIVE" ? "AGGRESSIVE CONDITIONS" : "PATH TO AGGRESSIVE";
  return (
    <div
      style={{
        display: "flex",
        flexWrap: "wrap",
        alignItems: "center",
        gap: 6,
        opacity: dimmed ? 0.45 : 1,
        filter: dimmed ? "grayscale(0.8)" : "none",
      }}
    >
      <span style={{ fontSize: 9, color: C.muted, letterSpacing: 1.5, fontFamily: "monospace", marginRight: 4 }}>
        {title} {checklist.met}/{checklist.total}
      </span>
      {checklist.items.map((it) => (
        <span
          key={it.key}
          title={it.detail}
          style={{
            fontSize: 10,
            fontFamily: "monospace",
            padding: "3px 8px",
            borderRadius: 5,
            background: C.card,
            border: `1px solid ${it.ok ? C.border : C.red}`,
            color: it.ok ? C.green : C.red,
          }}
        >
          {it.ok ? "✓" : "✗"} {it.label}
        </span>
      ))}
      {checklist.held_by && (
        <span style={{ fontSize: 9, color: C.amber, fontFamily: "monospace" }} title={checklist.held_by}>
          all met — held by: {checklist.held_by.slice(0, 90)}
        </span>
      )}
    </div>
  );
}
