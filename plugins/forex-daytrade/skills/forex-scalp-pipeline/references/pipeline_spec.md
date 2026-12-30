# Forex Scalp Pipeline — Deep Reference

## 7-Stage Fail-Fast Execution Order

`run_pipeline()` executes gates in cheapest-first order inside Python so non-setups return a ~35-token JSON immediately:

1. **Kill Switch** (`data/kill_switch.json`)
2. **Time / Killzone** (`Asia/Bangkok` UTC+7: London `14:00–17:30`, NY/Overlap `19:00–23:30`, Rollover blackout `03:00–06:00`, Friday cutoff `22:30`)
3. **Calendar News Blackout** (Forex Factory USD JSON: High ±30m, Medium ±15m)
4. **Account & Spread Precheck** (Max Spread `XAUUSD <= 30 pts`, Daily Loss `-2.5%`, Max Loss Streak `3`, Max 1 open position per symbol)
5. **Scan (`M15`) + Entry (`M5`/`M1`)**: M15 Bias + S/R & Supply-Demand zones + Breakout & Retest + Engulfing/Pin Bar confirmation
6. **Exact Lot Sizing**: `risk_per_trade_pct` (default `0.5%`) using MT5 `trade_tick_value` / `trade_tick_size`, floored to `volume_step`
7. **Chart PNG + Filtered RSS Headlines (≤5) + Approval Token**: Only computed when all gates above pass!

## Token-Saving `/schedule` Setup

- For scheduled scans in Antigravity, set **`model_tier: "flash_lite"`** and schedule only during Killzones (e.g., `*/15 14-17,19-23 * * 1-5` in `Asia/Bangkok`).
- Example scheduled prompt:
  `Run forex-scalp-pipeline for XAUUSD with auto_alert=true. If SKIP, reply in 1 line.`
- For **0 LLM tokens** on continuous monitoring (Partial TP 50% @ 1R, Move SL to BE, Pre-News Guard, Telegram `/kill` & Approve button), keep **Local Trade Guardian** running on Windows:
  `forex-daytrade-guardian`
