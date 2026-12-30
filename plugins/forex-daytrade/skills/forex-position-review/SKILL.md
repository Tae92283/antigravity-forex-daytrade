---
name: forex-position-review
description: >-
  Inspect or manage open MT5 positions (Partial TP @ 1R, Move SL to Breakeven,
  Pre-News protection, Close All), review daily/weekly trade journal stats, or
  toggle the emergency Kill Switch. Use when the user asks about open trades,
  PnL, journal summary, or stopping the trading bot.
---

# Forex Position Review & Kill Switch

## Steps

1. **Open Positions & Exit Management**:
   - Inspect/run automatic checks: `manage_positions(action="check")`
   - Force Partial TP / Move BE / Pre-News protect: `manage_positions(action="partial_tp"|"move_be"|"pre_news", ticket=...)`
   - Emergency close all: `manage_positions(action="close_all")`
2. **Account, Guardian & Journal**:
   - Quick status: `control_bot(action="status")`
   - Trade journal & winrate: `control_bot(action="journal", days=7)`
   - Guardian heartbeat: `control_bot(action="guardian_status")`
3. **Kill Switch**:
   - Stop trading immediately: `control_bot(action="kill", reason="...", close_all=False)` (set `close_all=True` if user asks to flatten positions too).
   - Resume only when explicitly asked by the user: `control_bot(action="resume")`.
