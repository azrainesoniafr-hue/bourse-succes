import { useMemo, useState } from "react";

// Executed trades only (no signals), same columns on the Paper and Live pages so the two can be compared.
// Row: { key, opened_at, closed_at, symbol, strategy, action, volume, entry, stop_loss, take_profit, exit,
//        status: "open" | "closed" | "unknown", close_reason, profit }

const num = (v) => (typeof v === "number" && Number.isFinite(v) ? v : null);
const digits = (symbol = "") => (symbol.includes("JPY") ? 3 : /XAU|XAG|\.cash|BTC|OIL/.test(symbol) ? 2 : 5);
const price = (v, symbol) => (num(v) === null ? "—" : v.toFixed(digits(symbol)));
const when = (iso) => (iso ? new Date(iso).toLocaleString() : "—");
const STATUS = {
  open: "bg-blue-500/20 text-blue-300",
  closed: "bg-white/10 text-gray-300",
  unknown: "bg-yellow-500/20 text-yellow-300",
};
const select = "bg-white/5 border border-white/10 rounded-lg px-3 py-2 text-white text-sm focus:outline-none focus:border-blue-500";

export default function ExecutedTradesTable({ trades, loading = false }) {
  const [strategy, setStrategy] = useState("");
  const [symbol, setSymbol] = useState("");
  const strategies = useMemo(() => [...new Set(trades.map((t) => t.strategy).filter(Boolean))].sort(), [trades]);
  const symbols = useMemo(() => [...new Set(trades.map((t) => t.symbol).filter(Boolean))].sort(), [trades]);
  const rows = useMemo(() => trades
    .filter((t) => (!strategy || t.strategy === strategy) && (!symbol || t.symbol === symbol))
    .sort((a, b) => String(b.opened_at || "").localeCompare(String(a.opened_at || ""))), [trades, strategy, symbol]);
  const closed = rows.filter((t) => t.status === "closed");
  const net = closed.reduce((s, t) => s + (num(t.profit) ?? 0), 0);

  return (
    <div>
      <div className="flex flex-wrap items-center gap-3 mb-4">
        <select value={strategy} onChange={(e) => setStrategy(e.target.value)} className={select}>
          <option value="">All strategies</option>
          {strategies.map((s) => <option key={s} value={s}>{s}</option>)}
        </select>
        <select value={symbol} onChange={(e) => setSymbol(e.target.value)} className={select}>
          <option value="">All symbols</option>
          {symbols.map((s) => <option key={s} value={s}>{s}</option>)}
        </select>
        <span className="text-gray-400 text-xs ml-auto">
          {rows.length} executed · {rows.length - closed.length} open · closed net{" "}
          <span className={net >= 0 ? "text-emerald-400" : "text-red-400"}>{net >= 0 ? "+" : "-"}${Math.abs(net).toFixed(2)}</span>
        </span>
      </div>
      {!rows.length ? (
        <p className="text-center py-10 text-gray-500 text-sm">{loading ? "Loading executed trades…" : "No executed trades"}</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b border-white/10">
                {["Opened", "Symbol", "Strategy", "Side", "Lot", "Entry", "Stop", "Target", "Exit", "Status", "P&L", "Closed"].map((h) => (
                  <th key={h} className="px-3 py-3 text-left text-xs text-gray-400 font-medium uppercase tracking-wide">{h}</th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-white/5">
              {rows.map((t) => {
                const p = num(t.profit);
                return (
                  <tr key={t.key} className="hover:bg-white/5">
                    <td className="px-3 py-2 text-gray-400 text-xs whitespace-nowrap">{when(t.opened_at)}</td>
                    <td className="px-3 py-2 text-white font-medium">{t.symbol}</td>
                    <td className="px-3 py-2 text-gray-300 text-xs">{t.strategy || "—"}</td>
                    <td className="px-3 py-2">
                      <span className={`px-2 py-0.5 rounded text-xs font-bold ${t.action === "BUY" ? "bg-emerald-500/20 text-emerald-300" : "bg-red-500/20 text-red-300"}`}>{t.action}</span>
                    </td>
                    <td className="px-3 py-2 text-gray-300 font-mono">{num(t.volume) === null ? "—" : t.volume}</td>
                    <td className="px-3 py-2 text-gray-300 font-mono">{price(t.entry, t.symbol)}</td>
                    <td className="px-3 py-2 text-gray-400 font-mono">{price(t.stop_loss, t.symbol)}</td>
                    <td className="px-3 py-2 text-gray-400 font-mono">{price(t.take_profit, t.symbol)}</td>
                    <td className="px-3 py-2 text-gray-300 font-mono">{price(t.exit, t.symbol)}</td>
                    <td className="px-3 py-2">
                      <span className={`px-2 py-0.5 rounded text-xs ${STATUS[t.status] || STATUS.unknown}`}>
                        {t.status === "closed" ? (t.close_reason || "closed") : t.status}
                      </span>
                    </td>
                    <td className={`px-3 py-2 font-mono font-bold ${p === null ? "text-gray-500" : p >= 0 ? "text-emerald-400" : "text-red-400"}`}>
                      {p === null ? "—" : `${p >= 0 ? "+" : "-"}$${Math.abs(p).toFixed(2)}`}{t.status === "open" && p !== null ? "*" : ""}
                    </td>
                    <td className="px-3 py-2 text-gray-400 text-xs whitespace-nowrap">{when(t.closed_at)}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          <p className="text-gray-500 text-xs mt-2">* open trade: floating P&L. Stop = the stop at entry.</p>
        </div>
      )}
    </div>
  );
}
