import { useEffect, useRef, useState } from "react";
import {
  WS_URL as DEFAULT_WS_URL,
  RECONNECT_BASE_MS,
  RECONNECT_MAX_MS,
  RECONNECT_MAX_ATTEMPTS,
  STALE_THRESHOLD_S,
} from "../config.js";

/**
 * useAtlasState — owns the WebSocket connection to the ATLAS backend and exposes
 * the latest AtlasState plus HONEST connection health. This is the core of
 * Session 8: a frozen price must never read as live (CLAUDE.md §2 staleness guard,
 * carried to the UI).
 *
 * Returns:
 *   state               — latest AtlasState dict, or null before the first message
 *   status              — "connecting" | "live" | "reconnecting" | "disconnected"
 *   isStale             — true when connected but no data has flowed in STALE_THRESHOLD_S
 *   secondsSinceUpdate  — seconds since the last message landed (null before first)
 *   lastUpdate          — Dhaka HH:MM:SS string of the last message (null before first)
 *
 * Behaviour:
 *   • On open → "live", reset the reconnect attempt counter.
 *   • On message → JSON.parse, setState, stamp last-message time, "live".
 *   • On close/error → "reconnecting", reconnect after
 *       backoff = min(RECONNECT_MAX_MS, RECONNECT_BASE_MS * 2**attempt); after
 *       RECONNECT_MAX_ATTEMPTS failures → "disconnected" (keep retrying at the cap).
 *   • A 1s ticker recomputes secondsSinceUpdate from the last-message time, so a
 *     SILENTLY dead socket (open but no data) still surfaces as stale.
 *   • Full cleanup on unmount — no leaks, no zombie sockets (survives StrictMode's
 *     dev double-invoke because cleanup nulls onclose before closing).
 */
export function useAtlasState(wsUrl = DEFAULT_WS_URL) {
  const [state, setState] = useState(null);
  const [status, setStatus] = useState("connecting");
  const [secondsSinceUpdate, setSecondsSinceUpdate] = useState(null);

  const wsRef = useRef(null);
  const attemptRef = useRef(0);
  const reconnectTimerRef = useRef(null);
  const lastMessageTimeRef = useRef(null);
  const unmountedRef = useRef(false);

  useEffect(() => {
    unmountedRef.current = false;

    // Schedule the next reconnect with capped exponential backoff. Flips to
    // "disconnected" once attempts exhaust the budget — but keeps trying so a
    // backend that comes back is picked up automatically.
    function scheduleReconnect() {
      if (unmountedRef.current) return;
      const attempt = attemptRef.current;
      setStatus(attempt >= RECONNECT_MAX_ATTEMPTS ? "disconnected" : "reconnecting");
      const backoff = Math.min(RECONNECT_MAX_MS, RECONNECT_BASE_MS * 2 ** attempt);
      attemptRef.current = attempt + 1;
      reconnectTimerRef.current = setTimeout(() => {
        if (!unmountedRef.current) connect();
      }, backoff);
    }

    function connect() {
      if (unmountedRef.current) return;
      let ws;
      try {
        ws = new WebSocket(wsUrl);
      } catch {
        scheduleReconnect();
        return;
      }
      wsRef.current = ws;

      ws.onopen = () => {
        if (unmountedRef.current) return;
        attemptRef.current = 0; // recovered — reset backoff
        setStatus("live");
      };

      ws.onmessage = (ev) => {
        if (unmountedRef.current) return;
        try {
          const data = JSON.parse(ev.data);
          setState(data);
          lastMessageTimeRef.current = Date.now();
          setSecondsSinceUpdate(0);
          setStatus("live");
        } catch {
          // Ignore a malformed frame — keep the last good state.
        }
      };

      ws.onerror = () => {
        // onerror is normally followed by onclose; close defensively so the
        // reconnect path runs exactly once.
        try {
          ws.close();
        } catch {
          /* already closing */
        }
      };

      ws.onclose = () => {
        if (unmountedRef.current) return;
        scheduleReconnect();
      };
    }

    connect();

    // Staleness ticker — independent of socket events, so a silently dead but
    // still-"open" connection is caught (secondsSinceUpdate climbs past threshold).
    const staleInterval = setInterval(() => {
      if (lastMessageTimeRef.current == null) return;
      setSecondsSinceUpdate(Math.floor((Date.now() - lastMessageTimeRef.current) / 1000));
    }, 1000);

    return () => {
      unmountedRef.current = true;
      clearInterval(staleInterval);
      if (reconnectTimerRef.current) clearTimeout(reconnectTimerRef.current);
      if (wsRef.current) {
        wsRef.current.onclose = null; // prevent the intentional close from reconnecting
        try {
          wsRef.current.close();
        } catch {
          /* already closed */
        }
      }
    };
  }, [wsUrl]);

  const isStale = secondsSinceUpdate != null && secondsSinceUpdate > STALE_THRESHOLD_S;
  const lastUpdate =
    lastMessageTimeRef.current != null
      ? new Date(lastMessageTimeRef.current).toLocaleTimeString("en-US", {
          hour12: false,
          timeZone: "Asia/Dhaka",
        })
      : null;

  return { state, status, isStale, secondsSinceUpdate, lastUpdate };
}
