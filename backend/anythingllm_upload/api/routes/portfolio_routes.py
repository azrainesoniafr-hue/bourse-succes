"""
Portfolio and risk management routes.
"""
from fastapi import APIRouter, HTTPException, Depends
from typing import Dict, Any

from config.logging_config import get_logger
from models.api_models import CheckTradeRequest
from mt5.position_manager import PositionManager
from mt5.connection_manager import get_mt5_connection, MT5ConnectionManager

logger = get_logger("portfolio_routes")
router = APIRouter(prefix="/portfolio", tags=["Portfolio"])


@router.get("/correlation")
async def get_portfolio_correlation(
    mt5_conn: MT5ConnectionManager = Depends(get_mt5_connection)
):
    """
    Get portfolio correlation risk analysis.
    """
    try:
        # Get current positions
        position_manager = PositionManager(mt5_conn)
        positions = await position_manager.get_open_positions()
        
        # Check if correlation manager available
        try:
            from correlation_manager import correlation_manager
            
            # Convert positions to expected format
            formatted_positions = [
                {
                    'symbol': pos['symbol'],
                    'direction': 'BUY' if pos['type'] == 0 else 'SELL',
                    'ticket': pos['ticket'],
                    'profit': pos['profit'],
                    'lot_size': pos['volume']
                }
                for pos in positions
            ]
            
            # Get portfolio risk
            portfolio_risk = correlation_manager.get_portfolio_risk(formatted_positions)
            
            # Check if new positions can be opened
            test_symbols = ["USDJPY", "GBPJPY", "EURJPY", "GBPUSD"]
            can_open = {}
            
            for symbol in test_symbols:
                result = correlation_manager.can_open_position_advanced(
                    new_symbol=symbol,
                    new_direction="BUY",
                    open_positions=formatted_positions,
                    max_total=2,
                    max_jpy=2,
                    max_gbp=1
                )
                can_open[symbol] = result
            
            return {
                "success": True,
                "portfolio_risk": portfolio_risk,
                "can_open_new": can_open,
                "open_positions_count": len(positions)
            }
        except ImportError:
            logger.warning("correlation_manager module not available")
            return {
                "success": True,
                "portfolio_risk": {"total_risk": 0.0},
                "can_open_new": {},
                "open_positions_count": len(positions),
                "message": "Correlation manager not available"
            }
        
    except Exception as e:
        logger.error(f"Error analyzing portfolio: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/check-trade")
async def check_trade_correlation(
    request: CheckTradeRequest,
    mt5_conn: MT5ConnectionManager = Depends(get_mt5_connection)
):
    """
    Check if a specific trade can be opened based on correlation rules.
    """
    try:
        # Get current positions
        position_manager = PositionManager(mt5_conn)
        positions = await position_manager.get_open_positions()
        
        try:
            from correlation_manager import correlation_manager
            
            # Convert positions
            formatted_positions = [
                {
                    'symbol': pos['symbol'],
                    'direction': 'BUY' if pos['type'] == 0 else 'SELL',
                    'ticket': pos['ticket'],
                    'profit': pos['profit'],
                    'lot_size': pos['volume']
                }
                for pos in positions
            ]
            
            # Check if trade allowed
            result = correlation_manager.can_open_position_advanced(
                new_symbol=request.symbol,
                new_direction=request.direction,
                open_positions=formatted_positions,
                max_total=request.max_total or 2,
                max_jpy=request.max_jpy or 2,
                max_gbp=request.max_gbp or 1
            )
            
            return {
                "success": True,
                "symbol": request.symbol,
                "direction": request.direction,
                **result
            }
        except ImportError:
            return {
                "success": True,
                "symbol": request.symbol,
                "direction": request.direction,
                "allowed": True,
                "message": "Correlation manager not available"
            }
        
    except Exception as e:
        logger.error(f"Error checking trade: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/exposure")
async def get_portfolio_exposure(
    symbol: str = None,
    mt5_conn: MT5ConnectionManager = Depends(get_mt5_connection)
):
    """
    Get portfolio exposure metrics.
    """
    try:
        position_manager = PositionManager(mt5_conn)
        exposure = await position_manager.calculate_total_exposure(symbol=symbol)
        
        return {
            "success": True,
            "exposure": exposure
        }
        
    except Exception as e:
        logger.error(f"Error calculating exposure: {e}")
        raise HTTPException(status_code=500, detail=str(e))
