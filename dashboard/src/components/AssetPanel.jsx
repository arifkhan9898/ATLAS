import { C, BIAS_COLOR, fmt } from "../theme.js";

// ─── SPARKLINE (hand-rolled SVG — no chart dependency, per §3) ────────────────
function Spark({ data, color }) {
  if (!Array.isArray(data) || data.length < 2) {
    // No series yet (cold seed / stale) — keep the slot, draw nothing fabricated.
    return <svg width={80} height={28} />;
  }
  const min = Math.min(...data);
  const max = Math.max(...data);
  const range = max - min || 1;
  const W = 80;
  const H = 28;
  const pts = data
    .map((v, i) => `${(i / (data.length - 1)) * W},${H - ((v - min) / range) * H}`)
    .join(" ");
  return (
    <svg width={W} height={H} style={{ overflow: "visible" }}>
      <polyline points={pts} fill="none" stroke={color} strokeWidth="1.5" strokeLinejoin="round" opacity="0.85" />
    </svg>
  );
}

// ─── BIAS BAR ─────────────────────────────────────────────────────────────────
function BiasBar({ strength, bias }) {
  const color = BIAS_COLOR[bias] || C.muted;
  const width = typeof strength === "number" ? `${Math.max(0, Math.min(100, strength))}%` : "0%";
  return (
    <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
      <div style={{ flex: 1, height: 4, background: C.border2, borderRadius: 2, overflow: "hidden" }}>
        <div style={{ width, height: "100%", background: color, borderRadius: 2, transition: "width 0.6s ease" }} />
      </div>
      <span style={{ fontSize: 10, color, fontFamily: "monospace", minWidth: 28 }}>
        {typeof strength === "number" ? `${strength}%` : "—"}
      </span>
    </div>
  );
}

// ─── ASSET PANEL (from the mock's AssetCard) ──────────────────────────────────
// Reads the live §5 snapshot (snake_case) + the per-asset bias fields. Two honesty
// behaviours layered on the original design:
//   • `dimmed` (connection not live, or globally stale) desaturates the whole panel.
//   • the snapshot's OWN is_stale flag (Session 2 guard) badges THIS asset "stale"
//     even when the connection is live — so a frozen price is never read as current.
// `liquidity` (optional, XAU only — invariant #5): {status, spread_bps, in_london}
// from the PAXG bookTicker. UNKNOWN renders "—", never a fabricated tight spread.
// `market` (optional, XAU only — accuracy #7): {open, reason, reopens_at}. When spot
// gold is shut, PAXG still trades but has no gold anchor → badge it and grey the bias.
export default function AssetPanel({ label, snap, accent, bias, biasStrength, biasReason, dimmed, liquidity, market }) {
  const marketClosed = market && market.open === false;
  const reopenText = marketClosed && market.reopens_at
    ? new Date(market.reopens_at).toLocaleString("en-GB", {
        timeZone: "Asia/Dhaka", weekday: "short", hour: "2-digit", minute: "2-digit",
      })
    : null;
  const s = snap || {};
  const assetStale = Boolean(s.is_stale);
  const notCurrent = dimmed || assetStale;

  const chgColor = (n) => (typeof n === "number" ? (n >= 0 ? C.green : C.red) : C.muted);
  const chgText = (n, suffix) =>
    typeof n === "number" ? `${n >= 0 ? "▲" : "▼"} ${Math.abs(n).toFixed(2)}% ${suffix}` : `— ${suffix}`;

  const biasColor = BIAS_COLOR[bias] || C.muted;
  const atrPct = s.atr_pct;
  const aboveVwap = Boolean(s.above_vwap);

  return (
    <div
      style={{
        background: C.card,
        border: `1px solid ${assetStale ? `${C.amber}55` : C.border}`,
        borderRadius: 10,
        padding: "16px 18px",
        flex: 1,
        minWidth: 240,
        opacity: notCurrent ? 0.62 : 1,
        filter: notCurrent ? "saturate(0.55)" : "none",
        transition: "opacity 0.3s ease, filter 0.3s ease",
      }}
    >
      {/* Header */}
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", marginBottom: 12 }}>
        <div>
          <div
            style={{
              fontSize: 10,
              color: C.muted,
              fontFamily: "monospace",
              letterSpacing: 2,
              marginBottom: 3,
              display: "flex",
              alignItems: "center",
              gap: 6,
            }}
          >
            {label}
            {marketClosed && (
              <span
                title={`Spot gold ${market.reason || "closed"} — PAXG drifts without a gold anchor`}
                style={{
                  fontSize: 8,
                  color: C.muted,
                  border: `1px solid ${C.border2}`,
                  borderRadius: 3,
                  padding: "0px 4px",
                  letterSpacing: 1,
                }}
              >
                SPOT CLOSED{reopenText ? ` · OPENS ${reopenText}` : ""}
              </span>
            )}
            {assetStale && (
              <span
                style={{
                  fontSize: 8,
                  color: C.amber,
                  border: `1px solid ${C.amber}66`,
                  borderRadius: 3,
                  padding: "0px 4px",
                  letterSpacing: 1,
                }}
              >
                STALE
              </span>
            )}
          </div>
          <div style={{ fontSize: 22, fontWeight: 700, color: C.text, fontFamily: "monospace", letterSpacing: -0.5 }}>
            {typeof s.price === "number" ? `$${fmt(s.price)}` : "—"}
          </div>
        </div>
        <div style={{ textAlign: "right" }}>
          <div style={{ fontSize: 10, color: chgColor(s.change_1h), fontFamily: "monospace", marginBottom: 2 }}>
            {chgText(s.change_1h, "1H")}
          </div>
          <div style={{ fontSize: 10, color: chgColor(s.change_24h), fontFamily: "monospace" }}>
            {chgText(s.change_24h, "24H")}
          </div>
        </div>
      </div>

      {/* Sparkline */}
      <div style={{ marginBottom: 14 }}>
        <Spark data={s.spark} color={accent} />
      </div>

      {/* Bias */}
      <div style={{ marginBottom: 10, opacity: marketClosed ? 0.45 : 1 }}>
        <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 5 }}>
          <span style={{ fontSize: 9, color: C.muted, fontFamily: "monospace", letterSpacing: 1.5 }}>BIAS</span>
          <span style={{ fontSize: 9, fontWeight: 700, color: biasColor, fontFamily: "monospace", letterSpacing: 2 }}>
            {bias || "—"}
          </span>
        </div>
        <BiasBar strength={biasStrength} bias={bias} />
      </div>

      {/* Reason */}
      <div style={{ fontSize: 10, color: C.muted, lineHeight: 1.5, marginBottom: 12, minHeight: 30 }}>
        {biasReason || "—"}
      </div>

      {/* Structure (accuracy #3): 1h/4h trend + key levels. Absent → nothing drawn. */}
      {(s.htf || s.levels || s.flow || s.derivatives || s.peg) && (() => {
        const htf = s.htf || {};
        const lv = s.levels || {};
        const fl = s.flow || null;
        const dv = s.derivatives || null;
        const pg = s.peg || null;
        const arrow = (t) =>
          typeof t !== "number" ? "·" : t > 0.25 ? "▲" : t < -0.25 ? "▼" : "→";
        const tcol = (t) =>
          typeof t !== "number" ? C.dim : t > 0.25 ? C.green : t < -0.25 ? C.red : C.muted;
        const num = (v) => (typeof v === "number" ? fmt(v) : "—");
        return (
          <div style={{ background: C.surface, borderRadius: 6, padding: "6px 8px", marginBottom: 8 }}>
            <div style={{ display: "flex", justifyContent: "space-between", fontSize: 9, fontFamily: "monospace" }}>
              <span style={{ color: C.muted, letterSpacing: 1.5 }}>STRUCTURE</span>
              <span>
                <span style={{ color: tcol(htf.trend_1h) }}>1H {arrow(htf.trend_1h)}</span>{" "}
                <span style={{ color: tcol(htf.trend_4h) }}>4H {arrow(htf.trend_4h)}</span>{" "}
                <span style={{ color: C.text, fontWeight: 700 }}>{htf.label || "—"}</span>
              </span>
            </div>
            <div style={{ fontSize: 9, color: C.muted, fontFamily: "monospace", marginTop: 3, lineHeight: 1.6 }}>
              PDH {num(lv.pdh)} · PDL {num(lv.pdl)}
              <br />
              ASIA {num(lv.asia_low)}–{num(lv.asia_high)}
              {lv.asia_forming ? " (forming)" : ""} · OPEN {num(lv.session_open)}
            </div>
            {fl && (
              <div
                title="1h order-flow imbalance (net aggressive volume / total) and its percentile in this asset's own history"
                style={{ fontSize: 9, fontFamily: "monospace", marginTop: 2,
                         color: fl.imbalance >= 0 ? C.green : C.red }}
              >
                FLOW {fl.imbalance >= 0 ? "+" : ""}{(fl.imbalance * 100).toFixed(0)}% · p{fl.percentile}
                {fl.divergence && (
                  <span style={{ color: C.amber, fontWeight: 700 }}>
                    {" "}· {fl.divergence === "BEARISH" ? "BEAR" : "BULL"} DIV
                  </span>
                )}
              </div>
            )}
            {pg && (
              <div
                title="PAXG premium over COMEX gold futures (GC=F) vs its own recent median — a jump means PAXG is not tracking gold"
                style={{ fontSize: 9, fontFamily: "monospace", marginTop: 2,
                         color: pg.status === "DEPEG" ? C.red : C.muted,
                         fontWeight: pg.status === "DEPEG" ? 700 : 400 }}
              >
                PEG {pg.premium_pct >= 0 ? "+" : ""}{pg.premium_pct}% vs GC
                {typeof pg.baseline_pct === "number" ? ` (norm ${pg.baseline_pct >= 0 ? "+" : ""}${pg.baseline_pct}%)` : ""}
                {pg.status === "DEPEG" ? " · DE-PEGGED" : pg.status === "UNKNOWN" ? " · warming up" : ""}
              </div>
            )}
            {dv && (
              <div
                title="Binance perpetual futures: funding per 8h · 1h open-interest change · global account long/short ratio"
                style={{ fontSize: 9, fontFamily: "monospace", marginTop: 2, color: C.muted }}
              >
                FUND {(dv.funding_rate * 100).toFixed(3)}% · OI{" "}
                {typeof dv.oi_change_1h_pct === "number" ? `${dv.oi_change_1h_pct >= 0 ? "+" : ""}${dv.oi_change_1h_pct}%` : "—"}
                {" "}· L/S {typeof dv.long_short_ratio === "number" ? dv.long_short_ratio.toFixed(2) : "—"}
                {dv.crowding && (
                  <span style={{ color: C.amber, fontWeight: 700 }}> · CROWDED {dv.crowding}</span>
                )}
              </div>
            )}
            {Array.isArray(lv.context) && lv.context.length > 0 && (
              <div style={{ fontSize: 9, color: C.text, fontFamily: "monospace", marginTop: 2 }}>
                {lv.context.join(" · ")}
              </div>
            )}
          </div>
        );
      })()}

      {/* Stats row */}
      <div style={{ display: "flex", gap: 8 }}>
        {[
          { label: "VWAP", val: typeof s.vwap === "number" ? `$${fmt(s.vwap)}` : "—", ok: aboveVwap },
          { label: "ATR%", val: typeof atrPct === "number" ? `${Math.round(atrPct)}th` : "—", ok: typeof atrPct === "number" ? atrPct < 75 : true },
        ].map((stat) => (
          <div key={stat.label} style={{ flex: 1, background: C.surface, borderRadius: 6, padding: "6px 8px" }}>
            <div style={{ fontSize: 8, color: C.muted, fontFamily: "monospace", letterSpacing: 1.5, marginBottom: 3 }}>
              {stat.label}
            </div>
            <div style={{ fontSize: 11, fontWeight: 600, color: stat.ok ? C.green : C.red, fontFamily: "monospace" }}>
              {stat.val}
            </div>
          </div>
        ))}
        <div style={{ flex: 1, background: C.surface, borderRadius: 6, padding: "6px 8px" }}>
          <div style={{ fontSize: 8, color: C.muted, fontFamily: "monospace", letterSpacing: 1.5, marginBottom: 3 }}>
            VWAP POS
          </div>
          <div style={{ fontSize: 11, fontWeight: 600, color: aboveVwap ? C.green : C.red, fontFamily: "monospace" }}>
            {aboveVwap ? "ABOVE ▲" : "BELOW ▼"}
          </div>
        </div>
        {liquidity && (
          <div
            title={liquidity.status === "THIN" ? "Thin gold book — expect slippage" : "Live PAXG bid/ask spread"}
            style={{ flex: 1, background: C.surface, borderRadius: 6, padding: "6px 8px" }}
          >
            <div style={{ fontSize: 8, color: C.muted, fontFamily: "monospace", letterSpacing: 1.5, marginBottom: 3 }}>
              SPREAD
            </div>
            <div
              style={{
                fontSize: 11,
                fontWeight: 600,
                fontFamily: "monospace",
                color: liquidity.status === "THIN" ? C.red : liquidity.status === "NORMAL" ? C.green : C.muted,
              }}
            >
              {typeof liquidity.spread_bps === "number"
                ? `${liquidity.spread_bps.toFixed(1)}bp${liquidity.status === "THIN" ? " THIN" : ""}`
                : "—"}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
