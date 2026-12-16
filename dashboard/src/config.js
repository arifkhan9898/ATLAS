// ATLAS dashboard config (Session 8). Connection + reconnect/staleness tuning for
// the useAtlasState hook. Mirrors the Session 2 staleness discipline in the UI.

const DEV_BACKEND_WS = "ws://127.0.0.1:8000/ws";

// WS_URL derives from where the page is served:
//   • Vite dev (:5173) / CRA (:3000) → talk to the FastAPI backend on :8000.
//   • Served same-origin by FastAPI (the one-command build) → same host/port, so
//     it works on localhost AND from a phone on the LAN without reconfiguring.
function resolveWsUrl() {
  if (typeof window === "undefined" || !window.location) return DEV_BACKEND_WS;
  const { protocol, hostname, port } = window.location;
  if (port === "5173" || port === "3000") return DEV_BACKEND_WS;
  const wsProto = protocol === "https:" ? "wss:" : "ws:";
  const host = port ? `${hostname}:${port}` : hostname;
  return `${wsProto}//${host}/ws`;
}

export const WS_URL = resolveWsUrl();

// Reconnect backoff: delay = min(MAX, BASE * 2**attempt). After MAX_ATTEMPTS
// failures the status flips to "disconnected" (we keep retrying at the cap, but
// tell the user it's down). STALE_THRESHOLD_S ≈ 2× the 30s heartbeat — one missed
// beat is tolerated, two means the data is stale even if the socket looks open.
//
// COUPLING (T10): STALE_THRESHOLD_S is DERIVED from the server heartbeat
// (STATE_REBUILD_SECONDS in config/settings.py, currently 30s) as ≈ 2×beat + 5s
// margin. If that heartbeat changes, re-derive this value — too low makes the
// dashboard flap STALE on healthy data; too high hides a silently-dead feed.
export const RECONNECT_BASE_MS = 1000;
export const RECONNECT_MAX_MS = 15000;
export const RECONNECT_MAX_ATTEMPTS = 6;
export const STALE_THRESHOLD_S = 65;

// §5 standdown thresholds (minutes to next Tier 1) — drives the NewsRiskMeter rows.
export const STANDDOWN_MINUTES = 30;
export const CAUTION_MINUTES = 90;

// HTTP base for the REST endpoints (trade journal). Same derivation as WS_URL:
// dev servers talk to :8000, the one-command build is same-origin.
function resolveApiBase() {
  if (typeof window === "undefined" || !window.location) return "http://127.0.0.1:8000";
  const { protocol, hostname, port } = window.location;
  if (port === "5173" || port === "3000") return "http://127.0.0.1:8000";
  return `${protocol}//${port ? `${hostname}:${port}` : hostname}`;
}

export const API_BASE = resolveApiBase();
export const JOURNAL_REFRESH_MS = 60000;
