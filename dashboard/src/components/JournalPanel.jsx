import { useCallback, useEffect, useState } from "react";
import { C } from "../theme.js";
import { API_BASE, JOURNAL_REFRESH_MS } from "../config.js";

// Trade journal panel — the trader's OWN trades vs what ATLAS said at entry.
// Reads GET /api/journal, logs via POST /api/journal/trades (+ /close, /cancel).
// Live P&L on open trades uses the WS price ONLY while the feed is live and that
// asset isn't stale; otherwise it says so (never a P&L off a frozen price).

const mono = { fontFamily: "monospace" };
const label = { fontSize: 8, color: C.muted, letterSpacing: 2, ...mono };

function fmtStats(s) {
  if (!s || !s.n) return "no closed trades";
  const decided = s.wins + s.losses;
  const wr = s.win_rate == null ? "—" : `${Math.round(s.win_rate * 100)}%`;
  let t = `${wr} win (${s.wins}/${decided})`;
  if (s.avg_r != null) t += ` · ${s.avg_r >= 0 ? "+" : ""}${s.avg_r.toFixed(2)}R avg`;
  else if (s.avg_pnl_pct != null) t += ` · ${s.avg_pnl_pct >= 0 ? "+" : ""}${s.avg_pnl_pct.toFixed(2)}%`;
  if (s.low_sample) t += " · small sample";
  return t;
}

function livePnl(trade, snap, live) {
  const px = snap?.price;
  if (!live || !px || snap?.is_stale) return null;
  const sign = trade.side === "long" ? 1 : -1;
  const pct = ((px - trade.entry) / trade.entry) * 100 * sign;
  let r = null;
  if (trade.sl != null) {
    const risk = (trade.entry - trade.sl) * sign;
    if (risk > 0) r = ((px - trade.entry) * sign) / risk;
  }
  return { pct, r };
}

const inputStyle = {
  background: C.surface,
  border: `1px solid ${C.border2}`,
  color: C.text,
  borderRadius: 5,
  padding: "5px 7px",
  fontSize: 11,
  width: 82,
  ...mono,
};

function Btn({ children, color, onClick, disabled }) {
  return (
    <button
      onClick={onClick}
      disabled={disabled}
      style={{
        background: "transparent",
        border: `1px solid ${color}`,
        color,
        borderRadius: 5,
        padding: "5px 10px",
        fontSize: 10,
        fontWeight: 700,
        letterSpacing: 1,
        cursor: disabled ? "default" : "pointer",
        opacity: disabled ? 0.5 : 1,
        ...mono,
      }}
    >
      {children}
    </button>
  );
}

export default function JournalPanel({ state, live }) {
  const [report, setReport] = useState(null);
  const [error, setError] = useState(null);
  const [msg, setMsg] = useState(null);
  const [busy, setBusy] = useState(false);
  const [form, setForm] = useState({ asset: "btc", entry: "", sl: "", tp: "", note: "" });

  const load = useCallback(async () => {
    try {
      const r = await fetch(`${API_BASE}/api/journal`);
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      setReport(await r.json());
      setError(null);
    } catch (e) {
      setError(`journal unavailable (${e.message})`);
    }
  }, []);

  useEffect(() => {
    load();
    const id = setInterval(load, JOURNAL_REFRESH_MS);
    return () => clearInterval(id);
  }, [load]);

  const post = async (path, body) => {
    setBusy(true);
    try {
      const r = await fetch(`${API_BASE}${path}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const data = await r.json();
      setMsg({ ok: data.ok, text: data.headline || data.message });
      if (data.ok) await load();
      return data.ok;
    } catch (e) {
      setMsg({ ok: false, text: `request failed (${e.message})` });
      return false;
    } finally {
      setBusy(false);
    }
  };

  const open = async (side) => {
    const ok = await post("/api/journal/trades", { ...form, side });
    if (ok) setForm({ ...form, entry: "", sl: "", tp: "", note: "" });
  };

  const close = async (t) => {
    const snap = state?.[t.asset];
    const suggested = live && snap?.price && !snap?.is_stale ? String(snap.price) : "";
    const exit = window.prompt(`Exit price for #${t.id} (${t.side} ${t.asset.toUpperCase()})`, suggested);
    if (exit === null) return;
    await post(`/api/journal/trades/${t.id}/close`, { exit });
  };

  const cancel = async (t) => {
    if (window.confirm(`Remove trade #${t.id} from your stats (logged by mistake)?`)) {
      await post(`/api/journal/trades/${t.id}/cancel`, {});
    }
  };

  const s = report?.summary;
  const al = s?.by_alignment || {};

  return (
    <div style={{ background: C.card, border: `1px solid ${C.border}`, borderRadius: 10, padding: 14 }}>
      <div style={{ display: "flex", alignItems: "center", gap: 10, marginBottom: 10, flexWrap: "wrap" }}>
        <span style={{ ...label, color: C.text }}>📒 TRADE JOURNAL</span>
        <span style={label}>LAST {report?.days ?? 30} DAYS</span>
        {error && <span style={{ fontSize: 10, color: C.red, ...mono }}>{error}</span>}
      </div>

      {/* Summary: overall + the comparison that matters (with vs against the bias) */}
      <div style={{ display: "flex", gap: 18, flexWrap: "wrap", marginBottom: 10 }}>
        <div>
          <div style={label}>OVERALL</div>
          <div style={{ fontSize: 11, ...mono }}>{fmtStats(s?.all)}</div>
        </div>
        <div>
          <div style={label}>WITH ATLAS BIAS</div>
          <div style={{ fontSize: 11, color: C.green, ...mono }}>{fmtStats(al.with)}</div>
        </div>
        <div>
          <div style={label}>AGAINST BIAS</div>
          <div style={{ fontSize: 11, color: C.amber, ...mono }}>{fmtStats(al.against)}</div>
        </div>
      </div>
      {(report?.insights || []).map((line) => (
        <div key={line} style={{ fontSize: 10, color: C.teal, marginBottom: 6, ...mono }}>▶ {line}</div>
      ))}

      {/* Open trades */}
      <div style={{ ...label, marginTop: 6, marginBottom: 4 }}>OPEN TRADES</div>
      {(report?.open || []).length === 0 && (
        <div style={{ fontSize: 10, color: C.dim, ...mono }}>none — log one below or with /long in Telegram</div>
      )}
      {(report?.open || []).map((t) => {
        const p = livePnl(t, state?.[t.asset], live);
        const align = t.context?.alignment;
        return (
          <div key={t.id} style={{ display: "flex", gap: 10, alignItems: "center", fontSize: 11, padding: "3px 0", flexWrap: "wrap", ...mono }}>
            <span style={{ color: C.muted }}>#{t.id}</span>
            <span style={{ color: t.side === "long" ? C.green : C.red, fontWeight: 700 }}>{t.side.toUpperCase()}</span>
            <span>{t.asset.toUpperCase()} @ {t.entry}</span>
            <span style={{ color: C.muted }}>SL {t.sl ?? "—"}</span>
            <span style={{ color: align === "with" ? C.green : align === "against" ? C.amber : C.muted }}>
              {align === "with" ? "with bias" : align === "against" ? "against bias" : align || "—"}
            </span>
            <span style={{ color: p ? (p.pct >= 0 ? C.green : C.red) : C.dim }}>
              {p ? `${p.pct >= 0 ? "+" : ""}${p.pct.toFixed(2)}%${p.r != null ? ` / ${p.r >= 0 ? "+" : ""}${p.r.toFixed(2)}R` : ""}` : "P&L n/a (feed not live)"}
            </span>
            <Btn color={C.blue} onClick={() => close(t)} disabled={busy}>CLOSE</Btn>
            <Btn color={C.dim} onClick={() => cancel(t)} disabled={busy}>✕</Btn>
          </div>
        );
      })}

      {/* Quick log form — entry blank = ATLAS live price (refused if stale) */}
      <div style={{ display: "flex", gap: 6, alignItems: "center", marginTop: 10, flexWrap: "wrap" }}>
        <select value={form.asset} onChange={(e) => setForm({ ...form, asset: e.target.value })} style={{ ...inputStyle, width: 70 }}>
          <option value="btc">BTC</option>
          <option value="xau">XAU</option>
        </select>
        <input placeholder="entry" title="Leave blank to use the ATLAS live price" value={form.entry} onChange={(e) => setForm({ ...form, entry: e.target.value })} style={inputStyle} />
        <input placeholder="stop" value={form.sl} onChange={(e) => setForm({ ...form, sl: e.target.value })} style={inputStyle} />
        <input placeholder="target" value={form.tp} onChange={(e) => setForm({ ...form, tp: e.target.value })} style={inputStyle} />
        <input placeholder="note" value={form.note} onChange={(e) => setForm({ ...form, note: e.target.value })} style={{ ...inputStyle, width: 140 }} />
        <Btn color={C.green} onClick={() => open("long")} disabled={busy}>LONG</Btn>
        <Btn color={C.red} onClick={() => open("short")} disabled={busy}>SHORT</Btn>
      </div>
      {msg && (
        <div style={{ fontSize: 10, marginTop: 6, color: msg.ok ? C.green : C.amber, ...mono }}>{msg.text}</div>
      )}
    </div>
  );
}
