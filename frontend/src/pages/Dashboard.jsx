import React, { useEffect, useState } from "react";
import axios from "axios";
import { TrendingUp, TrendingDown, Activity, DollarSign, Target, AlertCircle } from "lucide-react";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import DailyCheckCard from "@/components/DailyCheckCard";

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

const numOr = (value, fallback = 0) => {
  const n = toFiniteNumber(value);
  return n === null ? fallback : n;
};

const formatFixed = (value, digits = 2, fallback = "0.00") => {
  const n = toFiniteNumber(value);
  return n === null ? fallback : n.toFixed(digits);
};

// Tailwind only ships class names it can read whole: bg-${color}-500/20 was never generated.
const CARD_COLORS = {
  emerald: { bg: "bg-emerald-500/20", text: "text-emerald-400" },
  red: { bg: "bg-red-500/20", text: "text-red-400" },
  cyan: { bg: "bg-cyan-500/20", text: "text-cyan-400" },
  purple: { bg: "bg-purple-500/20", text: "text-purple-400" },
};

const Dashboard = () => {
  const [liveStatus, setLiveStatus] = useState(null);
  const [performance, setPerformance] = useState([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    fetchDashboardData();
    const interval = setInterval(fetchDashboardData, 5000);
    return () => clearInterval(interval);
  }, []);

  const fetchDashboardData = async () => {
    try {
      const [statusRes, perfRes] = await Promise.all([
        axios.get(`${API}/live/status`),
        axios.get(`${API}/live/performance`)
      ]);

      const status = statusRes.data;

      // Try to get real balance from MT5 (auto-reconnects if not connected)
      let balanceSource = "live_status";
      let balanceValue = status?.account_balance ?? 10000;
      try {
        const balanceRes = await axios.get(`${API}/mt5/balance`, { timeout: 8000 });
        if (balanceRes.data.success && balanceRes.data.balance != null && !balanceRes.data.is_mock) {
          balanceValue = balanceRes.data.balance;
          balanceSource = "mt5";
        }
      } catch (balanceError) {
        console.debug("MT5 balance unavailable:", balanceError.message);
      }

      // Attach the best balance we have to the status object
      status.account_balance = balanceValue;
      status._balanceSource = balanceSource;

      // Extract performance data
      const perfData = perfRes.data;
      if (perfData && perfData.statistics) {
        setPerformance(Array.isArray(perfData.statistics) ? perfData.statistics : []);
      } else if (Array.isArray(perfData)) {
        setPerformance(perfData);
      } else {
        setPerformance([]);
      }

      setLiveStatus(status);
    } catch (error) {
      console.error("Error fetching dashboard data:", error);
      setPerformance([]);
    } finally {
      setLoading(false);
    }
  };

  // Calculate balance change percentage
  const initialBalance = 10000; // FTMO initial balance
  const currentBalance = numOr(liveStatus?.account_balance, initialBalance);
  const balanceChange = currentBalance - initialBalance;
  const balanceChangePercent = formatFixed((balanceChange / initialBalance) * 100, 2, "0.00");
  const balanceChangeDisplay = balanceChange >= 0 ? `+${balanceChangePercent}%` : `${balanceChangePercent}%`;
  const totalPnl = numOr(liveStatus?.total_pnl, 0);
  const isRealBalance = liveStatus?._balanceSource === "mt5";

  const statCards = [
    {
      title: "Account Balance",
      value: `$${formatFixed(currentBalance, 2, "0.00")}`,
      subtitle: isRealBalance ? "Live MT5" : "Fallback (MT5 not connected)",
      icon: DollarSign,
      color: balanceChange >= 0 ? "emerald" : "red",
      change: balanceChangeDisplay
    },
    {
      title: "Total P&L",
      value: `$${formatFixed(totalPnl, 2, "0.00")}`,
      icon: totalPnl >= 0 ? TrendingUp : TrendingDown,
      color: totalPnl >= 0 ? "emerald" : "red",
      change: ""
    },
    {
      title: "Open Positions",
      value: liveStatus?.open_positions || 0,
      icon: Activity,
      color: "cyan",
      change: ""
    },
    {
      title: "Active Strategies",
      value: liveStatus?.active_strategies?.length || 0,
      icon: Target,
      color: "purple",
      change: ""
    }
  ];

  return (
    <div className="p-8 space-y-8" data-testid="dashboard-page">
      {/* Header */}
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-4xl font-bold text-white mb-2" style={{ fontFamily: 'Space Grotesk, sans-serif' }}>
            Trading Dashboard
          </h1>
          <p className="text-gray-400" style={{ fontFamily: 'Inter, sans-serif' }}>
            Real-time monitoring of your automated trading strategies
          </p>
        </div>
        <div className="flex items-center gap-3">
          <div className={`px-4 py-2 rounded-full flex items-center gap-2 ${
            liveStatus?.is_running 
              ? "bg-emerald-500/20 border border-emerald-500/50" 
              : "bg-gray-500/20 border border-gray-500/50"
          }`}>
            <div className={`w-2 h-2 rounded-full ${
              liveStatus?.is_running ? "bg-emerald-400 animate-pulse" : "bg-gray-400"
            }`}></div>
            <span className="text-sm font-medium">
              {liveStatus?.is_running ? "Live Trading Active" : "Trading Inactive"}
            </span>
          </div>
        </div>
      </div>

      {/* Stats Grid */}
      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-6" data-testid="stats-grid">
        {loading ? (
          // Loading skeletons
          Array.from({ length: 4 }).map((_, index) => (
            <Card key={index} className="bg-white/5 border-white/10 backdrop-blur-sm">
              <CardContent className="p-6">
                <div className="flex items-start justify-between">
                  <div className="space-y-2 flex-1">
                    <Skeleton className="h-4 w-24 bg-white/10" />
                    <Skeleton className="h-8 w-32 bg-white/10" />
                    <Skeleton className="h-4 w-16 bg-white/10" />
                  </div>
                  <Skeleton className="w-12 h-12 rounded-xl bg-white/10" />
                </div>
              </CardContent>
            </Card>
          ))
        ) : (
          statCards.map((stat, index) => {
            const Icon = stat.icon;
            return (
              <Card key={index} className="bg-white/5 border-white/10 backdrop-blur-sm hover:bg-white/10 transition-all" data-testid={`stat-card-${index}`}>
                <CardContent className="p-6">
                  <div className="flex items-start justify-between">
                    <div className="space-y-2">
                      <p className="text-sm text-gray-400 font-medium">{stat.title}</p>
                      {stat.subtitle && (
                        <p className={`text-xs font-medium ${stat.subtitle.includes("not") ? "text-red-400" : "text-emerald-400"}`}>
                          {stat.subtitle}
                        </p>
                      )}
                      <p className="text-3xl font-bold text-white">{stat.value}</p>
                      {stat.change && (
                        <p className={`text-sm ${
                          stat.change.startsWith('+') ? 'text-emerald-400' :
                          stat.change.startsWith('-') ? 'text-red-400' :
                          'text-gray-400'
                        }`}>
                          {stat.change}
                        </p>
                      )}
                    </div>
                    <div className={`p-3 rounded-xl ${CARD_COLORS[stat.color].bg}`}>
                      <Icon className={`w-6 h-6 ${CARD_COLORS[stat.color].text}`} />
                    </div>
                  </div>
                </CardContent>
              </Card>
            );
          })
        )}
      </div>

      <DailyCheckCard />

      {/* Strategy Performance */}
      <Card className="bg-white/5 border-white/10 backdrop-blur-sm" data-testid="strategy-performance-card">
        <CardHeader>
          <CardTitle className="text-white" style={{ fontFamily: 'Space Grotesk, sans-serif' }}>Strategy Performance</CardTitle>
          <CardDescription className="text-gray-400">Active strategies with real-time metrics</CardDescription>
        </CardHeader>
        <CardContent>
          {loading ? (
            <div className="space-y-4">
              {Array.from({ length: 3 }).map((_, index) => (
                <div key={index} className="flex items-center justify-between p-4 bg-white/5 rounded-lg border border-white/10">
                  <div className="flex-1">
                    <Skeleton className="h-5 w-48 bg-white/10 mb-2" />
                    <Skeleton className="h-4 w-32 bg-white/10" />
                  </div>
                  <div className="flex items-center gap-8">
                    <div className="text-center">
                      <Skeleton className="h-3 w-16 bg-white/10 mb-2" />
                      <Skeleton className="h-6 w-12 bg-white/10" />
                    </div>
                    <div className="text-center">
                      <Skeleton className="h-3 w-16 bg-white/10 mb-2" />
                      <Skeleton className="h-6 w-12 bg-white/10" />
                    </div>
                    <div className="text-center">
                      <Skeleton className="h-3 w-16 bg-white/10 mb-2" />
                      <Skeleton className="h-6 w-16 bg-white/10" />
                    </div>
                  </div>
                </div>
              ))}
            </div>
          ) : !Array.isArray(performance) || performance.length === 0 ? (
            <div className="text-center py-12">
              <AlertCircle className="w-12 h-12 text-gray-500 mx-auto mb-4" />
              <p className="text-gray-400">No active strategies. Start live trading to see performance data.</p>
            </div>
          ) : (
            <div className="space-y-4">
              {(Array.isArray(performance) ? performance : []).slice(0, 6).map((strat, index) => {
                const winRate = numOr(strat.win_rate, 0);
                const stratPnl = numOr(strat.total_pnl, 0);
                return (
                  <div key={index} className="flex items-center justify-between p-4 bg-white/5 rounded-lg border border-white/10" data-testid={`strategy-row-${index}`}>
                    <div className="flex-1">
                      <h4 className="text-white font-semibold">{strat.strategy_name}</h4>
                      <p className="text-sm text-gray-400">{strat.symbol} • {strat.timeframe}</p>
                    </div>
                    <div className="flex items-center gap-8">
                      <div className="text-center">
                        <p className="text-xs text-gray-400">Win Rate</p>
                        <p className="text-lg font-bold text-emerald-400">{formatFixed(winRate, 1, "0.0")}%</p>
                      </div>
                      <div className="text-center">
                        <p className="text-xs text-gray-400">Trades</p>
                        <p className="text-lg font-bold text-white">{strat.total_trades ?? 0}</p>
                      </div>
                      <div className="text-center">
                        <p className="text-xs text-gray-400">P&L</p>
                        <p className={`text-lg font-bold ${
                          stratPnl >= 0 ? 'text-emerald-400' : 'text-red-400'
                        }`}>
                          ${formatFixed(stratPnl, 2, "0.00")}
                        </p>
                      </div>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
};

export default Dashboard;
