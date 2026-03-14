"""
Chart Screenshot Service
Renders TradingView-style charts and captures screenshots for Telegram
"""

import os
import asyncio
import logging
from typing import Dict, Any, Optional
from datetime import datetime
import base64

logger = logging.getLogger(__name__)

# HTML template for chart rendering
CHART_HTML_TEMPLATE = """
<!DOCTYPE html>
<html>
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Trading Signal - {symbol}</title>
    <script src="https://unpkg.com/lightweight-charts/dist/lightweight-charts.standalone.production.js"></script>
    <style>
        body {{
            margin: 0;
            padding: 20px;
            background: linear-gradient(135deg, #0a0e27 0%, #1a1f3a 100%);
            font-family: 'Arial', sans-serif;
        }}
        .container {{
            max-width: 1200px;
            margin: 0 auto;
            background: rgba(255, 255, 255, 0.05);
            border-radius: 16px;
            padding: 30px;
            border: 1px solid rgba(255, 255, 255, 0.1);
        }}
        .header {{
            display: flex;
            justify-content: space-between;
            align-items: center;
            margin-bottom: 30px;
            padding-bottom: 20px;
            border-bottom: 2px solid rgba(16, 185, 129, 0.3);
        }}
        .title {{
            font-size: 32px;
            font-weight: bold;
            color: #10b981;
            margin: 0;
        }}
        .signal {{
            font-size: 42px;
            font-weight: bold;
            padding: 10px 30px;
            border-radius: 8px;
            {signal_style}
        }}
        .info-grid {{
            display: grid;
            grid-template-columns: repeat(4, 1fr);
            gap: 20px;
            margin-bottom: 30px;
        }}
        .info-card {{
            background: rgba(255, 255, 255, 0.08);
            padding: 15px;
            border-radius: 8px;
            border: 1px solid rgba(255, 255, 255, 0.1);
        }}
        .info-label {{
            font-size: 12px;
            color: rgba(255, 255, 255, 0.6);
            margin-bottom: 8px;
            text-transform: uppercase;
            letter-spacing: 1px;
        }}
        .info-value {{
            font-size: 20px;
            font-weight: bold;
            color: #ffffff;
            font-family: 'Courier New', monospace;
        }}
        #chart {{
            width: 100%;
            height: 500px;
            background: rgba(10, 14, 39, 0.8);
            border-radius: 12px;
            border: 1px solid rgba(255, 255, 255, 0.1);
        }}
        .footer {{
            margin-top: 30px;
            padding-top: 20px;
            border-top: 1px solid rgba(255, 255, 255, 0.1);
            display: flex;
            justify-content: space-between;
            align-items: center;
        }}
        .strategy {{
            font-size: 14px;
            color: rgba(255, 255, 255, 0.7);
        }}
        .timestamp {{
            font-size: 12px;
            color: rgba(255, 255, 255, 0.5);
        }}
        .risk-reward {{
            display: grid;
            grid-template-columns: 1fr 1fr;
            gap: 20px;
            margin-bottom: 30px;
        }}
        .rr-card {{
            background: rgba(255, 255, 255, 0.05);
            padding: 20px;
            border-radius: 8px;
            border: 2px solid;
        }}
        .rr-card.sl {{
            border-color: rgba(239, 68, 68, 0.5);
        }}
        .rr-card.tp {{
            border-color: rgba(16, 185, 129, 0.5);
        }}
        .rr-title {{
            font-size: 14px;
            color: rgba(255, 255, 255, 0.7);
            margin-bottom: 10px;
        }}
        .rr-price {{
            font-size: 28px;
            font-weight: bold;
            font-family: 'Courier New', monospace;
        }}
        .rr-card.sl .rr-price {{
            color: #ef4444;
        }}
        .rr-card.tp .rr-price {{
            color: #10b981;
        }}
    </style>
</head>
<body>
    <div class="container">
        <div class="header">
            <div>
                <h1 class="title">{symbol} Analysis</h1>
            </div>
            <div class="signal">{signal}</div>
        </div>

        <div class="info-grid">
            <div class="info-card">
                <div class="info-label">Entry Price</div>
                <div class="info-value">{entry_price}</div>
            </div>
            <div class="info-card">
                <div class="info-label">Timeframe</div>
                <div class="info-value">{timeframe}</div>
            </div>
            <div class="info-card">
                <div class="info-label">RR Ratio</div>
                <div class="info-value">{rr_ratio}</div>
            </div>
            <div class="info-card">
                <div class="info-label">Lot Size</div>
                <div class="info-value">{lot_size}</div>
            </div>
        </div>

        <div class="risk-reward">
            <div class="rr-card sl">
                <div class="rr-title">🛑 Stop Loss</div>
                <div class="rr-price">{stop_loss}</div>
            </div>
            <div class="rr-card tp">
                <div class="rr-title">🎯 Take Profit</div>
                <div class="rr-price">{take_profit}</div>
            </div>
        </div>

        <div id="chart"></div>

        <div class="footer">
            <div class="strategy">📊 Strategy: {strategy}</div>
            <div class="timestamp">⏰ {timestamp}</div>
        </div>
    </div>

    <script>
        console.log('📊 Initializing chart...');
        
        try {{
            const chartContainer = document.getElementById('chart');
            console.log('Chart container:', chartContainer);
            
            const chart = LightweightCharts.createChart(chartContainer, {{
                width: chartContainer.clientWidth,
                height: 500,
                layout: {{
                    background: {{ color: '#0a0e27' }},
                    textColor: '#d1d4dc',
                }},
                grid: {{
                    vertLines: {{ color: 'rgba(197, 203, 206, 0.1)' }},
                    horzLines: {{ color: 'rgba(197, 203, 206, 0.1)' }},
                }},
                crosshair: {{
                    mode: LightweightCharts.CrosshairMode.Normal,
                }},
                rightPriceScale: {{
                    borderColor: 'rgba(197, 203, 206, 0.2)',
                }},
                timeScale: {{
                    borderColor: 'rgba(197, 203, 206, 0.2)',
                    timeVisible: true,
                    secondsVisible: false,
                }},
            }});
            
            console.log('✅ Chart created');

            const candlestickSeries = chart.addCandlestickSeries({{
                upColor: '#10b981',
                downColor: '#ef4444',
                borderVisible: false,
                wickUpColor: '#10b981',
                wickDownColor: '#ef4444',
            }});
            
            console.log('✅ Candlestick series added');

            // Add candlestick data (will be injected)
            const candleData = {candle_data};
            console.log('📈 Candle data:', candleData.length, 'candles');
            console.log('First candle:', candleData[0]);
            console.log('Last candle:', candleData[candleData.length - 1]);
            
            candlestickSeries.setData(candleData);
            console.log('✅ Data set on series');

            // Add price lines for SL, TP, Entry
            const entryPrice = {entry_price_js};
            const stopLoss = {stop_loss_js};
            const takeProfit = {take_profit_js};
            
            console.log('Prices - Entry:', entryPrice, 'SL:', stopLoss, 'TP:', takeProfit);

            if (entryPrice) {{
                candlestickSeries.createPriceLine({{
                    price: entryPrice,
                    color: '#fbbf24',
                    lineWidth: 2,
                    lineStyle: LightweightCharts.LineStyle.Dashed,
                    axisLabelVisible: true,
                    title: 'Entry',
                }});
                console.log('✅ Entry line added');
            }}

            if (stopLoss) {{
                candlestickSeries.createPriceLine({{
                    price: stopLoss,
                    color: '#ef4444',
                    lineWidth: 3,
                    lineStyle: LightweightCharts.LineStyle.Solid,
                    axisLabelVisible: true,
                    title: 'Stop Loss',
                }});
                console.log('✅ SL line added');
            }}

            if (takeProfit) {{
                candlestickSeries.createPriceLine({{
                    price: takeProfit,
                    color: '#10b981',
                    lineWidth: 3,
                    lineStyle: LightweightCharts.LineStyle.Solid,
                    axisLabelVisible: true,
                    title: 'Take Profit',
                }});
                console.log('✅ TP line added');
            }}

            chart.timeScale().fitContent();
            console.log('✅ Chart rendering complete!');
            
            // Mark as ready for screenshot
            window.chartReady = true;
        }} catch (error) {{
            console.error('❌ Error rendering chart:', error);
            window.chartError = error.message;
        }}
    </script>
</body>
</html>
"""


class ChartScreenshot:
    """Service for rendering and capturing chart screenshots"""
    
    def __init__(self):
        self.screenshots_dir = "/tmp/chart_screenshots"
        os.makedirs(self.screenshots_dir, exist_ok=True)
    
    def generate_chart_html(self, signal_log: Dict[str, Any]) -> str:
        """Generate HTML for chart rendering"""
        
        # Extract data
        symbol = signal_log.get('symbol', 'UNKNOWN')
        signal = signal_log.get('signal', 'HOLD')
        strategy = signal_log.get('strategy_name', 'Unknown Strategy')
        timeframe = signal_log.get('timeframe', 'M15')
        entry_price = signal_log.get('entry_price') or signal_log.get('current_price', 0.0)
        stop_loss = signal_log.get('stop_loss_price', 0.0)
        take_profit = signal_log.get('take_profit_price', 0.0)
        rr_ratio = signal_log.get('rr_ratio', 0.0)
        lot_size = signal_log.get('lot_size', 0.0)
        timestamp = signal_log.get('timestamp', datetime.now().isoformat())
        
        logger.info(f"📊 Generating chart HTML for {symbol} {signal}")
        logger.info(f"   Entry: {entry_price}, SL: {stop_loss}, TP: {take_profit}")
        
        # Format timestamp
        try:
            if isinstance(timestamp, str):
                dt = datetime.fromisoformat(timestamp.replace('Z', '+00:00'))
            else:
                dt = timestamp
            timestamp_str = dt.strftime('%Y-%m-%d %H:%M:%S UTC')
        except:
            timestamp_str = str(timestamp)
        
        # Signal styling
        signal_style = ""
        if signal == "BUY":
            signal_style = "background: rgba(16, 185, 129, 0.2); color: #10b981; border: 2px solid #10b981;"
        elif signal == "SELL":
            signal_style = "background: rgba(239, 68, 68, 0.2); color: #ef4444; border: 2px solid #ef4444;"
        else:
            signal_style = "background: rgba(100, 116, 139, 0.2); color: #94a3b8; border: 2px solid #94a3b8;"
        
        # Generate mock candle data (in real implementation, fetch from MT5)
        candle_data = self._generate_mock_candles(entry_price, 50)
        candle_data_js = str(candle_data).replace("'", '"')
        
        # Fill template
        html = CHART_HTML_TEMPLATE.format(
            symbol=symbol,
            signal=signal,
            signal_style=signal_style,
            entry_price=f"{entry_price:.5f}",
            timeframe=timeframe,
            rr_ratio=f"{rr_ratio:.2f}:1" if rr_ratio else "N/A",
            lot_size=f"{lot_size:.2f}" if lot_size else "N/A",
            stop_loss=f"{stop_loss:.5f}" if stop_loss else "N/A",
            take_profit=f"{take_profit:.5f}" if take_profit else "N/A",
            strategy=strategy,
            timestamp=timestamp_str,
            candle_data=candle_data_js,
            entry_price_js=entry_price if entry_price else "null",
            stop_loss_js=stop_loss if stop_loss else "null",
            take_profit_js=take_profit if take_profit else "null"
        )
        
        return html
    
    def _generate_mock_candles(self, base_price: float, count: int = 50) -> list:
        """Generate mock candlestick data for visualization"""
        import random
        from datetime import datetime, timedelta
        
        # Validate base_price
        if not base_price or base_price <= 0:
            logger.warning(f"⚠️ Invalid base_price ({base_price}), using default 1.0")
            base_price = 1.0
        
        logger.info(f"📊 Generating {count} mock candles with base_price={base_price:.5f}")
        
        candles = []
        current_time = datetime.now() - timedelta(minutes=count * 15)  # M15 timeframe
        current_price = base_price * 0.98  # Start slightly lower
        
        for i in range(count):
            # Random price movement
            direction = random.choice([1, -1])
            open_price = current_price
            change = (base_price * 0.002) * random.random() * direction  # 0.2% max change
            close_price = open_price + change
            
            high_price = max(open_price, close_price) + (base_price * 0.001 * random.random())
            low_price = min(open_price, close_price) - (base_price * 0.001 * random.random())
            
            candles.append({
                "time": int(current_time.timestamp()),
                "open": round(open_price, 5),
                "high": round(high_price, 5),
                "low": round(low_price, 5),
                "close": round(close_price, 5)
            })
            
            current_price = close_price
            current_time += timedelta(minutes=15)
        
        logger.info(f"✅ Generated {len(candles)} candles - Price range: {min(c['low'] for c in candles):.5f} to {max(c['high'] for c in candles):.5f}")
        
        return candles
    
    async def capture_screenshot(self, signal_log: Dict[str, Any]) -> Optional[bytes]:
        """Capture screenshot of chart using playwright"""
        try:
            from playwright.async_api import async_playwright
        except ImportError:
            logger.error("❌ Playwright not installed. Run: pip install playwright && playwright install chromium")
            return None
        
        try:
            # Generate HTML
            html_content = self.generate_chart_html(signal_log)
            
            # Save HTML temporarily
            html_path = os.path.join(self.screenshots_dir, f"chart_{signal_log.get('id', 'temp')}.html")
            with open(html_path, 'w', encoding='utf-8') as f:
                f.write(html_content)
            
            logger.info("🌐 Launching headless browser...")
            
            # Launch browser and capture screenshot
            async with async_playwright() as p:
                try:
                    browser = await p.chromium.launch(
                        headless=True,
                        args=[
                            '--disable-dev-shm-usage',
                            '--disable-setuid-sandbox',
                            '--no-sandbox',
                            '--disable-gpu'
                        ]
                    )
                except Exception as launch_error:
                    logger.error(f"❌ Failed to launch browser: {launch_error}")
                    logger.error("💡 Hint: In Docker, rebuild the container after updating Dockerfile")
                    logger.error("   Run: docker-compose build backend && docker-compose up -d")
                    return None
                
                page = await browser.new_page(viewport={'width': 1400, 'height': 1000})
                
                # Capture console messages for debugging
                page.on('console', lambda msg: logger.info(f"🌐 Browser console: {msg.text}"))
                page.on('pageerror', lambda err: logger.error(f"❌ Browser error: {err}"))
                
                await page.goto(f'file://{html_path}')
                logger.info("⏳ Waiting for chart to render...")
                
                # Wait for chart to be ready (check window.chartReady)
                try:
                    await page.wait_for_function('window.chartReady === true', timeout=5000)
                    logger.info("✅ Chart ready!")
                except Exception as e:
                    logger.warning(f"⚠️ Chart ready timeout: {e}")
                
                # Additional wait for rendering
                await page.wait_for_timeout(1000)
                
                # Check for errors
                chart_error = await page.evaluate('window.chartError')
                if chart_error:
                    logger.error(f"❌ Chart rendering error: {chart_error}")
                
                # Take screenshot
                logger.info("📸 Capturing screenshot...")
                screenshot_bytes = await page.screenshot(full_page=True, type='png')
                
                await browser.close()
            
            # Clean up HTML file
            try:
                os.remove(html_path)
            except:
                pass
            
            logger.info(f"✅ Chart screenshot captured ({len(screenshot_bytes)} bytes)")
            return screenshot_bytes
            
        except Exception as e:
            logger.error(f"❌ Failed to capture screenshot: {e}")
            import traceback
            logger.error(traceback.format_exc())
            return None


# Global instance
chart_screenshot = ChartScreenshot()
