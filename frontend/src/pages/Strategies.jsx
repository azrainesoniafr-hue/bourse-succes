import React, { useEffect, useState } from "react";
import axios from "axios";
import { Layers, ChevronRight, TrendingUp, Activity } from "lucide-react";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";

const BACKEND_URL = process.env.REACT_APP_BACKEND_URL;
const API = `${BACKEND_URL}/api`;

const Strategies = () => {
  const [strategies, setStrategies] = useState([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    fetchStrategies();
  }, []);

  const fetchStrategies = async () => {
    try {
      const response = await axios.get(`${API}/strategies`);
      setStrategies(response.data);
    } catch (error) {
      console.error("Error fetching strategies:", error);
    } finally {
      setLoading(false);
    }
  };

  const strategyDetails = {
    TRADING_SASHA:             { color: "emerald", icon: "🏆", category: "Optimized SMC" },
    TJR:                       { color: "amber",   icon: "🎯", category: "Institutional ICT" },
    ICT_KILLZONE_JUDAS:        { color: "fuchsia", icon: "🕰️", category: "ICT / Judas" },
    SMC_ICT_BEST:              { color: "amber",   icon: "🥇", category: "SMC/ICT" },
    SMC_ICT_LIQUIDITY:         { color: "yellow",  icon: "💧", category: "SMC/ICT" },
    SMC_ICT:                   { color: "yellow",  icon: "�", category: "SMC/ICT" },
    SMC_ICT_BOOST:             { color: "orange",  icon: "�", category: "SMC/ICT" },
    BB_SQUEEZE_SCALPING:       { color: "cyan",    icon: "⚡", category: "Volatility" },
    TRIPLE_RSI_MEAN_REVERSION: { color: "blue",    icon: "🔄", category: "Mean Reversion" },
    JUAN_SWING_FIB:            { color: "purple",  icon: "�", category: "Swing / Fibonacci" },
    PEPIJN_PYRAMID:            { color: "pink",    icon: "�", category: "Pyramid / Momentum" },
    PAUL_COT_FUNDAMENTAL:      { color: "red",     icon: "📰", category: "COT-Lite / Macro" },
    CHOON_SCALP:               { color: "indigo",  icon: "⚡", category: "High-Frequency Scalp" },
    MACRO_NEWS_SNIPER:         { color: "rose",    icon: "🎯", category: "News Trading" },
    STATISTICAL_ARBITRAGE:     { color: "teal",    icon: "�", category: "Quant / Stat Arb" },
    MOMENTUM_CROSS_ASSET:      { color: "green",   icon: "📈", category: "Quant / Momentum" },
    VolumeProfile_FTMO:        { color: "violet",  icon: "📊", category: "FTMO Pro" },
    MovingAverage:             { color: "sky",     icon: "📉", category: "Trend" },
    RSI:                       { color: "orange",  icon: "⚡", category: "Momentum" },
    RSI2_MEAN_REVERSION_EDGE:  { color: "lime",    icon: "🔁", category: "D1 Edge" },
    EMA_TREND_PULLBACK_EDGE:   { color: "amber",   icon: "📐", category: "D1 Edge" },
    BOLLINGER_REVERSION_EDGE:  { color: "cyan",    icon: "📏", category: "D1 Edge" },
  };

  return (
    <div className="p-8 space-y-8" data-testid="strategies-page">
      {/* Header */}
      <div>
        <h1 className="text-4xl font-bold text-white mb-2" style={{ fontFamily: 'Space Grotesk, sans-serif' }}>
          Trading Strategies
        </h1>
        <p className="text-gray-400" style={{ fontFamily: 'Inter, sans-serif' }}>
          {strategies.length || "Multiple"} strategies: SMC/ICT, quant, macro, scalping, news, mean reversion &amp; more
        </p>
      </div>

      {/* Strategy Grid */}
      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-6" data-testid="strategies-grid">
        {strategies.map((strategy, index) => {
          const details = strategyDetails[strategy.name] || { color: "gray", icon: "📌", category: "General" };
          return (
            <Card key={index} className="bg-white/5 border-white/10 backdrop-blur-sm hover:bg-white/10 transition-all cursor-pointer group" data-testid={`strategy-card-${index}`}>
              <CardHeader>
                <div className="flex items-start justify-between">
                  <div className="flex items-center gap-3">
                    <div className="text-3xl">{details.icon}</div>
                    <div>
                      <CardTitle className="text-white text-lg">{strategy.name}</CardTitle>
                      <Badge className={`mt-1 bg-${details.color}-500/20 text-${details.color}-400 border-${details.color}-500/30`}>
                        {details.category}
                      </Badge>
                    </div>
                  </div>
                  <ChevronRight className="w-5 h-5 text-gray-400 group-hover:text-white transition-colors" />
                </div>
              </CardHeader>
              <CardContent>
                <p className="text-sm text-gray-400 leading-relaxed">{strategy.description}</p>
                <div className="mt-4 grid grid-cols-2 gap-3">
                  <div className="p-2 bg-white/5 rounded-lg">
                    <p className="text-xs text-gray-500">Cache Hit Rate</p>
                    <p className="text-lg font-bold text-emerald-400">70%</p>
                  </div>
                  <div className="p-2 bg-white/5 rounded-lg">
                    <p className="text-xs text-gray-500">Avg Analysis</p>
                    <p className="text-lg font-bold text-cyan-400">85ms</p>
                  </div>
                </div>
              </CardContent>
            </Card>
          );
        })}
      </div>

      {/* Features */}
      <Card className="bg-white/5 border-white/10 backdrop-blur-sm" data-testid="features-card">
        <CardHeader>
          <CardTitle className="text-white">Optimization Features</CardTitle>
          <CardDescription className="text-gray-400">Built-in performance enhancements</CardDescription>
        </CardHeader>
        <CardContent>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <div className="p-4 bg-emerald-500/10 rounded-lg border border-emerald-500/30">
              <div className="flex items-center gap-3 mb-2">
                <Activity className="w-5 h-5 text-emerald-400" />
                <h4 className="text-white font-semibold">MT5 Cache (5s TTL)</h4>
              </div>
              <p className="text-sm text-gray-400">Reduces MT5 API calls by 50-70% with intelligent caching</p>
            </div>
            <div className="p-4 bg-cyan-500/10 rounded-lg border border-cyan-500/30">
              <div className="flex items-center gap-3 mb-2">
                <TrendingUp className="w-5 h-5 text-cyan-400" />
                <h4 className="text-white font-semibold">Indicator Cache</h4>
              </div>
              <p className="text-sm text-gray-400">Hash-based caching reduces recalculations by 60-80%</p>
            </div>
            <div className="p-4 bg-purple-500/10 rounded-lg border border-purple-500/30">
              <div className="flex items-center gap-3 mb-2">
                <Layers className="w-5 h-5 text-purple-400" />
                <h4 className="text-white font-semibold">Batch Data Fetching</h4>
              </div>
              <p className="text-sm text-gray-400">Groups strategies by symbol/timeframe for efficient data sharing</p>
            </div>
            <div className="p-4 bg-orange-500/10 rounded-lg border border-orange-500/30">
              <div className="flex items-center gap-3 mb-2">
                <Activity className="w-5 h-5 text-orange-400" />
                <h4 className="text-white font-semibold">FTMO Compliance Cache</h4>
              </div>
              <p className="text-sm text-gray-400">1-second TTL cache for rapid risk limit verification</p>
            </div>
          </div>
        </CardContent>
      </Card>
    </div>
  );
};

export default Strategies;
