#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Closed Trade Logger - Logs COMPLETED trades (SL/TP/Manual close) to 'executed trade' folder.

IMPORTANT: Only logs when a trade is CLOSED (not when opened), so we can see
the result (win/loss), exit reason, and full analysis for review.

Output format matches the user-specified prompt format with:
- TRADE INFORMATION (date, symbol, action, entry, SL, TP, RR, result)
- TECHNICAL ANALYSIS (H4 direction, M15 confluence/opposing, M5 pattern, TP/SL zones)
- QUESTIONS (scoring, failure analysis, code improvement suggestions)
"""

import os
import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Any

logger = logging.getLogger(__name__)

# Dossier pour les trades clôturés - à la racine du projet
PROJECT_ROOT = Path(__file__).parent.parent
EXECUTED_TRADE_DIR = PROJECT_ROOT / "executed trade"
EXECUTED_TRADE_DIR.mkdir(exist_ok=True)


class ClosedTradeLogger:
    """
    Logger pour les trades CLOTURÉS (SL, TP, ou fermeture manuelle).
    Chaque trade clôturé est enregistré dans un fichier texte individuel
    dans le dossier 'executed trade/'.
    """

    def __init__(self):
        self.trades_index_file = EXECUTED_TRADE_DIR / "trades_index.json"
        self.trades_index: List[Dict] = []
        self._load_index()
        logger.info(f"📝 ClosedTradeLogger initialized - Output: {EXECUTED_TRADE_DIR}")

    def _load_index(self):
        """Charge l'index des trades existants"""
        if self.trades_index_file.exists():
            try:
                with open(self.trades_index_file, 'r', encoding='utf-8') as f:
                    self.trades_index = json.load(f)
                logger.info(f"📝 Loaded index with {len(self.trades_index)} closed trades")
            except Exception as e:
                logger.error(f"Error loading trades index: {e}")
                self.trades_index = []

    def _save_index(self):
        """Sauvegarde l'index des trades"""
        try:
            with open(self.trades_index_file, 'w', encoding='utf-8') as f:
                json.dump(self.trades_index, f, indent=2, ensure_ascii=False, default=str)
        except Exception as e:
            logger.error(f"Error saving trades index: {e}")

    def _get_decimal_places(self, symbol: str) -> int:
        """Determine decimal places for a symbol"""
        sym = symbol.upper()
        if 'JPY' in sym:
            return 3
        elif 'XAU' in sym:
            return 2
        elif 'XAG' in sym:
            return 3
        elif any(idx in sym for idx in ('US30', 'US100', 'US500')):
            return 1
        elif 'BTC' in sym:
            return 2
        elif 'ETH' in sym:
            return 2
        else:
            return 5

    def _determine_close_reason(self, trade_data: Dict) -> str:
        """
        Determine how the trade was closed based on deal history data.
        
        MT5 deal reasons:
        0=CLIENT, 1=MOBILE, 2=WEB, 3=EXPERT, 4=SL, 5=TP, 6=SO (Stop Out)
        """
        deal_reason = trade_data.get("deal_reason")
        
        if deal_reason == 4:
            return "STOP LOSS"
        elif deal_reason == 5:
            return "TAKE PROFIT"
        elif deal_reason == 6:
            return "STOP OUT"
        elif deal_reason in (0, 1, 2):
            return "MANUAL CLOSE"
        elif deal_reason == 3:
            return "EXPERT/BOT CLOSE"
        
        # Fallback: analyze exit price vs SL/TP
        exit_price = trade_data.get("exit_price", 0)
        entry_price = trade_data.get("entry_price", 0)
        sl = trade_data.get("stop_loss", 0)
        tp = trade_data.get("take_profit", 0)
        action = trade_data.get("action", "").upper()
        profit = trade_data.get("profit", 0)
        
        if sl and exit_price:
            sl_dist = abs(exit_price - sl)
            price_range = abs(entry_price - sl) if entry_price else 1
            if price_range > 0 and sl_dist / price_range < 0.05:  # Within 5% of SL
                return "STOP LOSS"
        
        if tp and exit_price:
            tp_dist = abs(exit_price - tp)
            price_range = abs(tp - entry_price) if entry_price else 1
            if price_range > 0 and tp_dist / price_range < 0.05:  # Within 5% of TP
                return "TAKE PROFIT"
        
        if profit > 0:
            return "MANUAL CLOSE (PROFIT)"
        elif profit < 0:
            return "MANUAL CLOSE (LOSS)"
        else:
            return "MANUAL CLOSE"

    def _format_result(self, close_reason: str, profit: float) -> str:
        """Format the result string"""
        if profit >= 0:
            return f"{close_reason} (+{profit:.2f}$)"
        else:
            return f"{close_reason} ({profit:.2f}$)"

    def _calc_rr(self, entry: float, sl: float, tp: float) -> str:
        """Calculate Risk/Reward ratio string"""
        try:
            sl_dist = abs(entry - sl)
            tp_dist = abs(entry - tp)
            if sl_dist == 0:
                return "N/A"
            rr = tp_dist / sl_dist
            return f"1:{rr:.1f}"
        except:
            return "N/A"

    def log_closed_trade(self, trade_data: Dict) -> Optional[str]:
        """
        Log a closed trade with the full formatted output.
        
        Args:
            trade_data: Dictionary containing:
                - ticket: MT5 ticket number
                - symbol: Trading symbol
                - action: BUY or SELL
                - entry_price: Entry price
                - exit_price: Exit price
                - stop_loss: SL level
                - take_profit: TP level
                - profit: P&L in dollars
                - volume: Lot size
                - deal_reason: MT5 deal reason code (4=SL, 5=TP, etc.)
                - open_time: Trade open datetime
                - close_time: Trade close datetime
                - strategy: Strategy name
                - signal_metadata: Original signal analysis data
                - signal_reasons: Original signal reasons list
                
        Returns:
            Path to the created file, or None on error
        """
        try:
            now = trade_data.get("close_time", datetime.now(timezone.utc))
            if isinstance(now, str):
                try:
                    now = datetime.fromisoformat(now)
                except:
                    now = datetime.now(timezone.utc)

            symbol = trade_data.get("symbol", "UNKNOWN")
            action = trade_data.get("action", "UNKNOWN").upper()
            entry_price = trade_data.get("entry_price", 0)
            exit_price = trade_data.get("exit_price", 0)
            sl = trade_data.get("stop_loss", 0)
            tp = trade_data.get("take_profit", 0)
            profit = trade_data.get("profit", 0)
            ticket = trade_data.get("ticket", 0)
            volume = trade_data.get("volume", 0.01)
            strategy = trade_data.get("strategy", "SMC_ICT")

            dp = self._get_decimal_places(symbol)
            close_reason = self._determine_close_reason(trade_data)
            result_str = self._format_result(close_reason, profit)
            rr_str = self._calc_rr(entry_price, sl, tp)

            # Signal metadata for technical analysis section
            meta = trade_data.get("signal_metadata", {}) or {}
            reasons = trade_data.get("signal_reasons", []) or []

            # === Extract technical analysis details ===
            h4_direction = meta.get("h4_direction", "N/A")
            h4_trend = meta.get("htf_analysis", {}).get("trend", "")
            if h4_trend and h4_direction == "N/A":
                h4_direction = h4_trend

            # H4 structure description
            h4_zone = meta.get("htf_analysis", {}).get("zone", "N/A")
            h4_price_pos = meta.get("htf_analysis", {}).get("price_position", "N/A")
            h4_desc = f"{h4_direction}"
            if h4_zone and h4_zone != "N/A":
                h4_desc += f" ({h4_zone})"

            # M15 confluence analysis
            m15_conf_count = meta.get("m15_confluence", 0)
            m15_opp_count = meta.get("m15_opposing", 0)
            opp_ratio = meta.get("opposing_ratio", 0)
            score_bull = meta.get("score_bullish", 0)
            score_bear = meta.get("score_bearish", 0)
            
            # Separate confluence reasons from opposing reasons
            confluence_reasons = []
            opposing_reasons = []
            for reason in reasons:
                reason_lower = reason.lower()
                if any(w in reason_lower for w in ['warning', 'opposing', 'contre', 'against', 'counter']):
                    opposing_reasons.append(reason)
                elif any(w in reason_lower for w in ['bullish', 'bearish', 'ob ', 'order block', 'bos', 'choch', 
                                                       'fvg', 'sweep', 'liquidity', 'ma ', 'momentum', 'mss',
                                                       'discount', 'premium', 'confirmation', 'aligned']):
                    if (action == "BUY" and 'bearish' in reason_lower) or \
                       (action == "SELL" and 'bullish' in reason_lower):
                        opposing_reasons.append(reason)
                    else:
                        confluence_reasons.append(reason)
                else:
                    confluence_reasons.append(reason)

            # M5 pattern
            m5_pattern = meta.get("m5_pattern", "N/A")
            if m5_pattern == "N/A":
                # Try to extract from reasons
                for r in reasons:
                    if 'm5' in r.lower() or 'momentum' in r.lower() or 'mss' in r.lower():
                        m5_pattern = r
                        break

            # SL/TP zone descriptions
            sl_source = meta.get("sl_source", "")
            tp_source = meta.get("tp2_source", "") or meta.get("tp_source", "")
            sl_type = meta.get("sl_type", "")

            sl_zone_desc = sl_type if sl_type else "N/A"
            if sl_source:
                sl_zone_desc = sl_source

            tp_zone_desc = tp_source if tp_source else "N/A"

            # === Build the formatted output ===
            date_str = now.strftime("%d/%m/%Y")
            time_str = now.strftime("%H.%M.%S")

            lines = []
            lines.append("=" * 70)
            lines.append(f"TRADE #{ticket} - {symbol} - {'WIN' if profit >= 0 else 'LOSS'}")
            lines.append("=" * 70)
            lines.append("")

            # TRADE INFORMATION
            lines.append("**TRADE INFORMATION**")
            lines.append(f"Day Hour : {date_str} => {time_str}")
            lines.append(f"Symbol: {symbol}")
            lines.append(f"Action: {action}")
            lines.append(f"Entry: {entry_price:.{dp}f}")
            lines.append(f"Exit: {exit_price:.{dp}f}")
            lines.append(f"SL: {sl:.{dp}f}")
            lines.append(f"TP: {tp:.{dp}f}")
            lines.append(f"Volume: {volume} lots")
            lines.append(f"Risk/Reward: {rr_str}")
            lines.append(f"Result: {result_str}")
            lines.append(f"Strategy: {strategy}")
            lines.append("")

            # TECHNICAL ANALYSIS
            lines.append("**TECHNICAL ANALYSIS**")
            lines.append(f"H4 Direction: {h4_desc}")

            if confluence_reasons:
                lines.append(f"M15 Confluence: {len(confluence_reasons)} sources")
                for cr in confluence_reasons:
                    lines.append(f"  \u2022 {cr}")
            else:
                lines.append(f"M15 Confluence: {m15_conf_count} sources")

            if opposing_reasons:
                lines.append(f"M15 Opposing: {len(opposing_reasons)} signal(s)")
                for opr in opposing_reasons:
                    lines.append(f"  \u2022 {opr}")
            elif m15_opp_count:
                lines.append(f"M15 Opposing: {m15_opp_count} signal(s)")

            if isinstance(opp_ratio, float) and opp_ratio > 0:
                opp_pct = f"{opp_ratio:.0%}" if opp_ratio <= 1 else f"{opp_ratio:.0f}%"
                total = len(confluence_reasons) + len(opposing_reasons)
                lines.append(f"Opposing Ratio: {opp_pct} ({len(opposing_reasons)}/{total})")
            elif m15_opp_count and m15_conf_count:
                total = m15_conf_count + m15_opp_count
                ratio = m15_opp_count / total * 100 if total > 0 else 0
                lines.append(f"Opposing Ratio: {ratio:.0f}% ({m15_opp_count}/{total})")

            lines.append(f"M5 Pattern: {m5_pattern}")
            lines.append(f"Score: Bullish={score_bull} / Bearish={score_bear}")

            if tp_zone_desc and tp_zone_desc != "N/A":
                lines.append(f"Tp : {tp_zone_desc} [{tp:.{dp}f}]")
            else:
                lines.append(f"Tp : {tp:.{dp}f}")

            if sl_zone_desc and sl_zone_desc != "N/A":
                lines.append(f"Sl : {sl_zone_desc} [{sl:.{dp}f}]")
            else:
                lines.append(f"Sl : {sl:.{dp}f}")

            # Extra metadata
            sl_pips = meta.get("sl_pips", "N/A")
            actual_rr = meta.get("actual_rr", "N/A")
            if sl_pips != "N/A" or actual_rr != "N/A":
                lines.append(f"SL Distance: {sl_pips} pips | Actual RR: {actual_rr}")

            lines.append("")

            # ALL SIGNAL REASONS (for complete reference)
            if reasons:
                lines.append("**ALL SIGNAL REASONS**")
                for i, reason in enumerate(reasons, 1):
                    lines.append(f"  {i}. {reason}")
                lines.append("")

            # QUESTIONS
            lines.append("**QUESTIONS**")
            lines.append("1. Score this setup 0-100 => ...")
            
            if profit < 0:
                lines.append("2. Why did this trade fail?")
                lines.append("3. Should it have been blocked?")
                if len(opposing_reasons) > 0 or (isinstance(opp_ratio, float) and opp_ratio > 0.3):
                    opp_display = f"{opp_ratio:.0%}" if isinstance(opp_ratio, float) and opp_ratio <= 1 else "high"
                    lines.append(f"4. What's wrong with {opp_display} opposing ratio?")
                else:
                    lines.append("4. What warning signs were missed?")
                lines.append("5. What code change is needed?")
            else:
                lines.append("2. What made this trade succeed?")
                lines.append("3. Could the entry have been better?")
                lines.append("4. Was the R:R optimal?")
                lines.append("5. What can be improved for next time?")

            lines.append("")
            lines.append("=" * 70)
            lines.append("")

            # === Write the file ===
            filename = f"trade_{now.strftime('%Y%m%d_%H%M%S')}_{symbol}_{action}_{'WIN' if profit >= 0 else 'LOSS'}.txt"
            filepath = EXECUTED_TRADE_DIR / filename

            content = "\n".join(lines)

            with open(filepath, 'w', encoding='utf-8') as f:
                f.write(content)

            # Update index
            index_entry = {
                "id": len(self.trades_index) + 1,
                "filename": filename,
                "timestamp": now.isoformat(),
                "symbol": symbol,
                "action": action,
                "entry_price": entry_price,
                "exit_price": exit_price,
                "profit": profit,
                "result": close_reason,
                "ticket": ticket,
                "rr": rr_str,
                "strategy": strategy
            }
            self.trades_index.append(index_entry)
            self._save_index()

            # Console log
            emoji = "\u2705" if profit >= 0 else "\u274c"
            logger.info("=" * 60)
            logger.info(f"{emoji} TRADE CLOTURE - {symbol} {action}")
            logger.info(f"   Result: {result_str}")
            logger.info(f"   Entry: {entry_price:.{dp}f} -> Exit: {exit_price:.{dp}f}")
            logger.info(f"   R/R: {rr_str} | Profit: {profit:.2f}$")
            logger.info(f"   File: {filename}")
            logger.info("=" * 60)

            return str(filepath)

        except Exception as e:
            logger.error(f"Error logging closed trade: {e}")
            import traceback
            logger.error(traceback.format_exc())
            return None

    def get_summary(self) -> Dict:
        """Get summary statistics of closed trades"""
        if not self.trades_index:
            return {"total": 0}

        wins = [t for t in self.trades_index if t.get("profit", 0) >= 0]
        losses = [t for t in self.trades_index if t.get("profit", 0) < 0]
        total_profit = sum(t.get("profit", 0) for t in self.trades_index)

        return {
            "total": len(self.trades_index),
            "wins": len(wins),
            "losses": len(losses),
            "win_rate": len(wins) / len(self.trades_index) * 100 if self.trades_index else 0,
            "total_profit": round(total_profit, 2),
            "avg_profit": round(total_profit / len(self.trades_index), 2) if self.trades_index else 0
        }


# Global instance
closed_trade_logger = ClosedTradeLogger()
