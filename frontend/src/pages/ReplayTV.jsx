import React, { useState, useEffect } from "react";
import axios from "axios";
import { Play, Filter, TrendingUp, TrendingDown, Eye, ChevronDown, ChevronUp } from "lucide-react";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import { toast } from "sonner";
import TradingChart from "@/components/TradingChart";
import MetricsPanel from "@/components/MetricsPanel";
import { replayMode } from "../replayMode.js";

const BACKEND_URL = process.env.REACT_APP_BACKEND_URL;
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

const ReplayTV = () => {
  const [signalLogs, setSignalLogs] = useState([]);
  const [selectedLog, setSelectedLog] = useState(null);
  const [loading, setLoading] = useState(true);
  const [filters, setFilters] = useState({
    execution_status: "all",
    symbol: "all",
    strategy: "all",
    signal_type: "all",
    hours: 720  // Default to 30 days to show historical executed trades
  });
  const [availableSymbols, setAvailableSymbols] = useState([]);
  const [availableStrategies, setAvailableStrategies] = useState([]);
  const [registeredStrategies, setRegisteredStrategies] = useState([]);
  const [executedExpanded, setExecutedExpanded] = useState(true);
  const [almostExecutedExpanded, setAlmostExecutedExpanded] = useState(true);
  const [notExecutedExpanded, setNotExecutedExpanded] = useState(true);

  // Paper/Live mode filter (global state — persists across re-renders, NOT in localStorage)
  const [modeFilter, setModeFilter] = useState('ALL');

  // Subscribe to global replayMode changes
  useEffect(() => {
    setModeFilter(replayMode.get());
    const unsub = replayMode.subscribe((val) => setModeFilter(val));
    return unsub;
  }, []);

  useEffect(() => {
    fetchSignalLogs();
  }, [filters, modeFilter]);

  useEffect(() => {
    fetchRegisteredStrategies();
    fetchAvailableFilters();
  }, []);

  const handleModeChange = (mode) => {
    replayMode.set(mode);
    setModeFilter(mode);
  };

  const fetchRegisteredStrategies = async () => {
    try {
      const response = await axios.get(`${API}/strategies`);
      const names = Array.isArray(response.data)
        ? response.data
            .map((s) => s?.name)
            .filter((n) => typeof n === "string" && n.trim() !== "")
        : [];
      setRegisteredStrategies(names);
    } catch (error) {
      console.error("Error fetching registered strategies:", error);
    }
  };

  const fetchSignalLogs = async () => {
    setLoading(true);
    try {
      // Always fetch executed trades separately with no time limit (hours=0)
      // so they never disappear even after TP/SL
      const executedParams = new URLSearchParams();
      if (filters.symbol && filters.symbol !== "all") executedParams.append("symbol", filters.symbol);
      if (filters.strategy && filters.strategy !== "all") executedParams.append("strategy_name", filters.strategy);
      if (filters.signal_type && filters.signal_type !== "all") executedParams.append("signal", filters.signal_type);
      executedParams.append("executed", "true");
      executedParams.append("hours", "0");  // all time — never miss a closed trade
      executedParams.append("limit", "500");

      // Fetch non-executed signals within the selected time window
      const nonExecParams = new URLSearchParams();
      if (filters.symbol && filters.symbol !== "all") nonExecParams.append("symbol", filters.symbol);
      if (filters.strategy && filters.strategy !== "all") nonExecParams.append("strategy_name", filters.strategy);
      if (filters.signal_type && filters.signal_type !== "all") nonExecParams.append("signal", filters.signal_type);
      nonExecParams.append("executed", "false");
      if (filters.hours > 0) nonExecParams.append("hours", filters.hours);
      nonExecParams.append("limit", "500");

      let logs = [];

      if (filters.execution_status === "executed") {
        const res = await axios.get(`${API}/live/signal-logs?${executedParams.toString()}`);
        logs = res.data.logs || [];
      } else if (filters.execution_status === "not_executed") {
        const res = await axios.get(`${API}/live/signal-logs?${nonExecParams.toString()}`);
        logs = res.data.logs || [];
      } else {
        // Fetch both live AND paper signals, then apply modeFilter client-side
      let liveLogs = [];
      let paperLogs = [];

      if (modeFilter === 'ALL' || modeFilter === 'LIVE') {
        const [execRes, nonExecRes] = await Promise.all([
          axios.get(`${API}/live/signal-logs?${executedParams.toString()}`),
          axios.get(`${API}/live/signal-logs?${nonExecParams.toString()}`)
        ]);
        const execL = execRes.data.logs || [];
        const nonExecL = nonExecRes.data.logs || [];
        liveLogs = [...execL, ...nonExecL].sort((a, b) => new Date(b.timestamp) - new Date(a.timestamp));
      }

      if (modeFilter === 'ALL' || modeFilter === 'PAPER') {
        try {
          // Paper signals: account_id required, no executed filter
          // Get first paper account_id from localStorage or use default
          const paperAccounts = JSON.parse(localStorage.getItem('paper_accounts') || '[]');
          const accountId = paperAccounts[0]?.id || 'default_paper_account';

          const paperParams = new URLSearchParams();
          if (filters.symbol && filters.symbol !== "all") paperParams.append("symbol_filter", filters.symbol);
          if (filters.strategy && filters.strategy !== "all") paperParams.append("strategy", filters.strategy);
          if (filters.signal_type && filters.signal_type !== "all") paperParams.append("signal_filter", filters.signal_type);
          paperParams.append("account_id", accountId);
          paperParams.append("hours", filters.hours > 0 ? filters.hours : "0");
          paperParams.append("limit", "500");

          const res = await axios.get(`${API}/paper/signals?${paperParams.toString()}`);
          paperLogs = res.data.logs || [];
        } catch {
          // paper endpoint may not be available
        }
      }

      logs = [...liveLogs, ...paperLogs].sort((a, b) => new Date(b.timestamp) - new Date(a.timestamp));
      }

      setSignalLogs(logs);

      // Auto-select first log if none selected
      if (!selectedLog && logs.length > 0) {
        setSelectedLog(logs[0]);
      }
    } catch (error) {
      console.error("Error fetching signal logs:", error);
      toast.error("Failed to load signal logs");
    } finally {
      setLoading(false);
    }
  };

  const fetchAvailableFilters = async () => {
    try {
      const response = await axios.get(`${API}/live/signal-logs?hours=168&limit=1000`);
      const logs = response.data.logs || [];
      
      const symbols = [...new Set(logs.map(log => log.symbol))]
        .filter(s => s && typeof s === 'string' && s.trim() !== '');
      const strategies = [
        ...new Set([
          ...registeredStrategies,
          ...logs.map((log) => log.strategy_name),
        ]),
      ].filter((s) => s && typeof s === 'string' && s.trim() !== '');
      
      setAvailableSymbols(symbols);
      setAvailableStrategies(strategies);
    } catch (error) {
      console.error("Error fetching filters:", error);
    }
  };

  const selectSignal = (log) => {
    setSelectedLog(log);
  };

  // Group logs by execution status
  const groupedLogs = {
    executed: signalLogs.filter(log => log.signal_executed),
    almost_executed: signalLogs.filter(log => !log.signal_executed && log.almost_executed),
    not_executed: signalLogs.filter(log => !log.signal_executed && !log.almost_executed)
  };

  // Mode filter buttons (PAPER / LIVE / ALL) using global replayMode
  const handleModeChange = (mode) => {
    replayMode.set(mode);
    setModeFilter(mode);
  };

  return (
    <div className="h-screen flex flex-col overflow-hidden">
      {/* Header */}
      <div className="p-6 border-b border-white/10 bg-[#0f1629]">
        <h1 className="text-3xl font-bold text-white" style={{ fontFamily: 'Space Grotesk, sans-serif' }}>
          Replay TV
        </h1>
        <p className="text-gray-400 text-sm mt-1" style={{ fontFamily: 'Inter, sans-serif' }}>
          Visual analysis of trading signals with TradingView charts
        </p>
      </div>

      {/* Performance Metrics Bar */}
      <div className="px-6 py-2 border-b border-white/10 bg-[#0a0e27]">
        <MetricsPanel />
      </div>

      {/* Paper/Live/All Toggle */}
      <div className="px-6 py-2 border-b border-white/10 bg-[#0a0e27] flex items-center gap-3">
        <span className="text-xs text-gray-400 font-semibold">Mode:</span>
        {['PAPER', 'LIVE', 'ALL'].map((mode) => (
          <button
            key={mode}
            onClick={() => handleModeChange(mode)}
            className={`px-3 py-1 rounded text-xs font-bold transition-all border ${
              modeFilter === mode
                ? mode === 'PAPER'
                  ? 'bg-blue-600 text-white border-blue-500'
                  : mode === 'LIVE'
                  ? 'bg-red-600 text-white border-red-500'
                  : 'bg-emerald-600 text-white border-emerald-500'
                : 'bg-white/5 text-gray-400 border-white/10 hover:bg-white/10'
            }`}
          >
            {mode}
          </button>
        ))}
        <span className="text-[10px] text-gray-500 ml-auto">
          {signalLogs.length} signal{signalLogs.length !== 1 ? 's' : ''} loaded
        </span>
      </div>

      {/* Main Content: Split Layout */}
      <div className="flex-1 flex overflow-hidden">
        {/* LEFT PANEL - 30% */}
        <div className="w-[30%] border-r border-white/10 flex flex-col overflow-hidden bg-[#0a0e27]">
          {/* Filters */}
          <div className="p-4 border-b border-white/10 space-y-3">
            <div className="flex items-center gap-2 mb-3">
              <Filter className="w-4 h-4 text-emerald-400" />
              <h3 className="text-white font-semibold">Filters</h3>
            </div>
            
            <div>
              <Label className="text-gray-400 text-xs">Status</Label>
              <Select
                value={filters.execution_status}
                onValueChange={(value) => setFilters({ ...filters, execution_status: value })}
              >
                <SelectTrigger className="bg-white/5 border-white/10 text-white h-9 text-sm">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent className="bg-[#1a2236] border-white/10">
                  <SelectItem value="all">All</SelectItem>
                  <SelectItem value="executed">Executed</SelectItem>
                  <SelectItem value="not_executed">Not Executed</SelectItem>
                </SelectContent>
              </Select>
            </div>

            <div>
              <Label className="text-gray-400 text-xs">Symbol</Label>
              <Select
                value={filters.symbol}
                onValueChange={(value) => setFilters({ ...filters, symbol: value })}
              >
                <SelectTrigger className="bg-white/5 border-white/10 text-white h-9 text-sm">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent className="bg-[#1a2236] border-white/10">
                  <SelectItem value="all">All Symbols</SelectItem>
                  {availableSymbols.map((symbol) => (
                    <SelectItem key={symbol} value={symbol}>{symbol}</SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>

            <div>
              <Label className="text-gray-400 text-xs">Strategy</Label>
              <Select
                value={filters.strategy}
                onValueChange={(value) => setFilters({ ...filters, strategy: value })}
              >
                <SelectTrigger className="bg-white/5 border-white/10 text-white h-9 text-sm">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent className="bg-[#1a2236] border-white/10">
                  <SelectItem value="all">All Strategies</SelectItem>
                  {availableStrategies.map((strategy) => (
                    <SelectItem key={strategy} value={strategy}>{strategy}</SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>

            <div>
              <Label className="text-gray-400 text-xs">Type</Label>
              <Select
                value={filters.signal_type}
                onValueChange={(value) => setFilters({ ...filters, signal_type: value })}
              >
                <SelectTrigger className="bg-white/5 border-white/10 text-white h-9 text-sm">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent className="bg-[#1a2236] border-white/10">
                  <SelectItem value="all">All Types</SelectItem>
                  <SelectItem value="BUY">BUY</SelectItem>
                  <SelectItem value="SELL">SELL</SelectItem>
                  <SelectItem value="HOLD">HOLD</SelectItem>
                </SelectContent>
              </Select>
            </div>

            <div>
              <Label className="text-gray-400 text-xs">Time Range</Label>
              <Select
                value={filters.hours.toString()}
                onValueChange={(value) => setFilters({ ...filters, hours: parseInt(value) })}
              >
                <SelectTrigger className="bg-white/5 border-white/10 text-white h-9 text-sm">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent className="bg-[#1a2236] border-white/10">
                  <SelectItem value="1">Last 1 hour</SelectItem>
                  <SelectItem value="6">Last 6 hours</SelectItem>
                  <SelectItem value="24">Last 24 hours</SelectItem>
                  <SelectItem value="48">Last 2 days</SelectItem>
                  <SelectItem value="168">Last 1 week</SelectItem>
                  <SelectItem value="720">Last 30 days</SelectItem>
                  <SelectItem value="2160">Last 90 days</SelectItem>
                  <SelectItem value="0">All Time</SelectItem>
                </SelectContent>
              </Select>
            </div>
          </div>

          {/* Signal Lists - Scrollable */}
          <div className="flex-1 overflow-y-auto">
            {loading ? (
              <div className="p-4 space-y-2">
                {Array.from({ length: 6 }).map((_, index) => (
                  <div key={index} className="p-2 rounded border bg-white/5 border-white/10">
                    <div className="flex items-start justify-between mb-1">
                      <div className="flex items-center gap-1">
                        <Skeleton className="h-4 w-12 bg-white/10" />
                        <Skeleton className="h-4 w-16 bg-white/10" />
                      </div>
                      <Skeleton className="h-3 w-8 bg-white/10" />
                    </div>
                    <Skeleton className="h-3 w-32 bg-white/10 mb-1" />
                    <Skeleton className="h-3 w-20 bg-white/10" />
                  </div>
                ))}
              </div>
            ) : (
              <>
                {/* Executed Trades */}
                {(filters.execution_status === "all" || filters.execution_status === "executed") && (
                  <div className="border-b border-white/10">
                    <button
                      onClick={() => setExecutedExpanded(!executedExpanded)}
                      className="w-full p-3 flex items-center justify-between hover:bg-white/5 transition-colors"
                    >
                      <div className="flex items-center gap-2">
                        <TrendingUp className="w-4 h-4 text-emerald-400" />
                        <span className="text-white font-semibold text-sm">Executed</span>
                        <Badge className="bg-emerald-500/20 text-emerald-400 border-emerald-500/30 text-xs">
                          {groupedLogs.executed.length}
                        </Badge>
                      </div>
                      {executedExpanded ? <ChevronUp className="w-4 h-4 text-gray-400" /> : <ChevronDown className="w-4 h-4 text-gray-400" />}
                    </button>
                    
                    {executedExpanded && (
                      <div className="space-y-1 p-2">
                        {groupedLogs.executed.length === 0 ? (
                          <div className="text-center py-4 text-gray-500 text-xs">No executed trades</div>
                        ) : (
                          groupedLogs.executed.map((log) => (
                            <CompactSignalCard
                              key={log.id || log.timestamp}
                              log={log}
                              isSelected={selectedLog?.timestamp === log.timestamp}
                              onClick={() => selectSignal(log)}
                            />
                          ))
                        )}
                      </div>
                    )}
                  </div>
                )}

                {/* Almost Executed - Passed Most Validations */}
                {filters.execution_status === "all" && (
                  <div className="border-b border-white/10">
                    <button
                      onClick={() => setAlmostExecutedExpanded(!almostExecutedExpanded)}
                      className="w-full p-3 flex items-center justify-between hover:bg-white/5 transition-colors"
                    >
                      <div className="flex items-center gap-2">
                        <Filter className="w-4 h-4 text-amber-400" />
                        <span className="text-white font-semibold text-sm">Almost Executed</span>
                        <Badge className="bg-amber-500/20 text-amber-400 border-amber-500/30 text-xs">
                          {groupedLogs.almost_executed.length}
                        </Badge>
                      </div>
                      {almostExecutedExpanded ? <ChevronUp className="w-4 h-4 text-gray-400" /> : <ChevronDown className="w-4 h-4 text-gray-400" />}
                    </button>
                    
                    {almostExecutedExpanded && (
                      <div className="space-y-1 p-2">
                        {groupedLogs.almost_executed.length === 0 ? (
                          <div className="text-center py-4 text-gray-500 text-xs">
                            No trades almost executed
                          </div>
                        ) : (
                          <>
                            <div className="text-xs text-amber-400/80 px-2 py-1 mb-1">
                              ⚠️ Trades blocked at final execution stage (RR, SL distance, etc.)
                            </div>
                            {groupedLogs.almost_executed.map((log) => (
                              <CompactSignalCard
                                key={log.id || log.timestamp}
                                log={log}
                                isSelected={selectedLog?.timestamp === log.timestamp}
                                onClick={() => selectSignal(log)}
                              />
                            ))}
                          </>
                        )}
                      </div>
                    )}
                  </div>
                )}

                {/* Not Executed */}
                {(filters.execution_status === "all" || filters.execution_status === "not_executed") && (
                  <div>
                    <button
                      onClick={() => setNotExecutedExpanded(!notExecutedExpanded)}
                      className="w-full p-3 flex items-center justify-between hover:bg-white/5 transition-colors"
                    >
                      <div className="flex items-center gap-2">
                        <TrendingDown className="w-4 h-4 text-red-400" />
                        <span className="text-white font-semibold text-sm">Not Executed</span>
                        <Badge className="bg-red-500/20 text-red-400 border-red-500/30 text-xs">
                          {groupedLogs.not_executed.length}
                        </Badge>
                      </div>
                      {notExecutedExpanded ? <ChevronUp className="w-4 h-4 text-gray-400" /> : <ChevronDown className="w-4 h-4 text-gray-400" />}
                    </button>
                    
                    {notExecutedExpanded && (
                      <div className="space-y-1 p-2">
                        {groupedLogs.not_executed.length === 0 ? (
                          <div className="text-center py-4 text-gray-500 text-xs">No signals</div>
                        ) : (
                          groupedLogs.not_executed.map((log) => (
                            <CompactSignalCard
                              key={log.id || log.timestamp}
                              log={log}
                              isSelected={selectedLog?.timestamp === log.timestamp}
                              onClick={() => selectSignal(log)}
                            />
                          ))
                        )}
                      </div>
                    )}
                  </div>
                )}
              </>
            )}
          </div>
        </div>

        {/* RIGHT PANEL - 70% */}
        <div className="w-[70%] overflow-y-auto bg-gradient-to-br from-[#0a0e27] to-[#1a1f3a]">
          {selectedLog ? (
            <DetailedSignalView log={selectedLog} />
          ) : (
            <div className="flex items-center justify-center h-full">
              <div className="text-center">
                <Eye className="w-16 h-16 text-gray-600 mx-auto mb-4" />
                <p className="text-gray-400">Select a signal to view details</p>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
};

// Compact Signal Card Component
const CompactSignalCard = ({ log, isSelected, onClick }) => {
  const signalColor = log.signal === "BUY" ? "emerald" : log.signal === "SELL" ? "red" : "blue";
  const isPaper = log.is_paper === true;
  const isLive = !isPaper && log.signal_executed === true;

  return (
    <div
      onClick={onClick}
      className={`p-2 rounded border cursor-pointer transition-all hover:bg-white/10 ${
        isSelected
          ? "bg-white/10 border-emerald-500/50"
          : "bg-white/5 border-white/10"
      }`}
    >
      <div className="flex items-start justify-between mb-1">
        <div className="flex items-center gap-1">
          {isPaper && (
            <span className="px-1 py-0 rounded text-[9px] font-bold bg-blue-600 text-white">
              P
            </span>
          )}
          {isLive && (
            <span className="px-1 py-0 rounded text-[9px] font-bold bg-red-600 text-white">
              L
            </span>
          )}
          <Badge
            variant="outline"
            className={`text-${signalColor}-400 border-${signalColor}-400/30 text-xs px-1 py-0`}
          >
            {log.signal}
          </Badge>
          <span className="text-white text-xs font-semibold">{log.symbol}</span>
        </div>
        <span className="text-gray-500 text-[10px]">{log.timeframe}</span>
      </div>

      <p className="text-gray-400 text-[10px] truncate">{log.strategy_name}</p>
      <p className="text-gray-500 text-[10px]">
        {new Date(log.timestamp).toLocaleTimeString()}
      </p>
    </div>
  );
};

// Detailed Signal View Component
const DetailedSignalView = ({ log }) => {
  if (!log) return null;

  const formatIndicatorValue = (value) => {
    if (value === null || value === undefined) return "N/A";
    if (typeof value === "number") return Number.isFinite(value) ? value.toFixed(4) : "N/A";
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

  const displayIndicators =
    log.indicators_snapshot && Object.keys(log.indicators_snapshot).length > 0
      ? log.indicators_snapshot
      : (log.strategy_metadata || {});

  return (
    <div className="p-6 space-y-6">
      {/* Header */}
      <div>
        <h2 className="text-2xl font-bold text-white mb-1">
          {log.symbol} - {log.signal} Signal
        </h2>
        <p className="text-gray-400 text-sm">
          {log.strategy_name} • {new Date(log.timestamp).toLocaleString()}
        </p>
      </div>

      {/* Signal Analysis */}
      <Card className="bg-white/5 border-white/10">
        <CardHeader className="pb-3">
          <CardTitle className="text-white text-base">Signal Analysis</CardTitle>
        </CardHeader>
        <CardContent className="space-y-2 pt-0">
          <div className="grid grid-cols-4 gap-3">
            <div>
              <p className="text-[10px] text-gray-400 mb-1">Signal</p>
              <Badge
                variant="outline"
                className={`text-xs ${
                  log.signal === "BUY"
                    ? "text-emerald-400 border-emerald-400/30"
                    : log.signal === "SELL"
                    ? "text-red-400 border-red-400/30"
                    : "text-blue-400 border-blue-400/30"
                }`}
              >
                {log.signal}
              </Badge>
            </div>
            <div>
              <p className="text-[10px] text-gray-400 mb-1">Price</p>
              <p className="text-white font-semibold text-sm">{formatFixed(log.current_price, 5)}</p>
            </div>
            <div>
              <p className="text-[10px] text-gray-400 mb-1">Timeframe (MTF)</p>
              <div className="flex items-center gap-1">
                <p className="text-white font-semibold text-sm">{log.timeframe || 'M15'}</p>
                <span className="text-[9px] text-gray-500">(H4→M15→M5)</span>
              </div>
            </div>
            <div>
              <p className="text-[10px] text-gray-400 mb-1">Status</p>
              <Badge
                className={`text-xs ${
                  log.signal_executed
                    ? "bg-emerald-500/20 text-emerald-400 border-emerald-500/30"
                    : "bg-red-500/20 text-red-400 border-red-500/30"
                }`}
              >
                {log.signal_executed ? "Executed" : "Not Executed"}
              </Badge>
            </div>
            <div>
              <p className="text-[10px] text-gray-400 mb-1">Mode</p>
              {log.is_paper ? (
                <span className="px-2 py-1 rounded text-xs font-bold bg-blue-600 text-white">
                  PAPER
                </span>
              ) : (
                <span className="px-2 py-1 rounded text-xs font-bold bg-red-600 text-white">
                  LIVE
                </span>
              )}
            </div>
          </div>

          <div className="pt-1">
            <p className="text-[10px] text-gray-400 mb-1">Reason</p>
            <p className="text-white text-xs">{log.reason}</p>
          </div>

          {log.error_message && (
            <div className="p-2 bg-red-500/10 border border-red-500/30 rounded">
              <p className="text-[10px] text-red-400">
                <span className="font-semibold">Error:</span> {log.error_message}
              </p>
            </div>
          )}
        </CardContent>
      </Card>

      {/* Chart Analysis */}
      <Card className="bg-white/5 border-white/10">
        <CardHeader className="pb-3">
          <CardTitle className="text-white text-base">Chart Analysis</CardTitle>
          <CardDescription className="text-gray-400 text-[10px]">
            TradingView Lightweight Charts with SMC/ICT indicators
          </CardDescription>
        </CardHeader>
        <CardContent className="pt-0">
          <TradingChart log={log} />
        </CardContent>
      </Card>

      {/* Bot Logic */}
      <Card className="bg-white/5 border-white/10">
        <CardHeader>
          <CardTitle className="text-white text-lg">Bot Logic</CardTitle>
        </CardHeader>
        <CardContent>
          <div className="space-y-2">
            <p className="text-xs text-gray-400">
              • <span className="text-white">Entry Signal:</span> {log.signal} based on {log.strategy_name}
            </p>
            <p className="text-xs text-gray-400">
              • <span className="text-white">Price Level:</span> {formatFixed(log.current_price, 5)}
            </p>
            <p className="text-xs text-gray-400">
              • <span className="text-white">Decision:</span> {log.reason}
            </p>
            {displayIndicators && Object.keys(displayIndicators).length > 0 && (
              <>
                <p className="text-xs text-gray-400 mt-3 font-semibold">Indicators Used:</p>
                <div className="grid grid-cols-2 gap-2 mt-2">
                  {Object.entries(displayIndicators).map(([key, value]) => (
                    <div key={key} className="p-2 bg-white/5 rounded border border-white/10">
                      <p className="text-xs text-gray-400">{key}</p>
                      <p className="text-white text-sm font-semibold">
                        {formatIndicatorValue(value)}
                      </p>
                    </div>
                  ))}
                </div>
              </>
            )}
          </div>
        </CardContent>
      </Card>
    </div>
  );
};

export default ReplayTV;
