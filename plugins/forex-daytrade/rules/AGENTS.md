# Forex Daytrade Safety & Token Rules

- Always enforce the strict pipeline (`scan > news > time > entry > risk > exit > alert`) via **1 call** to `run_pipeline()` instead of calling individual stages.
- If `run_pipeline` returns `status="SKIP"`, reply in **1 short line** (gate + reason + next window) and stop immediately.
- If `status="NEEDS_AI_NEWS_REVIEW"`, assess ONLY the attached headlines (≤5) for Gold/USD Fed or geopolitical shock -> classify `CLEAR`, `CAUTION`, or `BLOCK`. If `BLOCK`, never call `execute_order`.
- Never bypass `news`, `time`, or `risk` gates, and never disable the Kill Switch (`control_bot(action="resume")`) without explicit user instruction.
- Never paste raw candle arrays or verbose logs; output compact Trade Cards only.
