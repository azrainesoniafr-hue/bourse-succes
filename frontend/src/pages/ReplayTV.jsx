import React, { useState, useEffect } from "react";
import axios from "axios";
import { Play, Funnel, TrendingUp, TrendingDown, Eye, ChevronDown, ChevronUp, Send } from "lucide-react";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import { toast } from "sonner";
import TradingChart, { priceDigits } from "@/components/TradingChart";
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
  const [sendingTelegram, setSendingTelegram] = useState(false);

  // Paper/Live mode filter (global state — persists across re-renders, NOT in localStorage)
  const [modeFilter, setModeFilter] = useState('ALL');

  // Active timeframe for chart display (MTF buttons)
  const [activeTimeframe, setActiveTimeframe] = useState('M15');

  // Reset activeTimeframe when selected log changes
  useEffect(() => {
    if (selectedLog) {
      // Default to the strategy's main timeframe or M15
      const tfs = selectedLog.timeframes || [];
      setActiveTimeframe(tfs[0] || selectedLog.timeframe || 'M15');
    }
  }, [selectedLog]);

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
  }, []);

  useEffect(() => {
    fetchAvailableFilters();
  }, [registeredStrategies]);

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
          // Fetch ALL paper account IDs (not just the first one)
          const acctRes = await axios.get(`${API}/paper/accounts`);
          const accounts = acctRes.data.accounts || [];
          const runningAccounts = accounts.filter(a => a.is_running);

          // Fetch signals from ALL running accounts in parallel
          const symbolFilter = filters.symbol && filters.symbol !== "all" ? filters.symbol : "";
          const strategyFilter = filters.strategy && filters.strategy !== "all" ? filters.strategy : "";
          const signalFilter = filters.signal_type && filters.signal_type !== "all" ? filters.signal_type : "";

          const paperRequests = runningAccounts.filter(a => !strategyFilter || a.strategy === strategyFilter).map(account => {
            const params = new URLSearchParams();
            if (symbolFilter) params.append("symbol_filter", symbolFilter);
            if (signalFilter) params.append("signal_filter", signalFilter);
            params.append("hours", filters.hours > 0 ? filters.hours : "0");
            params.append("limit", "500");
            return axios.get(`${API}/paper/accounts/${account.account_id}/signals?${params.toString()}`);
          });

          const paperResponses = await Promise.allSettled(paperRequests);
          for (const result of paperResponses) {
            if (result.status === "fulfilled") {
              paperLogs.push(...(result.value.data.logs || []));
            }
          }
        } catch (err) {
          console.warn("Paper signals fetch failed:", err?.response?.data || err?.message);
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
      
      // Live logs stay empty until live has run: the paper accounts also name symbols.
      const accountsRes = await axios.get(`${API}/paper/accounts`).catch(() => ({ data: {} }));
      const paperSymbols = (accountsRes.data.accounts || []).flatMap(a => a.symbols || []);
      const symbols = [...new Set([...logs.map(log => log.symbol), ...paperSymbols])]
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

  const sendToTelegram = async (log) => {
    if (sendingTelegram) return;
    setSendingTelegram(true);
    try {
      const payload = {
        symbol: log.symbol,
        signal: log.signal,
        strategy_name: log.strategy_name || log.strategy,
        current_price: log.current_price,
        stop_loss_price: log.stop_loss_price || log.stop_loss,
        take_profit_price: log.take_profit_price || log.take_profit,
        rr_ratio: log.rr_ratio || log.rr || log.risk_reward,
        timeframe: log.timeframe || 'M15',
        timestamp: log.timestamp,
        timeframes: log.timeframes || [log.timeframe || 'M15'],
        reason: log.reason || log.signal_reason || '',
        reasons: log.reasons || [],
      };
      const res = await axios.post(`${API}/live/signal-logs/send-telegram`, payload);
      if (res.data.success) {
        toast.success(res.data.message || "📱 Sent to Telegram!");
      } else {
        toast.error(res.data.error || "Telegram failed");
      }
    } catch (err) {
      toast.error("Failed to send to Telegram");
    } finally {
      setSendingTelegram(false);
    }
  };

  const selectSignal = (log) => {
    setSelectedLog(log);
  };

  // Normalize execution check: live uses "signal_executed", paper uses "executed"
  const isExecuted = (log) => log.signal_executed || (log.is_paper && log.executed);

  // Unique key factory — stable across re-renders, prevents duplicate-card bugs
  const logKey = (log) =>
    log._id || log.id || `${log.symbol}_${log.strategy_name}_${log.timestamp}_${log.signal}`;

  // Timestamp comparison helper — handles string vs Date
  const sameTimestamp = (a, b) => {
    if (!a || !b) return false;
    const ta = typeof a === "string" ? a : String(a);
    const tb = typeof b === "string" ? b : String(b);
    return ta === tb || new Date(ta).getTime() === new Date(tb).getTime();
  };

  // Recompute almost_executed client-side as fallback (server may not set it)
  const _isAlmostExecuted = (log) => {
    if (log.almost_executed === true) return true;
    // Fallback: real signal with SL+TP set but not executed = almost_executed
    if (!isExecuted(log)) {
      const sig = (log.signal || "").toUpperCase();
      if (sig === "BUY" || sig === "SELL") {
        const hasSL = log.stop_loss_price != null || log.stop_loss != null;
        const hasTP = log.take_profit_price != null || log.take_profit != null;
        if (hasSL && hasTP) return true;
      }
    }
    return false;
  };

  // Group logs by execution status
  const groupedLogs = {
    executed: signalLogs.filter(log => isExecuted(log)),
    almost_executed: signalLogs.filter(log => !isExecuted(log) && _isAlmostExecuted(log)),
    not_executed: signalLogs.filter(log => !isExecuted(log) && !_isAlmostExecuted(log))
  };

  // Mode filter buttons (PAPER / LIVE / ALL) using global replayMode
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
              <Funnel className="w-4 h-4 text-emerald-400" />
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
                <SelectContent className="bg-[#1a2236] border-white/10 text-white">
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
                <SelectContent className="bg-[#1a2236] border-white/10 text-white">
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
                <SelectContent className="bg-[#1a2236] border-white/10 text-white">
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
                <SelectContent className="bg-[#1a2236] border-white/10 text-white">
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
                <SelectContent className="bg-[#1a2236] border-white/10 text-white">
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
                              key={logKey(log)}
                              log={log}
                              isSelected={selectedLog ? sameTimestamp(selectedLog.timestamp, log.timestamp) && selectedLog.symbol === log.symbol && selectedLog.strategy_name === log.strategy_name : false}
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
                        <Funnel className="w-4 h-4 text-amber-400" />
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
                                  key={logKey(log)}
                                  log={log}
                                  isSelected={selectedLog ? sameTimestamp(selectedLog.timestamp, log.timestamp) && selectedLog.symbol === log.symbol && selectedLog.strategy_name === log.strategy_name : false}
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
                              key={logKey(log)}
                              log={log}
                              isSelected={selectedLog ? sameTimestamp(selectedLog.timestamp, log.timestamp) && selectedLog.symbol === log.symbol && selectedLog.strategy_name === log.strategy_name : false}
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
            <DetailedSignalView
              log={selectedLog}
              activeTimeframe={activeTimeframe}
              setActiveTimeframe={setActiveTimeframe}
              onSendToTelegram={sendToTelegram}
              sendingTelegram={sendingTelegram}
            />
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
        {new Date(log.timestamp).toLocaleString([], { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" })}
      </p>
    </div>
  );
};

// Detailed Signal View Component
const DetailedSignalView = ({ log, activeTimeframe, setActiveTimeframe, onSendToTelegram, sendingTelegram }) => {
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
      <div className="flex items-start justify-between">
        <div>
          <h2 className="text-2xl font-bold text-white mb-1">
            {log.symbol} - {log.signal} Signal
          </h2>
          <p className="text-gray-400 text-sm">
            {log.strategy_name} • {new Date(log.timestamp).toLocaleString()}
          </p>
        </div>
        <Button
          variant="outline"
          size="sm"
          onClick={() => onSendToTelegram(log)}
          disabled={sendingTelegram}
          className="mt-1 border-blue-500/40 text-blue-400 hover:bg-blue-500/10 hover:border-blue-400 disabled:opacity-50"
        >
          <Send className="w-3 h-3 mr-1" />
          {sendingTelegram ? "Sending…" : "Send to Telegram"}
        </Button>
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
              <p className="text-white font-semibold text-sm">{formatFixed(log.current_price ?? log.entry_price, priceDigits(log.symbol))}</p>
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
                  log.signal_executed || (log.is_paper && log.executed)
                    ? "bg-emerald-500/20 text-emerald-400 border-emerald-500/30"
                    : "bg-red-500/20 text-red-400 border-red-500/30"
                }`}
              >
                {log.signal_executed || (log.is_paper && log.executed) ? "Executed" : "Not Executed"}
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
          <TradingChart log={log} activeTimeframe={activeTimeframe} setActiveTimeframe={setActiveTimeframe} />
        </CardContent>
      </Card>

      {/* MTF Timeframe Buttons */}
      {Array.isArray(log.timeframes) && log.timeframes.length > 1 && (
        <Card className="bg-white/5 border-white/10">
          <CardHeader className="pb-2">
            <CardTitle className="text-white text-sm">Timeframes Used</CardTitle>
          </CardHeader>
          <CardContent className="pt-0">
            <div className="flex items-center gap-2 flex-wrap">
              {log.timeframes.map((tf) => (
                <button
                  key={tf}
                  onClick={() => setActiveTimeframe(tf)}
                  className={`px-3 py-1.5 rounded text-xs font-bold border transition-all ${
                    activeTimeframe === tf
                      ? tf === 'M15'
                        ? 'bg-emerald-600 text-white border-emerald-500'
                        : tf === 'M5'
                        ? 'bg-blue-600 text-white border-blue-500'
                        : tf === 'H4'
                        ? 'bg-purple-600 text-white border-purple-500'
                        : tf === 'H1'
                        ? 'bg-amber-600 text-white border-amber-500'
                        : tf === 'D1'
                        ? 'bg-red-600 text-white border-red-500'
                        : 'bg-emerald-600 text-white border-emerald-500'
                      : 'bg-white/5 text-gray-400 border-white/10 hover:bg-white/10'
                  }`}
                >
                  {tf}
                </button>
              ))}
              <span className="text-[10px] text-gray-500 ml-2">
                Currently showing: <span className="text-white font-semibold">{activeTimeframe}</span>
              </span>
            </div>
          </CardContent>
        </Card>
      )}

      {/* Bot Logic */}
      <Card className="bg-white/5 border-white/10">
        <CardHeader>
          <CardTitle className="text-white text-lg">Bot Logic</CardTitle>
        </CardHeader>
        <CardContent>
          <div className="space-y-3">
            {/* Entry Signal */}
            <div className="flex items-center gap-3">
              <span className="text-xs text-gray-400 w-24">Entry Signal</span>
              <span className={`text-xs font-bold px-2 py-0.5 rounded ${
                log.signal === "BUY" ? "bg-emerald-500/20 text-emerald-400" :
                log.signal === "SELL" ? "bg-red-500/20 text-red-400" :
                "bg-blue-500/20 text-blue-400"
              }`}>{log.signal}</span>
              <span className="text-xs text-white">based on <span className="text-emerald-400">{log.strategy_name}</span></span>
              <span className="text-xs text-gray-500 ml-auto">{log.confidence}% confidence</span>
            </div>

            {/* Price Levels */}
            <div className="grid grid-cols-3 gap-2">
              <div className="bg-white/5 rounded border border-white/10 p-2">
                <p className="text-[10px] text-gray-400 mb-0.5">Entry Price</p>
                <p className="text-white text-sm font-semibold">{formatFixed(log.entry_price || log.current_price, priceDigits(log.symbol))}</p>
              </div>
              <div className="bg-white/5 rounded border border-white/10 p-2">
                <p className="text-[10px] text-gray-400 mb-0.5">Stop Loss</p>
                <p className="text-red-400 text-sm font-semibold">{(log.stop_loss ?? log.stop_loss_price) ? formatFixed(log.stop_loss ?? log.stop_loss_price, priceDigits(log.symbol)) : "N/A"}</p>
              </div>
              <div className="bg-white/5 rounded border border-white/10 p-2">
                <p className="text-[10px] text-gray-400 mb-0.5">Take Profit</p>
                <p className="text-emerald-400 text-sm font-semibold">{(log.take_profit ?? log.take_profit_price) ? formatFixed(log.take_profit ?? log.take_profit_price, priceDigits(log.symbol)) : "N/A"}</p>
              </div>
            </div>

            {/* RR & Volume */}
            {(log.rr_ratio > 0 || log.volume > 0) && (
              <div className="flex items-center gap-4">
                {log.rr_ratio > 0 && (
                  <div className="flex items-center gap-1">
                    <span className="text-[10px] text-gray-400">Risk/Reward</span>
                    <span className="text-xs text-white font-semibold">{log.rr_ratio}:1</span>
                  </div>
                )}
                {log.volume > 0 && (
                  <div className="flex items-center gap-1">
                    <span className="text-[10px] text-gray-400">Volume</span>
                    <span className="text-xs text-white font-semibold">{log.volume.toFixed(2)}</span>
                  </div>
                )}
                {log.timeframe && (
                  <div className="flex items-center gap-1">
                    <span className="text-[10px] text-gray-400">Timeframe</span>
                    <span className="text-xs text-white font-semibold">{log.timeframe}</span>
                  </div>
                )}
              </div>
            )}

            {/* Decision */}
            <div className="border-t border-white/10 pt-2">
              <p className="text-[10px] text-gray-400 mb-1">Decision</p>
              <p className="text-xs text-white/80 leading-relaxed">{log.reason}</p>
            </div>

            {/* Step-by-step reasoning */}
            {Array.isArray(log.reasons) && log.reasons.length > 0 && (
              <div className="border-t border-white/10 pt-2">
                <p className="text-[10px] text-gray-400 mb-1">Step-by-Step Analysis</p>
                <div className="space-y-1">
                  {log.reasons.map((step, i) => {
                    const isOK = step.toUpperCase().includes(" OK ") || step.toUpperCase().includes(" PASS ");
                    const isFAIL = step.toUpperCase().includes(" FAIL") || step.toUpperCase().includes(" SKIP") || step.toUpperCase().includes(" REJECT");
                    return (
                      <div key={i} className="flex items-start gap-2">
                        <span className={`mt-0.5 flex-shrink-0 w-4 h-4 rounded-full flex items-center justify-center text-[9px] font-bold ${
                          isOK ? "bg-emerald-500/20 text-emerald-400" :
                          isFAIL ? "bg-red-500/20 text-red-400" :
                          "bg-white/10 text-gray-400"
                        }`}>
                          {isOK ? "✓" : isFAIL ? "✗" : i + 1}
                        </span>
                        <p className={`text-[11px] leading-tight ${
                          isOK ? "text-emerald-300/80" :
                          isFAIL ? "text-red-400/80" :
                          "text-gray-300"
                        }`}>{step}</p>
                      </div>
                    );
                  })}
                </div>
              </div>
            )}

            {/* Signal Metadata (strategy-specific data) */}
            {displayIndicators && Object.keys(displayIndicators).length > 0 && (
              <div className="border-t border-white/10 pt-2">
                <p className="text-[10px] text-gray-400 mb-2">Strategy Indicators</p>
                <div className="grid grid-cols-2 gap-1">
                  {Object.entries(displayIndicators).map(([key, value]) => (
                    <div key={key} className="p-1.5 bg-white/5 rounded border border-white/10">
                      <p className="text-[10px] text-gray-500">{key}</p>
                      <p className="text-white text-xs font-semibold">{formatIndicatorValue(value)}</p>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>
        </CardContent>
      </Card>
    </div>
  );
};

export default ReplayTV;
