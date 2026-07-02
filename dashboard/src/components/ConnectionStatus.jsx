import { C } from "../theme.js";

// ConnectionStatus — the always-visible honesty pill (Session 8's most important
// new UI). Failure states are direction, not decoration: the user must always know
// whether what they're looking at is live, stale, reconnecting, or dead.
//
// Priority of meaning: a dropped/dead socket (reconnecting/disconnected) outranks
// staleness, which outranks the healthy "live" state. state===null (never
// connected) shows a neutral "Connecting…".
export default function ConnectionStatus({ status, isStale, secondsSinceUpdate }) {
  const secs = secondsSinceUpdate == null ? "—" : `${secondsSinceUpdate}`;

  let color = C.muted;
  let label = "Connecting to ATLAS…";
  let pulse = false;
  let dotSolid = true;

  if (status === "disconnected") {
    color = C.red;
    label = "DISCONNECTED · backend unreachable — start the ATLAS service";
    pulse = true;
  } else if (status === "reconnecting") {
    color = C.amber;
    label = `RECONNECTING… last update ${secs}s ago`;
    pulse = true;
  } else if (status === "live" && secondsSinceUpdate == null) {
    // Audit D4.3: the socket is open but NO first frame has landed yet — that is
    // "connecting", not "LIVE · updated —s ago". Keeps the pill honest + consistent
    // with the body's "waiting for the first state" screen.
    color = C.muted;
    label = "Connecting… waiting for the first state";
    dotSolid = false;
  } else if (status === "live" && isStale) {
    color = C.amber;
    label = `STALE · no update in ${secs}s — data may be out of date`;
  } else if (status === "live") {
    color = C.green;
    label = `LIVE · updated ${secs}s ago`;
  } else {
    // "connecting" — never connected yet.
    color = C.muted;
    label = "Connecting to ATLAS…";
    dotSolid = false;
  }

  const prominent = color !== C.green && color !== C.muted;

  return (
    <div
      style={{
        display: "flex",
        alignItems: "center",
        gap: 8,
        padding: "5px 12px",
        borderRadius: 20,
        border: `1px solid ${color}${prominent ? "55" : "33"}`,
        background: `${color}${prominent ? "1A" : "10"}`,
      }}
      title={label}
    >
      <div
        style={{
          width: 9,
          height: 9,
          borderRadius: "50%",
          flexShrink: 0,
          background: dotSolid ? color : "transparent",
          border: dotSolid ? "none" : `1.5px solid ${color}`,
          boxShadow: dotSolid ? `0 0 6px ${color}` : "none",
          animation: pulse ? "atlas-pulse 1.1s ease-in-out infinite" : "none",
        }}
      />
      <span
        style={{
          fontSize: 10,
          fontFamily: "monospace",
          letterSpacing: 0.5,
          color: prominent ? C.text : C.muted,
          fontWeight: prominent ? 700 : 500,
          whiteSpace: "nowrap",
        }}
      >
        {label}
      </span>
    </div>
  );
}
