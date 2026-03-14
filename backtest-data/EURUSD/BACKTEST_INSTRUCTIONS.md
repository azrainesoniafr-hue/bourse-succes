# EURUSD Backtest Instructions - MT5

## How to import EURUSD_ticks_2025_2026_MT5.csv into MT5
1. Open MT5 -> Tools -> History Center (Ctrl+U)
2. Select Forex -> EURUSD -> Ticks tab
3. Click Import -> select EURUSD_ticks_2025_2026_MT5.csv
4. Confirm format: DATE, TIME, BID, ASK
5. Total ticks to expect: 26,296,164

## How to run the backtest
1. Strategy Tester (Ctrl+R)
2. EA: MeanReversionScalper_M5
3. Symbol: EURUSD
4. Modelling: Every tick based on real ticks
5. Timeframe: M5
6. Date: 2025.01.01 -> 2026.03.09
7. Deposit: 10 000 USD | Leverage: 1:100 | Spread: Current
8. Run -> verify Modeling Quality >= 90%

## Validation targets
- Winrate > 75%
- Max DD < 8%
- Profit Factor > 1.8
- Total trades > 200
