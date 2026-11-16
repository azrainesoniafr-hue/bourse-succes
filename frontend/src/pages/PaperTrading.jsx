import { useState, useEffect, useCallback, useRef } from "react";
import axios from "axios";
import { toast } from "sonner";
import {
  FlaskConical, TrendingUp, TrendingDown, RefreshCw, Plus, Trash2,
  RotateCcw, Play, Square, ChevronDown, ChevronUp, BarChart3,
  DollarSign, Target, Activity, AlertTriangle, CheckCircle, Zap,
  Radio, Filter, Rocket, Trash,
} from "lucide-react";

const BACKEND_URL = process.env.REACT_APP_BACKEND_URL || "http://localhost:8000";
// When running with Docker, localhost inside the browser often won't reach the API.
// Override with REACT_APP_BACKEND_URL (e.g. http://backend:8000) in your frontend container/env.
const API       = `${BACKEND_URL}/api/paper`;
const LIVE_API  = `${BACKEND_URL}/api`;
const POLL_MS   = 15_000;

const ALL_PAIRS = [
  "EURUSD","GBPUSD","USDJPY","GBPJPY","XAUUSD","XAGUSD",
  "US30.cash","US100.cash","US500.cash","BTCUSD","AUDUSD",
  "USDCAD","USDCHF","NZDUSD","EURJPY","AUDJPY","USOIL.cash","UKOIL.cash",
];

// ── Helpers ───────────────────────────────────────────────────────────────────
const toFiniteNumber = (value) => {
  if (typeof value === "number") {
    return Number.isFinite(value) ? value : null;
  }
  if (typeof value === "string" && value.trim() !== "") {
    const parsed = Number(value);
    return Number.isFinite(parsed) ? parsed : null;
  }
  return null;
};
const numOr = (value, fallback = 0) => {
  const n = toFiniteNumber(value);
  return n === null ? fallback : n;
};
const formatFixed = (value, digits = 2, fallback = "0.00") => {
  const n = toFiniteNumber(value);
  return n === null ? fallback : n.toFixed(digits);
};
const pnlColor  = (v) => (v >= 0 ? "text-emerald-400" : "text-red-400");
const pnlPrefix = (v) => (v >= 0 ? "+" : "-");
const badgeWR   = (wr) => {
  if (wr >= 60) return "bg-emerald-500/20 text-emerald-300 border-emerald-500/30";
  if (wr >= 45) return "bg-yellow-500/20  text-yellow-300  border-yellow-500/30";
  return "bg-red-500/20 text-red-300 border-red-500/30";
};
const signalColor = (s) => {
  if (!s) return "text-gray-400";
  const u = s.toUpperCase();
  if (u === "BUY")  return "text-emerald-400";
  if (u === "SELL") return "text-red-400";
  return "text-gray-400";
};

// ── StatCard ──────────────────────────────────────────────────────────────────
function StatCard({ label, value, icon: Icon, color = "emerald" }) {
  const c = {
    emerald: "from-emerald-500/10 to-emerald-500/5 border-emerald-500/20 text-emerald-400",
    cyan:    "from-cyan-500/10    to-cyan-500/5    border-cyan-500/20    text-cyan-400",
    yellow:  "from-yellow-500/10  to-yellow-500/5  border-yellow-500/20  text-yellow-400",
    red:     "from-red-500/10     to-red-500/5     border-red-500/20     text-red-400",
    blue:    "from-blue-500/10    to-blue-500/5    border-blue-500/20    text-blue-400",
  };
  return (
    <div className={`bg-gradient-to-br ${c[color]} border rounded-xl p-4`}>
      <div className="flex items-center justify-between mb-2">
        <span className="text-xs text-gray-400 font-medium uppercase tracking-wide">{label}</span>
        {Icon && <Icon className="w-4 h-4 text-gray-500" />}
      </div>
      <div className="text-2xl font-bold text-white">{value}</div>
    </div>
  );
}

// ── Create / Edit account modal ───────────────────────────────────────────────
function CreateAccountModal({ onClose, onCreated, availableStrategies }) {
  const [strategy,  setStrategy]  = useState("TRADING_SASHA");
  const [balance,   setBalance]   = useState(10000);
  const [riskPct,   setRiskPct]   = useState(0.5);
  const [symbols,   setSymbols]   = useState(["EURUSD"]);
  const [loading,   setLoading]   = useState(false);
  const [error,     setError]     = useState("");

  // When strategy changes, preset its supported symbols if available
  const handleStrategyChange = (name) => {
    setStrategy(name);
    const strat = availableStrategies.find((s) => s.name === name);
    if (strat?.supported_symbols?.length) {
      setSymbols([strat.supported_symbols[0]]);
    }
  };

  const supportedSymbols = (() => {
    const strat = availableStrategies.find((s) => s.name === strategy);
    return strat?.supported_symbols?.length ? strat.supported_symbols : ALL_PAIRS;
  })();

  const toggleSymbol = (sym) => {
    setSymbols((prev) =>
      prev.includes(sym) ? prev.filter((s) => s !== sym) : [...prev, sym]
    );
  };

  const handleCreate = async () => {
    if (!strategy.trim())  { setError("Select a strategy"); return; }
    if (!symbols.length)   { setError("Select at least one symbol"); return; }
    setLoading(true);
    setError("");
    try {
      const res = await axios.post(`${API}/accounts`, {
        strategy:        strategy.trim(),
        initial_balance: parseFloat(balance),
        risk_pct:        parseFloat(riskPct),
        symbols,
      });
      if (res.data.success) { onCreated(res.data.account); onClose(); }
    } catch (e) {
      setError(e.response?.data?.detail || "Error creating account");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="fixed inset-0 bg-black/60 flex items-center justify-center z-50 p-4">
      <div className="bg-[#1a2236] border border-white/10 rounded-2xl p-6 w-full max-w-lg">
        <h3 className="text-lg font-bold text-white mb-5 flex items-center gap-2">
          <FlaskConical className="w-5 h-5 text-blue-400" />
          New Paper Trading Account
        </h3>

        <div className="space-y-4">
          {/* Strategy dropdown */}
          <div>
            <label className="text-xs text-gray-400 font-medium mb-1 block">Strategy</label>
            <select
              value={strategy}
              onChange={(e) => handleStrategyChange(e.target.value)}
              className="w-full bg-[#0f1629] border border-white/10 rounded-lg px-3 py-2 text-white text-sm focus:outline-none focus:border-blue-500"
            >
              {availableStrategies.map((s) => (
                <option key={s.name} value={s.name}>
                  {s.name} — {s.category}
                </option>
              ))}
            </select>
            {availableStrategies.find((s) => s.name === strategy)?.description && (
              <p className="text-xs text-gray-500 mt-1 leading-relaxed">
                {availableStrategies.find((s) => s.name === strategy).description}
              </p>
            )}
          </div>

          {/* Symbols multi-select */}
          <div>
            <label className="text-xs text-gray-400 font-medium mb-2 block">
              Symbols ({symbols.length} selected)
            </label>
            <div className="flex flex-wrap gap-2 max-h-32 overflow-y-auto p-1">
              {supportedSymbols.map((sym) => (
                <button
                  key={sym}
                  onClick={() => toggleSymbol(sym)}
                  className={`px-3 py-1 rounded-lg text-xs font-medium border transition ${
                    symbols.includes(sym)
                      ? "bg-blue-600 border-blue-500 text-white"
                      : "bg-white/5 border-white/10 text-gray-400 hover:border-white/30"
                  }`}
                >
                  {sym}
                </button>
              ))}
            </div>
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="text-xs text-gray-400 font-medium mb-1 block">Initial Balance ($)</label>
              <input
                type="number" value={balance} min={100} step={1000}
                onChange={(e) => setBalance(e.target.value)}
                className="w-full bg-[#0f1629] border border-white/10 rounded-lg px-3 py-2 text-white text-sm focus:outline-none focus:border-blue-500"
              />
            </div>
            <div>
              <label className="text-xs text-gray-400 font-medium mb-1 block">Risk per trade (%)</label>
              <input
                type="number" value={riskPct} min={0.1} max={1} step={0.1}
                onChange={(e) => setRiskPct(e.target.value)}
                className="w-full bg-[#0f1629] border border-white/10 rounded-lg px-3 py-2 text-white text-sm focus:outline-none focus:border-blue-500"
              />
            </div>
          </div>

          {error && <p className="text-red-400 text-xs">{error}</p>}
        </div>

        <div className="flex gap-3 mt-6">
          <button
            onClick={onClose}
            className="flex-1 py-2 rounded-lg border border-white/10 text-gray-400 text-sm hover:bg-white/5 transition"
          >
            Cancel
          </button>
          <button
            onClick={handleCreate}
            disabled={loading || !symbols.length}
            className="flex-1 py-2 rounded-lg bg-blue-600 hover:bg-blue-500 text-white text-sm font-medium transition disabled:opacity-50"
          >
            {loading ? "Creating…" : "Create Account"}
          </button>
        </div>
      </div>
    </div>
  );
}

// ── Bulk delete modal ─────────────────────────────────────────────────────────
function BulkDeleteModal({ onClose, accountCount, onSuccess }) {
  const [confirming,   setConfirming]   = useState(false);
  const [deleting,    setDeleting]     = useState(false);
  const [result,       setResult]       = useState(null);

  const handleConfirm = async () => {
    setConfirming(true);
    setDeleting(true);
    try {
      const res = await axios.post(`${API}/bulk-delete`);
      if (res.data.success) {
        const r = res.data.result;
        setResult(r);
        setDeleting(false);
        const parts = [];
        if (r.deleted?.length) parts.push(`${r.deleted.length} deleted`);
        if (r.errors?.length)  parts.push(`${r.errors.length} errors`);
        const msg = parts.length
          ? `All accounts deleted — ${parts.join(" | ")}`
          : "No accounts to delete";
        toast.success(msg, { duration: 6000 });
        onSuccess(r);
      }
    } catch (e) {
      toast.error(e.response?.data?.detail || "Bulk delete failed");
      setDeleting(false);
    }
  };

  return (
    <div className="fixed inset-0 bg-black/60 flex items-center justify-center z-50 p-4">
      <div className="bg-[#1a2236] border border-white/10 rounded-2xl p-6 w-full max-w-md">
        {/* Header */}
        <div className="flex items-center gap-3 mb-4">
          <div className="w-10 h-10 bg-gradient-to-br from-red-500 to-orange-500 rounded-xl flex items-center justify-center">
            <Trash className="w-5 h-5 text-white" />
          </div>
          <div>
            <h3 className="text-lg font-bold text-white">Delete All Accounts</h3>
            <p className="text-xs text-gray-400">{accountCount} accounts will be deleted</p>
          </div>
        </div>

        {!result ? (
          <>
            <div className="bg-[#0f1629] border border-red-500/20 rounded-xl p-4 mb-5">
              <div className="flex items-start gap-2">
                <AlertTriangle className="w-4 h-4 text-red-400 flex-shrink-0 mt-0.5" />
                <p className="text-sm text-red-300">
                  This action <b>cannot be undone</b>. All paper trading accounts, open positions,
                  and trade history will be permanently deleted.
                </p>
              </div>
            </div>

            <div className="flex gap-3">
              <button
                onClick={onClose}
                disabled={deleting}
                className="flex-1 py-2 rounded-lg border border-white/10 text-gray-400 text-sm hover:bg-white/5 transition disabled:opacity-50"
              >
                Cancel
              </button>
              <button
                onClick={handleConfirm}
                disabled={deleting}
                className="flex-1 py-2 rounded-lg bg-red-600 hover:bg-red-500 text-white text-sm font-medium transition disabled:opacity-50 flex items-center justify-center gap-2"
              >
                {deleting ? (
                  <>
                    <div className="w-4 h-4 border-2 border-white/30 border-t-white rounded-full animate-spin" />
                    Deleting…
                  </>
                ) : (
                  <>
                    <Trash className="w-4 h-4" />
                    Confirm
                  </>
                )}
              </button>
            </div>
          </>
        ) : (
          <>
            <div className="space-y-3 mb-5">
              {result.deleted?.length > 0 && (
                <div className="flex items-center gap-2 text-emerald-400 text-sm">
                  <CheckCircle className="w-4 h-4 flex-shrink-0" />
                  <span><b>{result.deleted.length}</b> accounts deleted</span>
                </div>
              )}
              {result.errors?.length > 0 && (
                <div className="flex items-center gap-2 text-red-400 text-sm">
                  <AlertTriangle className="w-4 h-4 flex-shrink-0" />
                  <span><b>{result.errors.length}</b> errors</span>
                  <div className="flex flex-wrap gap-1 mt-1">
                    {result.errors.map((e) => (
                      <span key={e} className="px-1.5 py-0.5 bg-red-500/10 border border-red-500/20 rounded text-[10px] text-red-300">
                        {e}: {result.error_details?.[e]}
                      </span>
                    ))}
                  </div>
                </div>
              )}
            </div>
            <button
              onClick={onClose}
              className="w-full py-2 rounded-lg bg-red-600 hover:bg-red-500 text-white text-sm font-medium transition"
            >
              Done
            </button>
          </>
        )}
      </div>
    </div>
  );
}

// ── Bulk create modal ─────────────────────────────────────────────────────────
const ALL_PAIRS_FOR_BULK = [
  "EURUSD","GBPUSD","USDJPY","GBPJPY","XAUUSD","XAGUSD",
  "US30.cash","US100.cash","US500.cash","AUDUSD",
  "USDCAD","USDCHF","NZDUSD","EURJPY","AUDJPY","BTCUSD",
  "USOIL.cash","UKOIL.cash",
];

function BulkCreateModal({ onClose, availableStrategies, onSuccess }) {
  // Fallback if API gave empty list
  const ALL_STRATEGY_NAMES = [
    "MovingAverage", "RSI", "SMC_ICT_LIQUIDITY", "SMC_ICT", "SMC_ICT_BOOST",
    "SMC_ICT_BEST", "VolumeProfile_FTMO", "TRADING_SASHA", "TJR",
    "TRIPLE_RSI_MEAN_REVERSION", "JUAN_SWING_FIB", "PEPIJN_PYRAMID",
    "PAUL_COT_FUNDAMENTAL", "CHOON_SCALP", "MACRO_NEWS_SNIPER",
    "STATISTICAL_ARBITRAGE", "MOMENTUM_CROSS_ASSET", "BB_SQUEEZE_SCALPING",
    "ASIAN_RANGE_BREAKOUT", "EMA_PULLBACK_TREND", "KILLZONE_ORDER_BLOCK",
    "ICT_SILVER_BULLET", "ORB_LONDON_OPEN", "LIQUIDITY_SWEEP_REVERSAL",
    "VWAP_INSTITUTIONAL_REVERSAL", "QNN_REGIME", "ICT_KILLZONE_JUDAS",
    "TREND_RSI_PULLBACK",
  ];

  const [confirming,  setConfirming]  = useState(false);
  const [creating,    setCreating]    = useState(false);
  const [result,      setResult]      = useState(null);
  const [selectedSymbols, setSelectedSymbols] = useState(["EURUSD"]);

  const strategies = availableStrategies.length > 0
    ? availableStrategies.map((s) => s.name)
    : ALL_STRATEGY_NAMES;

  const toggleSymbol = (sym) => {
    setSelectedSymbols((prev) =>
      prev.includes(sym) ? prev.filter((s) => s !== sym) : [...prev, sym]
    );
  };

  const handleConfirm = async () => {
    setConfirming(true);
    setCreating(true);
    setResult(null);
    try {
      // Send selected symbols as comma-separated query param
      const symParam = selectedSymbols.join(",");
      const res = await axios.post(`${API}/bulk-create?symbols=${encodeURIComponent(symParam)}`);
      if (res.data.success) {
        const r = res.data.result;
        setResult(r);
        setCreating(false);
        const parts = [];
        if (r.created?.length) parts.push(`${r.created.length} created`);
        if (r.already_existed?.length) parts.push(`${r.already_existed.length} already existed`);
        if (r.errors?.length) parts.push(`${r.errors.length} errors`);
        const msg = parts.length
          ? `${r.created?.length ?? 0} paper accounts created — ${parts.join(" | ")}`
          : "No accounts needed (all already exist)";
        toast.success(msg, { duration: 6000 });
        onSuccess(r);
      }
    } catch (e) {
      toast.error(e.response?.data?.detail || "Bulk creation failed");
      setCreating(false);
    }
  };

  return (
    <div className="fixed inset-0 bg-black/60 flex items-center justify-center z-50 p-4">
      <div className="bg-[#1a2236] border border-white/10 rounded-2xl p-6 w-full max-w-lg">
        {/* Header */}
        <div className="flex items-center gap-3 mb-4">
          <div className="w-10 h-10 bg-gradient-to-br from-emerald-500 to-green-500 rounded-xl flex items-center justify-center">
            <Rocket className="w-5 h-5 text-white" />
          </div>
          <div>
            <h3 className="text-lg font-bold text-white">Create All Strategy Accounts</h3>
            <p className="text-xs text-gray-400">{strategies.length} strategies detected</p>
          </div>
        </div>

        {!result ? (
          <>
            {/* Info */}
            <div className="bg-[#0f1629] border border-white/10 rounded-xl p-4 mb-4 space-y-2 text-sm">
              <div className="flex justify-between text-gray-400">
                <span>Strategies</span>
                <span className="text-white font-medium">{strategies.length}</span>
              </div>
              <div className="flex justify-between text-gray-400">
                <span>Initial capital</span>
                <span className="text-white font-medium">$10,000 each</span>
              </div>
              <div className="flex justify-between text-gray-400">
                <span>Risk per trade</span>
                <span className="text-white font-medium">1%</span>
              </div>
              <div className="flex justify-between text-gray-400">
                <span>Symbols</span>
                <span className="text-white font-medium">{selectedSymbols.length} selected</span>
              </div>
            </div>

            {/* Symbol selector */}
            <div className="mb-4">
              <p className="text-xs text-gray-500 mb-2">Select symbols:</p>
              <div className="flex flex-wrap gap-1.5 max-h-40 overflow-y-auto border border-white/10 rounded-lg p-2 bg-[#0f1629]">
                {ALL_PAIRS_FOR_BULK.map((sym) => {
                  const active = selectedSymbols.includes(sym);
                  return (
                    <button
                      key={sym}
                      onClick={() => toggleSymbol(sym)}
                      className={`px-2.5 py-1 rounded text-xs font-medium border transition-all ${
                        active
                          ? "bg-emerald-600/30 border-emerald-500/50 text-emerald-300"
                          : "bg-white/5 border-white/10 text-gray-400 hover:bg-white/10"
                      }`}
                    >
                      {sym}
                    </button>
                  );
                })}
              </div>
              {selectedSymbols.length === 0 && (
                <p className="text-[10px] text-red-400 mt-1">Select at least one symbol</p>
              )}
            </div>

            {/* Strategy list */}
            <div className="mb-5">
              <p className="text-xs text-gray-500 mb-2">Strategies that will be created:</p>
              <div className="flex flex-wrap gap-1 max-h-32 overflow-y-auto">
                {strategies.map((s) => (
                  <span key={s} className="px-2 py-0.5 bg-white/5 border border-white/10 rounded text-[10px] text-gray-400">
                    {s}
                  </span>
                ))}
              </div>
            </div>

            {/* Progress bar */}
            {creating && (
              <div className="mb-4">
                <div className="flex justify-between text-xs text-gray-400 mb-1">
                  <span>Creating accounts…</span>
                  <span className="text-white">{strategies.length}/{strategies.length}</span>
                </div>
                <div className="h-1.5 bg-white/10 rounded-full overflow-hidden">
                  <div
                    className="h-full bg-emerald-500 transition-all duration-300"
                    style={{ width: "100%" }}
                  />
                </div>
              </div>
            )}

            {/* Buttons */}
            <div className="flex gap-3">
              <button
                onClick={onClose}
                disabled={creating}
                className="flex-1 py-2 rounded-lg border border-white/10 text-gray-400 text-sm hover:bg-white/5 transition disabled:opacity-50"
              >
                Cancel
              </button>
              <button
                onClick={handleConfirm}
                disabled={creating || selectedSymbols.length === 0}
                className="flex-1 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white text-sm font-medium transition disabled:opacity-50 flex items-center justify-center gap-2"
              >
                {creating ? (
                  <>
                    <div className="w-4 h-4 border-2 border-white/30 border-t-white rounded-full animate-spin" />
                    Creating…
                  </>
                ) : (
                  <>
                    <Rocket className="w-4 h-4" />
                    Confirm ({selectedSymbols.length} sym{selectedSymbols.length !== 1 ? "s" : ""})
                  </>
                )}
              </button>
            </div>
          </>
        ) : (
          <>
            {/* Result summary */}
            <div className="space-y-3 mb-5">
              {result.created?.length > 0 && (
                <div className="flex items-center gap-2 text-emerald-400 text-sm">
                  <CheckCircle className="w-4 h-4 flex-shrink-0" />
                  <span><b>{result.created.length}</b> accounts created</span>
                </div>
              )}
              {result.already_existed?.length > 0 && (
                <div className="flex items-center gap-2 text-yellow-400 text-sm">
                  <AlertTriangle className="w-4 h-4 flex-shrink-0" />
                  <span><b>{result.already_existed.length}</b> already existed</span>
                </div>
              )}
              {result.errors?.length > 0 && (
                <div className="flex items-center gap-2 text-red-400 text-sm">
                  <AlertTriangle className="w-4 h-4 flex-shrink-0" />
                  <span><b>{result.errors.length}</b> errors</span>
                  <div className="flex flex-wrap gap-1 mt-1">
                    {result.errors.map((e) => (
                      <span key={e} className="px-1.5 py-0.5 bg-red-500/10 border border-red-500/20 rounded text-[10px] text-red-300">
                        {e}: {result.error_details?.[e]}
                      </span>
                    ))}
                  </div>
                </div>
              )}
            </div>
            <button
              onClick={onClose}
              className="w-full py-2 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white text-sm font-medium transition"
            >
              Done
            </button>
          </>
        )}
      </div>
    </div>
  );
}

// ── Account card ──────────────────────────────────────────────────────────────
function AccountCard({ account, onReset, onDelete, onStart, onStop, onRefresh }) {
  const [expanded, setExpanded] = useState(false);

  const pnl     = numOr(account.total_pnl, 0);
  const openPnl = numOr(account.open_pnl, 0);
  const running = account.is_running;

  return (
    <div className="bg-[#1a2236] border border-white/10 rounded-2xl overflow-hidden">
      {/* Header */}
      <div className="p-5 flex items-start justify-between">
        <div className="flex items-center gap-3">
          <div className="w-10 h-10 bg-gradient-to-br from-blue-500 to-cyan-500 rounded-xl flex items-center justify-center">
            <FlaskConical className="w-5 h-5 text-white" />
          </div>
          <div>
            <div className="flex items-center gap-2 flex-wrap">
              <h3 className="text-white font-bold">{account.strategy}</h3>
              {running ? (
                <span className="px-2 py-0.5 bg-emerald-500/20 text-emerald-300 border border-emerald-500/30 rounded-full text-xs font-medium flex items-center gap-1">
                  <Radio className="w-3 h-3 animate-pulse" /> LIVE
                </span>
              ) : (
                <span className="px-2 py-0.5 bg-gray-500/20 text-gray-400 border border-gray-500/30 rounded-full text-xs">
                  PAUSED
                </span>
              )}
            </div>
            <p className="text-xs text-gray-400 mt-0.5">{account.account_id}</p>
            {account.symbols?.length > 0 && (
              <div className="flex flex-wrap gap-1 mt-1">
                {account.symbols.map((s) => (
                  <span key={s} className="px-1.5 py-0.5 bg-white/5 rounded text-[10px] text-gray-400">{s}</span>
                ))}
              </div>
            )}
          </div>
        </div>
        <div className="flex items-center gap-2">
          <button onClick={onRefresh} className="p-2 text-gray-400 hover:text-white hover:bg-white/5 rounded-lg transition" title="Refresh">
            <RefreshCw className="w-4 h-4" />
          </button>
          <button onClick={() => setExpanded((v) => !v)} className="p-2 text-gray-400 hover:text-white hover:bg-white/5 rounded-lg transition">
            {expanded ? <ChevronUp className="w-4 h-4" /> : <ChevronDown className="w-4 h-4" />}
          </button>
        </div>
      </div>

      {/* Stats grid */}
      <div className="px-5 pb-4 grid grid-cols-2 md:grid-cols-4 gap-3">
        {[
          { label: "Balance",       value: `$${formatFixed(account.balance, 2, "0.00")}` },
          { label: "Equity",        value: `$${formatFixed(account.equity, 2, "0.00")}` },
          { label: "Open P&L",      value: `${pnlPrefix(openPnl)}$${Math.abs(openPnl).toFixed(2)}`, color: openPnl >= 0 ? "text-emerald-400" : "text-red-400" },
          { label: "Total P&L",     value: `${pnlPrefix(pnl)}$${Math.abs(pnl).toFixed(2)}`,         color: pnl     >= 0 ? "text-emerald-400" : "text-red-400" },
          { label: "Win Rate",      value: `${formatFixed(account.win_rate, 1, "0.0")}%`,           color: numOr(account.win_rate, 0) >= 50 ? "text-emerald-400" : "text-yellow-400" },
          { label: "Trades",        value: `${account.total_trades ?? 0} (${account.wins ?? 0}W/${account.losses ?? 0}L)` },
          { label: "Max Drawdown",  value: `${formatFixed(account.max_drawdown_pct, 1, "0.0")}%`,   color: numOr(account.max_drawdown_pct, 0) > 10 ? "text-red-400" : "text-yellow-400" },
          { label: "Profit Factor", value: `${formatFixed(account.profit_factor, 2, "0.00")}`,       color: numOr(account.profit_factor, 0) >= 1.5 ? "text-emerald-400" : "text-yellow-400" },
        ].map(({ label, value, color }) => (
          <div key={label} className="bg-white/5 rounded-xl p-3">
            <p className="text-xs text-gray-400 mb-1">{label}</p>
            <p className={`font-bold text-sm ${color ?? "text-white"}`}>{value}</p>
          </div>
        ))}
      </div>

      {/* Action buttons */}
      <div className="px-5 pb-5 flex flex-wrap gap-3">
        {running ? (
          <button
            onClick={onStop}
            className="flex items-center gap-2 px-4 py-2 rounded-lg bg-red-600/20 border border-red-500/40 text-red-400 text-sm font-medium hover:bg-red-600/30 transition"
          >
            <Square className="w-4 h-4" />
            Stop Strategy
          </button>
        ) : (
          <button
            onClick={onStart}
            className="flex items-center gap-2 px-4 py-2 rounded-lg bg-emerald-600/20 border border-emerald-500/40 text-emerald-400 text-sm font-medium hover:bg-emerald-600/30 transition"
          >
            <Play className="w-4 h-4" />
            Start Strategy
          </button>
        )}
        <button onClick={onReset} className="flex items-center gap-2 px-4 py-2 rounded-lg border border-yellow-500/30 text-yellow-300 text-sm hover:bg-yellow-500/10 transition">
          <RotateCcw className="w-4 h-4" />
          Reset
        </button>
        <button onClick={onDelete} className="flex items-center gap-2 px-4 py-2 rounded-lg border border-red-500/30 text-red-400 text-sm hover:bg-red-500/10 transition">
          <Trash2 className="w-4 h-4" />
          Delete
        </button>
      </div>
    </div>
  );
}

// ── Open positions table ──────────────────────────────────────────────────────
function OpenPositionsTable({ positions }) {
  if (!positions.length) return (
    <div className="text-center py-12 text-gray-500">
      <Target className="w-10 h-10 mx-auto mb-3 opacity-30" />
      <p>No open positions</p>
    </div>
  );
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm">
        <thead>
          <tr className="border-b border-white/10">
            {["Symbol","Action","Entry","Current","SL","TP","Unreal. P&L","Opened","Account"].map((h) => (
              <th key={h} className="px-4 py-3 text-left text-xs text-gray-400 font-medium uppercase tracking-wide">{h}</th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-white/5">
          {positions.map((pos) => {
            const upnl = numOr(pos.unrealized_pnl, 0);
            const dp   = pos.symbol?.includes("JPY") ? 3 : pos.symbol?.includes("XAU") ? 2 : 5;
            return (
              <tr key={pos.ticket} className="hover:bg-white/3 transition">
                <td className="px-4 py-3 text-white font-medium">{pos.symbol}</td>
                <td className="px-4 py-3">
                  <span className={`px-2 py-0.5 rounded text-xs font-bold ${pos.action === "BUY" ? "bg-emerald-500/20 text-emerald-300" : "bg-red-500/20 text-red-300"}`}>
                    {pos.action}
                  </span>
                </td>
                <td className="px-4 py-3 text-gray-300 font-mono">{formatFixed(pos.entry_price, dp, "0.00000")}</td>
                <td className="px-4 py-3 text-gray-300 font-mono">{formatFixed(pos.current_price, dp, "0.00000")}</td>
                <td className="px-4 py-3 text-red-400 font-mono">{formatFixed(pos.stop_loss, dp, "0.00000")}</td>
                <td className="px-4 py-3 text-emerald-400 font-mono">{formatFixed(pos.take_profit, dp, "0.00000")}</td>
                <td className={`px-4 py-3 font-bold font-mono ${pnlColor(upnl)}`}>{pnlPrefix(upnl)}${Math.abs(upnl).toFixed(2)}</td>
                <td className="px-4 py-3 text-gray-400 text-xs">{pos.opened_at ? new Date(pos.opened_at).toLocaleString() : "—"}</td>
                <td className="px-4 py-3 text-gray-400 text-xs truncate max-w-[120px]">{pos.account_id}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

// ── Trade history table ───────────────────────────────────────────────────────
function TradeHistoryTable({ trades, filterSymbol, filterResult }) {
  const filtered = trades.filter((t) => {
    if (filterSymbol && t.symbol !== filterSymbol) return false;
    if (filterResult && t.result !== filterResult) return false;
    return true;
  });
  if (!filtered.length) return (
    <div className="text-center py-12 text-gray-500">
      <BarChart3 className="w-10 h-10 mx-auto mb-3 opacity-30" />
      <p>No trades yet</p>
    </div>
  );
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm">
        <thead>
          <tr className="border-b border-white/10">
            {["Date","Symbol","Action","Entry","Exit","P&L","Pips","Result","Duration"].map((h) => (
              <th key={h} className="px-4 py-3 text-left text-xs text-gray-400 font-medium uppercase tracking-wide">{h}</th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-white/5">
          {filtered.map((t) => {
            const profit = numOr(t.profit, 0);
            const pips = numOr(t.pips, 0);
            const dp     = t.symbol?.includes("JPY") ? 3 : t.symbol?.includes("XAU") ? 2 : 5;
            const durSec = t.duration_secs ?? 0;
            const durStr = durSec > 3600 ? `${Math.floor(durSec/3600)}h${Math.floor((durSec%3600)/60)}m` : `${Math.floor(durSec/60)}m`;
            return (
              <tr key={t.ticket} className="hover:bg-white/3 transition">
                <td className="px-4 py-3 text-gray-400 text-xs">{t.closed_at ? new Date(t.closed_at).toLocaleString() : "—"}</td>
                <td className="px-4 py-3 text-white font-medium">{t.symbol}</td>
                <td className="px-4 py-3">
                  <span className={`px-2 py-0.5 rounded text-xs font-bold ${t.action === "BUY" ? "bg-emerald-500/20 text-emerald-300" : "bg-red-500/20 text-red-300"}`}>
                    {t.action}
                  </span>
                </td>
                <td className="px-4 py-3 text-gray-300 font-mono">{formatFixed(t.entry_price, dp, "0.00000")}</td>
                <td className="px-4 py-3 text-gray-300 font-mono">{formatFixed(t.exit_price, dp, "0.00000")}</td>
                <td className={`px-4 py-3 font-bold font-mono ${pnlColor(profit)}`}>{pnlPrefix(profit)}${Math.abs(profit).toFixed(2)}</td>
                <td className={`px-4 py-3 font-mono ${pnlColor(pips)}`}>{pnlPrefix(pips)}{Math.abs(pips).toFixed(1)}</td>
                <td className="px-4 py-3">
                  <span className={`px-2 py-0.5 rounded text-xs font-bold ${t.result === "TP" ? "bg-emerald-500/20 text-emerald-300" : "bg-red-500/20 text-red-300"}`}>
                    {t.result}
                  </span>
                </td>
                <td className="px-4 py-3 text-gray-400 text-xs">{durStr}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

// ── Signal logs table ─────────────────────────────────────────────────────────
function SignalLogsTable({ logs, loading }) {
  if (loading) return (
    <div className="text-center py-12 text-gray-500">
      <RefreshCw className="w-8 h-8 mx-auto mb-2 animate-spin opacity-40" />
      <p className="text-sm">Loading signals…</p>
    </div>
  );
  if (!logs.length) return (
    <div className="text-center py-12 text-gray-500">
      <Zap className="w-10 h-10 mx-auto mb-3 opacity-30" />
      <p className="font-medium">No paper signals yet</p>
      <p className="text-xs mt-1 text-gray-600">Signals are logged once per closed bar while the strategy is running</p>
    </div>
  );

  const sigBadge = (s) => {
    if (!s) return <span className="text-gray-500">—</span>;
    const u = s.toUpperCase();
    if (u === "BUY")  return <span className="px-2 py-0.5 rounded text-xs font-bold bg-emerald-500/20 text-emerald-300">BUY</span>;
    if (u === "SELL") return <span className="px-2 py-0.5 rounded text-xs font-bold bg-red-500/20 text-red-300">SELL</span>;
    return <span className="px-2 py-0.5 rounded text-xs bg-gray-500/20 text-gray-400">HOLD</span>;
  };

  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm">
        <thead>
          <tr className="border-b border-white/10">
            {["Time","Symbol","Signal","Confidence","Executed","Reason / Gates"].map((h) => (
              <th key={h} className="px-4 py-3 text-left text-xs text-gray-400 font-medium uppercase tracking-wide">{h}</th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-white/5">
          {logs.map((log, i) => {
            const allReasons = log.reasons?.length ? log.reasons : log.reason ? [log.reason] : [];
            return (
              <tr key={i} className="hover:bg-white/3 transition align-top">
                <td className="px-4 py-3 text-gray-400 text-xs whitespace-nowrap">
                  {log.timestamp ? new Date(log.timestamp).toLocaleString() : "—"}
                </td>
                <td className="px-4 py-3 text-white font-medium">{log.symbol}</td>
                <td className="px-4 py-3">{sigBadge(log.signal)}</td>
                <td className="px-4 py-3 text-gray-300 text-xs">
                  {log.confidence != null ? `${Number(log.confidence).toFixed(1)}%` : "—"}
                </td>
                <td className="px-4 py-3">
                  {log.executed
                    ? <span className="flex items-center gap-1 text-emerald-400 text-xs"><CheckCircle className="w-3 h-3" />Opened</span>
                    : <span className="text-gray-500 text-xs">—</span>
                  }
                </td>
                <td className="px-4 py-3 text-gray-400 text-xs max-w-sm">
                  {allReasons.length > 0 ? (
                    <ul className="space-y-0.5">
                      {allReasons.slice(0, 4).map((r, j) => (
                        <li key={j} className="truncate" title={r}>• {r}</li>
                      ))}
                    </ul>
                  ) : "—"}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

// ── Strategy comparison ───────────────────────────────────────────────────────
function ComparisonTable({ data }) {
  if (!data.length) return (
    <div className="text-center py-12 text-gray-500">
      <BarChart3 className="w-10 h-10 mx-auto mb-3 opacity-30" />
      <p>No accounts to compare</p>
    </div>
  );
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm">
        <thead>
          <tr className="border-b border-white/10">
            {["Strategy","Trades","Win %","Total P&L","Max Drawdown","Profit Factor","Open"].map((h) => (
              <th key={h} className="px-4 py-3 text-left text-xs text-gray-400 font-medium uppercase tracking-wide">{h}</th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-white/5">
          {data.map((acc) => {
            const winRate = numOr(acc.win_rate, 0);
            const totalPnl = numOr(acc.total_pnl, 0);
            const maxDrawdownPct = numOr(acc.max_drawdown_pct, 0);
            const profitFactor = numOr(acc.profit_factor, 0);
            return (
              <tr key={acc.account_id} className="hover:bg-white/3 transition">
                <td className="px-4 py-3 text-white font-medium">{acc.strategy}</td>
                <td className="px-4 py-3 text-gray-300">{acc.total_trades ?? 0}</td>
                <td className="px-4 py-3">
                  <span className={`px-2 py-0.5 rounded border text-xs font-bold ${badgeWR(winRate)}`}>
                    {formatFixed(winRate, 1, "0.0")}%
                  </span>
                </td>
                <td className={`px-4 py-3 font-bold ${pnlColor(totalPnl)}`}>
                  {pnlPrefix(totalPnl)}${Math.abs(totalPnl).toFixed(2)}
                </td>
                <td className={`px-4 py-3 ${maxDrawdownPct > 10 ? "text-red-400" : "text-yellow-400"}`}>
                  {formatFixed(maxDrawdownPct, 1, "0.0")}%
                </td>
                <td className={`px-4 py-3 ${profitFactor >= 1.5 ? "text-emerald-400" : "text-yellow-400"}`}>
                  {formatFixed(profitFactor, 2, "0.00")}
                </td>
                <td className="px-4 py-3 text-gray-300">{acc.open_positions ?? 0}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

// ─────────────────────────────────────────────────────────────────────────────
// Equity Curve SVG mini-chart
// ─────────────────────────────────────────────────────────────────────────────
function MiniEquityChart({ curve, width = 320, height = 80 }) {
  if (!curve || curve.length < 2) return (
    <div className="flex items-center justify-center h-20 text-gray-600 text-xs">No data yet</div>
  );
  const values = curve.map((p) => p.equity);
  const minV = Math.min(...values);
  const maxV = Math.max(...values);
  const range = maxV - minV || 1;
  const pts = values.map((v, i) => {
    const x = (i / (values.length - 1)) * width;
    const y = height - ((v - minV) / range) * (height - 8) - 4;
    return `${x.toFixed(1)},${y.toFixed(1)}`;
  }).join(" ");
  const lastV = values[values.length - 1];
  const firstV = values[0];
  const isUp = lastV >= firstV;
  const color = isUp ? "#34d399" : "#f87171";
  return (
    <svg viewBox={`0 0 ${width} ${height}`} className="w-full" style={{ height }}>
      <polyline points={pts} fill="none" stroke={color} strokeWidth="2" strokeLinejoin="round" />
      <circle cx={parseFloat(pts.split(" ").pop().split(",")[0])} cy={parseFloat(pts.split(" ").pop().split(",")[1])} r="3" fill={color} />
    </svg>
  );
}

// ─────────────────────────────────────────────────────────────────────────────
// Performance Tab
// ─────────────────────────────────────────────────────────────────────────────
function PerformanceTab({ accounts, availableStrategies }) {
  const [curves, setCurves]     = useState({});
  const [loading, setLoading]   = useState(false);
  const [days, setDays]         = useState(30);

  const fetchCurves = useCallback(async () => {
    if (!accounts.length) return;
    setLoading(true);
    const results = {};
    await Promise.all(
      accounts.map(async (acc) => {
        try {
          const { data } = await axios.get(
            `${API}/accounts/${acc.account_id}/equity-curve?days=${days}`
          );
          if (data.success) results[acc.account_id] = data;
        } catch (_) {}
      })
    );
    setCurves(results);
    setLoading(false);
  }, [accounts, days]);

  useEffect(() => { fetchCurves(); }, [fetchCurves]);

  const STRATEGIES_INFO = [
    { name: "TRADING_SASHA",           category: "Smart Money",    desc: "SMC/ICT H4→M15→M5" },
    { name: "TJR",                     category: "Institutional",  desc: "6-step liquidity sweep" },
    { name: "ICT_KILLZONE_JUDAS",      category: "ICT / Judas",    desc: "Killzone NY + Judas sweep + MSS + FVG/OTE" },
    { name: "TRIPLE_RSI_MEAN_REVERSION", category: "Quantitative", desc: "RSI(2)<10 + SMA200" },
    { name: "JUAN_SWING_FIB",          category: "Swing",          desc: "Fib 61.8% + SMA200 D1" },
    { name: "PEPIJN_PYRAMID",          category: "Momentum",       desc: "BOS + FVG + Pyramid" },
    { name: "PAUL_COT_FUNDAMENTAL",    category: "Macro",          desc: "Weekly RSI/MACD + divergence" },
    { name: "CHOON_SCALP",             category: "Scalping",       desc: "BB + RSI div at S/R" },
    { name: "MACRO_NEWS_SNIPER",       category: "News",           desc: "1:10-1:20 RRR news FVG" },
  ];

  return (
    <div>
      {/* Controls */}
      <div className="flex items-center gap-3 mb-6">
        <span className="text-gray-400 text-sm">Period:</span>
        {[7, 14, 30, 60, 90].map((d) => (
          <button key={d}
            onClick={() => setDays(d)}
            className={`px-3 py-1 rounded-lg text-sm transition ${
              days === d
                ? "bg-blue-500/20 text-blue-300 border border-blue-500/30"
                : "text-gray-400 hover:text-white hover:bg-white/5"
            }`}
          >{d}d</button>
        ))}
        <button onClick={fetchCurves} disabled={loading}
          className="ml-auto px-3 py-1 text-xs bg-white/5 hover:bg-white/10 rounded-lg text-gray-300 transition">
          {loading ? "Loading…" : "Refresh"}
        </button>
      </div>

      {/* Strategy info grid (all known strategies) */}
      <div className="mb-6">
        <h3 className="text-white font-semibold mb-3 text-sm">Strategy Library</h3>
        <div className="grid grid-cols-2 md:grid-cols-4 gap-2">
          {STRATEGIES_INFO.map((s) => {
            const acc = accounts.find((a) => a.strategy === s.name);
            const curve_data = acc ? curves[acc.account_id] : null;
            const pnl = acc?.total_pnl ?? null;
            return (
              <div key={s.name}
                className={`bg-white/3 border rounded-xl p-3 text-xs transition ${
                  acc ? "border-white/10 hover:border-white/20" : "border-white/5 opacity-50"
                }`}>
                <div className="flex items-start justify-between mb-1">
                  <span className="text-white font-medium truncate mr-1">{s.name}</span>
                  {acc && (
                    <span className={`text-[10px] px-1.5 py-0.5 rounded-full border ${
                      acc.is_running
                        ? "bg-emerald-500/20 text-emerald-300 border-emerald-500/30"
                        : "bg-gray-500/20 text-gray-400 border-gray-500/20"
                    }`}>
                      {acc.is_running ? "LIVE" : "OFF"}
                    </span>
                  )}
                </div>
                <div className="text-gray-500 mb-2">{s.desc}</div>
                <span className="text-[10px] bg-blue-500/10 text-blue-400 border border-blue-500/20 rounded px-1">
                  {s.category}
                </span>
                {acc && pnl !== null && (
                  <div className={`mt-2 font-semibold ${pnl >= 0 ? "text-emerald-400" : "text-red-400"}`}>
                    {pnl >= 0 ? "+" : ""}{formatFixed(pnl, 2, "0.00")} USD
                  </div>
                )}
                {!acc && (
                  <div className="mt-2 text-gray-600 italic">No account</div>
                )}
              </div>
            );
          })}
        </div>
      </div>

      {/* Equity curves for active accounts */}
      <h3 className="text-white font-semibold mb-3 text-sm">Equity Curves ({days}d)</h3>
      {accounts.length === 0 ? (
        <div className="text-gray-500 text-sm">Create accounts to see equity curves.</div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          {accounts.map((acc) => {
            const cd = curves[acc.account_id];
            const curve = cd?.curve || [];
            const pnl = numOr(acc.total_pnl, 0);
            const equity = numOr(cd?.current_equity ?? acc.equity ?? acc.balance, 0);
            const initial = numOr(cd?.initial_balance ?? acc.initial_balance ?? acc.balance, 0);
            const pct = initial ? ((equity - initial) / initial * 100) : 0;
            return (
              <div key={acc.account_id}
                className="bg-white/3 border border-white/10 rounded-2xl p-4">
                <div className="flex items-center justify-between mb-1">
                  <span className="text-white font-semibold text-sm">{acc.strategy}</span>
                  <span className={`text-xs font-medium ${pnl >= 0 ? "text-emerald-400" : "text-red-400"}`}>
                    {pnl >= 0 ? "+" : ""}{formatFixed(pnl, 2, "0.00")} USD ({pct >= 0 ? "+" : ""}{formatFixed(pct, 2, "0.00")}%)
                  </span>
                </div>
                <div className="flex items-center gap-4 text-xs text-gray-400 mb-3">
                  <span>Equity <b className="text-white">${equity.toLocaleString()}</b></span>
                  <span>WR <b className="text-white">{formatFixed(acc.win_rate, 1, "0.0")}%</b></span>
                  <span>Trades <b className="text-white">{acc.total_trades ?? 0}</b></span>
                  <span>DD <b className="text-red-400">{formatFixed(acc.max_drawdown_pct, 1, "0.0")}%</b></span>
                </div>
                <MiniEquityChart curve={curve} height={70} />
                {curve.length > 0 && (
                  <div className="flex justify-between text-[10px] text-gray-600 mt-1">
                    <span>{curve[0]?.date}</span>
                    <span>{curve[curve.length - 1]?.date}</span>
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}

// ─────────────────────────────────────────────────────────────────────────────
// Main page
// ─────────────────────────────────────────────────────────────────────────────
// Last list read, kept across page changes: back from Live, the page shows it while the busy backend
// answers instead of "No paper accounts yet". null = never read in this tab.
let lastAccounts = null;

export default function PaperTrading() {
  const [accounts,            setAccounts]            = useState(lastAccounts ?? []);
  const [allPositions,        setAllPositions]        = useState([]);
  const [allTrades,           setAllTrades]           = useState([]);
  const [comparison,          setComparison]          = useState([]);
  const [signalLogs,          setSignalLogs]          = useState([]);
  const [signalLogsLoading,   setSignalLogsLoading]   = useState(false);
  const [activeTab,           setActiveTab]           = useState("accounts");
  const [showCreate,          setShowCreate]          = useState(false);
  const [showBulkCreate,      setShowBulkCreate]      = useState(false);
  const [showBulkDelete,      setShowBulkDelete]      = useState(false);
  const [loading,             setLoading]             = useState(false);
  const [error,               setError]               = useState("");
  const [availableStrategies, setAvailableStrategies] = useState([]);
  const [selectedAccount,     setSelectedAccount]     = useState("all");

  // History filters
  const [filterSymbol, setFilterSymbol] = useState("");
  const [filterResult, setFilterResult] = useState("");

  // Signal filters
  const [signalHours,        setSignalHours]        = useState(24);
  const [signalSymbolFilter, setSignalSymbolFilter] = useState("");
  const [signalTypeFilter,   setSignalTypeFilter]   = useState("");

  // ── Load available strategies ──────────────────────────────────────────────
  const FALLBACK_STRATEGIES = [
    { name: "MovingAverage",             category: "Trend" },
    { name: "RSI",                       category: "Momentum" },
    { name: "SMC_ICT_LIQUIDITY",         category: "SMC/ICT" },
    { name: "SMC_ICT",                   category: "SMC/ICT" },
    { name: "SMC_ICT_BOOST",             category: "SMC/ICT" },
    { name: "SMC_ICT_BEST",              category: "SMC/ICT" },
    { name: "VolumeProfile_FTMO",       category: "Volume Analysis" },
    { name: "TRADING_SASHA",            category: "Smart Money" },
    { name: "TJR",                      category: "Smart Money" },
    { name: "TRIPLE_RSI_MEAN_REVERSION", category: "Quantitative" },
    { name: "JUAN_SWING_FIB",           category: "Swing" },
    { name: "PEPIJN_PYRAMID",           category: "Momentum" },
    { name: "PAUL_COT_FUNDAMENTAL",     category: "Macro" },
    { name: "CHOON_SCALP",               category: "Scalping" },
    { name: "MACRO_NEWS_SNIPER",        category: "News Trading" },
    { name: "STATISTICAL_ARBITRAGE",   category: "Statistical" },
    { name: "MOMENTUM_CROSS_ASSET",     category: "Quantitative" },
    { name: "BB_SQUEEZE_SCALPING",      category: "Volatility" },
    { name: "ASIAN_RANGE_BREAKOUT",     category: "Session Breakout" },
    { name: "EMA_PULLBACK_TREND",        category: "Trend Following" },
    { name: "KILLZONE_ORDER_BLOCK",     category: "Smart Money" },
    { name: "ICT_SILVER_BULLET",        category: "Smart Money" },
    { name: "ORB_LONDON_OPEN",           category: "Session Breakout" },
    { name: "LIQUIDITY_SWEEP_REVERSAL", category: "Smart Money" },
    { name: "VWAP_INSTITUTIONAL_REVERSAL", category: "Quantitative" },
    { name: "QNN_REGIME",               category: "Quantitative" },
    { name: "ICT_KILLZONE_JUDAS",       category: "Smart Money" },
    { name: "TREND_RSI_PULLBACK",       category: "Trend Following" },
  ];

  useEffect(() => {
    axios.get(`${LIVE_API}/strategies`, { timeout: 10000 })
      .then((r) => {
        const strats = Array.isArray(r.data) && r.data.length > 0
          ? r.data.filter((s) => s.registered !== false)
          : FALLBACK_STRATEGIES;
        setAvailableStrategies(strats);
      })
      .catch(() => setAvailableStrategies(FALLBACK_STRATEGIES));
  }, []);

  // ── Data fetching ──────────────────────────────────────────────────────────
  const fetchAccounts = useCallback(async () => {
    try {
      const res = await axios.get(`${API}/accounts`);
      if (res.data.success) {
        lastAccounts = res.data.accounts;
        setAccounts(res.data.accounts);
        // a failed refresh (backend restarting, busy) must not stay on screen once a later one works
        setError((e) => (e === "Could not load paper accounts" ? "" : e));
        return res.data.accounts;
      }
      return [];
    } catch { setError("Could not load paper accounts"); return []; }
  }, []);

  const fetchPositions = useCallback(async (accsOverride) => {
    try {
      const accs = selectedAccount === "all"
        ? (accsOverride ?? (await axios.get(`${API}/accounts`)).data.accounts ?? [])
        : [{ account_id: selectedAccount }];

      const all = [];
      for (const acc of accs) {
        const r = await axios.get(`${API}/accounts/${acc.account_id}/positions`);
        if (r.data.success) all.push(...r.data.positions);
      }
      setAllPositions(all);
    } catch { /* silent */ }
  }, [selectedAccount]);

  const fetchTrades = useCallback(async (accsOverride) => {
    try {
      const accs = selectedAccount === "all"
        ? (accsOverride ?? (await axios.get(`${API}/accounts`)).data.accounts ?? [])
        : [{ account_id: selectedAccount }];

      const all = [];
      for (const acc of accs) {
        const r = await axios.get(`${API}/accounts/${acc.account_id}/history?limit=200`);
        if (r.data.success) all.push(...r.data.trades);
      }
      all.sort((a, b) => new Date(b.closed_at) - new Date(a.closed_at));
      setAllTrades(all);
    } catch { /* silent */ }
  }, [selectedAccount]);

  const fetchComparison = useCallback(async () => {
    try {
      const res = await axios.get(`${API}/compare`);
      if (res.data.success) setComparison(res.data.comparison);
    } catch { /* silent */ }
  }, []);

  const fetchSignals = useCallback(async () => {
    if (activeTab !== "signals") return;
    setSignalLogsLoading(true);
    try {
      // Collect target accounts (only paper accounts, never live)
      const accs = selectedAccount === "all"
        ? accounts   // all paper accounts, running or not
        : accounts.filter((a) => a.account_id === selectedAccount);

      if (!accs.length) { setSignalLogs([]); return; }

      const all = [];
      for (const acc of accs) {
        const params = new URLSearchParams({
          hours: signalHours,
          limit: 200,
        });
        if (signalSymbolFilter) params.append("symbol_filter", signalSymbolFilter);
        if (signalTypeFilter)   params.append("signal_filter",  signalTypeFilter);

        const r = await axios.get(
          `${API}/accounts/${acc.account_id}/signals?${params.toString()}`
        );
        if (r.data.success) all.push(...r.data.logs);
      }
      // Sort newest first, dedupe by (account_id + timestamp + symbol)
      all.sort((a, b) => new Date(b.timestamp) - new Date(a.timestamp));
      setSignalLogs(all.slice(0, 300));
    } catch { /* silent */ } finally {
      setSignalLogsLoading(false);
    }
  }, [activeTab, selectedAccount, accounts, signalHours, signalSymbolFilter, signalTypeFilter]);

  const refreshing = useRef(false);
  const fetchAll = useCallback(async () => {
    if (refreshing.current) return;   // a refresh slower than POLL_MS: skip, never stack them on the backend
    refreshing.current = true;
    setLoading(true);
    try {
      // Fetch accounts first, then pass them to positions/trades to avoid triple-fetching
      const accsRes = await fetchAccounts();
      await Promise.all([fetchPositions(accsRes), fetchTrades(accsRes), fetchComparison()]);
    } finally {
      refreshing.current = false;
      setLoading(false);
    }
  }, [fetchAccounts, fetchPositions, fetchTrades, fetchComparison]);

  useEffect(() => { fetchAll(); const t = setInterval(fetchAll, POLL_MS); return () => clearInterval(t); }, [fetchAll]);
  useEffect(() => { fetchSignals(); const t = setInterval(fetchSignals, POLL_MS); return () => clearInterval(t); }, [fetchSignals]);

  // ── Actions ────────────────────────────────────────────────────────────────
  const handleStart = async (account) => {
    try {
      await axios.post(`${API}/strategies/${account.strategy}/start`, {
        account_id: account.account_id,
        symbols:    account.symbols ?? ["EURUSD"],
        risk_pct:   account.risk_pct ?? 0.5,
      });
      fetchAll();
    } catch (e) { setError(e.response?.data?.detail || "Could not start strategy"); }
  };

  const handleStop = async (account) => {
    try {
      await axios.post(
        `${API}/strategies/${account.strategy}/stop`,
        { account_id: account.account_id }
      );
      fetchAll();
    } catch (e) { setError(e.response?.data?.detail || "Could not stop strategy"); }
  };

  const handleReset = async (accountId) => {
    if (!window.confirm(`Reset account ${accountId}? All history will be erased.`)) return;
    try { await axios.post(`${API}/accounts/${accountId}/reset`); fetchAll(); }
    catch { setError("Reset failed"); }
  };

  const handleDelete = async (accountId) => {
    if (!window.confirm(`Delete account ${accountId}? This cannot be undone.`)) return;
    try {
      const res = await axios.delete(`${API}/accounts/${accountId}`);
      toast.success(res.data?.message || `Account ${accountId} deleted`);
      fetchAll();
    } catch (e) {
      const msg = e.response?.data?.detail || e.response?.data?.message || "Delete failed";
      toast.error(msg);
      console.error("Delete account error:", e.response?.data || e);
    }
  };

  // ── Summary stats (defensive: balance may come from balance|initial_balance|equity) ──
  // Defensive: try all possible field names — balance / initial_balance / equity
  const totalBalance = accounts.reduce(
    (s, a) => s + (numOr(a.balance, null) ?? numOr(a.initial_balance, null) ?? numOr(a.equity, 0)),
    0
  );
  const totalPnl     = accounts.reduce((s, a) => s + numOr(a.total_pnl, 0), 0);
  const avgWR        = accounts.length
    ? formatFixed(accounts.reduce((s, a) => s + numOr(a.win_rate, 0), 0) / accounts.length, 1, "0.0")
    : "—";

  const tabs = [
    { id: "accounts",    label: "Accounts",                      icon: FlaskConical },
    { id: "positions",   label: `Open (${allPositions.length})`, icon: Activity },
    { id: "history",     label: "History",                       icon: BarChart3 },
    { id: "signals",     label: "Signals",                       icon: Zap },
    { id: "comparison",  label: "Comparison",                    icon: TrendingUp },
    { id: "performance", label: "Performance",                   icon: TrendingUp },
  ];

  return (
    <div className="p-6 min-h-screen">
      {/* Header */}
      <div className="flex items-center justify-between mb-6">
        <div>
          <h1 className="text-2xl font-bold text-white flex items-center gap-2">
            <FlaskConical className="w-7 h-7 text-blue-400" />
            Paper Trading
          </h1>
          <p className="text-sm text-gray-400 mt-1">
            Simulated trading with live MT5 prices — no real orders
          </p>
        </div>
        <div className="flex items-center gap-3">
          <button onClick={fetchAll} disabled={loading}
            className="p-2 text-gray-400 hover:text-white hover:bg-white/5 rounded-lg transition disabled:opacity-50">
            <RefreshCw className={`w-5 h-5 ${loading ? "animate-spin" : ""}`} />
          </button>
          <button onClick={() => setShowCreate(true)}
            className="flex items-center gap-2 px-4 py-2 bg-blue-600 hover:bg-blue-500 text-white rounded-xl text-sm font-medium transition">
            <Plus className="w-4 h-4" />
            New Account
          </button>
          <button onClick={() => setShowBulkCreate(true)}
            className="flex items-center gap-2 px-4 py-2 bg-emerald-600 hover:bg-emerald-500 text-white rounded-xl text-sm font-medium transition">
            <Rocket className="w-4 h-4" />
            Create All Strategy Accounts
          </button>
          {accounts.length > 0 && (
            <button onClick={() => setShowBulkDelete(true)}
              className="flex items-center gap-2 px-4 py-2 bg-red-600 hover:bg-red-500 text-white rounded-xl text-sm font-medium transition">
              <Trash className="w-4 h-4" />
              Delete All Accounts
            </button>
          )}
        </div>
      </div>

      {error && (
        <div className="mb-4 p-4 bg-red-500/10 border border-red-500/30 rounded-xl flex items-center gap-2 text-red-400 text-sm">
          <AlertTriangle className="w-4 h-4 flex-shrink-0" />
          {error}
          <button onClick={() => setError("")} className="ml-auto text-xs underline">Dismiss</button>
        </div>
      )}

      {/* Summary stats */}
      <div className="grid grid-cols-2 md:grid-cols-4 gap-4 mb-6">
        <StatCard label="Total Virtual Balance" value={`$${totalBalance.toFixed(2)}`}                                 icon={DollarSign}                             color="blue"    />
        <StatCard label="Total P&L"             value={`${pnlPrefix(totalPnl)}$${Math.abs(totalPnl).toFixed(2)}`}    icon={totalPnl >= 0 ? TrendingUp : TrendingDown} color={totalPnl >= 0 ? "emerald" : "red"} />
        <StatCard label="Open Positions"        value={allPositions.length}                                           icon={Activity}                               color="cyan"    />
        <StatCard label="Avg Win Rate"          value={`${avgWR}%`}                                                   icon={Target}                                 color="yellow"  />
      </div>

      {/* Tabs */}
      <div className="bg-[#1a2236] border border-white/10 rounded-2xl overflow-hidden">
        <div className="flex border-b border-white/10 overflow-x-auto">
          {tabs.map(({ id, label, icon: Icon }) => (
            <button key={id} onClick={() => setActiveTab(id)}
              className={`flex items-center gap-2 px-5 py-4 text-sm font-medium whitespace-nowrap transition ${
                activeTab === id
                  ? "text-blue-400 border-b-2 border-blue-400 bg-blue-500/5"
                  : "text-gray-400 hover:text-white hover:bg-white/5"
              }`}>
              <Icon className="w-4 h-4" />
              {label}
            </button>
          ))}
        </div>

        <div className="p-6">

          {/* ACCOUNTS */}
          {activeTab === "accounts" && (
            <div className="space-y-4">
              {!accounts.length && lastAccounts === null ? (
                <div className="text-center py-16 text-gray-500">
                  <RefreshCw className="w-8 h-8 mx-auto mb-4 opacity-40 animate-spin" />
                  <p className="text-lg font-medium">Loading paper accounts…</p>
                  <p className="text-sm mt-1">The backend can take a while when live trading or the night validation runs</p>
                </div>
              ) : !accounts.length ? (
                <div className="text-center py-16 text-gray-500">
                  <FlaskConical className="w-12 h-12 mx-auto mb-4 opacity-30" />
                  <p className="text-lg font-medium">No paper accounts yet</p>
                  <p className="text-sm mt-1">Click "New Account" to get started</p>
                </div>
              ) : accounts.map((acc) => (
                <AccountCard
                  key={acc.account_id}
                  account={acc}
                  onStart={() => handleStart(acc)}
                  onStop={() => handleStop(acc)}
                  onReset={() => handleReset(acc.account_id)}
                  onDelete={() => handleDelete(acc.account_id)}
                  onRefresh={fetchAccounts}
                />
              ))}
            </div>
          )}

          {/* OPEN POSITIONS */}
          {activeTab === "positions" && (
            <div>
              <div className="flex items-center gap-4 mb-4">
                <select value={selectedAccount} onChange={(e) => setSelectedAccount(e.target.value)}
                  className="bg-white/5 border border-white/10 rounded-lg px-3 py-2 text-white text-sm focus:outline-none focus:border-blue-500">
                  <option value="all">All Accounts</option>
                  {accounts.map((a) => <option key={a.account_id} value={a.account_id}>{a.strategy}</option>)}
                </select>
                <span className="text-gray-400 text-xs">Auto-refresh every {POLL_MS/1000}s</span>
              </div>
              <OpenPositionsTable positions={allPositions} />
            </div>
          )}

          {/* HISTORY */}
          {activeTab === "history" && (
            <div>
              <div className="flex flex-wrap items-center gap-3 mb-4">
                <select value={selectedAccount} onChange={(e) => setSelectedAccount(e.target.value)}
                  className="bg-white/5 border border-white/10 rounded-lg px-3 py-2 text-white text-sm focus:outline-none focus:border-blue-500">
                  <option value="all">All Accounts</option>
                  {accounts.map((a) => <option key={a.account_id} value={a.account_id}>{a.strategy}</option>)}
                </select>
                <input placeholder="Filter symbol…" value={filterSymbol}
                  onChange={(e) => setFilterSymbol(e.target.value.toUpperCase())}
                  className="bg-white/5 border border-white/10 rounded-lg px-3 py-2 text-white text-sm w-36 focus:outline-none focus:border-blue-500" />
                <select value={filterResult} onChange={(e) => setFilterResult(e.target.value)}
                  className="bg-white/5 border border-white/10 rounded-lg px-3 py-2 text-white text-sm focus:outline-none focus:border-blue-500">
                  <option value="">All results</option>
                  <option value="TP">TP only</option>
                  <option value="SL">SL only</option>
                </select>
                {(filterSymbol || filterResult) && (
                  <button onClick={() => { setFilterSymbol(""); setFilterResult(""); }}
                    className="text-gray-400 hover:text-white text-xs underline">
                    Clear
                  </button>
                )}
                <span className="text-gray-500 text-xs ml-auto">{allTrades.length} trades</span>
              </div>
              <TradeHistoryTable trades={allTrades} filterSymbol={filterSymbol} filterResult={filterResult} />
            </div>
          )}

          {/* SIGNALS */}
          {activeTab === "signals" && (
            <div>
              {/* Info banner — paper vs live isolation */}
              <div className="mb-4 p-3 bg-blue-500/10 border border-blue-500/20 rounded-xl text-blue-300 text-xs flex items-center gap-2">
                <FlaskConical className="w-4 h-4 flex-shrink-0 text-blue-400" />
                <span>
                  <b>Paper signals only</b> — stored in <code>paper_signal_logs</code>, 100% isolated from Live Trading signals.
                  ALL signals are logged (BUY / SELL / HOLD) so you can see exactly why the strategy passed or rejected each setup.
                </span>
              </div>

              <div className="flex flex-wrap items-center gap-3 mb-4">
                {/* Account filter */}
                <select value={selectedAccount} onChange={(e) => setSelectedAccount(e.target.value)}
                  className="bg-white/5 border border-white/10 rounded-lg px-3 py-2 text-white text-sm focus:outline-none focus:border-blue-500">
                  <option value="all">All accounts</option>
                  {accounts.map((a) => (
                    <option key={a.account_id} value={a.account_id}>
                      {a.strategy} {a.is_running ? "▶" : "⏸"}
                    </option>
                  ))}
                </select>

                {/* Signal type filter */}
                <select value={signalTypeFilter} onChange={(e) => setSignalTypeFilter(e.target.value)}
                  className="bg-white/5 border border-white/10 rounded-lg px-3 py-2 text-white text-sm focus:outline-none focus:border-blue-500">
                  <option value="">All signals</option>
                  <option value="BUY">BUY only</option>
                  <option value="SELL">SELL only</option>
                  <option value="HOLD">HOLD only</option>
                </select>

                {/* Symbol filter */}
                <input
                  placeholder="Symbol filter…"
                  value={signalSymbolFilter}
                  onChange={(e) => setSignalSymbolFilter(e.target.value.toUpperCase())}
                  className="bg-white/5 border border-white/10 rounded-lg px-3 py-2 text-white text-sm w-36 focus:outline-none focus:border-blue-500"
                />

                {/* Time range */}
                <select value={signalHours} onChange={(e) => setSignalHours(Number(e.target.value))}
                  className="bg-white/5 border border-white/10 rounded-lg px-3 py-2 text-white text-sm focus:outline-none focus:border-blue-500">
                  <option value={6}>Last 6h</option>
                  <option value={24}>Last 24h</option>
                  <option value={48}>Last 48h</option>
                  <option value={168}>Last 7 days</option>
                </select>

                <button onClick={fetchSignals}
                  className="flex items-center gap-1 px-3 py-2 bg-white/5 border border-white/10 rounded-lg text-gray-400 text-sm hover:text-white hover:bg-white/10 transition">
                  <RefreshCw className="w-4 h-4" />
                  Refresh
                </button>

                {(signalSymbolFilter || signalTypeFilter) && (
                  <button onClick={() => { setSignalSymbolFilter(""); setSignalTypeFilter(""); }}
                    className="text-gray-400 hover:text-white text-xs underline">
                    Clear filters
                  </button>
                )}

                <span className="text-gray-500 text-xs ml-auto">{signalLogs.length} entries</span>
              </div>

              {!accounts.some((a) => a.is_running) && (
                <div className="mb-4 p-3 bg-yellow-500/10 border border-yellow-500/20 rounded-xl text-yellow-400 text-sm flex items-center gap-2">
                  <AlertTriangle className="w-4 h-4 flex-shrink-0" />
                  No running account — start a strategy first. Signals are logged once per closed bar.
                </div>
              )}

              <SignalLogsTable logs={signalLogs} loading={signalLogsLoading} />
            </div>
          )}

          {/* COMPARISON */}
          {activeTab === "comparison" && (
            <div>
              <p className="text-gray-400 text-sm mb-4">Side-by-side performance of all paper strategies</p>
              <ComparisonTable data={comparison} />
            </div>
          )}

          {/* PERFORMANCE */}
          {activeTab === "performance" && (
            <PerformanceTab accounts={accounts} />
          )}

        </div>
      </div>

      {showCreate && (
        <CreateAccountModal
          onClose={() => setShowCreate(false)}
          onCreated={(acc) => {
            setAccounts((prev) => [...prev, { ...acc, total_trades: 0, win_rate: 0, total_pnl: 0 }]);
          }}
          availableStrategies={availableStrategies}
        />
      )}

      {showBulkCreate && (
        <BulkCreateModal
          onClose={() => setShowBulkCreate(false)}
          availableStrategies={availableStrategies}
          onSuccess={(result) => {
            setShowBulkCreate(false);
            fetchAccounts();
          }}
        />
      )}

      {showBulkDelete && (
        <BulkDeleteModal
          onClose={() => setShowBulkDelete(false)}
          accountCount={accounts.length}
          onSuccess={(result) => {
            setShowBulkDelete(false);
            fetchAccounts();
          }}
        />
      )}
    </div>
  );
}
