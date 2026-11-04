import React, { useEffect, useRef, useState } from 'react';
import { createChart } from 'lightweight-charts';
import { Button } from './ui/button';
import { Play, Pause, SkipForward, SkipBack, RefreshCw, Sun, Moon, Pencil, Minus, Square, Circle, TrendingUp, Trash2, Send, Brain } from 'lucide-react';
import axios from 'axios';

const BACKEND_URL = process.env.REACT_APP_BACKEND_URL;
const API = `${BACKEND_URL}/api`;

const toFiniteNumber = (value) => {
  if (typeof value === 'number') {
    return Number.isFinite(value) ? value : null;
  }
  if (typeof value === 'string' && value.trim() !== '') {
    const parsed = Number(value);
    return Number.isFinite(parsed) ? parsed : null;
  }
  return null;
};

const formatFixed = (value, digits = 2, fallback = 'N/A') => {
  const n = toFiniteNumber(value);
  return n === null ? fallback : n.toFixed(digits);
};

export const priceDigits = (symbol) => {
  const s = String(symbol || '').toUpperCase();
  if (s.includes('JPY') || s.includes('XAG')) return 3;
  if (s.includes('XAU') || s.includes('OIL') || (s.startsWith('US') && !s.startsWith('USD'))) return 2;
  return 5;
};

// Bars are stamped in broker time (New York + 7 h), signal logs in UTC.
const brokerSeconds = (timestamp) => {
  const text = String(timestamp || '');
  const ms = Date.parse(/(Z|[+-]\d\d:\d\d)$/.test(text) ? text : `${text}Z`);
  if (Number.isNaN(ms)) return null;
  const newYork = new Date(ms).toLocaleString('sv-SE', { timeZone: 'America/New_York' });
  return Date.parse(`${newYork.replace(' ', 'T')}Z`) / 1000 + 7 * 3600;
};

const TradingChart = ({ log, activeTimeframe = 'M15', setActiveTimeframe = null }) => {
  const digits = priceDigits(log?.symbol);
  const chartContainerRef = useRef(null);
  const chartRef = useRef(null);
  const candlestickSeriesRef = useRef(null);

  // Playback state
  const [isPlaying, setIsPlaying] = useState(false);
  const [currentBarIndex, setCurrentBarIndex] = useState(100); // Start at end
  const [candlestickData, setCandlestickData] = useState([]);
  const playbackIntervalRef = useRef(null);
  const [loadingCandles, setLoadingCandles] = useState(true);

  // FVG, OB, and EQH/EQL zones data
  const [fvgBullishZones, setFvgBullishZones] = useState([]);
  const [fvgBearishZones, setFvgBearishZones] = useState([]);
  const [obBullishZones, setObBullishZones] = useState([]);
  const [obBearishZones, setObBearishZones] = useState([]);
  const [eqhZones, setEqhZones] = useState([]);
  const [eqlZones, setEqlZones] = useState([]);
  const [indicatorsSnapshot, setIndicatorsSnapshot] = useState({});
  const [atrValues, setAtrValues] = useState([]);
  const [premiumDiscount, setPremiumDiscount] = useState(null);
  const [fetchError, setFetchError] = useState(null);

  // Click-to-analyze state
  const [selectedBar, setSelectedBar] = useState(null);
  const [clickedIndicators, setClickedIndicators] = useState(null);

  // Theme state
  const [isDarkTheme, setIsDarkTheme] = useState(true);

  // Telegram state
  const [sendingToTelegram, setSendingToTelegram] = useState(false);

  // NanoGPT analysis state
  const [analyzingWithNano, setAnalyzingWithNano] = useState(false);
  const [nanoGptResult, setNanoGptResult] = useState(null);
  const [showNanoConfirm, setShowNanoConfirm] = useState(false);

  // Send signal + chart screenshot to Telegram
  const sendToTelegram = async () => {
    if (!log) return;

    setSendingToTelegram(true);
    try {
      // Step 1: Capture chart screenshot using Lightweight Charts takeScreenshot()
      let chartImageBase64 = null;
      
      if (chartRef.current) {
        try {
          // takeScreenshot() returns a canvas element
          const canvas = chartRef.current.takeScreenshot();
          if (canvas) {
            chartImageBase64 = canvas.toDataURL('image/png').split(',')[1]; // Get base64 without prefix
            console.log("📸 Chart screenshot captured successfully");
          }
        } catch (screenshotError) {
          console.warn("⚠️ Could not capture chart screenshot:", screenshotError);
        }
      }

      // Step 2: Send signal data + chart image to backend
      const payload = {
        ...log,
        chart_image_base64: chartImageBase64,
      };

      const response = await axios.post(`${API}/live/signal-logs/send-telegram`, payload, {
        maxContentLength: 50 * 1024 * 1024, // 50MB max
        maxBodyLength: 50 * 1024 * 1024,
      });

      if (response.data.success) {
        console.log("✅ Signal sent to Telegram!");
        alert(response.data.message || "Signal sent to Telegram successfully!");
      } else {
        alert(`⚠️ ${response.data.error || 'Unknown error'}`);
      }
    } catch (error) {
      console.error("❌ Error sending to Telegram:", error);
      const errorMsg = error.response?.data?.detail || error.message || "Failed to send to Telegram";
      alert(`Error: ${errorMsg}`);
    } finally {
      setSendingToTelegram(false);
    }
  };

  // ── NanoGPT multi-timeframe chart analysis (with Telegram confirmation) ──
  const analyzeWithNanoGPT = async () => {
    if (!log || !chartRef.current) return;

    setAnalyzingWithNano(true);
    setNanoGptResult(null);

    try {
      // Step 1: Send confirmation request to Telegram via backend
      const confirmPayload = {
        symbol: log.symbol,
        signal: log.signal,
        strategy_name: log.strategy_name || log.strategy,
        entry_price: log.entry_price || log.current_price,
        stop_loss_price: log.stop_loss || log.stop_loss_price,
        take_profit_price: log.take_profit || log.take_profit_price,
        rr_ratio: log.rr_ratio,
        timeframes: log.timeframes || [log.timeframe || 'M15'],
        reason: log.reason || '',
        reasons: Array.isArray(log.reasons) ? log.reasons : [],
      };

      const confirmResp = await axios.post(`${API}/live/nano-confirm`, confirmPayload);

      if (!confirmResp.data.success) {
        alert(`⚠️ ${confirmResp.data.error || 'Erreur lors de la demande de confirmation'}`);
        setAnalyzingWithNano(false);
        return;
      }

      const pendingId = confirmResp.data.pending_id;

      // Step 2: Poll Telegram status until user responds (or expires)
      let status = 'pending';
      let pollCount = 0;
      const maxPolls = 150; // ~5 minutes at 2s interval

      while (status === 'pending' && pollCount < maxPolls) {
        await new Promise(r => setTimeout(r, 2000));

        try {
          const statusResp = await axios.get(`${API}/live/nano-status/${pendingId}`);
          status = statusResp.data.status;

          if (status === 'rejected') {
            alert('❌ Analyse NanoGPT annulée via Telegram.');
            setAnalyzingWithNano(false);
            return;
          }

          if (status === 'expired') {
            alert('⏰ Délai de confirmation expiré (5 min). Veuillez réessayer.');
            setAnalyzingWithNano(false);
            return;
          }

          if (status === 'unknown') {
            alert('⚠️ Demande non trouvée. Veuillez réessayer.');
            setAnalyzingWithNano(false);
            return;
          }
        } catch (pollErr) {
          console.warn('Polling error, retrying:', pollErr.message);
        }

        pollCount++;
      }

      if (status !== 'confirmed') {
        alert('⏰ En attente de confirmation Telegram... (Si rien ne se passe, vérifiez vos messages Telegram)');
        setAnalyzingWithNano(false);
        return;
      }

      // Step 3: User confirmed on Telegram — the BACKEND generates the
      // strategy-specific charts and calls NanoGPT itself (no API key in the
      // browser). We simply poll nano-status until the report is ready.
      const timeframes = log.timeframes || [log.timeframe || 'M15'];
      let report = null;
      let reportTfs = timeframes;
      let backendError = null;
      let finalStatus = 'confirmed';
      let analysisPolls = 0;
      const maxAnalysisPolls = 90; // ~3 minutes at 2s interval

      while (finalStatus === 'confirmed' && analysisPolls < maxAnalysisPolls) {
        await new Promise(r => setTimeout(r, 2000));
        try {
          const statusResp = await axios.get(`${API}/live/nano-status/${pendingId}`);
          finalStatus = statusResp.data.status;
          if (finalStatus === 'done') {
            report = statusResp.data.data?.report;
            reportTfs = statusResp.data.data?.timeframes || timeframes;
          } else if (finalStatus === 'error') {
            backendError = statusResp.data.data?.error || "Erreur backend pendant l'analyse";
          }
        } catch (pollErr) {
          console.warn('Analysis polling error, retrying:', pollErr.message);
        }
        analysisPolls++;
      }

      if (backendError) {
        throw new Error(backendError);
      }
      if (!report) {
        throw new Error("Analyse non terminée dans le délai imparti. Le rapport reste disponible sur Telegram.");
      }

      setNanoGptResult({ analysis: report, timeframes: reportTfs });
    } catch (error) {
      console.error('NanoGPT analysis failed:', error);
      alert(`NanoGPT analysis failed: ${error.message}`);
    } finally {
      setAnalyzingWithNano(false);
    }
  };

  // Drawing state
  const [drawingMode, setDrawingMode] = useState(null); // 'line', 'horizontal', 'rectangle', 'circle', 'trendline'
  const [drawings, setDrawings] = useState([]);

  // Additional indicator data from API (VWAP, BB, Volume Profile)
  const [vwapValues, setVwapValues] = useState([]);
  const [vwapStd, setVwapStd] = useState([]);
  const [bbUpper, setBbUpper] = useState([]);
  const [bbLower, setBbLower] = useState([]);
  const [bbBasis, setBbBasis] = useState([]);
  const [volumeProfile, setVolumeProfile] = useState(null);

  // Indicator visibility toggles (auto-saved to database)
  // Neutral defaults: nothing SMC until a strategy is displayed.
  const [indicatorSettings, setIndicatorSettings] = useState({
    showMAFast: false,
    showMASlow: false,
    showBOS: false,
    showCHoCH: false,
    showFVG: false,
    showOB: false,
    showEQH: false,
    showEQL: false,
    showSweep: false,
    showSessions: false,
    showATR: false,
    showPremiumDiscount: false,
    showJudasLevels: false,
    // New per-strategy indicators:
    showVWAP: false,
    showBB: false,
    showVolumeProfile: false,
    showFibLevels: false,
    showKillzones: false,
    showQWI: false,
    showRegimeVol: false,
    showRSIMulti: false,
  });

  // ─── Strategy → default indicator visibility map ───────────────────────────
  const STRATEGY_VISIBILITY = {
    RSI:                   { showMAFast: true,  showMASlow: false, showBOS: false, showCHoCH: false, showFVG: false, showOB: false, showEQH: false, showEQL: false, showSweep: false, showSessions: false, showATR: true,  showPremiumDiscount: false, showJudasLevels: false, showVWAP: false, showBB: false, showVolumeProfile: false, showFibLevels: false, showKillzones: false },
    EMA_PULLBACK_TREND:     { showMAFast: true,  showMASlow: true,  showBOS: true,  showCHoCH: true,  showFVG: true,  showOB: true,  showEQH: true,  showEQL: true,  showSweep: true,  showSessions: false, showATR: true,  showPremiumDiscount: false, showJudasLevels: false, showVWAP: false, showBB: false, showVolumeProfile: false, showFibLevels: false, showKillzones: false },
    MovingAverage:         { showMAFast: true,  showMASlow: true,  showBOS: false, showCHoCH: false, showFVG: false, showOB: false, showEQH: false, showEQL: false, showSweep: false, showSessions: false, showATR: true,  showPremiumDiscount: false, showJudasLevels: false, showVWAP: false, showBB: false, showVolumeProfile: false, showFibLevels: false, showKillzones: false },
    ASIAN_RANGE_BREAKOUT:  { showMAFast: true,  showMASlow: true,  showBOS: true,  showCHoCH: true,  showFVG: true,  showOB: false, showEQH: false, showEQL: false, showSweep: false, showSessions: false, showATR: false, showPremiumDiscount: false, showJudasLevels: false, showVWAP: false, showBB: false, showVolumeProfile: false, showFibLevels: false, showKillzones: false },
    ORB_LONDON_OPEN:       { showMAFast: true,  showMASlow: false, showBOS: false, showCHoCH: false, showFVG: false, showOB: false, showEQH: false, showEQL: false, showSweep: false, showSessions: false, showATR: false, showPremiumDiscount: false, showJudasLevels: false, showVWAP: false, showBB: false, showVolumeProfile: false, showFibLevels: false, showKillzones: false },
    LIQUIDITY_SWEEP_REVERSAL: { showMAFast: false, showMASlow: false, showBOS: true, showCHoCH: true, showFVG: true, showOB: true, showEQH: true, showEQL: true, showSweep: true, showSessions: false, showATR: false, showPremiumDiscount: false, showJudasLevels: false, showVWAP: false, showBB: false, showVolumeProfile: false, showFibLevels: false, showKillzones: false },
    TJR:                   { showMAFast: false, showMASlow: false, showBOS: true,  showCHoCH: true,  showFVG: true,  showOB: true,  showEQH: true,  showEQL: true,  showSweep: true,  showSessions: false, showATR: false, showPremiumDiscount: false, showJudasLevels: false, showVWAP: false, showBB: false, showVolumeProfile: false, showFibLevels: false, showKillzones: false },
    SMC_ICT_LIQUIDITY:     { showMAFast: true,  showMASlow: true,  showBOS: true,  showCHoCH: true,  showFVG: true,  showOB: true,  showEQH: true,  showEQL: true,  showSweep: true,  showSessions: false, showATR: true,  showPremiumDiscount: true,  showJudasLevels: false, showVWAP: false, showBB: false, showVolumeProfile: false, showFibLevels: true,  showKillzones: false },
    SMC_ICT:               { showMAFast: true,  showMASlow: true,  showBOS: true,  showCHoCH: true,  showFVG: true,  showOB: true,  showEQH: true,  showEQL: true,  showSweep: true,  showSessions: false, showATR: true,  showPremiumDiscount: true,  showJudasLevels: false, showVWAP: false, showBB: false, showVolumeProfile: false, showFibLevels: true,  showKillzones: false },
    SMC_ICT_BEST:          { showMAFast: true,  showMASlow: true,  showBOS: true,  showCHoCH: true,  showFVG: true,  showOB: true,  showEQH: true,  showEQL: true,  showSweep: true,  showSessions: false, showATR: true,  showPremiumDiscount: true,  showJudasLevels: false, showVWAP: false, showBB: false, showVolumeProfile: false, showFibLevels: true,  showKillzones: false },
    SMC_ICT_BOOST:         { showMAFast: true,  showMASlow: true,  showBOS: true,  showCHoCH: true,  showFVG: true,  showOB: true,  showEQH: true,  showEQL: true,  showSweep: true,  showSessions: false, showATR: true,  showPremiumDiscount: true,  showJudasLevels: false, showVWAP: false, showBB: false, showVolumeProfile: false, showFibLevels: true,  showKillzones: false },
    TRADING_SASHA:        { showMAFast: false, showMASlow: false, showBOS: true,  showCHoCH: true,  showFVG: true,  showOB: true,  showEQH: true,  showEQL: true,  showSweep: false, showSessions: false, showATR: false, showPremiumDiscount: true,  showJudasLevels: false, showVWAP: false, showBB: false, showVolumeProfile: false, showFibLevels: true,  showKillzones: true  },
    KILLZONE_ORDER_BLOCK:  { showMAFast: false, showMASlow: false, showBOS: false, showCHoCH: false, showFVG: true,  showOB: true,  showEQH: false, showEQL: false, showSweep: false, showSessions: true,  showATR: false, showPremiumDiscount: false, showJudasLevels: false, showVWAP: false, showBB: false, showVolumeProfile: false, showFibLevels: false, showKillzones: true  },
    ICT_SILVER_BULLET:     { showMAFast: false, showMASlow: false, showBOS: false, showCHoCH: false, showFVG: true,  showOB: true,  showEQH: true,  showEQL: true,  showSweep: true,  showSessions: false, showATR: false, showPremiumDiscount: false, showJudasLevels: false, showVWAP: false, showBB: false, showVolumeProfile: false, showFibLevels: false, showKillzones: false },
    VWAP_INSTITUTIONAL_REVERSAL: { showMAFast: true,  showMASlow: true,  showBOS: false, showCHoCH: false, showFVG: false, showOB: false, showEQH: false, showEQL: false, showSweep: false, showSessions: false, showATR: false, showPremiumDiscount: false, showJudasLevels: false, showVWAP: true,  showBB: false, showVolumeProfile: false, showFibLevels: false, showKillzones: false },
    VolumeProfile_FTMO:    { showMAFast: true,  showMASlow: false, showBOS: false, showCHoCH: false, showFVG: false, showOB: false, showEQH: false, showEQL: false, showSweep: false, showSessions: false, showATR: false, showPremiumDiscount: false, showJudasLevels: false, showVWAP: false, showBB: false, showVolumeProfile: true,  showFibLevels: false, showKillzones: false },
    BB_SQUEEZE_SCALPING:   { showMAFast: true,  showMASlow: false, showBOS: false, showCHoCH: false, showFVG: false, showOB: false, showEQH: false, showEQL: false, showSweep: false, showSessions: false, showATR: false, showPremiumDiscount: false, showJudasLevels: false, showVWAP: false, showBB: true,  showVolumeProfile: false, showFibLevels: false, showKillzones: false },
    CHOON_SCALP:           { showMAFast: true,  showMASlow: false, showBOS: false, showCHoCH: false, showFVG: false, showOB: false, showEQH: false, showEQL: false, showSweep: false, showSessions: false, showATR: false, showPremiumDiscount: false, showJudasLevels: false, showVWAP: false, showBB: true,  showVolumeProfile: false, showFibLevels: false, showKillzones: false },
    PEPIJN_PYRAMID:        { showMAFast: false, showMASlow: false, showBOS: true,  showCHoCH: true,  showFVG: true,  showOB: true,  showEQH: false, showEQL: false, showSweep: false, showSessions: false, showATR: false, showPremiumDiscount: false, showJudasLevels: false, showVWAP: false, showBB: false, showVolumeProfile: false, showFibLevels: true,  showKillzones: false },
    JUAN_SWING_FIB:        { showMAFast: false, showMASlow: false, showBOS: false, showCHoCH: false, showFVG: false, showOB: false, showEQH: false, showEQL: false, showSweep: false, showSessions: false, showATR: false, showPremiumDiscount: false, showJudasLevels: false, showVWAP: false, showBB: false, showVolumeProfile: false, showFibLevels: true,  showKillzones: false },
    MACRO_NEWS_SNIPER:     { showMAFast: true,  showMASlow: false, showBOS: false, showCHoCH: false, showFVG: false, showOB: false, showEQH: false, showEQL: false, showSweep: false, showSessions: false, showATR: true,  showPremiumDiscount: false, showJudasLevels: false, showVWAP: false, showBB: false, showVolumeProfile: false, showFibLevels: false, showKillzones: false },
    PAUL_COT_FUNDAMENTAL:  { showMAFast: false, showMASlow: false, showBOS: false, showCHoCH: false, showFVG: false, showOB: false, showEQH: false, showEQL: false, showSweep: false, showSessions: false, showATR: true,  showPremiumDiscount: false, showJudasLevels: false, showVWAP: false, showBB: false, showVolumeProfile: false, showFibLevels: false, showKillzones: false },
    MOMENTUM_CROSS_ASSET:  { showMAFast: false, showMASlow: false, showBOS: false, showCHoCH: false, showFVG: false, showOB: false, showEQH: false, showEQL: false, showSweep: false, showSessions: false, showATR: false, showPremiumDiscount: false, showJudasLevels: false, showVWAP: false, showBB: false, showVolumeProfile: false, showFibLevels: false, showKillzones: false },
    QNN_REGIME:            { showMAFast: false, showMASlow: false, showBOS: false, showCHoCH: false, showFVG: false, showOB: false, showEQH: false, showEQL: false, showSweep: false, showSessions: false, showATR: false, showPremiumDiscount: false, showJudasLevels: false, showVWAP: false, showBB: false, showVolumeProfile: false, showFibLevels: false, showKillzones: false },
    TRIPLE_RSI_MEAN_REVERSION: { showMAFast: false, showMASlow: false, showBOS: false, showCHoCH: false, showFVG: false, showOB: false, showEQH: false, showEQL: false, showSweep: false, showSessions: false, showATR: false, showPremiumDiscount: false, showJudasLevels: false, showVWAP: false, showBB: false, showVolumeProfile: false, showFibLevels: false, showKillzones: false },
    STATISTICAL_ARBITRAGE: { showMAFast: false, showMASlow: false, showBOS: false, showCHoCH: false, showFVG: false, showOB: false, showEQH: false, showEQL: false, showSweep: false, showSessions: false, showATR: false, showPremiumDiscount: false, showJudasLevels: false, showVWAP: false, showBB: false, showVolumeProfile: false, showFibLevels: false, showKillzones: false },
    ICT_KILLZONE_JUDAS:    { showMAFast: true,  showMASlow: false, showBOS: false, showCHoCH: false, showFVG: true,  showOB: false, showEQH: true,  showEQL: true,  showSweep: true,  showSessions: true,  showATR: false, showPremiumDiscount: false, showJudasLevels: true,  showVWAP: false, showBB: false, showVolumeProfile: false, showFibLevels: true,  showKillzones: true  },
    TREND_RSI_PULLBACK:    { showMAFast: false, showMASlow: false, showBOS: false, showCHoCH: false, showFVG: false, showOB: false, showEQH: false, showEQL: false, showSweep: false, showSessions: false, showATR: false, showPremiumDiscount: false, showJudasLevels: false, showVWAP: false, showBB: false, showVolumeProfile: false, showFibLevels: false, showKillzones: false },
  };

  // Aliases (mirror of backend StrategyFactory._ALIASES) so that any persisted
  // strategy name resolves to its canonical STRATEGY_VISIBILITY key.
  const STRATEGY_ALIASES = {
    RSI_STRATEGY: 'RSI',
    RSI_MEAN_REVERSION: 'RSI',
    MOVING_AVERAGE: 'MovingAverage',
    VOLUME_PROFILE: 'VolumeProfile_FTMO',
    VOLUME_PROFILE_FTMO: 'VolumeProfile_FTMO',
    GAMMA_SCALPING: 'BB_SQUEEZE_SCALPING',
    BB_SQUEEZE: 'BB_SQUEEZE_SCALPING',
    SILVER_BULLET: 'ICT_SILVER_BULLET',
    TJR_STRATEGY: 'TJR',
    ASIAN_RANGE: 'ASIAN_RANGE_BREAKOUT',
    EMA_PULLBACK: 'EMA_PULLBACK_TREND',
    EMA_TREND_PULLBACK_EDGE: 'EMA_PULLBACK_TREND',
    RSI2_MEAN_REVERSION_EDGE: 'TREND_RSI_PULLBACK',
    BOLLINGER_REVERSION_EDGE: 'SMC_ICT_BEST',
    LIQUIDITY_SWEEP: 'LIQUIDITY_SWEEP_REVERSAL',
    VWAP_REVERSAL: 'VWAP_INSTITUTIONAL_REVERSAL',
    KILLZONE_OB: 'KILLZONE_ORDER_BLOCK',
    STAT_ARB: 'STATISTICAL_ARBITRAGE',
    STATISTICAL_ARBITRATION: 'STATISTICAL_ARBITRAGE',
    TRIPLE_RSI: 'TRIPLE_RSI_MEAN_REVERSION',
    ORB: 'ORB_LONDON_OPEN',
    Swing: 'TRADING_SASHA',
    MACD: 'TREND_RSI_PULLBACK',
    SupportResistance: 'SMC_ICT',
    PriceAction: 'TRADING_SASHA',
    SupplyDemand: 'SMC_ICT_LIQUIDITY',
  };

  // Unknown strategy → explicit clean chart (never keep stale SMC overlays).
  const CLEAN_VISIBILITY = {
    showMAFast: false, showMASlow: false, showBOS: false, showCHoCH: false,
    showFVG: false, showOB: false, showEQH: false, showEQL: false,
    showSweep: false, showSessions: false, showATR: false,
    showPremiumDiscount: false, showJudasLevels: false,
    showVWAP: false, showBB: false, showVolumeProfile: false,
    showFibLevels: false, showKillzones: false,
  };

  const resolveStrategyKey = (name) => {
    if (!name || name === 'default') return null;
    if (STRATEGY_VISIBILITY[name]) return name;
    const aliased = STRATEGY_ALIASES[name];
    if (aliased && STRATEGY_VISIBILITY[aliased]) return aliased;
    return null; // unknown → clean fallback
  };

  // Apply strategy defaults when log changes (but preserve user toggles they've changed)
  const strategyKey = log?.strategy_name || log?.strategy || 'default';
  useEffect(() => {
    const canonical = resolveStrategyKey(strategyKey);
    const strategyDefaults = (canonical && STRATEGY_VISIBILITY[canonical]) || CLEAN_VISIBILITY;
    if (!canonical && strategyKey !== 'default') {
      console.warn(`[TradingChart] Unknown strategy '${strategyKey}' — clean chart fallback`);
    }
    setIndicatorSettings(prev => ({ ...prev, ...strategyDefaults }));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [strategyKey]);

  // Load indicator settings from database on mount, then re-apply the current
  // strategy defaults on top so stale persisted SMC overlays never win.
  useEffect(() => {
    const loadSettings = async () => {
      try {
        const response = await axios.get(`${API}/user/indicator-settings`);
        if (response.data.success && response.data.settings) {
          const canonical = resolveStrategyKey(log?.strategy_name || log?.strategy);
          const strategyDefaults = (canonical && STRATEGY_VISIBILITY[canonical]) || {};
          setIndicatorSettings((prev) => ({
            ...prev,
            ...response.data.settings,
            ...strategyDefaults,
          }));
        }
      } catch (error) {
        console.log("Using default indicator settings");
      }
    };
    loadSettings();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Auto-save indicator settings to database when they change
  useEffect(() => {
    const saveSettings = async () => {
      try {
        await axios.post(`${API}/user/indicator-settings`, indicatorSettings);
        console.log("✅ Indicator settings saved");
      } catch (error) {
        console.error("❌ Error saving indicator settings:", error);
      }
    };

    // Debounce: only save after user stops changing settings for 500ms
    const timeoutId = setTimeout(saveSettings, 500);
    return () => clearTimeout(timeoutId);
  }, [indicatorSettings]);

  // Fetch real candles from MT5
  const fetchCandles = async () => {
    if (!log || !log.symbol) return;

    try {
      setLoadingCandles(true);
      const timeframe = activeTimeframe || log.timeframe || "M15";
      console.log(`Fetching candles for ${log.symbol} on ${timeframe}...`);
      const response = await axios.get(`${API}/live/candles/${log.symbol}?timeframe=${timeframe}&bars=1000`);

      if (response.data.success && response.data.candles && response.data.candles.length > 0) {
        console.log(`✅ Loaded ${response.data.candles.length} candles from MT5`);
        setCandlestickData(response.data.candles);
        setCurrentBarIndex(response.data.candles.length);

        setFvgBullishZones(response.data.fvg_bullish_zones || []);
        setFvgBearishZones(response.data.fvg_bearish_zones || []);
        setObBullishZones(response.data.ob_bullish_zones || []);
        setObBearishZones(response.data.ob_bearish_zones || []);
        setEqhZones(response.data.eqh_zones || []);
        setEqlZones(response.data.eql_zones || []);
        setIndicatorsSnapshot(response.data.indicators_snapshot || {});
        setAtrValues(response.data.atr_values || []);
        setPremiumDiscount(response.data.premium_discount || null);
        setVwapValues(response.data.vwap_values || []);
        setVwapStd(response.data.vwap_std || []);
        setBbUpper(response.data.bb_upper || []);
        setBbLower(response.data.bb_lower || []);
        setBbBasis(response.data.bb_basis || []);
        setVolumeProfile(response.data.volume_profile || null);

        setLoadingCandles(false);
      } else {
        const errMsg = response.data?.error || "No candles returned from API";
        console.warn("⚠️ " + errMsg);
        setFetchError(errMsg);
      }
    } catch (error) {
      console.error("❌ Error fetching candles:", error.response?.data || error.message);
      setFetchError(error.response?.data?.error || error.message);
    }
  };

  useEffect(() => {
    fetchCandles();
  }, [log?.symbol, activeTimeframe]);

  useEffect(() => {
    if (!chartContainerRef.current || !log || candlestickData.length === 0) return;

    // Theme colors
    const themeColors = isDarkTheme ? {
      background: '#0a0e27',
      textColor: '#d1d4dc',
      gridColor: 'rgba(197, 203, 206, 0.1)',
      borderColor: 'rgba(197, 203, 206, 0.2)',
      upColor: '#10b981',
      downColor: '#ef4444',
    } : {
      background: '#ffffff',
      textColor: '#1f2937',
      gridColor: 'rgba(0, 0, 0, 0.1)',
      borderColor: 'rgba(0, 0, 0, 0.2)',
      upColor: '#10b981',
      downColor: '#ef4444',
    };

    // Create chart
    const chart = createChart(chartContainerRef.current, {
      width: chartContainerRef.current.clientWidth,
      height: 600,
      layout: {
        background: { color: themeColors.background },
        textColor: themeColors.textColor,
      },
      grid: {
        vertLines: { color: themeColors.gridColor },
        horzLines: { color: themeColors.gridColor },
      },
      crosshair: {
        mode: 1,
      },
      rightPriceScale: {
        visible: true,
        borderVisible: true,
        borderColor: themeColors.borderColor,
        autoScale: true,
        mode: 0,
        ticksVisible: true,
        scaleMargins: {
          top: 0.05,
          bottom: 0.05,
        },
      },
      timeScale: {
        visible: true,
        borderVisible: true,
        borderColor: themeColors.borderColor,
        timeVisible: true,
        secondsVisible: false,
      },
    });

    chartRef.current = chart;

    // Create candlestick series
    const candlestickSeries = chart.addCandlestickSeries({
      upColor: '#10b981',
      downColor: '#ef4444',
      borderVisible: false,
      wickUpColor: '#10b981',
      wickDownColor: '#ef4444',
      priceFormat: {
        type: 'price',
        precision: digits,
        minMove: 10 ** -digits,
      },
    });
    candlestickSeriesRef.current = candlestickSeries;

    // Use fetched candlestick data (filter duplicates to ensure unique timestamps)
    const fullData = candlestickData.filter((candle, index, arr) =>
      index === 0 || candle.time !== arr[index - 1].time
    );

    // Show only current progress
    const visibleData = fullData.slice(0, currentBarIndex);
    candlestickSeries.setData(visibleData);

    // Use indicators from API response (calculated from chart data) if available,
    // otherwise fall back to log.indicators_snapshot
    const hasApiIndicators = indicatorsSnapshot && Object.keys(indicatorsSnapshot).length > 0;
    const indicators = hasApiIndicators ? indicatorsSnapshot : (log.indicators_snapshot || {});
    const strategyMeta =
      log && log.strategy_metadata && typeof log.strategy_metadata === 'object'
        ? log.strategy_metadata
        : {};

    // ========== ENTRY SIGNAL MARKER + BOS/CHoCH MARKERS ==========
    const markers = [];

    // Entry signal marker (only for BUY/SELL, not HOLD)
    if (log.signal === 'BUY' || log.signal === 'SELL') {
      // No arrow when the signal is older than the bars on screen.
      const signalSeconds = brokerSeconds(log.timestamp);
      const signalBar = signalSeconds === null ? undefined : visibleData.filter(c => c.time <= signalSeconds).pop();
      if (signalBar) {
        markers.push({
          time: signalBar.time,
          position: log.signal === 'BUY' ? 'belowBar' : 'aboveBar',
          color: log.signal === 'BUY' ? '#10b981' : '#ef4444',
          shape: log.signal === 'BUY' ? 'arrowUp' : 'arrowDown',
          text: `${log.signal} @ ${formatFixed(log.entry_price ?? log.current_price, digits)}`,
        });
      }
    }

    // ========== BOS EVENTS (TradingView style: label + short line) ==========
    if (indicatorSettings.showBOS && indicators.bos_events && indicators.bos_events.length > 0) {
      indicators.bos_events.forEach((event) => {
        // Only show events within visible data range
        const lastVisibleTime = visibleData.length > 0 ? visibleData[visibleData.length - 1].time : 0;
        if (event.time > lastVisibleTime) return;

        // Add "BOS" text marker at the break candle
        markers.push({
          time: event.time,
          position: event.direction === 'bullish' ? 'aboveBar' : 'belowBar',
          color: event.direction === 'bullish' ? '#10b981' : '#ef4444',
          shape: 'circle',
          text: 'BOS',
        });

        // Draw short dashed line from swing point to break point at the swing price level
        if (event.start_time && event.start_time < event.time) {
          const bosLine = chart.addLineSeries({
            color: event.direction === 'bullish' ? '#10b981' : '#ef4444',
            lineWidth: 1,
            lineStyle: 2, // dashed
            priceLineVisible: false,
            lastValueVisible: false,
            crosshairMarkerVisible: false,
          });
          bosLine.setData([
            { time: event.start_time, value: event.price },
            { time: event.time, value: event.price }
          ]);
        }
      });
    }

    // ========== CHoCH EVENTS (TradingView style: label + short line) ==========
    if (indicatorSettings.showCHoCH && indicators.choch_events && indicators.choch_events.length > 0) {
      indicators.choch_events.forEach((event) => {
        const lastVisibleTime = visibleData.length > 0 ? visibleData[visibleData.length - 1].time : 0;
        if (event.time > lastVisibleTime) return;

        // Add "ChoCH" text marker at the break candle
        markers.push({
          time: event.time,
          position: event.direction === 'bullish' ? 'aboveBar' : 'belowBar',
          color: '#f59e0b', // Amber for CHoCH
          shape: 'circle',
          text: 'ChoCH',
        });

        // Draw short dashed line from swing point to break point
        if (event.start_time && event.start_time < event.time) {
          const chochLine = chart.addLineSeries({
            color: '#f59e0b',
            lineWidth: 1,
            lineStyle: 2, // dashed
            priceLineVisible: false,
            lastValueVisible: false,
            crosshairMarkerVisible: false,
          });
          chochLine.setData([
            { time: event.start_time, value: event.price },
            { time: event.time, value: event.price }
          ]);
        }
      });
    }

    // NOTE: markers are set AFTER all indicators (BOS, ChoCH, EQH, EQL) have been added below

    // ========== STOP LOSS & TAKE PROFIT DISPLAY ==========
    const entryPrice = toFiniteNumber(log.entry_price) ?? toFiniteNumber(log.current_price);
    const slPrice = toFiniteNumber(log.stop_loss_price) ?? toFiniteNumber(log.stop_loss);
    const tpPrice = toFiniteNumber(log.take_profit_price) ?? toFiniteNumber(log.take_profit);

    // Stop Loss Zone (Red) - Enhanced visibility
    if (slPrice !== null) {
      // Main SL line
      candlestickSeries.createPriceLine({
        price: slPrice,
        color: '#ef4444',
        lineWidth: 4, // Thicker for better visibility
        lineStyle: 0, // solid
        axisLabelVisible: true,
        title: `🛑 STOP LOSS ${formatFixed(slPrice, digits)}`,
      });

      // Add SL shaded zone (risk zone)
      if (entryPrice !== null && slPrice !== entryPrice) {
        const slZoneSeries = chart.addAreaSeries({
          topColor: 'rgba(239, 68, 68, 0.15)',
          bottomColor: 'rgba(239, 68, 68, 0.05)',
          lineColor: 'transparent',
          lineWidth: 0,
          priceLineVisible: false,
          lastValueVisible: false,
          crosshairMarkerVisible: false,
        });

        const slZoneTop = Math.max(slPrice, entryPrice);
        const slZoneBottom = Math.min(slPrice, entryPrice);
        // Filter to ensure unique timestamps
        const slZoneData = fullData
          .slice(0, currentBarIndex)
          .filter((d, index, arr) => index === 0 || d.time !== arr[index - 1].time)
          .map(d => ({
            time: d.time,
            value: slZoneTop
          }));
        slZoneSeries.setData(slZoneData);
      }
    }

    // Take Profit Zone (Green) - Enhanced visibility
    if (tpPrice !== null) {
      // Main TP line
      candlestickSeries.createPriceLine({
        price: tpPrice,
        color: '#10b981',
        lineWidth: 4, // Thicker for better visibility
        lineStyle: 0,
        axisLabelVisible: true,
        title: `🎯 TAKE PROFIT ${formatFixed(tpPrice, digits)}`,
      });

      // Add TP shaded zone (profit zone)
      if (entryPrice !== null && tpPrice !== entryPrice) {
        const tpZoneSeries = chart.addAreaSeries({
          topColor: 'rgba(16, 185, 129, 0.15)',
          bottomColor: 'rgba(16, 185, 129, 0.05)',
          lineColor: 'transparent',
          lineWidth: 0,
          priceLineVisible: false,
          lastValueVisible: false,
          crosshairMarkerVisible: false,
        });

        const tpZoneTop = Math.max(tpPrice, entryPrice);
        const tpZoneBottom = Math.min(tpPrice, entryPrice);
        // Filter to ensure unique timestamps
        const tpZoneData = fullData
          .slice(0, currentBarIndex)
          .filter((d, index, arr) => index === 0 || d.time !== arr[index - 1].time)
          .map(d => ({
            time: d.time,
            value: tpZoneTop
          }));
        tpZoneSeries.setData(tpZoneData);
      }
    }

    // Entry Price marker (yellow dot on the Y-axis, only for BUY/SELL)
    if (entryPrice !== null && (log.signal === 'BUY' || log.signal === 'SELL')) {
      candlestickSeries.createPriceLine({
        price: entryPrice,
        color: '#fbbf24',
        lineWidth: 0,       // no visible line
        lineStyle: 2,
        axisLabelVisible: true,
        title: `ENTRY ${formatFixed(entryPrice, digits)}`,
      });
    }

    // ========== FEATURE 3: TRADING SESSION OVERLAYS ==========
    if (indicatorSettings.showSessions) {
      // Add session background colors using histogram series as background
      const sessionSeries = chart.addHistogramSeries({
        priceFormat: { type: 'price' },
        priceScaleId: '',
        scaleMargins: { top: 0, bottom: 0 },
      });

      // Filter to ensure unique timestamps
      const sessionData = fullData
        .filter((candle, index, arr) => index === 0 || candle.time !== arr[index - 1].time)
        .map(candle => {
          const date = new Date(candle.time * 1000);
          const hour = date.getUTCHours();

          // Determine session (UTC times)
          let sessionColor = 'rgba(100, 100, 100, 0.05)'; // Default
          if (hour >= 0 && hour < 8) {
            sessionColor = 'rgba(255, 193, 7, 0.08)'; // Asian (Yellow)
          } else if (hour >= 8 && hour < 16) {
            sessionColor = 'rgba(33, 150, 243, 0.08)'; // London (Blue)
          } else if (hour >= 13 && hour < 21) {
            sessionColor = 'rgba(76, 175, 80, 0.08)'; // New York (Green)
          }

          return {
            time: candle.time,
            value: candle.high * 1.005, // Place above price
            color: sessionColor,
          };
        });

      sessionSeries.setData(sessionData);
    }

    // ========== MOVING AVERAGES (MA) - CURVED LINES ==========
    // MA Fast (20-period) - Blue curved line
    if (indicatorSettings.showMAFast) {
      const maFastData = fullData
        .slice(0, currentBarIndex)
        .filter(d => d.ma_fast !== null && d.ma_fast !== undefined)
        .filter((d, index, arr) => index === 0 || d.time !== arr[index - 1].time)
        .map(d => ({
          time: d.time,
          value: d.ma_fast
        }));

      if (maFastData.length > 0) {
        const maFastSeries = chart.addLineSeries({
          color: '#3b82f6', // Blue
          lineWidth: 2,
          lineStyle: 0, // solid
          priceLineVisible: false,
          lastValueVisible: true,
          crosshairMarkerVisible: true,
          title: 'MA Fast (20)',
        });
        maFastSeries.setData(maFastData);
      }
    }

    // MA Slow (50-period) - Amber/Orange curved line
    if (indicatorSettings.showMASlow) {
      const maSlowData = fullData
        .slice(0, currentBarIndex)
        .filter(d => d.ma_slow !== null && d.ma_slow !== undefined)
        .filter((d, index, arr) => index === 0 || d.time !== arr[index - 1].time)
        .map(d => ({
          time: d.time,
          value: d.ma_slow
        }));

      if (maSlowData.length > 0) {
        const maSlowSeries = chart.addLineSeries({
          color: '#f59e0b', // Amber/Orange
          lineWidth: 2,
          lineStyle: 0, // solid
          priceLineVisible: false,
          lastValueVisible: true,
          crosshairMarkerVisible: true,
          title: 'MA Slow (50)',
        });
        maSlowSeries.setData(maSlowData);
      }
    }

    // ========== ATR (Average True Range) as dotted red line ==========
    if (indicatorSettings.showATR && atrValues && atrValues.length > 0) {
      const atrData = [];
      for (let i = 0; i < visibleData.length; i++) {
        const atrIdx = candlestickData.indexOf(candlestickData.find(c => c.time === visibleData[i].time));
        const atrVal = atrIdx >= 0 ? atrValues[atrIdx] : null;
        if (atrVal !== null && atrVal !== undefined && atrVal > 0) {
          atrData.push({ time: visibleData[i].time, value: atrVal });
        }
      }
      if (atrData.length > 0) {
        const atrSeries = chart.addLineSeries({
          color: '#FF6B6B',
          lineWidth: 1,
          lineStyle: 1, // Dotted
          priceLineVisible: false,
          lastValueVisible: true,
          crosshairMarkerVisible: false,
          title: 'ATR (14)',
          priceScaleId: 'atr',
        });
        chart.priceScale('atr').applyOptions({
          scaleMargins: { top: 0.85, bottom: 0.02 },
        });
        atrSeries.setData(atrData);
      }
    }

    // ========== VWAP (Institutional Reversal + other VWAP strategies) ==========
    if (indicatorSettings.showVWAP && vwapValues && vwapValues.length > 0) {
      const vwapData = [];
      for (let i = 0; i < visibleData.length; i++) {
        const idx = candlestickData.indexOf(candlestickData.find(c => c.time === visibleData[i].time));
        const vw = idx >= 0 ? vwapValues[idx] : null;
        if (vw !== null && vw !== undefined) {
          vwapData.push({ time: visibleData[i].time, value: vw });
        }
      }
      if (vwapData.length > 0) {
        const vwapSeries = chart.addLineSeries({
          color: '#06b6d4', // Cyan
          lineWidth: 2,
          lineStyle: 0,
          priceLineVisible: false,
          lastValueVisible: true,
          crosshairMarkerVisible: true,
          title: 'VWAP',
        });
        vwapSeries.setData(vwapData);

        // ±1σ / ±2σ / ±2.5σ deviation bands
        const sdBands = [
          { label: '+1σ', factor: 1, color: 'rgba(6, 182, 212, 0.25)', style: 1 },
          { label: '-1σ', factor: -1, color: 'rgba(6, 182, 212, 0.25)', style: 1 },
          { label: '+2σ', factor: 2, color: 'rgba(6, 182, 212, 0.15)', style: 2 },
          { label: '-2σ', factor: -2, color: 'rgba(6, 182, 212, 0.15)', style: 2 },
          { label: '+2.5σ', factor: 2.5, color: 'rgba(6, 182, 212, 0.08)', style: 3 },
          { label: '-2.5σ', factor: -2.5, color: 'rgba(6, 182, 212, 0.08)', style: 3 },
        ];
        sdBands.forEach(({ label, factor, color, style }) => {
          const bandData = [];
          for (let i = 0; i < visibleData.length; i++) {
            const idx = candlestickData.indexOf(candlestickData.find(c => c.time === visibleData[i].time));
            const vw = idx >= 0 ? vwapValues[idx] : null;
            const std = idx >= 0 ? vwapStd[idx] : null;
            if (vw !== null && vw !== undefined && std !== null && std !== undefined) {
              bandData.push({ time: visibleData[i].time, value: vw + factor * std });
            }
          }
          if (bandData.length > 0) {
            const bandSeries = chart.addLineSeries({
              color,
              lineWidth: 1,
              lineStyle: style,
              priceLineVisible: false,
              lastValueVisible: false,
              crosshairMarkerVisible: false,
              title: label,
            });
            bandSeries.setData(bandData);
          }
        });
      }
    }

    // ========== BOLLINGER BANDS (BB_SQUEEZE_SCALPING, CHOON_SCALP) ==========
    if (indicatorSettings.showBB && bbUpper && bbLower && bbBasis) {
      const bbUpperData = [];
      const bbLowerData = [];
      const bbBasisData = [];
      for (let i = 0; i < visibleData.length; i++) {
        const idx = candlestickData.indexOf(candlestickData.find(c => c.time === visibleData[i].time));
        if (idx >= 0 && bbUpper[idx] !== null && bbLower[idx] !== null) {
          bbUpperData.push({ time: visibleData[i].time, value: bbUpper[idx] });
          bbLowerData.push({ time: visibleData[i].time, value: bbLower[idx] });
          if (bbBasis[idx] !== null) {
            bbBasisData.push({ time: visibleData[i].time, value: bbBasis[idx] });
          }
        }
      }
      if (bbUpperData.length > 0) {
        const bbUpperSeries = chart.addLineSeries({
          color: '#9333ea', // Purple
          lineWidth: 1,
          lineStyle: 0,
          priceLineVisible: false,
          lastValueVisible: false,
          crosshairMarkerVisible: false,
          title: 'BB Upper',
        });
        bbUpperSeries.setData(bbUpperData);

        const bbLowerSeries = chart.addLineSeries({
          color: '#9333ea',
          lineWidth: 1,
          lineStyle: 0,
          priceLineVisible: false,
          lastValueVisible: false,
          crosshairMarkerVisible: false,
          title: 'BB Lower',
        });
        bbLowerSeries.setData(bbLowerData);

        if (bbBasisData.length > 0) {
          const bbBasisSeries = chart.addLineSeries({
            color: '#a855f7', // Lighter purple for basis
            lineWidth: 1,
            lineStyle: 2,
            priceLineVisible: false,
            lastValueVisible: false,
            crosshairMarkerVisible: false,
            title: 'BB Basis',
          });
          bbBasisSeries.setData(bbBasisData);
        }
      }
    }

    // ========== VOLUME PROFILE (VolumeProfile_FTMO) ==========
    if (indicatorSettings.showVolumeProfile && volumeProfile && volumeProfile.poc !== null) {
      const { poc, vah, val } = volumeProfile;
      if (poc !== null && poc !== undefined) {
        const addVPLevel = (price, color, title) => {
          if (typeof price !== 'number' || !Number.isFinite(price)) return;
          candlestickSeries.createPriceLine({
            price,
            color,
            lineWidth: 2,
            lineStyle: 1, // dotted
            axisLabelVisible: true,
            title,
          });
        };
        addVPLevel(poc, '#facc15', `POC ${formatFixed(poc, digits)}`);
        if (vah !== null && vah !== undefined) addVPLevel(vah, '#ef4444', `VAH ${formatFixed(vah, digits)}`);
        if (val !== null && val !== undefined) addVPLevel(val, '#10b981', `VAL ${formatFixed(val, digits)}`);
      }
    }

    // ========== FIBONACCI LEVELS (PEPIJN_PYRAMID, JUAN_SWING_FIB, SMC variants) ==========
    // Draw Fib levels 50%, 61.8%, 78.6% using premiumDiscount swing range
    if (indicatorSettings.showFibLevels && premiumDiscount && premiumDiscount.swing_high && premiumDiscount.swing_low) {
      const fibHigh = toFiniteNumber(premiumDiscount.swing_high);
      const fibLow = toFiniteNumber(premiumDiscount.swing_low);
      if (fibHigh !== null && fibLow !== null && fibHigh !== fibLow) {
        const range = fibHigh - fibLow;
        const fibLevels = [
          { label: '50%', pct: 0.50, color: '#6b7280' },
          { label: '61.8%', pct: 0.618, color: '#9ca3af' },
          { label: '78.6%', pct: 0.786, color: '#4b5563' },
        ];
        fibLevels.forEach(({ label, pct, color }) => {
          const fibPrice = fibLow + range * pct;
          candlestickSeries.createPriceLine({
            price: fibPrice,
            color,
            lineWidth: 1,
            lineStyle: 2,
            axisLabelVisible: true,
            title: `${label} ${formatFixed(fibPrice, digits)}`,
          });
        });
      }
    }

    // ========== PREMIUM / DISCOUNT ZONES (Fibonacci) ==========
    const pdSwingHigh = toFiniteNumber(premiumDiscount?.swing_high);
    const pdSwingLow = toFiniteNumber(premiumDiscount?.swing_low);
    const pdEquilibrium = toFiniteNumber(premiumDiscount?.equilibrium);
    if (
      indicatorSettings.showPremiumDiscount &&
      premiumDiscount &&
      pdSwingHigh !== null &&
      pdSwingLow !== null &&
      pdEquilibrium !== null
    ) {
      const pd = {
        ...premiumDiscount,
        swing_high: pdSwingHigh,
        swing_low: pdSwingLow,
        equilibrium: pdEquilibrium,
      };
      const lastVisibleTime = visibleData.length > 0 ? visibleData[visibleData.length - 1].time : null;
      const firstVisibleTime = visibleData.length > 0 ? visibleData[0].time : null;

      if (lastVisibleTime) {
        // Equilibrium line (50% Fibonacci) — orange dashed
        candlestickSeries.createPriceLine({
          price: pd.equilibrium,
          color: '#FFA500',
          lineWidth: 2,
          lineStyle: 2, // Dashed
          axisLabelVisible: true,
          title: `EQ ${formatFixed(pd.equilibrium, digits)}`,
        });

        // Premium zone top (swing high)
        candlestickSeries.createPriceLine({
          price: pd.swing_high,
          color: '#ef4444',
          lineWidth: 1,
          lineStyle: 1, // Dotted
          axisLabelVisible: true,
          title: 'Swing High',
        });

        // Discount zone bottom (swing low)
        candlestickSeries.createPriceLine({
          price: pd.swing_low,
          color: '#10b981',
          lineWidth: 1,
          lineStyle: 1,
          axisLabelVisible: true,
          title: 'Swing Low',
        });

        // Fibonacci levels (thin gray lines)
        const fibLevels = ['0.236', '0.382', '0.618', '0.786'];
        fibLevels.forEach(level => {
          const levelPrice = toFiniteNumber(pd.levels?.[level]);
          if (levelPrice !== null) {
            candlestickSeries.createPriceLine({
              price: levelPrice,
              color: '#404040',
              lineWidth: 1,
              lineStyle: 1,
              axisLabelVisible: false,
              title: `Fib ${level}`,
            });
          }
        });

        // Premium zone (red semi-transparent) using BaselineSeries
        if (visibleData.length >= 2) {
          const premZone = chart.addBaselineSeries({
            baseValue: { type: 'price', price: pd.equilibrium },
            topFillColor1: 'rgba(255, 0, 0, 0.06)',
            topFillColor2: 'rgba(255, 0, 0, 0.06)',
            topLineColor: 'transparent',
            topLineWidth: 0,
            bottomFillColor1: 'transparent',
            bottomFillColor2: 'transparent',
            bottomLineColor: 'transparent',
            bottomLineWidth: 0,
            priceLineVisible: false,
            lastValueVisible: false,
            crosshairMarkerVisible: false,
          });
          premZone.setData(visibleData.map(d => ({ time: d.time, value: pd.swing_high })));

          // Discount zone (green semi-transparent)
          const discZone = chart.addBaselineSeries({
            baseValue: { type: 'price', price: pd.swing_low },
            topFillColor1: 'rgba(0, 255, 0, 0.06)',
            topFillColor2: 'rgba(0, 255, 0, 0.06)',
            topLineColor: 'transparent',
            topLineWidth: 0,
            bottomFillColor1: 'transparent',
            bottomFillColor2: 'transparent',
            bottomLineColor: 'transparent',
            bottomLineWidth: 0,
            priceLineVisible: false,
            lastValueVisible: false,
            crosshairMarkerVisible: false,
          });
          discZone.setData(visibleData.map(d => ({ time: d.time, value: pd.equilibrium })));
        }
      }
    }

    // ========== FVG, OB AS FILLED RECTANGLES (BaselineSeries) ==========
    // Helper: render a zone as a filled rectangle using BaselineSeries
    const renderZoneRectangle = (zoneData, fillColor, borderColor, borderWidth, borderStyle, label) => {
      if (!zoneData || zoneData.upper === undefined || zoneData.lower === undefined) return;
      if (zoneData.upper <= zoneData.lower) return;

      // Get candle time points within the zone range for proper rectangle fill
      const zonePoints = visibleData
        .filter(d => d.time >= zoneData.start_time && d.time <= zoneData.end_time)
        .filter((d, idx, arr) => idx === 0 || d.time !== arr[idx - 1].time);

      // Need at least 2 points for visible rectangle
      if (zonePoints.length < 2) {
        if (zonePoints.length === 1) {
          const nextCandle = visibleData.find(d => d.time > zonePoints[0].time);
          if (nextCandle) zonePoints.push(nextCandle);
          else return;
        } else {
          return;
        }
      }

      // Create filled rectangle using BaselineSeries
      // BaselineSeries fills between the data value (upper) and the baseline (lower)
      const zoneSeries = chart.addBaselineSeries({
        baseValue: { type: 'price', price: zoneData.lower },
        topFillColor1: fillColor,
        topFillColor2: fillColor,
        topLineColor: borderColor,
        topLineWidth: borderWidth,
        topLineStyle: borderStyle,
        bottomFillColor1: 'transparent',
        bottomFillColor2: 'transparent',
        bottomLineColor: borderColor,
        bottomLineWidth: borderWidth,
        bottomLineStyle: borderStyle,
        priceLineVisible: false,
        lastValueVisible: false,
        crosshairMarkerVisible: false,
        title: label || '',
      });

      zoneSeries.setData(zonePoints.map(d => ({
        time: d.time,
        value: zoneData.upper
      })));
    };

    // ===== FVG Bullish zones (green filled rectangles, dashed borders) =====
    if (indicatorSettings.showFVG && fvgBullishZones && fvgBullishZones.length > 0) {
      fvgBullishZones.forEach((zone) => {
        renderZoneRectangle(zone, 'rgba(16, 185, 129, 0.25)', 'rgba(16, 185, 129, 0.8)', 1, 2, 'FVG Bull');
      });
    }

    // ===== FVG Bearish zones (red filled rectangles, dashed borders) =====
    if (indicatorSettings.showFVG && fvgBearishZones && fvgBearishZones.length > 0) {
      fvgBearishZones.forEach((zone) => {
        renderZoneRectangle(zone, 'rgba(239, 68, 68, 0.25)', 'rgba(239, 68, 68, 0.8)', 1, 2, 'FVG Bear');
      });
    }

    // ===== OB Bullish zones (green filled rectangles, solid borders) =====
    if (indicatorSettings.showOB && obBullishZones && obBullishZones.length > 0) {
      obBullishZones.forEach((zone) => {
        renderZoneRectangle(zone, 'rgba(34, 197, 94, 0.3)', 'rgba(34, 197, 94, 0.9)', 2, 0, 'OB Bull');
      });
    }

    // ===== OB Bearish zones (red filled rectangles, solid borders) =====
    if (indicatorSettings.showOB && obBearishZones && obBearishZones.length > 0) {
      obBearishZones.forEach((zone) => {
        renderZoneRectangle(zone, 'rgba(220, 38, 38, 0.3)', 'rgba(220, 38, 38, 0.9)', 2, 0, 'OB Bear');
      });
    }

    // ========== EQUAL HIGHS (EQH) - Unswept only ==========
    // EQH zones are active liquidity pools (not yet swept)
    // Displayed as: dotted line at level price + "EQH" label at each touch + extending line to current
    if (indicatorSettings.showEQH && eqhZones && eqhZones.length > 0) {
      const lastVisibleTime = visibleData.length > 0 ? visibleData[visibleData.length - 1].time : 0;

      eqhZones.forEach((zone) => {
        if (zone.start_time > lastVisibleTime) return;

        const displayPrice = zone.level || zone.price;
        const endTime = lastVisibleTime; // Extend to current (still active)

        // Add "EQH" marker at the last touch point
        const markerTime = zone.end_time <= lastVisibleTime ? zone.end_time : lastVisibleTime;
        markers.push({
          time: markerTime,
          position: 'aboveBar',
          color: '#a855f7',
          shape: 'circle',
          text: `EQH x${zone.count}`,
        });

        // Draw dotted line from first touch extending to current time (active level)
        if (zone.start_time < endTime) {
          const eqhLine = chart.addLineSeries({
            color: '#a855f7',
            lineWidth: 1,
            lineStyle: 1, // dotted
            priceLineVisible: false,
            lastValueVisible: false,
            crosshairMarkerVisible: false,
          });
          eqhLine.setData([
            { time: zone.start_time, value: displayPrice },
            { time: endTime, value: displayPrice }
          ]);
        }

        // Small markers at each individual touch
        if (zone.touch_times && zone.touch_times.length > 1) {
          zone.touch_times.forEach((t) => {
            if (t <= lastVisibleTime && t !== markerTime) {
              markers.push({
                time: t,
                position: 'aboveBar',
                color: 'rgba(168, 85, 247, 0.6)',
                shape: 'circle',
                text: '',
              });
            }
          });
        }
      });
    }

    // ========== EQUAL LOWS (EQL) - Unswept only ==========
    if (indicatorSettings.showEQL && eqlZones && eqlZones.length > 0) {
      const lastVisibleTime = visibleData.length > 0 ? visibleData[visibleData.length - 1].time : 0;

      eqlZones.forEach((zone) => {
        if (zone.start_time > lastVisibleTime) return;

        const displayPrice = zone.level || zone.price;
        const endTime = lastVisibleTime;

        const markerTime = zone.end_time <= lastVisibleTime ? zone.end_time : lastVisibleTime;
        markers.push({
          time: markerTime,
          position: 'belowBar',
          color: '#ec4899',
          shape: 'circle',
          text: `EQL x${zone.count}`,
        });

        if (zone.start_time < endTime) {
          const eqlLine = chart.addLineSeries({
            color: '#ec4899',
            lineWidth: 1,
            lineStyle: 1, // dotted
            priceLineVisible: false,
            lastValueVisible: false,
            crosshairMarkerVisible: false,
          });
          eqlLine.setData([
            { time: zone.start_time, value: displayPrice },
            { time: endTime, value: displayPrice }
          ]);
        }

        if (zone.touch_times && zone.touch_times.length > 1) {
          zone.touch_times.forEach((t) => {
            if (t <= lastVisibleTime && t !== markerTime) {
              markers.push({
                time: t,
                position: 'belowBar',
                color: 'rgba(236, 72, 153, 0.6)',
                shape: 'circle',
                text: '',
              });
            }
          });
        }
      });
    }

    // ========== LIQUIDITY SWEEPS ==========
    // Type A = wick sweep (same candle), Type B = outbreak & retest
    // Bearish sweep (orange-red): price swept above EQH/swing high → bearish signal
    // Bullish sweep (orange-green): price swept below EQL/swing low → bullish signal
    if (indicatorSettings.showSweep && indicators.sweep_events && indicators.sweep_events.length > 0) {
      const lastVisibleTime = visibleData.length > 0 ? visibleData[visibleData.length - 1].time : 0;

      indicators.sweep_events.forEach((event) => {
        if (event.time > lastVisibleTime) return;

        const isBearish = event.direction === 'bearish';
        const sweepColor = isBearish ? '#ff4757' : '#2ed573'; // red-ish / green-ish
        const typeLabel = event.type === 'A' ? 'SWEEP' : 'SWEEP';
        const sourceLabel = event.source === 'eqh' || event.source === 'eql' ? ` ${event.source.toUpperCase()}` : '';

        // Marker at the sweep candle
        markers.push({
          time: event.time,
          position: isBearish ? 'aboveBar' : 'belowBar',
          color: sweepColor,
          shape: 'square',
          text: `${typeLabel}${sourceLabel}`,
        });

        // Draw line from the liquidity level's start time to the sweep candle
        const lineStart = event.level_start_time || event.time;
        if (lineStart < event.time) {
          const sweepLine = chart.addLineSeries({
            color: sweepColor,
            lineWidth: 2,
            lineStyle: 2, // dashed
            priceLineVisible: false,
            lastValueVisible: false,
            crosshairMarkerVisible: false,
          });
          sweepLine.setData([
            { time: lineStart, value: event.price },
            { time: event.time, value: event.price }
          ]);
        }

        // Draw the "sweep area" as a small zone between level and extreme
        // Using BaselineSeries for the filled zone
        if (event.sweep_extreme && event.sweep_extreme !== event.price) {
          const zoneUpper = Math.max(event.price, event.sweep_extreme);
          const zoneLower = Math.min(event.price, event.sweep_extreme);

          // Find 2 unique time points around the sweep for the zone rectangle
          const sweepIdx = visibleData.findIndex(d => d.time >= event.time);
          if (sweepIdx >= 0) {
            const prevTime = sweepIdx > 0 ? visibleData[sweepIdx - 1].time : null;
            const sweepTime = visibleData[sweepIdx].time;
            const nextTime = sweepIdx < visibleData.length - 1 ? visibleData[sweepIdx + 1].time : null;

            // Need at least 2 distinct timestamps
            const zoneStart = prevTime && prevTime < sweepTime ? prevTime : sweepTime;
            const zoneEnd = nextTime && nextTime > sweepTime ? nextTime : null;

            if (zoneEnd && zoneStart < zoneEnd) {
              const sweepZone = chart.addBaselineSeries({
                baseValue: { type: 'price', price: zoneLower },
                topFillColor1: isBearish ? 'rgba(255, 71, 87, 0.25)' : 'rgba(46, 213, 115, 0.25)',
                topFillColor2: isBearish ? 'rgba(255, 71, 87, 0.1)' : 'rgba(46, 213, 115, 0.1)',
                topLineColor: sweepColor,
                topLineWidth: 1,
                topLineStyle: 2,
                bottomFillColor1: 'transparent',
                bottomFillColor2: 'transparent',
                bottomLineColor: 'transparent',
                bottomLineWidth: 0,
                priceLineVisible: false,
                lastValueVisible: false,
                crosshairMarkerVisible: false,
              });
              sweepZone.setData([
                { time: zoneStart, value: zoneUpper },
                { time: zoneEnd, value: zoneUpper },
              ]);
            }
          }
        }
      });
    }

    // ========== SET ALL MARKERS (Entry + BOS + ChoCH + EQH + EQL + SWEEP) ==========
    markers.sort((a, b) => a.time - b.time);
    const uniqueMarkers = markers.filter((m, idx, arr) =>
      idx === 0 || m.time !== arr[idx - 1].time || m.text !== arr[idx - 1].text
    );
    candlestickSeries.setMarkers(uniqueMarkers);

    // Add Liquidity Levels
    if (indicators.liquidity_bullish) {
      candlestickSeries.createPriceLine({
        price: indicators.liquidity_bullish,
        color: '#10b981',
        lineWidth: 1,
        lineStyle: 1,
        axisLabelVisible: true,
        title: 'Liq. Bullish',
      });
    }

    if (indicators.liquidity_bearish) {
      candlestickSeries.createPriceLine({
        price: indicators.liquidity_bearish,
        color: '#ef4444',
        lineWidth: 1,
        lineStyle: 1,
        axisLabelVisible: true,
        title: 'Liq. Bearish',
      });
    }

    // ========== ICT KILLZONE JUDAS-SPECIFIC LEVELS ==========
    if (indicatorSettings.showJudasLevels && log.strategy_name === 'ICT_KILLZONE_JUDAS') {
      const judas = {
        ...strategyMeta,
        ...(log.indicators_snapshot || {}),
      };

      const addLevel = (price, color, title, style = 2) => {
        if (typeof price !== 'number' || !Number.isFinite(price)) return;
        candlestickSeries.createPriceLine({
          price,
          color,
          lineWidth: 2,
          lineStyle: style,
          axisLabelVisible: true,
          title,
        });
      };

      addLevel(judas.sweep_level, '#f97316', 'Judas Sweep Lvl');
      addLevel(judas.sweep_extreme, '#fb7185', 'Judas Extreme');
      addLevel(judas.mss_break_level, '#22d3ee', 'MSS Break');
      addLevel(judas.fvg_low, '#06b6d4', 'FVG Low');
      addLevel(judas.fvg_high, '#0891b2', 'FVG High');
      addLevel(judas.ote_low, '#a855f7', 'OTE 62-79 Low');
      addLevel(judas.ote_high, '#9333ea', 'OTE 62-79 High');

      const lastVisibleTime = visibleData.length > 0 ? visibleData[visibleData.length - 1].time : null;
      if (lastVisibleTime && judas.killzone) {
        markers.push({
          time: lastVisibleTime,
          position: 'aboveBar',
          color: '#facc15',
          shape: 'arrowDown',
          text: `KZ ${judas.killzone}`,
        });
      }
    }

    // ========== FEATURE 5: CLICK TO ANALYZE ==========
    chart.subscribeCrosshairMove((param) => {
      if (param.time && param.point) {
        const barIndex = fullData.findIndex(d => d.time === param.time);
        if (barIndex >= 0) {
          const bar = fullData[barIndex];
          setSelectedBar({
            index: barIndex,
            time: new Date(bar.time * 1000).toLocaleString(),
            open: bar.open,
            high: bar.high,
            low: bar.low,
            close: bar.close,
          });
        }
      }
    });

    // ========== DRAWING MODE HANDLER ==========
    const handleChartClick = (param) => {
      if (!drawingMode || !param.point || !param.seriesData) return;

      const price = toFiniteNumber(candlestickSeries.coordinateToPrice(param.point.y));
      if (price === null) return;

      if (drawingMode === 'horizontal') {
        // Draw horizontal line
        const line = candlestickSeries.createPriceLine({
          price: price,
          color: '#3b82f6',
          lineWidth: 2,
          lineStyle: 2,
          axisLabelVisible: true,
          title: `Line ${formatFixed(price, 5, '0.00000')}`,
        });
        setDrawings(prev => [...prev, { type: 'horizontal', price, line }]);
      } else if (drawingMode === 'trendline') {
        // For trendline, we would need two points - simplified for now
        const line = candlestickSeries.createPriceLine({
          price: price,
          color: '#8b5cf6',
          lineWidth: 2,
          lineStyle: 0,
          axisLabelVisible: true,
          title: `Trend ${formatFixed(price, 5, '0.00000')}`,
        });
        setDrawings(prev => [...prev, { type: 'trendline', price, line }]);
      }
    };

    chart.subscribeClick(handleChartClick);

    // Handle resize
    const handleResize = () => {
      if (chartContainerRef.current && chartRef.current) {
        chartRef.current.applyOptions({
          width: chartContainerRef.current.clientWidth,
        });
      }
    };

    window.addEventListener('resize', handleResize);

    // Cleanup
    return () => {
      window.removeEventListener('resize', handleResize);
      if (playbackIntervalRef.current) {
        clearInterval(playbackIntervalRef.current);
      }
      if (chartRef.current) {
        chartRef.current.remove();
        chartRef.current = null;
      }
    };
  }, [log, currentBarIndex, isDarkTheme, drawingMode, candlestickData, indicatorSettings, indicatorsSnapshot, fvgBullishZones, fvgBearishZones, obBullishZones, obBearishZones, eqhZones, eqlZones, atrValues, premiumDiscount, vwapValues, vwapStd, bbUpper, bbLower, bbBasis, volumeProfile]);

  // ========== FEATURE 4: PLAYBACK CONTROLS ==========
  const handlePlayPause = () => {
    if (isPlaying) {
      // Pause
      clearInterval(playbackIntervalRef.current);
      setIsPlaying(false);
    } else {
      // Play
      setIsPlaying(true);
      playbackIntervalRef.current = setInterval(() => {
        setCurrentBarIndex(prev => {
          if (prev >= candlestickData.length) {
            clearInterval(playbackIntervalRef.current);
            setIsPlaying(false);
            return prev;
          }
          return prev + 1;
        });
      }, 500); // 500ms per bar
    }
  };

  const handleStepForward = () => {
    setCurrentBarIndex(prev => Math.min(prev + 1, candlestickData.length));
  };

  const handleStepBackward = () => {
    setCurrentBarIndex(prev => Math.max(prev - 1, 10));
  };

  const handleReset = () => {
    clearInterval(playbackIntervalRef.current);
    setIsPlaying(false);
    setCurrentBarIndex(10);
  };

  const indicators = log.indicators_snapshot || {};
  const entryPrice = toFiniteNumber(log.entry_price) ?? toFiniteNumber(log.current_price);
  const slPrice = toFiniteNumber(log.stop_loss_price) ?? toFiniteNumber(log.stop_loss);
  const tpPrice = toFiniteNumber(log.take_profit_price) ?? toFiniteNumber(log.take_profit);
  const rrRatio = toFiniteNumber(log.rr_ratio);
  const riskAmount = toFiniteNumber(log.risk_amount);
  const premiumZone = typeof premiumDiscount?.zone === 'string' ? premiumDiscount.zone : '';
  const fibLevelPct = (() => {
    const fib = toFiniteNumber(premiumDiscount?.fib_level);
    return fib === null ? null : fib * 100;
  })();
  const potentialProfit =
    riskAmount !== null && rrRatio !== null
      ? (riskAmount * rrRatio).toFixed(2)
      : 'N/A';
  const slDistancePct =
    slPrice !== null && entryPrice !== null && entryPrice !== 0
      ? `${((Math.abs(entryPrice - slPrice) / Math.abs(entryPrice)) * 100).toFixed(2)}%`
      : '';
  const tpDistancePct =
    tpPrice !== null && entryPrice !== null && entryPrice !== 0
      ? `${((Math.abs(tpPrice - entryPrice) / Math.abs(entryPrice)) * 100).toFixed(2)}%`
      : '';

  // Show error state
  if (fetchError) {
    return (
      <div className="relative w-full h-[600px] flex flex-col items-center justify-center bg-[#0a0e27] rounded-lg border border-red-500/30">
        <div className="flex flex-col items-center gap-3 p-6">
          <div className="text-red-400 text-4xl">⚠️</div>
          <div className="text-center">
            <p className="text-red-400 text-lg font-semibold">Chart Unavailable</p>
            <p className="text-gray-400 text-sm mt-2 max-w-md">{fetchError}</p>
          </div>
          <button
            onClick={() => { setFetchError(null); setLoadingCandles(true); fetchCandles(); }}
            className="mt-2 px-4 py-2 bg-blue-600 hover:bg-blue-700 text-white text-sm rounded transition-colors"
          >
            Retry
          </button>
        </div>
      </div>
    );
  }

  // Show loading state if no candles loaded yet
  if (loadingCandles || candlestickData.length === 0) {
    return (
      <div className="relative w-full h-[600px] flex items-center justify-center bg-[#0a0e27] rounded-lg border border-white/10">
        <div className="flex flex-col items-center gap-4">
          <RefreshCw className="w-8 h-8 animate-spin text-blue-500" />
          <div className="text-center">
            <p className="text-white text-lg font-semibold">Loading Real MT5 Candles</p>
            <p className="text-gray-400 text-sm mt-1">
              Fetching {log?.symbol} {log?.timeframe || 'M15'} data...
            </p>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="relative w-full space-y-4">

      {/* Theme Switch & Telegram Button */}
      <div className="flex items-center justify-between gap-2 p-3 bg-white/5 rounded-lg border border-white/10">
        <div className="flex items-center gap-2">
          <Button
            onClick={() => setIsDarkTheme(!isDarkTheme)}
            size="sm"
            variant="outline"
            className="bg-white/10 hover:bg-white/20 text-white border-white/20"
          >
            {isDarkTheme ? <Sun className="w-4 h-4" /> : <Moon className="w-4 h-4" />}
            <span className="ml-2">{isDarkTheme ? 'Light' : 'Dark'}</span>
          </Button>

          <Button
            onClick={sendToTelegram}
            disabled={sendingToTelegram}
            size="sm"
            variant="outline"
            className="bg-emerald-500/20 hover:bg-emerald-500/30 text-emerald-400 border-emerald-500/30"
          >
            <Send className="w-4 h-4" />
            <span className="ml-2">{sendingToTelegram ? 'Sending...' : 'Send to Telegram'}</span>
          </Button>

          <Button
            onClick={analyzeWithNanoGPT}
            disabled={analyzingWithNano}
            size="sm"
            variant="outline"
            className="bg-blue-500/20 hover:bg-blue-500/30 text-blue-400 border-blue-500/30"
            title="Analyze all timeframe charts with NanoGPT AI — confirmation required on Telegram"
          >
            <Brain className="w-4 h-4" />
            <span className="ml-2">{analyzingWithNano ? 'Telegram Confirm...' : 'AI Analysis'}</span>
          </Button>
        </div>
      </div>

      {/* ── NanoGPT Analysis Result Panel ── */}
      {nanoGptResult && (
        <div className="p-4 bg-white/5 rounded-lg border border-blue-500/30">
          <div className="flex items-center justify-between mb-3">
            <div className="flex items-center gap-2">
              <Brain className="w-4 h-4 text-blue-400" />
              <span className="text-blue-400 text-sm font-semibold">NanoGPT AI Analysis</span>
              <span className="text-gray-500 text-xs">
                ({nanoGptResult.timeframes.join(', ')})
              </span>
            </div>
            <button
              onClick={() => setNanoGptResult(null)}
              className="text-gray-500 hover:text-white text-sm"
            >
              ✕
            </button>
          </div>
          <div className="text-gray-300 text-xs leading-relaxed whitespace-pre-wrap max-h-96 overflow-y-auto">
            {nanoGptResult.analysis}
          </div>
        </div>
      )}

      {/* Chart Container */}
      <div ref={chartContainerRef} className="rounded-lg overflow-hidden border border-white/10" />

      {/* Drawing Mode Status */}
      {drawingMode && (
        <div className="flex items-center justify-center gap-2 p-2 bg-emerald-500/20 rounded text-sm text-emerald-300 border border-emerald-500/30">
          <Pencil className="w-4 h-4" />
          <span>Drawing Mode Active: {drawingMode === 'horizontal' ? 'Horizontal Line' : drawingMode === 'trendline' ? 'Trend Line' : drawingMode === 'rectangle' ? 'Rectangle' : ''}</span>
          <span className="text-xs opacity-70">Click on the chart to draw</span>
        </div>
      )}

      {/* ========== PLAYBACK CONTROLS & INDICATORS ========== */}
      <div className="flex items-center justify-between gap-3 p-3 bg-white/5 rounded-lg border border-white/10">
        {/* Playback Controls */}
        <div className="flex items-center gap-2">
          <Button
            onClick={handleReset}
            size="sm"
            variant="outline"
            className="bg-white/10 hover:bg-white/20 text-white border-white/20"
          >
            <RefreshCw className="w-4 h-4" />
          </Button>
          <Button
            onClick={handleStepBackward}
            size="sm"
            variant="outline"
            className="bg-white/10 hover:bg-white/20 text-white border-white/20"
          >
            <SkipBack className="w-4 h-4" />
          </Button>
          <Button
            onClick={handlePlayPause}
            size="sm"
            className="bg-emerald-500 hover:bg-emerald-600 text-white"
          >
            {isPlaying ? <Pause className="w-4 h-4" /> : <Play className="w-4 h-4" />}
          </Button>
          <Button
            onClick={handleStepForward}
            size="sm"
            variant="outline"
            className="bg-white/10 hover:bg-white/20 text-white border-white/20"
          >
            <SkipForward className="w-4 h-4" />
          </Button>
        </div>

        {/* Indicator Toggles - Auto-saved to Database */}
        <div className="flex items-center gap-2">
          <span className="text-xs text-gray-400 mr-1">Indicators:</span>
          <Button
            onClick={() => setIndicatorSettings(prev => ({ ...prev, showMAFast: !prev.showMAFast }))}
            size="sm"
            variant={indicatorSettings.showMAFast ? 'default' : 'outline'}
            className={indicatorSettings.showMAFast ? 'bg-blue-500 text-white' : 'bg-white/10 hover:bg-white/20 text-white border-white/20'}
          >
            MA Fast
          </Button>
          <Button
            onClick={() => setIndicatorSettings(prev => ({ ...prev, showMASlow: !prev.showMASlow }))}
            size="sm"
            variant={indicatorSettings.showMASlow ? 'default' : 'outline'}
            className={indicatorSettings.showMASlow ? 'bg-amber-500 text-white' : 'bg-white/10 hover:bg-white/20 text-white border-white/20'}
          >
            MA Slow
          </Button>
          <Button
            onClick={() => setIndicatorSettings(prev => ({ ...prev, showBOS: !prev.showBOS }))}
            size="sm"
            variant={indicatorSettings.showBOS ? 'default' : 'outline'}
            className={indicatorSettings.showBOS ? 'bg-green-500 text-white' : 'bg-white/10 hover:bg-white/20 text-white border-white/20'}
          >
            BOS
          </Button>
          <Button
            onClick={() => setIndicatorSettings(prev => ({ ...prev, showCHoCH: !prev.showCHoCH }))}
            size="sm"
            variant={indicatorSettings.showCHoCH ? 'default' : 'outline'}
            className={indicatorSettings.showCHoCH ? 'bg-amber-600 text-white' : 'bg-white/10 hover:bg-white/20 text-white border-white/20'}
          >
            CHoCH
          </Button>
          <Button
            onClick={() => setIndicatorSettings(prev => ({ ...prev, showFVG: !prev.showFVG }))}
            size="sm"
            variant={indicatorSettings.showFVG ? 'default' : 'outline'}
            className={indicatorSettings.showFVG ? 'bg-cyan-500 text-white' : 'bg-white/10 hover:bg-white/20 text-white border-white/20'}
          >
            FVG
          </Button>
          <Button
            onClick={() => setIndicatorSettings(prev => ({ ...prev, showOB: !prev.showOB }))}
            size="sm"
            variant={indicatorSettings.showOB ? 'default' : 'outline'}
            className={indicatorSettings.showOB ? 'bg-purple-500 text-white' : 'bg-white/10 hover:bg-white/20 text-white border-white/20'}
          >
            OB
          </Button>
          <Button
            onClick={() => setIndicatorSettings(prev => ({ ...prev, showEQH: !prev.showEQH }))}
            size="sm"
            variant={indicatorSettings.showEQH ? 'default' : 'outline'}
            className={indicatorSettings.showEQH ? 'bg-purple-500 text-white' : 'bg-white/10 hover:bg-white/20 text-white border-white/20'}
          >
            EQH
          </Button>
          <Button
            onClick={() => setIndicatorSettings(prev => ({ ...prev, showEQL: !prev.showEQL }))}
            size="sm"
            variant={indicatorSettings.showEQL ? 'default' : 'outline'}
            className={indicatorSettings.showEQL ? 'bg-pink-500 text-white' : 'bg-white/10 hover:bg-white/20 text-white border-white/20'}
          >
            EQL
          </Button>
          <Button
            onClick={() => setIndicatorSettings(prev => ({ ...prev, showSweep: !prev.showSweep }))}
            size="sm"
            variant={indicatorSettings.showSweep ? 'default' : 'outline'}
            className={indicatorSettings.showSweep ? 'bg-orange-500 text-white' : 'bg-white/10 hover:bg-white/20 text-white border-white/20'}
          >
            Sweep
          </Button>
          <Button
            onClick={() => setIndicatorSettings(prev => ({ ...prev, showSessions: !prev.showSessions }))}
            size="sm"
            variant={indicatorSettings.showSessions ? 'default' : 'outline'}
            className={indicatorSettings.showSessions ? 'bg-indigo-500 text-white' : 'bg-white/10 hover:bg-white/20 text-white border-white/20'}
          >
            Sessions
          </Button>
          <Button
            onClick={() => setIndicatorSettings(prev => ({ ...prev, showATR: !prev.showATR }))}
            size="sm"
            variant={indicatorSettings.showATR ? 'default' : 'outline'}
            className={indicatorSettings.showATR ? 'bg-red-400 text-white' : 'bg-white/10 hover:bg-white/20 text-white border-white/20'}
          >
            ATR
          </Button>
          <Button
            onClick={() => setIndicatorSettings(prev => ({ ...prev, showPremiumDiscount: !prev.showPremiumDiscount }))}
            size="sm"
            variant={indicatorSettings.showPremiumDiscount ? 'default' : 'outline'}
            className={indicatorSettings.showPremiumDiscount ? 'bg-orange-400 text-white' : 'bg-white/10 hover:bg-white/20 text-white border-white/20'}
          >
            P/D Zones
          </Button>
          <Button
            onClick={() => setIndicatorSettings(prev => ({ ...prev, showJudasLevels: !prev.showJudasLevels }))}
            size="sm"
            variant={indicatorSettings.showJudasLevels ? 'default' : 'outline'}
            className={indicatorSettings.showJudasLevels ? 'bg-fuchsia-500 text-white' : 'bg-white/10 hover:bg-white/20 text-white border-white/20'}
          >
            Judas
          </Button>
          <Button
            onClick={() => setIndicatorSettings(prev => ({ ...prev, showVWAP: !prev.showVWAP }))}
            size="sm"
            variant={indicatorSettings.showVWAP ? 'default' : 'outline'}
            className={indicatorSettings.showVWAP ? 'bg-cyan-500 text-white' : 'bg-white/10 hover:bg-white/20 text-white border-white/20'}
          >
            VWAP
          </Button>
          <Button
            onClick={() => setIndicatorSettings(prev => ({ ...prev, showBB: !prev.showBB }))}
            size="sm"
            variant={indicatorSettings.showBB ? 'default' : 'outline'}
            className={indicatorSettings.showBB ? 'bg-purple-500 text-white' : 'bg-white/10 hover:bg-white/20 text-white border-white/20'}
          >
            BB
          </Button>
          <Button
            onClick={() => setIndicatorSettings(prev => ({ ...prev, showVolumeProfile: !prev.showVolumeProfile }))}
            size="sm"
            variant={indicatorSettings.showVolumeProfile ? 'default' : 'outline'}
            className={indicatorSettings.showVolumeProfile ? 'bg-yellow-500 text-white' : 'bg-white/10 hover:bg-white/20 text-white border-white/20'}
          >
            VolProf
          </Button>
          <Button
            onClick={() => setIndicatorSettings(prev => ({ ...prev, showFibLevels: !prev.showFibLevels }))}
            size="sm"
            variant={indicatorSettings.showFibLevels ? 'default' : 'outline'}
            className={indicatorSettings.showFibLevels ? 'bg-gray-500 text-white' : 'bg-white/10 hover:bg-white/20 text-white border-white/20'}
          >
            Fibs
          </Button>
          <Button
            onClick={() => setIndicatorSettings(prev => ({ ...prev, showKillzones: !prev.showKillzones }))}
            size="sm"
            variant={indicatorSettings.showKillzones ? 'default' : 'outline'}
            className={indicatorSettings.showKillzones ? 'bg-teal-500 text-white' : 'bg-white/10 hover:bg-white/20 text-white border-white/20'}
          >
            KZ
          </Button>
        </div>
      </div>

      {/* ========== VOLUME PROFILE BADGE ========== */}
      {indicatorSettings.showVolumeProfile && volumeProfile && volumeProfile.poc !== null && (
        <div className="flex items-center gap-3 px-4 py-2">
          <span className="px-3 py-1 rounded-full text-xs font-bold bg-yellow-500/20 text-yellow-400 border border-yellow-500/30">
            POC {formatFixed(volumeProfile.poc, digits)}
          </span>
          {volumeProfile.vah !== null && (
            <span className="px-3 py-1 rounded-full text-xs font-bold bg-red-500/20 text-red-400 border border-red-500/30">
              VAH {formatFixed(volumeProfile.vah, digits)}
            </span>
          )}
          {volumeProfile.val !== null && (
            <span className="px-3 py-1 rounded-full text-xs font-bold bg-green-500/20 text-green-400 border border-green-500/30">
              VAL {formatFixed(volumeProfile.val, digits)}
            </span>
          )}
        </div>
      )}

      {/* ========== PREMIUM/DISCOUNT ZONE BADGE ========== */}
      {indicatorSettings.showPremiumDiscount && premiumDiscount && premiumZone && (
        <div className="flex items-center gap-3 px-4 py-2">
          <span className={`px-3 py-1 rounded-full text-xs font-bold ${
            premiumZone.includes('PREMIUM') ? 'bg-red-500/20 text-red-400 border border-red-500/30' :
            premiumZone.includes('DISCOUNT') ? 'bg-green-500/20 text-green-400 border border-green-500/30' :
            'bg-orange-500/20 text-orange-400 border border-orange-500/30'
          }`}>
            {premiumZone.replace('_', ' ')}
          </span>
          <span className="text-xs text-gray-400">
            Fib Level: {formatFixed(fibLevelPct, 1, 'N/A')}%
          </span>
          <span className="text-xs text-gray-500">
            Range: {formatFixed(premiumDiscount.swing_low, digits)} — {formatFixed(premiumDiscount.swing_high, digits)}
          </span>
        </div>
      )}

      {/* ========== FEATURE 2: RISK/REWARD INFO PANEL ========== */}
      {(slPrice !== null || tpPrice !== null || rrRatio !== null) && (
        <div className="grid grid-cols-3 gap-3 p-4 bg-white/5 rounded-lg border border-white/10">
          <div className="text-center">
            <p className="text-xs text-gray-400 mb-1">Stop Loss</p>
            <p className="text-red-400 font-semibold">{formatFixed(slPrice, digits)}</p>
            <p className="text-xs text-gray-500 mt-1">
              {slDistancePct}
            </p>
          </div>
          <div className="text-center border-l border-r border-white/10">
            <p className="text-xs text-gray-400 mb-1">Risk/Reward</p>
            <p className="text-blue-400 font-semibold text-lg">{rrRatio !== null ? `1:${formatFixed(rrRatio, 1)}` : 'N/A'}</p>
            {riskAmount !== null && (
              <p className="text-xs text-gray-500 mt-1">
                Risk: ${formatFixed(riskAmount, 2)} → Profit: ${potentialProfit}
              </p>
            )}
          </div>
          <div className="text-center">
            <p className="text-xs text-gray-400 mb-1">Take Profit</p>
            <p className="text-emerald-400 font-semibold">{formatFixed(tpPrice, digits)}</p>
            <p className="text-xs text-gray-500 mt-1">
              {tpDistancePct}
            </p>
          </div>
        </div>
      )}

      {/* ========== FEATURE 5: CLICK-TO-ANALYZE PANEL ========== */}
      {selectedBar && (
        <div className="p-4 bg-blue-500/10 rounded-lg border border-blue-500/30">
          <p className="text-sm font-semibold text-blue-400 mb-2">📊 Clicked Bar Analysis</p>
          <div className="grid grid-cols-2 gap-3 text-xs">
            <div>
              <p className="text-gray-400">Time</p>
              <p className="text-white font-semibold">{selectedBar.time}</p>
            </div>
            <div>
              <p className="text-gray-400">Bar Index</p>
              <p className="text-white font-semibold">#{selectedBar.index}</p>
            </div>
            <div>
              <p className="text-gray-400">Open</p>
              <p className="text-white">{formatFixed(selectedBar.open, digits)}</p>
            </div>
            <div>
              <p className="text-gray-400">High</p>
              <p className="text-emerald-400">{formatFixed(selectedBar.high, digits)}</p>
            </div>
            <div>
              <p className="text-gray-400">Low</p>
              <p className="text-red-400">{formatFixed(selectedBar.low, digits)}</p>
            </div>
            <div>
              <p className="text-gray-400">Close</p>
              <p className="text-white font-semibold">{formatFixed(selectedBar.close, digits)}</p>
            </div>
          </div>
          <div className="mt-3 pt-3 border-t border-blue-500/30">
            <p className="text-xs text-gray-400">💡 What signal would be generated here?</p>
            <p className="text-xs text-gray-300 mt-1">
              At this bar, indicators show: MA Fast={formatFixed(indicators.ma_fast, digits)}, MA Slow={formatFixed(indicators.ma_slow, digits)}
            </p>
          </div>
        </div>
      )}

      {/* ========== ENHANCED LEGEND ========== */}
      <div className="grid grid-cols-2 gap-4">
        {/* Indicators Legend */}
        <div className="bg-black/50 backdrop-blur-sm p-3 rounded text-xs space-y-2">
          <p className="font-semibold text-white mb-2">📈 Indicators</p>
          <div className="flex items-center gap-2">
            <div className="w-4 h-0.5 bg-blue-500"></div>
            <span className="text-gray-300">MA Fast</span>
          </div>
          <div className="flex items-center gap-2">
            <div className="w-4 h-0.5 bg-amber-500"></div>
            <span className="text-gray-300">MA Slow</span>
          </div>
          <div className="flex items-center gap-2">
            <div className="w-4 h-3 bg-emerald-400 opacity-30 border border-emerald-400 border-dashed rounded"></div>
            <span className="text-gray-300">FVG Zones (Rectangles)</span>
          </div>
          <div className="flex items-center gap-2">
            <div className="w-4 h-3 bg-emerald-500 opacity-40 border border-emerald-500 rounded"></div>
            <span className="text-gray-300">Order Blocks (Rectangles)</span>
          </div>
          <div className="flex items-center gap-2">
            <div className="w-4 h-0.5 bg-emerald-400 border-dashed border border-emerald-400"></div>
            <span className="text-gray-300">Liquidity Levels</span>
          </div>
          <div className="flex items-center gap-2">
            <div className="w-4 h-3 bg-orange-500 opacity-50 border border-orange-500 rounded"></div>
            <span className="text-gray-300">Sweep (Liquidity Grab)</span>
          </div>
          <div className="flex items-center gap-2">
            <div className="w-4 h-0.5 bg-fuchsia-500"></div>
            <span className="text-gray-300">ICT Judas Levels (Sweep/MSS/FVG/OTE)</span>
          </div>
        </div>

        {/* Market Structure & Sessions Legend */}
        <div className="bg-black/50 backdrop-blur-sm p-3 rounded text-xs space-y-2">
          <p className="font-semibold text-white mb-2">🎯 Market Structure & Sessions</p>
          <div className="flex items-center gap-2">
            <div className="w-4 h-0.5 bg-emerald-400"></div>
            <span className="text-gray-300">✅ BOS (Solid Lines)</span>
          </div>
          <div className="flex items-center gap-2">
            <div className="w-4 h-0.5 bg-amber-400 border-dashed border-t border-amber-400"></div>
            <span className="text-gray-300">⚡ CHoCH (Dashed Lines)</span>
          </div>
          <div className="flex items-center gap-2">
            <div className="w-4 h-3 bg-yellow-500 opacity-30"></div>
            <span className="text-gray-300">Asian Session (00-08 UTC)</span>
          </div>
          <div className="flex items-center gap-2">
            <div className="w-4 h-3 bg-blue-500 opacity-30"></div>
            <span className="text-gray-300">London Session (08-16 UTC)</span>
          </div>
          <div className="flex items-center gap-2">
            <div className="w-4 h-3 bg-green-500 opacity-30"></div>
            <span className="text-gray-300">NY Session (13-21 UTC)</span>
          </div>
        </div>
      </div>
    </div>
  );
};

// Helper function to generate sample candlestick data
const generateSampleCandlestickData = (currentPrice, currentTime) => {
  const data = [];
  const basePrice = currentPrice || 100;
  let price = basePrice;

  // Start time 100 bars ago (ascending order required by lightweight-charts)
  const startTime = currentTime - (100 * 300); // 100 bars * 5 minutes

  // Generate 100 bars (5-minute bars = ~8 hours) in ASCENDING time order
  for (let i = 0; i < 100; i++) {
    const time = startTime + (i * 300); // 5 minutes = 300 seconds
    const volatility = basePrice * 0.0005;

    const open = price;
    const change = (Math.random() - 0.5) * volatility * 2;
    const close = open + change;
    const high = Math.max(open, close) + Math.random() * volatility;
    const low = Math.min(open, close) - Math.random() * volatility;

    data.push({
      time,
      open,
      high,
      low,
      close,
    });

    price = close;
  }

  return data;
};

export default TradingChart;
