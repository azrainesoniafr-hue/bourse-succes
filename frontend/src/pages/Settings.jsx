import React, { useState, useEffect } from "react";
import axios from "axios";
import { Settings as SettingsIcon, Database, Shield, Bell, TestTube } from "lucide-react";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Input } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";
import { toast } from "sonner";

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

const Settings = () => {
  const [ftmoLimits, setFtmoLimits] = useState({
    dailyLossLimit: 5.0,
    maxDrawdown: 10.0,
    newsFilter: true,
    weekendClosing: true
  });

  const [riskManagement, setRiskManagement] = useState({
    riskPerTrade: 1.0,
    initialBalance: 10000.0
  });

  const [loading, setLoading] = useState(true);
  const [testTrade, setTestTrade] = useState({
    symbol: "EURUSD",
    order_type: "BUY",
    volume: 0.01,
    sl_percent: 2.0,
    tp_percent: 3.0
  });
  const [testTradeLoading, setTestTradeLoading] = useState(false);
  const [tradingMode, setTradingMode] = useState({ mode: "MOCK", loading: true });

  useEffect(() => {
    loadSettings();
    loadTradingMode();
  }, []);

  const loadTradingMode = async () => {
    try {
      const response = await axios.get(`${API}/live/test-trade/status`);
      setTradingMode({ ...response.data, loading: false });
    } catch (error) {
      console.error("Error loading trading mode:", error);
      setTradingMode({ mode: "UNKNOWN", loading: false });
    }
  };

  const loadSettings = async () => {
    try {
      const response = await axios.get(`${API}/settings`);
      const settings = response.data;
      
      if (settings.ftmo_daily_loss_limit !== undefined) {
        setFtmoLimits({
          dailyLossLimit: settings.ftmo_daily_loss_limit,
          maxDrawdown: settings.ftmo_max_drawdown,
          newsFilter: settings.ftmo_news_filter !== undefined ? settings.ftmo_news_filter : true,
          weekendClosing: settings.ftmo_weekend_closing !== undefined ? settings.ftmo_weekend_closing : true
        });
      }
      
      if (settings.risk_per_trade !== undefined || settings.initial_balance !== undefined) {
        setRiskManagement({
          riskPerTrade: settings.risk_per_trade !== undefined ? settings.risk_per_trade : 1.0,
          initialBalance: settings.initial_balance !== undefined ? settings.initial_balance : 10000.0
        });
      }
    } catch (error) {
      console.error("Error loading settings:", error);
      toast.error("Failed to load settings", {
        description: error.message
      });
    } finally {
      setLoading(false);
    }
  };

  const saveSettings = async () => {
    try {
      await axios.post(`${API}/settings`, {
        ftmo_daily_loss_limit: ftmoLimits.dailyLossLimit,
        ftmo_max_drawdown: ftmoLimits.maxDrawdown,
        ftmo_news_filter: ftmoLimits.newsFilter,
        ftmo_weekend_closing: ftmoLimits.weekendClosing,
        risk_per_trade: riskManagement.riskPerTrade,
        initial_balance: riskManagement.initialBalance
      });
      toast.success("Settings saved successfully!");
    } catch (error) {
      console.error("Error saving settings:", error);
      toast.error("Failed to save settings");
    }
  };

  if (loading) {
    return (
      <div className="p-8">
        <p className="text-white">Loading settings...</p>
      </div>
    );
  }

  return (
    <div className="p-8 space-y-8" data-testid="settings-page">
      {/* Header */}
      <div>
        <h1 className="text-4xl font-bold text-white mb-2" style={{ fontFamily: 'Space Grotesk, sans-serif' }}>
          Settings
        </h1>
        <p className="text-gray-400" style={{ fontFamily: 'Inter, sans-serif' }}>
          Configure your trading system and risk parameters
        </p>
      </div>

      {/* Risk Management */}
      <Card className="bg-gradient-to-br from-emerald-500/10 to-cyan-500/10 border-emerald-500/30 backdrop-blur-sm" data-testid="risk-management-card">
        <CardHeader>
          <CardTitle className="text-white flex items-center gap-2">
            <Shield className="w-5 h-5 text-emerald-400" />
            Risk Management (Adaptive)
          </CardTitle>
          <CardDescription className="text-gray-300">
            Configure position sizing and capital protection
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-6">
          <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
            <div className="space-y-2">
              <Label className="text-gray-200 font-medium">Risk per Trade (%)</Label>
              <Input
                type="number"
                step="0.1"
                min="0.1"
                max="5.0"
                value={riskManagement.riskPerTrade}
                onChange={(e) => setRiskManagement({...riskManagement, riskPerTrade: parseFloat(e.target.value)})}
                className="bg-white/10 border-emerald-500/30 text-white font-semibold"
                data-testid="risk-per-trade-input"
              />
              <p className="text-xs text-gray-300">
                Max risk per trade when account is in profit (auto-reduced to 0.5% in drawdown)
              </p>
            </div>
            <div className="space-y-2">
              <Label className="text-gray-200 font-medium">Initial Balance (USD)</Label>
              <Input
                type="number"
                step="100"
                min="100"
                value={riskManagement.initialBalance}
                onChange={(e) => setRiskManagement({...riskManagement, initialBalance: parseFloat(e.target.value)})}
                className="bg-white/10 border-emerald-500/30 text-white font-semibold"
                data-testid="initial-balance-input"
              />
              <p className="text-xs text-gray-300">
                Starting capital for drawdown calculation (FTMO: 10,000 USD)
              </p>
            </div>
          </div>

          {/* Risk Rules Info */}
          <div className="bg-gradient-to-r from-emerald-500/20 to-cyan-500/20 rounded-lg p-4 border border-emerald-500/30">
            <p className="text-sm font-semibold text-emerald-300 mb-2">🎯 Adaptive Risk Rules</p>
            <div className="space-y-1 text-xs text-gray-200">
              <p>🟢 <strong>Account in Profit</strong> (Balance ≥ Initial): Risk up to <strong>{riskManagement.riskPerTrade}%</strong> per trade</p>
              <p>🔴 <strong>Account in Drawdown</strong> (Balance &lt; Initial): Risk reduced to <strong>0.5%</strong> per trade</p>
              <p className="text-emerald-300 mt-2">✅ Automatic protection: Never risk more than configured limits</p>
            </div>
          </div>
        </CardContent>
      </Card>

      {/* FTMO Risk Management */}
      <Card className="bg-white/5 border-white/10 backdrop-blur-sm" data-testid="ftmo-limits-card">
        <CardHeader>
          <CardTitle className="text-white flex items-center gap-2">
            <Shield className="w-5 h-5" />
            FTMO Risk Limits
          </CardTitle>
          <CardDescription className="text-gray-400">Configure risk management parameters</CardDescription>
        </CardHeader>
        <CardContent className="space-y-6">
          <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
            <div className="space-y-2">
              <Label className="text-gray-300">Daily Loss Limit (%)</Label>
              <Input
                type="number"
                step="0.1"
                value={ftmoLimits.dailyLossLimit}
                onChange={(e) => setFtmoLimits({...ftmoLimits, dailyLossLimit: parseFloat(e.target.value)})}
                className="bg-white/5 border-white/10 text-white"
                data-testid="daily-loss-input"
              />
            </div>
            <div className="space-y-2">
              <Label className="text-gray-300">Max Drawdown (%)</Label>
              <Input
                type="number"
                step="0.1"
                value={ftmoLimits.maxDrawdown}
                onChange={(e) => setFtmoLimits({...ftmoLimits, maxDrawdown: parseFloat(e.target.value)})}
                className="bg-white/5 border-white/10 text-white"
                data-testid="max-drawdown-input"
              />
            </div>
          </div>

          <div className="space-y-4">
            <div className="flex items-center justify-between p-4 bg-white/5 rounded-lg border border-white/10" data-testid="news-filter-toggle">
              <div>
                <Label className="text-white font-medium">News Filter</Label>
                <p className="text-sm text-gray-400">Block trades ±2 min around high-impact news</p>
              </div>
              <Switch
                checked={ftmoLimits.newsFilter}
                onCheckedChange={(checked) => setFtmoLimits({...ftmoLimits, newsFilter: checked})}
              />
            </div>
            <div className="flex items-center justify-between p-4 bg-white/5 rounded-lg border border-white/10" data-testid="weekend-closing-toggle">
              <div>
                <Label className="text-white font-medium">Weekend Position Closing</Label>
                <p className="text-sm text-gray-400">Automatically close positions before weekend</p>
              </div>
              <Switch
                checked={ftmoLimits.weekendClosing}
                onCheckedChange={(checked) => setFtmoLimits({...ftmoLimits, weekendClosing: checked})}
              />
            </div>
          </div>
        </CardContent>
      </Card>

      {/* Performance Settings */}
      <Card className="bg-white/5 border-white/10 backdrop-blur-sm" data-testid="performance-card">
        <CardHeader>
          <CardTitle className="text-white flex items-center gap-2">
            <Database className="w-5 h-5" />
            Performance Optimizations
          </CardTitle>
          <CardDescription className="text-gray-400">Cache and optimization settings</CardDescription>
        </CardHeader>
        <CardContent>
          <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
            <div className="p-4 bg-emerald-500/10 rounded-lg border border-emerald-500/30">
              <p className="text-sm text-gray-400">MT5 Cache TTL</p>
              <p className="text-2xl font-bold text-white">5s</p>
            </div>
            <div className="p-4 bg-cyan-500/10 rounded-lg border border-cyan-500/30">
              <p className="text-sm text-gray-400">Indicator Cache Size</p>
              <p className="text-2xl font-bold text-white">10</p>
            </div>
            <div className="p-4 bg-purple-500/10 rounded-lg border border-purple-500/30">
              <p className="text-sm text-gray-400">FTMO Cache TTL</p>
              <p className="text-2xl font-bold text-white">1s</p>
            </div>
          </div>
        </CardContent>
      </Card>

      {/* Test Trade */}
      <Card className="bg-white/5 border-white/10 backdrop-blur-sm" data-testid="test-trade-card">
        <CardHeader>
          <CardTitle className="text-white flex items-center gap-2">
            <TestTube className="w-5 h-5" />
            Test Trade
          </CardTitle>
          <CardDescription className="text-gray-400">
            Execute a test trade with a small amount to verify your MT5 connection and trading setup
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <div className="space-y-2">
              <Label className="text-gray-300">Symbol</Label>
              <Input
                type="text"
                value={testTrade.symbol}
                onChange={(e) => setTestTrade({...testTrade, symbol: e.target.value.toUpperCase()})}
                className="bg-white/5 border-white/10 text-white"
                placeholder="EURUSD"
                data-testid="test-trade-symbol-input"
              />
            </div>
            <div className="space-y-2">
              <Label className="text-gray-300">Order Type</Label>
              <select
                value={testTrade.order_type}
                onChange={(e) => setTestTrade({...testTrade, order_type: e.target.value})}
                className="w-full bg-white/5 border border-white/10 text-white rounded-md px-3 py-2 focus:outline-none focus:ring-2 focus:ring-emerald-500"
                data-testid="test-trade-order-type-select"
              >
                <option value="BUY" className="bg-[#1a2236]">BUY</option>
                <option value="SELL" className="bg-[#1a2236]">SELL</option>
              </select>
            </div>
            <div className="space-y-2">
              <Label className="text-gray-300">Volume (Lots)</Label>
              <Input
                type="number"
                step="0.01"
                min="0.01"
                value={testTrade.volume}
                onChange={(e) => setTestTrade({...testTrade, volume: parseFloat(e.target.value) || 0.01})}
                className="bg-white/5 border-white/10 text-white"
                placeholder="0.01"
                data-testid="test-trade-volume-input"
              />
              <p className="text-xs text-gray-400">Minimum: 0.01 lots</p>
            </div>
            <div className="space-y-2">
              <Label className="text-gray-300">Stop Loss (%)</Label>
              <Input
                type="number"
                step="0.1"
                min="0.1"
                value={testTrade.sl_percent}
                onChange={(e) => setTestTrade({...testTrade, sl_percent: parseFloat(e.target.value) || 2.0})}
                className="bg-white/5 border-white/10 text-white"
                placeholder="2.0"
                data-testid="test-trade-sl-input"
              />
            </div>
            <div className="space-y-2">
              <Label className="text-gray-300">Take Profit (%)</Label>
              <Input
                type="number"
                step="0.1"
                min="0.1"
                value={testTrade.tp_percent}
                onChange={(e) => setTestTrade({...testTrade, tp_percent: parseFloat(e.target.value) || 3.0})}
                className="bg-white/5 border-white/10 text-white"
                placeholder="3.0"
                data-testid="test-trade-tp-input"
              />
            </div>
          </div>
          
          <div className="pt-4 border-t border-white/10">
            {/* Trading Mode Indicator */}
            <div className={`mb-4 p-3 rounded-lg border ${
              tradingMode.mode === "REAL" 
                ? "bg-red-500/10 border-red-500/30" 
                : "bg-blue-500/10 border-blue-500/30"
            }`}>
              <p className="text-sm font-medium mb-1">
                <span className={tradingMode.mode === "REAL" ? "text-red-300" : "text-blue-300"}>
                  Trading Mode: {tradingMode.mode}
                </span>
              </p>
              <p className="text-xs text-gray-400">
                {tradingMode.mode === "REAL_BRIDGE" 
                  ? "✅ REAL MT5 Bridge connected - trades will execute on your LIVE FTMO account!"
                  : tradingMode.mode === "REAL" 
                  ? "⚠️ REAL trading is enabled - trades will execute on your live account!"
                  : tradingMode.mode === "REAL (disabled)"
                  ? "ℹ️ MT5 is connected but LIVE_TRADING_ENABLED=false - trades will be simulated"
                  : "ℹ️ Mock mode - trades are simulated. Connect to MT5 above for real trading."
                }
              </p>
            </div>
            
            <div className="bg-yellow-500/10 border border-yellow-500/30 rounded-lg p-4 mb-4">
              <p className="text-sm text-yellow-200 font-medium mb-2">⚠️ Important</p>
              <p className="text-xs text-yellow-200/80">
                {tradingMode.mode === "REAL"
                  ? "This will execute a REAL trade on your MT5 account. Make sure you are connected and have sufficient margin."
                  : "To execute trades on your real FTMO account:"
                }
              </p>
              {tradingMode.mode !== "REAL" && (
                <ol className="text-xs text-yellow-200/80 mt-2 ml-4 list-decimal space-y-1">
                  <li>Enter your MT5 credentials (Account, Password, Server) above</li>
                  <li>Click the "Connect" button to connect to your FTMO account</li>
                  <li>Once connected, trades will execute on your real account</li>
                </ol>
              )}
            </div>
            
            <Button
              onClick={async () => {
                // Confirmation dialog
                const confirmed = window.confirm(
                  `Are you sure you want to execute a ${testTrade.order_type} order?\n\n` +
                  `Symbol: ${testTrade.symbol}\n` +
                  `Volume: ${testTrade.volume} lots\n` +
                  `Stop Loss: ${testTrade.sl_percent}%\n` +
                  `Take Profit: ${testTrade.tp_percent}%\n\n` +
                  `⚠️ This may execute a REAL trade if live trading is enabled!`
                );
                
                if (!confirmed) return;
                
                setTestTradeLoading(true);
                
                // Show loading notification
                toast.info(`Executing ${testTrade.order_type} order...`, {
                  description: `${testTrade.symbol} - ${testTrade.volume} lots`,
                  duration: 2000
                });
                
                try {
                  console.log("🚀 Sending test trade request:", {
                    url: `${API}/live/test-trade`,
                    data: {
                      symbol: testTrade.symbol,
                      order_type: testTrade.order_type,
                      volume: testTrade.volume,
                      sl_percent: testTrade.sl_percent,
                      tp_percent: testTrade.tp_percent
                    }
                  });
                  
                  const response = await axios.post(`${API}/live/test-trade`, {
                    symbol: testTrade.symbol,
                    order_type: testTrade.order_type,
                    volume: testTrade.volume,
                    sl_percent: testTrade.sl_percent,
                    tp_percent: testTrade.tp_percent
                  });
                  
                  console.log("✅ Test trade response:", response.data);
                  
                  if (response.data && response.data.success) {
                    const ticket = response.data.deal || response.data.ticket;
                    const entryPrice = response.data.entry_price;
                    const slPrice = response.data.sl_price;
                    const tpPrice = response.data.tp_price;
                    
                    toast.success(`✅ ${testTrade.order_type} Order Executed!`, {
                      description: ticket 
                        ? `Ticket: ${ticket} | Entry: ${formatFixed(entryPrice, 5)} | SL: ${formatFixed(slPrice, 5)} | TP: ${formatFixed(tpPrice, 5)}`
                        : response.data.message || "Order placed successfully",
                      duration: 8000
                    });
                    
                    // Log details to console for debugging
                    console.log("Test trade details:", response.data);
                  } else {
                    const errorMsg = response.data?.error || response.data?.detail || "Test trade failed";
                    console.error("❌ Test trade failed:", response.data);
                    toast.error("Trade execution failed", {
                      description: errorMsg,
                      duration: 5000
                    });
                  }
                } catch (error) {
                  console.error("❌ Test trade error details:", {
                    message: error.message,
                    response: error.response?.data,
                    status: error.response?.status,
                    statusText: error.response?.statusText,
                    config: error.config
                  });
                  
                  let errorMsg = "Unknown error";
                  let errorDescription = "";
                  
                  if (error.response?.data?.detail) {
                    errorMsg = error.response.data.detail;
                  } else if (error.response?.data?.error) {
                    errorMsg = error.response.data.error;
                  } else if (error.message) {
                    errorMsg = error.message;
                  }
                  
                  if (error.response?.status === 0 || error.code === 'ERR_NETWORK') {
                    errorMsg = "Cannot connect to backend";
                    errorDescription = "Make sure the backend server is running on port 8001";
                  } else if (error.response?.status === 400) {
                    errorDescription = "Check MT5 is open and symbol is available";
                  } else if (error.response?.status === 500) {
                    errorDescription = "Server error - check backend logs";
                  }
                  
                  toast.error(errorMsg, {
                    description: errorDescription || `Status: ${error.response?.status || 'N/A'}`,
                    duration: 10000
                  });
                } finally {
                  setTestTradeLoading(false);
                  // Reload trading mode after trade attempt
                  loadTradingMode();
                }
              }}
              disabled={testTradeLoading}
              className="bg-gradient-to-r from-orange-500 to-red-500 hover:from-orange-600 hover:to-red-600 text-white px-6 py-2 rounded-lg font-semibold disabled:opacity-50 disabled:cursor-not-allowed"
              data-testid="execute-test-trade-btn"
            >
              <TestTube className="w-4 h-4 mr-2" />
              {testTradeLoading ? "Executing..." : "Execute Test Trade"}
            </Button>
          </div>
        </CardContent>
      </Card>

      {/* Save Button */}
      <div className="flex justify-end">
        <Button
          onClick={saveSettings}
          className="bg-gradient-to-r from-emerald-500 to-cyan-500 hover:from-emerald-600 hover:to-cyan-600 text-white px-8 py-2 rounded-lg font-semibold"
          data-testid="save-settings-btn"
        >
          <SettingsIcon className="w-4 h-4 mr-2" />
          Save Settings
        </Button>
      </div>
    </div>
  );
};

export default Settings;
