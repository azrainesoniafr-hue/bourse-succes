import React, { useState, useEffect, useRef, useCallback } from "react";
import axios from "axios";
import { Play, Square, Activity, TrendingUp, AlertTriangle, X, Bug, Filter, BarChart3, RefreshCw, ChevronUp, ChevronDown } from "lucide-react";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import { toast } from "sonner";
import ExecutedTradesTable from "@/components/ExecutedTradesTable";

const BACKEND_URL = process.env.REACT_APP_BACKEND_URL;
if (!BACKEND_URL) {
  console.error("REACT_APP_BACKEND_URL is not defined in environment");
}
const API = `${BACKEND_URL}/api`;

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

const formatFixed = (value, digits = 2, fallback = "N/A") => {
  const n = toFiniteNumber(value);
  return n === null ? fallback : n.toFixed(digits);
};

const formatMixedValue = (value, digits = 4) => {
  if (value === null || value === undefined) return "N/A";
  const n = toFiniteNumber(value);
  if (n !== null) return n.toFixed(digits);
  if (typeof value === "boolean") return value ? "true" : "false";
  if (Array.isArray(value)) return value.join(", ");
  if (typeof value === "object") {
    try {
      return JSON.stringify(value);
    } catch (_) {
      return "[object]";
    }
  }
  return String(value);
};

const getMt5StatusLine = (status) => {
  if (!status) return "Status unavailable";

  const details = [status.connection_type, status.server].filter(Boolean).join(" • ");

  if (status.mt5_connected) {
    return details || "Connected";
  }

  return status.mt5_message || details || "Not connected";
};

const DEFAULT_ENABLED_STRATEGIES = {
  TRADING_SASHA: true,
};

const LiveTrading = () => {
  const [isRunning, setIsRunning] = useState(false);
  const [positions, setPositions] = useState([]);
  const [status, setStatus] = useState(null);
  const [loading, setLoading] = useState(true);
  const [positionsLoading, setPositionsLoading] = useState(true);
  const [signalLogsLoading, setSignalLogsLoading] = useState(true);
  const [starting, setStarting] = useState(false);
  const [stopping, setStopping] = useState(false);
  const signalLogsInitialized = useRef(false);
  const [sortConfig, setSortConfig] = useState({ key: "timestamp", dir: "desc" });
  const [enabledStrategies, setEnabledStrategies] = useState(DEFAULT_ENABLED_STRATEGIES);
  const [strategyOptions, setStrategyOptions] = useState([]);
  const [enabledPairs, setEnabledPairs] = useState(["EURUSD"]);
  const availablePairs = ["EURUSD", "GBPUSD", "USDJPY", "GBPJPY", "XAUUSD", "XAGUSD", "US30.cash", "US100.cash", "US500.cash", "BTCUSD", "AUDUSD", "USDCAD", "USDCHF", "NZDUSD", "EURJPY", "AUDJPY", "USOIL.cash", "UKOIL.cash"];
  const [signalLogs, setSignalLogs] = useState([]);
  const [signalStats, setSignalStats] = useState(null);
  const [signalFilters, setSignalFilters] = useState({
    strategy_name: "",
    symbol: "",
    signal: "",
    executed: null,
    hours: 24
  });
  const [monitoringMetrics, setMonitoringMetrics] = useState(null);
  const [slAlerts, setSlAlerts] = useState([]);
  const [tpAlerts, setTpAlerts] = useState([]);
  const liveStrategyNames = strategyOptions.map((strategy) => strategy.name);

  const loadStrategies = useCallback(async () => {
    try {
      const response = await axios.get(`${API}/live/strategies`);
      const options = Array.isArray(response.data.strategies) ? response.data.strategies : [];
      const optionNames = options.map((s) => s.name);
      const saved = response.data.enabled_strategies || {};
      const merged = Object.fromEntries(
        optionNames.map((name) => [name, Boolean(saved[name])])
      );

      if (!Object.prototype.hasOwnProperty.call(saved, "TRADING_SASHA") && optionNames.includes("TRADING_SASHA")) {
        merged.TRADING_SASHA = true;
        try {
          await axios.post(`${API}/live/strategies`, { enabled_strategies: merged });
        } catch (e) {
          // silent
        }
      }

      setStrategyOptions(options);
      setEnabledStrategies(Object.keys(merged).length ? merged : DEFAULT_ENABLED_STRATEGIES);
    } catch (error) {
      console.error("Error loading strategies:", error);
      setStrategyOptions([]);
      setEnabledStrategies(DEFAULT_ENABLED_STRATEGIES);
    }
  }, []);

  const loadPairs = useCallback(async () => {
    try {
      const response = await axios.get(`${API}/live/pairs`);
      if (response.data.enabled_pairs) {
        setEnabledPairs(response.data.enabled_pairs);
      }
    } catch (error) {
      console.error("Error loading pairs:", error);
    }
  }, []);

  const savePairsWithData = useCallback(async (pairs) => {
    try {
      await axios.post(`${API}/live/pairs`, {
        enabled_pairs: pairs
      });
    } catch (error) {
      console.error("Error saving pairs:", error);
    }
  }, []);

  const addPair = (pair) => {
    if (!enabledPairs.includes(pair)) {
      const newPairs = [...enabledPairs, pair];
      setEnabledPairs(newPairs);
      savePairsWithData(newPairs);
    }
  };

  const removePair = (pair) => {
    if (enabledPairs.length > 1) {
      const newPairs = enabledPairs.filter(p => p !== pair);
      setEnabledPairs(newPairs);
      savePairsWithData(newPairs);
    } else {
      toast.error("At least one pair must be enabled");
    }
  };

  const fetchSignalLogs = useCallback(async (silent = false) => {
    if (!silent || !signalLogsInitialized.current) {
      setSignalLogsLoading(true);
    }

    try {
      const params = new URLSearchParams();
      if (signalFilters.strategy_name) params.append("strategy_name", signalFilters.strategy_name);
      if (signalFilters.symbol) params.append("symbol", signalFilters.symbol);
      if (signalFilters.signal) params.append("signal", signalFilters.signal);
      if (signalFilters.executed !== null) params.append("executed", signalFilters.executed);
      params.append("hours", signalFilters.hours);
      params.append("limit", "200");

      const response = await axios.get(`${API}/live/signal-logs?${params.toString()}`);
      setSignalLogs(response.data.logs || []);
      signalLogsInitialized.current = true;
    } catch (error) {
      console.error("Error fetching signal logs:", error);
    } finally {
      setSignalLogsLoading(false);
    }
  }, [signalFilters]);

  const fetchSignalStats = useCallback(async () => {
    try {
      const response = await axios.get(`${API}/live/signal-logs/stats?hours=${signalFilters.hours}`);
      setSignalStats(response.data);
    } catch (error) {
      console.error("Error fetching signal stats:", error);
    }
  }, [signalFilters.hours]);

  const fetchLiveStatus = useCallback(async () => {
    try {
      const [statusRes, posRes, metricsRes, slRes, tpRes] = await Promise.all([
        axios.get(`${API}/live/status`),
        axios.get(`${API}/live/positions`),
        axios.get(`${API}/live/monitoring/metrics`).catch(() => ({ data: { success: false } })),
        axios.get(`${API}/live/monitoring/alerts/stoploss`).catch(() => ({ data: { success: false, alerts: [] } })),
        axios.get(`${API}/live/monitoring/alerts/takeprofit`).catch(() => ({ data: { success: false, alerts: [] } }))
      ]);

      const newStatus = statusRes.data;
      setStatus(newStatus);
      setIsRunning(newStatus.is_running);

      const posData = posRes.data;
      if (Array.isArray(posData)) {
        setPositions(posData);
      } else if (posData && posData.positions) {
        setPositions(posData.positions);
      } else {
        setPositions([]);
      }

      if (metricsRes.data && metricsRes.data.success) {
        setMonitoringMetrics(metricsRes.data.metrics);
      } else {
        setMonitoringMetrics(null);
      }

      if (slRes.data && slRes.data.success) {
        setSlAlerts(slRes.data.alerts || []);
      } else {
        setSlAlerts([]);
      }

      if (tpRes.data && tpRes.data.success) {
        setTpAlerts(tpRes.data.alerts || []);
      } else {
        setTpAlerts([]);
      }
    } catch (error) {
      console.error("Error fetching live status:", error);
      setMonitoringMetrics(null);
      setSlAlerts([]);
      setTpAlerts([]);
    } finally {
      setLoading(false);
      setPositionsLoading(false);
    }
  }, []);

  useEffect(() => {
    loadStrategies();
    loadPairs();
    fetchLiveStatus();
  }, [loadStrategies, loadPairs, fetchLiveStatus]);

  useEffect(() => {
    fetchSignalLogs();
    fetchSignalStats();
    const statusInterval = setInterval(fetchLiveStatus, 5000);
    const logsInterval = setInterval(() => {
      fetchSignalLogs(true);
      fetchSignalStats();
    }, 30000);

    return () => {
      clearInterval(statusInterval);
      clearInterval(logsInterval);
    };
  }, [fetchLiveStatus, fetchSignalLogs, fetchSignalStats]);

  const startTrading = async () => {
    if (starting || stopping) {
      return;
    }

    // Get active strategies (only the enabled ones)
    const activeStrategies = Object.entries(enabledStrategies)
      .filter(([_, enabled]) => enabled)
      .map(([name]) => name);

    if (activeStrategies.length === 0) {
      toast.error("Please select at least one strategy before starting");
      return;
    }
    if (enabledPairs.length === 0) {
      toast.error("Please select at least one pair before starting");
      return;
    }

    setStarting(true);
    try {
      const response = await axios.post(`${API}/live/start`, {
        strategies: activeStrategies,
        symbols: enabledPairs,
        risk_per_trade: 0.5
      });
      toast.success(response.data?.message || "Live trading started!");
      setIsRunning(true);
      await fetchLiveStatus();
    } catch (error) {
      console.error("Error starting trading:", error);
      const detail = error.response?.data?.detail || "Failed to start live trading";
      toast.error(detail);
      await fetchLiveStatus();
    } finally {
      setStarting(false);
    }
  };

  // ── Best strategy per symbol: each symbol traded only by its strongest positive backtest ──
  const [bestPlan, setBestPlan] = useState(null);
  const [bestError, setBestError] = useState("");

  const loadBestPlan = useCallback(async () => {
    try {
      const response = await axios.get(`${API}/live/best-per-symbol`);
      setBestPlan(response.data);
      setBestError("");
    } catch (error) {
      setBestError(error.response?.status === 404
        ? "The backend runs older code without this mode: restart it (docker restart trading-bot-backend) to load it."
        : (error.response?.data?.detail || "Could not load the best strategy per symbol"));
    }
  }, []);

  useEffect(() => { loadBestPlan(); }, [loadBestPlan]);

  // ── Executed trades: orders the engine sent, open or closed as MT5 has them (one bridge read each, so on demand) ──
  const [executedTrades, setExecutedTrades] = useState([]);
  const [executedLoading, setExecutedLoading] = useState(false);
  const loadExecutedTrades = useCallback(async () => {
    setExecutedLoading(true);
    try {
      const response = await axios.get(`${API}/live/executed-trades?limit=200`, { timeout: 60000 });
      setExecutedTrades((response.data.trades || []).map((t) => ({ ...t, key: t.ticket })));
    } catch (error) {
      toast.error(error.response?.status === 404
        ? "Restart the backend to load the executed trades view"
        : "Could not load the executed trades");
    } finally {
      setExecutedLoading(false);
    }
  }, []);

  useEffect(() => { loadExecutedTrades(); }, [loadExecutedTrades]);

  const startBestPerSymbol = async () => {
    if (starting || stopping || !bestPlan?.pairs?.length) {
      return;
    }
    const lines = bestPlan.pairs.map((p) => `${p.symbol} → ${p.strategy}`).join("\n");
    if (!window.confirm(
      `Start LIVE trading on the MT5 account with one strategy per symbol?\n\n${lines}\n\n` +
      "Risk 1 % a trade (0.5 % in drawdown), 3 positions at most. None of these pairs is approved by the validation."
    )) {
      return;
    }
    setStarting(true);
    try {
      const assignments = bestPlan.assignments;
      const response = await axios.post(`${API}/live/start`, {
        strategies: [...new Set(Object.values(assignments).flat())],
        symbols: Object.keys(assignments),
        assignments,
        risk_per_trade: 0.5
      });
      toast.success(response.data?.message || "Live trading started (best strategy per symbol)");
      setIsRunning(true);
      await fetchLiveStatus();
    } catch (error) {
      console.error("Error starting best-per-symbol trading:", error);
      toast.error(error.response?.data?.detail || "Failed to start live trading");
      await fetchLiveStatus();
    } finally {
      setStarting(false);
    }
  };

  const stopTrading = async () => {
    if (starting || stopping) {
      return;
    }

    setStopping(true);
    try {
      const response = await axios.post(`${API}/live/stop`, {
        close_positions: false
      });
      toast.success(response.data?.message || "Live trading stopped!");
      setIsRunning(false);
      await fetchLiveStatus();
    } catch (error) {
      console.error("Error stopping trading:", error);
      const detail = error.response?.data?.detail || "Failed to stop live trading";
      toast.error(detail);
      await fetchLiveStatus();
    } finally {
      setStopping(false);
    }
  };

  return (
    <div className="p-8 space-y-8" data-testid="live-trading-page">
      {/* Header */}
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-4xl font-bold text-white mb-2" style={{ fontFamily: 'Space Grotesk, sans-serif' }}>
            Live Trading
          </h1>
          <p className="text-gray-400" style={{ fontFamily: 'Inter, sans-serif' }}>
            Execute trades in real-time with backend-synced strategy availability
          </p>
        </div>
        <div className="flex items-center gap-4">
          <Button
            onClick={isRunning ? stopTrading : startTrading}
            disabled={starting || stopping}
            className={`px-6 py-3 rounded-lg font-semibold flex items-center gap-2 ${isRunning
              ? "bg-red-500 hover:bg-red-600 text-white"
              : "bg-gradient-to-r from-emerald-500 to-cyan-500 hover:from-emerald-600 hover:to-cyan-600 text-white"
              }`}
            data-testid="toggle-trading-btn"
          >
            {isRunning ? (
              <>
                <Square className="w-5 h-5" />
                {stopping ? "Stopping..." : "Stop Trading"}
              </>
            ) : (
              <>
                <Play className="w-5 h-5" />
                {starting ? "Starting..." : "Start Trading"}
              </>
            )}
          </Button>
        </div>
      </div>

      {/* Two-Column Layout: Compact Status Left + Configuration Right */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        {/* LEFT COLUMN - Compact Status Cards (1/3 width) */}
        <div className="lg:col-span-1 space-y-4">
          {loading ? (
            // Loading skeletons for status cards
            Array.from({ length: 5 }).map((_, index) => (
              <Card key={index} className="bg-white/5 border-white/10 backdrop-blur-sm">
                <CardContent className="p-4">
                  <div className="flex items-center justify-between">
                    <div className="flex-1">
                      <Skeleton className="h-3 w-24 bg-white/10 mb-2" />
                      <Skeleton className="h-6 w-32 bg-white/10 mb-2" />
                      <Skeleton className="h-3 w-20 bg-white/10" />
                    </div>
                    <Skeleton className="w-10 h-10 rounded-full bg-white/10" />
                  </div>
                </CardContent>
              </Card>
            ))
          ) : (
            <>
              {/* Trading Status */}
              <Card className={`${isRunning ? "bg-emerald-500/10 border-emerald-500/30" : "bg-white/5 border-white/10"} backdrop-blur-sm`}>
                <CardContent className="p-4">
                  <div className="flex items-center justify-between">
                    <div>
                      <p className="text-xs text-gray-400">Trading Status</p>
                      <p className={`text-xl font-bold mt-1 ${isRunning ? "text-emerald-400" : "text-white"}`}>
                        {isRunning ? "ACTIVE" : "INACTIVE"}
                      </p>
                      <p className="text-xs text-gray-500 mt-1">
                        {isRunning ? `${status?.active_strategies?.length || 0} strategies` : "Not running"}
                      </p>
                    </div>
                    <div className={`w-10 h-10 rounded-full flex items-center justify-center ${isRunning ? "bg-emerald-500/20 animate-pulse" : "bg-gray-500/20"}`}>
                      <Activity className={`w-5 h-5 ${isRunning ? "text-emerald-400" : "text-gray-400"}`} />
                    </div>
                  </div>
                </CardContent>
              </Card>

              {/* MT5 Connection */}
              <Card className="bg-white/5 border-white/10 backdrop-blur-sm">
                <CardContent className="p-4">
                  <div className="flex items-center justify-between">
                    <div>
                      <p className="text-xs text-gray-400">MT5 Connection</p>
                      <p className="text-xl font-bold text-white mt-1">
                        {status?.mt5_connected ? "Connected" : "Disconnected"}
                      </p>
                      <p className="text-xs text-gray-500 mt-1">{getMt5StatusLine(status)}</p>
                    </div>
                    <div className={`w-10 h-10 rounded-full flex items-center justify-center ${status?.mt5_connected ? "bg-emerald-500/20" : "bg-red-500/20"}`}>
                      <Activity className={`w-5 h-5 ${status?.mt5_connected ? "text-emerald-400" : "text-red-400"}`} />
                    </div>
                  </div>
                </CardContent>
              </Card>

              {/* Open Positions */}
              <Card className="bg-white/5 border-white/10 backdrop-blur-sm">
                <CardContent className="p-4">
                  <div className="flex items-center justify-between">
                    <div>
                      <p className="text-xs text-gray-400">Open Positions</p>
                      <p className="text-xl font-bold text-white mt-1">{positions.length}</p>
                      <p className="text-xs text-emerald-400 mt-1">Active trades</p>
                    </div>
                    <div className="w-10 h-10 rounded-full bg-cyan-500/20 flex items-center justify-center">
                      <TrendingUp className="w-5 h-5 text-cyan-400" />
                    </div>
                  </div>
                </CardContent>
              </Card>

              {/* Monitoring */}
              <Card className={`${monitoringMetrics ? "bg-cyan-500/10 border-cyan-500/30" : "bg-white/5 border-white/10"} backdrop-blur-sm`}>
                <CardContent className="p-4">
                  <div className="flex items-center justify-between">
                    <div>
                      <p className="text-xs text-gray-400">Monitoring</p>
                      <p className={`text-xl font-bold mt-1 ${monitoringMetrics ? "text-cyan-400" : "text-gray-400"}`}>
                        {monitoringMetrics ? "ACTIVE" : "IDLE"}
                      </p>
                      <p className="text-xs text-gray-500 mt-1">
                        {monitoringMetrics
                          ? `${formatFixed(monitoringMetrics.performance?.update_latency_ms, 2, "0.00")} ms latency`
                          : "Metrics unavailable"}
                      </p>
                    </div>
                    <div className={`w-10 h-10 rounded-full flex items-center justify-center ${monitoringMetrics ? "bg-cyan-500/20 animate-pulse" : "bg-gray-500/20"}`}>
                      <Activity className={`w-5 h-5 ${monitoringMetrics ? "text-cyan-400" : "text-gray-400"}`} />
                    </div>
                  </div>
                </CardContent>
              </Card>

              {/* FTMO Compliance */}
              <Card className="bg-white/5 border-white/10 backdrop-blur-sm">
                <CardContent className="p-4">
                  <div className="flex items-center justify-between">
                    <div>
                      <p className="text-xs text-gray-400">FTMO Compliance</p>
                      <p className="text-xl font-bold text-gray-400 mt-1">N/A</p>
                      <p className="text-xs text-gray-500 mt-1">
                        Daily drawdown metric unavailable from live status API
                      </p>
                    </div>
                    <div className="w-10 h-10 rounded-full bg-emerald-500/20 flex items-center justify-center">
                      <AlertTriangle className="w-5 h-5 text-emerald-400" />
                    </div>
                  </div>
                </CardContent>
              </Card>
            </>
          )}
        </div>

        {/* RIGHT COLUMN - Configuration (2/3 width) */}
        <div className="lg:col-span-2 space-y-6">
          {/* Best strategy per symbol */}
          <Card className="bg-white/5 border-white/10 backdrop-blur-sm" data-testid="best-per-symbol-card">
            <CardHeader>
              <CardTitle className="text-white">Best Strategy per Symbol</CardTitle>
              <CardDescription className="text-gray-400">
                Each symbol traded only by the strategy whose backtest gains the most reliably on it.
                Replaces the pair and strategy choice below for this run.
              </CardDescription>
            </CardHeader>
            <CardContent>
              {bestError ? (
                <div className="flex items-center gap-3 text-yellow-300 text-sm">
                  {bestError}
                  <button onClick={loadBestPlan} className="p-2 text-gray-400 hover:text-white hover:bg-white/5 rounded-lg">
                    <RefreshCw className="w-4 h-4" />
                  </button>
                </div>
              ) : !bestPlan ? (
                <Skeleton className="h-24 w-full bg-white/10" />
              ) : (
                <div className="space-y-3">
                  <p className="text-xs text-gray-400">{bestPlan.rule}</p>
                  <div className="overflow-x-auto">
                    <table className="w-full text-sm">
                      <thead>
                        <tr className="border-b border-white/10 text-xs text-gray-400 uppercase tracking-wide">
                          <th className="px-2 py-2 text-left">Symbol</th>
                          <th className="px-2 py-2 text-left">Strategy</th>
                          <th className="px-2 py-2 text-left" title="Closed trades of the validation backtest, every cost paid">Trades</th>
                          <th className="px-2 py-2 text-left" title="Average backtest gain of one trade, in % of the capital">Gain / trade</th>
                          <th className="px-2 py-2 text-left" title="About 2 or more is unlikely to be luck alone; the validation asks about 5.8">t</th>
                          <th className="px-2 py-2 text-left" title="Largest backtest fall from a peak; FTMO closes an account at 10 %">Max DD</th>
                          <th className="px-2 py-2 text-left">Approved</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-white/5">
                        {bestPlan.pairs.map((p) => {
                          const live = status?.active_pairs?.[p.symbol];
                          return (
                            <tr key={p.symbol}>
                              <td className="px-2 py-2 text-white font-medium">
                                {p.symbol}
                                {isRunning && live && <span className="ml-2 text-[10px] text-emerald-400">live</span>}
                              </td>
                              <td className="px-2 py-2 text-gray-200">{p.strategy}</td>
                              <td className="px-2 py-2 text-gray-300">{p.trades}</td>
                              <td className="px-2 py-2 text-emerald-400">+{formatFixed(p.gain_per_trade_pct, 3)} %</td>
                              <td className={`px-2 py-2 ${p.t >= 2 ? "text-emerald-400" : "text-gray-300"}`}>{formatFixed(p.t, 2)}</td>
                              <td className={`px-2 py-2 ${(p.max_drawdown_pct ?? 0) >= 10 ? "text-red-400" : "text-gray-300"}`}>
                                {formatFixed(p.max_drawdown_pct, 1)} %
                              </td>
                              <td className={`px-2 py-2 ${p.approved ? "text-emerald-400" : "text-gray-500"}`}>{p.approved ? "yes" : "no"}</td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                  {bestPlan.without?.length > 0 && (
                    <p className="text-xs text-gray-500">Not traded: {bestPlan.without.join(", ")}</p>
                  )}
                  <div className="p-3 bg-yellow-500/10 border border-yellow-500/20 rounded-lg text-yellow-300 text-xs leading-relaxed">
                    A backtest gain picked after the fact is no proof: the validation approved none of these pairs.
                    With DRY_RUN=false the validation gate refuses every unapproved signal: this mode only places
                    orders on a demo account. Test it first in Paper Trading → Best per symbol.
                  </div>
                  <div className="flex items-center gap-3">
                    <Button
                      onClick={startBestPerSymbol}
                      disabled={isRunning || starting || stopping || !bestPlan.pairs.length}
                      className="bg-gradient-to-r from-amber-500 to-orange-500 hover:from-amber-600 hover:to-orange-600 text-white"
                      data-testid="start-best-per-symbol-btn"
                    >
                      <Play className="w-4 h-4 mr-2" />
                      {starting ? "Starting..." : `Start live with these ${bestPlan.pairs.length} symbols`}
                    </Button>
                    <button onClick={loadBestPlan} className="p-2 text-gray-400 hover:text-white hover:bg-white/5 rounded-lg">
                      <RefreshCw className="w-4 h-4" />
                    </button>
                    {isRunning && <span className="text-xs text-gray-400">Stop the current run to switch.</span>}
                  </div>
                </div>
              )}
            </CardContent>
          </Card>

          {/* Forex Pairs Configuration */}
          <Card className="bg-white/5 border-white/10 backdrop-blur-sm" data-testid="pairs-card">
            <CardHeader>
              <CardTitle className="text-white">Forex Pairs Configuration</CardTitle>
              <CardDescription className="text-gray-400">
                Select multiple forex pairs to trade simultaneously
              </CardDescription>
            </CardHeader>
            <CardContent>
              <div className="space-y-4">
                {/* Selected Pairs */}
                <div>
                  <Label className="text-gray-300 mb-2 block">Selected Pairs ({enabledPairs.length})</Label>
                  <div className="flex flex-wrap gap-2">
                    {enabledPairs.map((pair) => (
                      <div
                        key={pair}
                        className="flex items-center gap-2 px-3 py-2 bg-emerald-500/10 border border-emerald-500/30 rounded-lg"
                      >
                        <span className="text-emerald-300 font-medium">{pair}</span>
                        <button
                          onClick={() => removePair(pair)}
                          disabled={isRunning || enabledPairs.length === 1}
                          className="text-gray-400 hover:text-red-400 disabled:opacity-50 disabled:cursor-not-allowed"
                        >
                          <X className="w-4 h-4" />
                        </button>
                      </div>
                    ))}
                  </div>
                </div>

                {/* Add New Pair */}
                <div>
                  <Label className="text-gray-300 mb-2 block">Add Pair</Label>
                  <div className="flex gap-2">
                    <Select
                      value=""
                      onValueChange={(value) => {
                        if (value) {
                          addPair(value);
                        }
                      }}
                      disabled={isRunning}
                    >
                      <SelectTrigger className="bg-white/5 border-white/10 text-white flex-1">
                        <SelectValue placeholder="Select a pair to add" />
                      </SelectTrigger>
                      <SelectContent className="bg-[#1a2236] border-white/10 text-white">
                        {availablePairs
                          .filter(pair => !enabledPairs.includes(pair))
                          .map((pair) => (
                            <SelectItem key={pair} value={pair} className="text-white hover:bg-white/10">
                              {pair}
                            </SelectItem>
                          ))}
                      </SelectContent>
                    </Select>
                  </div>
                </div>
              </div>
            </CardContent>
          </Card>

          {/* Strategy Controls - Matching UI */}
          <Card className="bg-white/5 border-white/10 backdrop-blur-sm" data-testid="strategy-toggles-card">
            <CardHeader>
              <CardTitle className="text-white">Strategy Controls</CardTitle>
              <CardDescription className="text-gray-400">
                Only one strategy can be activated at a time
              </CardDescription>
            </CardHeader>
            <CardContent>
              <div className="space-y-4">
                {/* Active Strategy */}
                <div>
                  <Label className="text-gray-300 mb-2 block">Active Strategy</Label>
                  {(() => {
                    const activeStrategy = Object.entries(enabledStrategies).find(([_, enabled]) => enabled);
                    return activeStrategy ? (
                      <div className="flex items-center gap-2 px-3 py-2 bg-emerald-500/10 border border-emerald-500/30 rounded-lg w-fit">
                        <Badge className="bg-emerald-500/20 text-emerald-400 border-emerald-500/30">
                          ACTIVE
                        </Badge>
                        <span className="text-emerald-300 font-medium">{activeStrategy[0].replace(/_/g, ' ')}</span>
                      </div>
                    ) : (
                      <div className="px-3 py-2 bg-gray-500/10 border border-gray-500/30 rounded-lg w-fit">
                        <span className="text-gray-400">No strategy activated</span>
                      </div>
                    );
                  })()}
                </div>

                {/* Select Strategy Dropdown */}
                <div>
                  <Label className="text-gray-300 mb-2 block">Select Strategy</Label>
                  <Select
                    value={Object.entries(enabledStrategies).find(([_, enabled]) => enabled)?.[0] || "none"}
                    onValueChange={async (value) => {
                      if (value === "none") {
                        // Disable all strategies
                        const newStrategies = Object.fromEntries(
                          liveStrategyNames.map(key => [key, false])
                        );
                        setEnabledStrategies(newStrategies);
                        try {
                          await axios.post(`${API}/live/strategies`, {
                            enabled_strategies: newStrategies
                          });
                          toast.success("All strategies disabled");
                        } catch (error) {
                          console.error("Error saving strategies:", error);
                          toast.error("Failed to save strategies");
                        }
                      } else {
                        // Enable only the selected strategy, disable all others
                        const newStrategies = Object.fromEntries(
                          liveStrategyNames.map(key => [key, key === value])
                        );
                        setEnabledStrategies(newStrategies);
                        try {
                          await axios.post(`${API}/live/strategies`, {
                            enabled_strategies: newStrategies
                          });
                          toast.success(`Strategy "${value.replace(/_/g, ' ')}" activated`);
                        } catch (error) {
                          console.error("Error saving strategies:", error);
                          toast.error("Failed to save strategies");
                        }
                      }
                    }}
                    disabled={isRunning}
                  >
                    <SelectTrigger className="bg-white/5 border-white/10 text-white">
                      <SelectValue placeholder="Select a strategy" />
                    </SelectTrigger>
                    <SelectContent className="bg-[#1a2236] border-white/10 text-white">
                      <SelectItem value="none" className="text-gray-400 hover:bg-white/10">
                        None (Disable all)
                      </SelectItem>
                      {liveStrategyNames.map((strategy) => (
                        <SelectItem key={strategy} value={strategy} className="text-white hover:bg-white/10">
                          {strategy.replace(/_/g, ' ')}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>
              </div>
            </CardContent>
          </Card>
        </div>
      </div>

      {/* Real-Time Monitoring Metrics */}
      {monitoringMetrics && (
        <Card className="bg-gradient-to-br from-purple-500/10 to-blue-500/10 border-purple-500/30 backdrop-blur-sm">
          <CardHeader>
            <CardTitle className="text-white flex items-center gap-2">
              <BarChart3 className="w-5 h-5 text-purple-400" />
              Real-Time Monitoring
            </CardTitle>
            <CardDescription className="text-gray-400">
              Ultra-fast metrics (latency: {formatFixed(monitoringMetrics.performance?.update_latency_ms, 2, "0.00")}ms)
            </CardDescription>
          </CardHeader>
          <CardContent>
            <div className="grid grid-cols-1 md:grid-cols-3 gap-4 mb-4">
              <div className="p-4 bg-white/5 rounded-lg border border-white/10">
                <p className="text-xs text-gray-400 mb-1">Total Positions</p>
                <p className="text-2xl font-bold text-white">{monitoringMetrics.positions?.total || 0}</p>
                <p className="text-xs text-gray-500 mt-1">Volume: {formatFixed(monitoringMetrics.positions?.total_volume, 2, "0.00")}</p>
              </div>
              <div className="p-4 bg-white/5 rounded-lg border border-white/10">
                <p className="text-xs text-gray-400 mb-1">Total P&L</p>
                <p className={`text-2xl font-bold ${(monitoringMetrics.positions?.total_profit || 0) >= 0 ? 'text-emerald-400' : 'text-red-400'
                  }`}>
                  ${formatFixed(monitoringMetrics.positions?.total_profit, 2, "0.00")}
                </p>
                <p className="text-xs text-gray-500 mt-1">
                  At Risk: {monitoringMetrics.positions?.at_risk || 0}
                </p>
              </div>
              <div className="p-4 bg-white/5 rounded-lg border border-white/10">
                <p className="text-xs text-gray-400 mb-1">Win Rate</p>
                <p className="text-2xl font-bold text-blue-400">
                  {formatFixed(monitoringMetrics.statistics?.win_rate, 1, "0.0")}%
                </p>
                <p className="text-xs text-gray-500 mt-1">
                  {monitoringMetrics.statistics?.winning}W / {monitoringMetrics.statistics?.losing}L
                </p>
              </div>
            </div>

            {/* Alerts */}
            {(slAlerts.length > 0 || tpAlerts.length > 0) && (
              <div className="space-y-2">
                {slAlerts.length > 0 && (
                  <div className="p-3 bg-red-500/10 border border-red-500/30 rounded-lg">
                    <div className="flex items-center gap-2 mb-2">
                      <AlertTriangle className="w-4 h-4 text-red-400" />
                      <p className="text-sm font-semibold text-red-400">
                        {slAlerts.length} recent stop-loss exit(s)
                      </p>
                    </div>
                    {slAlerts.slice(0, 3).map((alert, idx) => (
                      <p key={idx} className="text-xs text-gray-400 ml-6">
                        {alert.symbol} (${formatFixed(alert.profit, 2, "0.00")})
                      </p>
                    ))}
                  </div>
                )}
                {tpAlerts.length > 0 && (
                  <div className="p-3 bg-emerald-500/10 border border-emerald-500/30 rounded-lg">
                    <div className="flex items-center gap-2 mb-2">
                      <TrendingUp className="w-4 h-4 text-emerald-400" />
                      <p className="text-sm font-semibold text-emerald-400">
                        {tpAlerts.length} recent take-profit exit(s)
                      </p>
                    </div>
                    {tpAlerts.slice(0, 3).map((alert, idx) => (
                      <p key={idx} className="text-xs text-gray-400 ml-6">
                        {alert.symbol} (${formatFixed(alert.profit, 2, "0.00")})
                      </p>
                    ))}
                  </div>
                )}
              </div>
            )}
          </CardContent>
        </Card>
      )}

      {/* Open Positions */}
      <Card className="bg-white/5 border-white/10 backdrop-blur-sm" data-testid="positions-card">
        <CardHeader>
          <CardTitle className="text-white">Open Positions</CardTitle>
          <CardDescription className="text-gray-400">Currently active trades across all strategies</CardDescription>
        </CardHeader>
        <CardContent>
          {positionsLoading ? (
            <div className="space-y-3">
              {Array.from({ length: 2 }).map((_, index) => (
                <div key={index} className="p-4 bg-white/5 rounded-lg border border-white/10">
                  <div className="flex items-center justify-between">
                    <div className="flex-1">
                      <Skeleton className="h-5 w-24 bg-white/10 mb-2" />
                      <Skeleton className="h-4 w-32 bg-white/10" />
                    </div>
                    <div className="flex items-center gap-6">
                      <div className="text-center">
                        <Skeleton className="h-3 w-12 bg-white/10 mb-1" />
                        <Skeleton className="h-4 w-16 bg-white/10" />
                      </div>
                      <div className="text-center">
                        <Skeleton className="h-3 w-12 bg-white/10 mb-1" />
                        <Skeleton className="h-4 w-16 bg-white/10" />
                      </div>
                      <div className="text-center">
                        <Skeleton className="h-3 w-12 bg-white/10 mb-1" />
                        <Skeleton className="h-6 w-20 bg-white/10" />
                      </div>
                    </div>
                  </div>
                </div>
              ))}
            </div>
          ) : positions.length === 0 ? (
            <div className="text-center py-12">
              <Activity className="w-12 h-12 text-gray-500 mx-auto mb-4" />
              <p className="text-gray-400">No open positions. Strategies are monitoring the market.</p>
            </div>
          ) : (
            <div className="space-y-3">
              {positions.map((pos, index) => (
                <div key={pos.ticket || pos.id || `pos-${index}`} className="p-4 bg-white/5 rounded-lg border border-white/10" data-testid={`position-row-${index}`}>
                  <div className="flex items-center justify-between">
                    <div>
                      <h4 className="text-white font-semibold">{pos.symbol}</h4>
                      <p className="text-sm text-gray-400">{pos.strategy} • {pos.type}</p>
                    </div>
                    <div className="flex items-center gap-6">
                      <div className="text-center">
                        <p className="text-xs text-gray-400">Entry</p>
                        <p className="text-sm font-bold text-white">{pos.entry_price}</p>
                      </div>
                      <div className="text-center">
                        <p className="text-xs text-gray-400">Current</p>
                        <p className="text-sm font-bold text-white">{pos.current_price}</p>
                      </div>
                      <div className="text-center">
                        <p className="text-xs text-gray-400">P&L</p>
                        <p className={`text-lg font-bold ${pos.pnl >= 0 ? 'text-emerald-400' : 'text-red-400'
                          }`}>
                          ${formatFixed(pos.pnl, 2, "0.00")}
                        </p>
                      </div>
                    </div>
                  </div>
                </div>
              ))}
            </div>
          )}
        </CardContent>
      </Card>

      {/* Executed Trades */}
      <Card className="bg-white/5 border-white/10 backdrop-blur-sm" data-testid="executed-trades-card">
        <CardHeader>
          <div className="flex items-center justify-between">
            <div>
              <CardTitle className="text-white">Executed Trades</CardTitle>
              <CardDescription className="text-gray-400">Trades the strategies executed on MT5 (open and closed), not the signals</CardDescription>
            </div>
            <Button onClick={loadExecutedTrades} disabled={executedLoading} variant="outline" size="sm"
              className="border-white/20 text-white hover:bg-white/10">
              <RefreshCw className={`w-4 h-4 mr-2 ${executedLoading ? "animate-spin" : ""}`} />
              Refresh
            </Button>
          </div>
        </CardHeader>
        <CardContent>
          <ExecutedTradesTable trades={executedTrades} loading={executedLoading} />
        </CardContent>
      </Card>

      {/* Signal Debugging & Logs */}
      <Card className="bg-white/5 border-white/10 backdrop-blur-sm" data-testid="signal-logs-card">
        <CardHeader>
          <div className="flex items-center justify-between">
            <div>
              <CardTitle className="text-white flex items-center gap-2">
                <Bug className="w-5 h-5" />
                Signal Debugging & Logs
              </CardTitle>
              <CardDescription className="text-gray-400">
                Monitor all signals generated by strategies and understand why trades are or aren't executed
              </CardDescription>
            </div>
            <Button
              onClick={() => {
                fetchSignalLogs();
                fetchSignalStats();
              }}
              variant="outline"
              size="sm"
              className="text-white border-white/20 hover:bg-white/10"
            >
              <RefreshCw className="w-4 h-4 mr-2" />
              Refresh
            </Button>
          </div>
        </CardHeader>
        <CardContent>
          <Tabs defaultValue="stats" className="w-full">
            <TabsList className="grid w-full grid-cols-2 mb-6">
              <TabsTrigger value="stats">
                <BarChart3 className="w-4 h-4 mr-2" />
                Statistics
              </TabsTrigger>
              <TabsTrigger value="logs">
                <Filter className="w-4 h-4 mr-2" />
                Signal Logs
              </TabsTrigger>
            </TabsList>

            <TabsContent value="stats" className="space-y-4">
              {signalStats ? (
                <>
                  <div className="grid grid-cols-1 md:grid-cols-4 gap-4">
                    <Card className="bg-white/5 border-white/10">
                      <CardContent className="p-4">
                        <p className="text-sm text-gray-400">Total Signals</p>
                        <p className="text-2xl font-bold text-white mt-1">{signalStats.total_signals ?? 0}</p>
                        <p className="text-xs text-gray-500 mt-1">Last {signalStats.time_range_hours ?? 24}h</p>
                      </CardContent>
                    </Card>
                    <Card className="bg-white/5 border-white/10">
                      <CardContent className="p-4">
                        <p className="text-sm text-gray-400">Execution Rate</p>
                        <p className="text-2xl font-bold text-emerald-400 mt-1">
                          {formatFixed(signalStats.by_execution?.execution_rate, 1, "0.0")}%
                        </p>
                        <p className="text-xs text-gray-500 mt-1">
                          {signalStats.by_execution?.executed ?? 0} / {signalStats.total_signals ?? 0} executed
                        </p>
                      </CardContent>
                    </Card>
                    <Card className="bg-white/5 border-white/10">
                      <CardContent className="p-4">
                        <p className="text-sm text-gray-400">BUY Signals</p>
                        <p className="text-2xl font-bold text-emerald-400 mt-1">{signalStats.by_signal_type?.BUY ?? 0}</p>
                      </CardContent>
                    </Card>
                    <Card className="bg-white/5 border-white/10">
                      <CardContent className="p-4">
                        <p className="text-sm text-gray-400">SELL Signals</p>
                        <p className="text-2xl font-bold text-red-400 mt-1">{signalStats.by_signal_type?.SELL ?? 0}</p>
                      </CardContent>
                    </Card>
                  </div>

                  <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                    <Card className="bg-white/5 border-white/10">
                      <CardHeader>
                        <CardTitle className="text-white text-lg">Signals by Strategy</CardTitle>
                      </CardHeader>
                      <CardContent>
                        <div className="space-y-2">
                          {(signalStats.by_strategy || []).map((item, idx) => (
                            <div key={idx} className="flex items-center justify-between p-2 bg-white/5 rounded">
                              <span className="text-white">{item.strategy}</span>
                              <Badge variant="outline" className="text-emerald-400 border-emerald-400/30">
                                {item.count}
                              </Badge>
                            </div>
                          ))}
                        </div>
                      </CardContent>
                    </Card>

                    <Card className="bg-white/5 border-white/10">
                      <CardHeader>
                        <CardTitle className="text-white text-lg">Non-Execution Reasons</CardTitle>
                      </CardHeader>
                      <CardContent>
                        <div className="space-y-2">
                          {(signalStats.non_execution_reasons || []).length > 0 ? (
                            (signalStats.non_execution_reasons || []).map((item, idx) => (
                              <div key={idx} className="p-2 bg-white/5 rounded">
                                <div className="flex items-center justify-between mb-1">
                                  <Badge variant="outline" className="text-red-400 border-red-400/30">
                                    {item.count}x
                                  </Badge>
                                </div>
                                <p className="text-xs text-gray-400">{item.reason}</p>
                              </div>
                            ))
                          ) : (
                            <p className="text-gray-400 text-sm">No non-execution reasons found</p>
                          )}
                        </div>
                      </CardContent>
                    </Card>
                  </div>
                </>
              ) : (
                <div className="text-center py-8">
                  <Activity className="w-12 h-12 text-gray-500 mx-auto mb-4 animate-pulse" />
                  <p className="text-gray-400">Loading statistics...</p>
                </div>
              )}
            </TabsContent>

            <TabsContent value="logs" className="space-y-4">
              {/* Filters */}
              <Card className="bg-white/5 border-white/10">
                <CardHeader>
                  <CardTitle className="text-white text-lg">Filters</CardTitle>
                </CardHeader>
                <CardContent>
                  <div className="grid grid-cols-1 md:grid-cols-4 gap-4">
                    <div>
                      <Label className="text-gray-300">Strategy</Label>
                      <Select
                        value={signalFilters.strategy_name || "all"}
                        onValueChange={(value) => setSignalFilters({ ...signalFilters, strategy_name: value === "all" ? "" : value })}
                      >
                        <SelectTrigger className="bg-white/5 border-white/10 text-white">
                          <SelectValue />
                        </SelectTrigger>
                        <SelectContent className="bg-[#1a2236] border-white/10 text-white">
                          <SelectItem value="all">All Strategies</SelectItem>
                          {liveStrategyNames.map((strat) => (
                            <SelectItem key={strat} value={strat}>{strat}</SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                    </div>
                    <div>
                      <Label className="text-gray-300">Symbol</Label>
                      <Select
                        value={signalFilters.symbol || "all"}
                        onValueChange={(value) => setSignalFilters({ ...signalFilters, symbol: value === "all" ? "" : value })}
                      >
                        <SelectTrigger className="bg-white/5 border-white/10 text-white">
                          <SelectValue />
                        </SelectTrigger>
                        <SelectContent className="bg-[#1a2236] border-white/10 text-white">
                          <SelectItem value="all">All Symbols</SelectItem>
                          {availablePairs.map((pair) => (
                            <SelectItem key={pair} value={pair}>{pair}</SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                    </div>
                    <div>
                      <Label className="text-gray-300">Signal</Label>
                      <Select
                        value={signalFilters.signal || "all"}
                        onValueChange={(value) => setSignalFilters({ ...signalFilters, signal: value === "all" ? "" : value })}
                      >
                        <SelectTrigger className="bg-white/5 border-white/10 text-white">
                          <SelectValue />
                        </SelectTrigger>
                        <SelectContent className="bg-[#1a2236] border-white/10 text-white">
                          <SelectItem value="all">All Signals</SelectItem>
                          <SelectItem value="BUY">BUY</SelectItem>
                          <SelectItem value="SELL">SELL</SelectItem>
                          <SelectItem value="HOLD">HOLD</SelectItem>
                        </SelectContent>
                      </Select>
                    </div>
                    <div>
                      <Label className="text-gray-300">Time Range</Label>
                      <Select
                        value={signalFilters.hours.toString()}
                        onValueChange={(value) => setSignalFilters({ ...signalFilters, hours: parseInt(value) })}
                      >
                        <SelectTrigger className="bg-white/5 border-white/10 text-white">
                          <SelectValue />
                        </SelectTrigger>
                        <SelectContent className="bg-[#1a2236] border-white/10 text-white">
                          <SelectItem value="1">Last Hour</SelectItem>
                          <SelectItem value="6">Last 6 Hours</SelectItem>
                          <SelectItem value="24">Last 24 Hours</SelectItem>
                          <SelectItem value="48">Last 48 Hours</SelectItem>
                          <SelectItem value="168">Last Week</SelectItem>
                        </SelectContent>
                      </Select>
                    </div>
                  </div>
                </CardContent>
              </Card>

              {/* Logs Table */}
              <Card className="bg-white/5 border-white/10">
                <CardHeader>
                  <CardTitle className="text-white text-lg">Signal Logs ({signalLogs.length})</CardTitle>
                </CardHeader>
                <CardContent>
                  {signalLogsLoading ? (
                    <div className="space-y-2">
                      {Array.from({ length: 5 }).map((_, index) => (
                        <div key={index} className="flex gap-2 p-2">
                          <Skeleton className="h-5 w-14 bg-white/10" />
                          <Skeleton className="h-5 w-20 bg-white/10" />
                          <Skeleton className="h-5 w-32 bg-white/10 flex-1" />
                          <Skeleton className="h-5 w-16 bg-white/10" />
                          <Skeleton className="h-5 w-20 bg-white/10" />
                          <Skeleton className="h-5 w-24 bg-white/10" />
                        </div>
                      ))}
                    </div>
                  ) : signalLogs.length === 0 ? (
                    <div className="text-center py-8">
                      <Activity className="w-12 h-12 text-gray-500 mx-auto mb-4" />
                      <p className="text-gray-400">No signal logs found for the selected filters</p>
                    </div>
                  ) : (
                    <SignalLogsTable logs={signalLogs} sortConfig={sortConfig} setSortConfig={setSortConfig} formatFixed={formatFixed} formatMixedValue={formatMixedValue} />
                  )}
                </CardContent>
              </Card>
            </TabsContent>
          </Tabs>
        </CardContent>
      </Card>
    </div>
  );
};

// ── Signal Logs Table with sortable columns ──────────────────────────────────
const COLUMNS = [
  { key: "signal",        label: "Signal"    },
  { key: "symbol",        label: "Symbole"   },
  { key: "strategy_name", label: "Stratégie" },
  { key: "timeframe",     label: "TF"        },
  { key: "current_price", label: "Prix"      },
  { key: "status",        label: "Statut"    },
  { key: "timestamp",     label: "Heure"     },
];

function signalStatus(log) {
  if (log.signal_executed) return "executed";
  if (log.almost_executed) return "almost";
  return "not_executed";
}

const SignalLogsTable = ({ logs, sortConfig, setSortConfig, formatFixed, formatMixedValue }) => {
  const handleSort = (key) => {
    setSortConfig(prev =>
      prev.key === key
        ? { key, dir: prev.dir === "asc" ? "desc" : "asc" }
        : { key, dir: "desc" }
    );
  };

  const sorted = [...logs].sort((a, b) => {
    let valA, valB;
    if (sortConfig.key === "status") {
      const order = { executed: 0, almost: 1, not_executed: 2 };
      valA = order[signalStatus(a)];
      valB = order[signalStatus(b)];
    } else if (sortConfig.key === "timestamp") {
      valA = new Date(a.timestamp || 0).getTime();
      valB = new Date(b.timestamp || 0).getTime();
    } else {
      valA = (a[sortConfig.key] ?? "").toString().toLowerCase();
      valB = (b[sortConfig.key] ?? "").toString().toLowerCase();
    }
    if (valA < valB) return sortConfig.dir === "asc" ? -1 : 1;
    if (valA > valB) return sortConfig.dir === "asc" ? 1 : -1;
    return 0;
  });

  const SortIcon = ({ col }) => {
    if (sortConfig.key !== col) return <ChevronDown className="w-3 h-3 text-gray-600 ml-1" />;
    return sortConfig.dir === "asc"
      ? <ChevronUp className="w-3 h-3 text-gray-300 ml-1" />
      : <ChevronDown className="w-3 h-3 text-gray-300 ml-1" />;
  };

  return (
    <div className="overflow-auto max-h-[520px]">
      <table className="w-full text-sm border-collapse">
        <thead className="sticky top-0 bg-[#0f1629] z-10">
          <tr>
            {COLUMNS.map(col => (
              <th
                key={col.key}
                onClick={() => handleSort(col.key)}
                className="text-left px-3 py-2 text-gray-400 font-semibold cursor-pointer hover:text-white select-none border-b border-white/10 whitespace-nowrap"
              >
                <span className="inline-flex items-center">
                  {col.label}
                  <SortIcon col={col.key} />
                </span>
              </th>
            ))}
            <th className="text-left px-3 py-2 text-gray-400 font-semibold border-b border-white/10">Raison</th>
          </tr>
        </thead>
        <tbody>
          {sorted.map((log, idx) => {
            const status = signalStatus(log);
            const rowClass = status === "executed"
              ? "bg-emerald-500/5 hover:bg-emerald-500/10"
              : status === "almost"
                ? "bg-amber-500/5 hover:bg-amber-500/10"
                : log.signal === "HOLD"
                  ? "bg-blue-500/5 hover:bg-blue-500/10"
                  : "bg-red-500/5 hover:bg-red-500/10";
            return (
              <tr key={log._id || `${log.timestamp}-${log.strategy_name}-${idx}`} className={`border-b border-white/5 transition-colors ${rowClass}`}>
                {/* Signal */}
                <td className="px-3 py-2 whitespace-nowrap">
                  <span className={`px-2 py-0.5 rounded text-xs font-bold border ${
                    log.signal === "BUY"
                      ? "text-emerald-400 border-emerald-400/30 bg-emerald-400/10"
                      : log.signal === "SELL"
                        ? "text-red-400 border-red-400/30 bg-red-400/10"
                        : "text-blue-400 border-blue-400/30 bg-blue-400/10"
                  }`}>
                    {log.signal || "N/A"}
                  </span>
                </td>
                {/* Symbole */}
                <td className="px-3 py-2 whitespace-nowrap text-white font-semibold">
                  {log.symbol || "N/A"}
                </td>
                {/* Stratégie */}
                <td className="px-3 py-2 text-gray-300 max-w-[160px] truncate" title={log.strategy_name}>
                  {log.strategy_name || "—"}
                </td>
                {/* TF */}
                <td className="px-3 py-2 whitespace-nowrap text-gray-400">
                  {log.timeframe || "—"}
                </td>
                {/* Prix */}
                <td className="px-3 py-2 whitespace-nowrap text-white font-mono text-xs">
                  {formatFixed(log.current_price, 5)}
                </td>
                {/* Statut */}
                <td className="px-3 py-2 whitespace-nowrap">
                  {status === "executed" ? (
                    <span className="px-2 py-0.5 rounded text-xs font-semibold bg-emerald-500/20 text-emerald-400 border border-emerald-500/30">
                      Exécuté
                    </span>
                  ) : status === "almost" ? (
                    <span className="px-2 py-0.5 rounded text-xs font-semibold bg-amber-500/20 text-amber-400 border border-amber-500/30">
                      Presque
                    </span>
                  ) : log.signal === "HOLD" ? (
                    <span className="px-2 py-0.5 rounded text-xs font-semibold bg-blue-500/20 text-blue-400 border border-blue-500/30">
                      HOLD
                    </span>
                  ) : (
                    <span className="px-2 py-0.5 rounded text-xs font-semibold bg-red-500/20 text-red-400 border border-red-500/30">
                      Rejeté
                    </span>
                  )}
                </td>
                {/* Heure */}
                <td className="px-3 py-2 whitespace-nowrap text-gray-500 text-xs">
                  {log.timestamp ? new Date(log.timestamp).toLocaleString("fr-FR", {
                    day: "2-digit", month: "2-digit",
                    hour: "2-digit", minute: "2-digit", second: "2-digit"
                  }) : "N/A"}
                </td>
                {/* Raison */}
                <td className="px-3 py-2 text-gray-400 text-xs max-w-[260px]">
                  <span className="block truncate" title={log.reason}>{log.reason || "—"}</span>
                  {log.error_message && (
                    <span className="block text-red-400 truncate text-[10px]" title={log.error_message}>
                      ⚠ {log.error_message}
                    </span>
                  )}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
};

export default LiveTrading;
