---
name: forex-scalp-pipeline
description: >-
  Run the token-optimized 7-stage XAUUSD/Forex scalping pipeline
  (scan > news > time > entry > risk > exit > alert) with MT5, AI news
  sentiment check, Telegram chart alert, and guarded execution. Use when the
  user asks to scan gold/forex, check for trade setups, or run a scheduled scan.
---

# Forex Scalp Pipeline (Token-Optimized)

Follow this exact flow to keep token usage minimal and safety strict.

## Steps

1. **Run 1-Call Fail-Fast Pipeline**:
   Call `run_pipeline(symbol="XAUUSD")` (or user's requested symbol).
2. **If `status == "SKIP"`**:
   Report in 1 concise line: `SKIP [<gate>] <sym>: <rsn> (next: <next>)`. Do not call extra tools.
3. **If `status == "NEEDS_AI_NEWS_REVIEW"`**:
   Review ONLY `news.hl` (≤5 headlines) for immediate Gold/USD shock (Fed surprise, CPI/NFP spike, war escalation):
   - **BLOCK**: High shock/whipsaw risk → report block & do NOT trade.
   - **CLEAR / CAUTION**: Note brief 1-line rationale and proceed to step 4.
4. **Alert & Execution**:
   - Call `send_alert(setup_id=entry.id)` so the user gets the Telegram Trade Card + PNG chart + Approve/Reject buttons.
   - Present a compact Trade Card in chat (Side, Pattern, Entry, SL, TP1/TP2, Lot, Spread, News AI verdict, `token`).
   - Only call `execute_order(approval_token=token)` if the user explicitly confirms (or config is `auto_execute` / `dry_run`).

## Reference

For detailed config keys, `/schedule` token-saving tips, and Guardian CLI usage, read [pipeline_spec.md](./references/pipeline_spec.md) only when needed.
