# Antigravity Forex Daytrade Plugin (`forex-daytrade`)

ปลั๊กอินสำหรับ **Google Antigravity** สำหรับ **XAUUSD / Forex Scalping & Day Trading** เชื่อมต่อ **MetaTrader 5 (MT5)** ครบวงจรทั้ง 7 ขั้นตอน พร้อมออกแบบให้ **ประหยัดโทเค่นสูงสุด (Token-Optimized)** และมีระบบความปลอดภัยหลายชั้น

```text
scan > news > time > entry > risk > exit > alert
```

---

## จุดเด่นหลัก

- **Token-Optimized Architecture (ลดการใช้โทเค่น ~80–90%)**:
  - รวมเครื่องมือเหลือเพียง **5 Compact MCP Tools** (`run_pipeline`, `execute_order`, `manage_positions`, `send_alert`, `control_bot`)
  - `run_pipeline()` รันครบทุกด่านแบบ **Fail-Fast** ใน **1 Tool Call** — ถ้านอก Killzone / ติดข่าวแดง / Spread เกิน / ไม่มี Setup จะหยุดทันทีและคืน JSON สั้นแค่ ~35 tokens
  - `rules/AGENTS.md` สั้นกระชับ (< 300 tokens) และไม่ส่งแท่งเทียน OHLCV ดิบเข้า LLM
  - กรองพาดหัวข่าว RSS ใน Python เหลือสูงสุด **5 หัวข้อล่าสุด** และส่งให้ AI ประเมิน Sentiment เฉพาะตอนมี Setup ผ่านเกณฑ์แล้วเท่านั้น
  - **Local Trade Guardian** เฝ้าออเดอร์ (Partial TP 50% @ 1R, ย้าย SL กันทุน, ป้องกันก่อนข่าวแดง, รับปุ่ม Telegram `/kill`) ใช้ **0 โทเค่น LLM**
- **กลยุทธ์ Price Action & Key Levels (เน้น `XAUUSD` Scalping)**:
  - **M15**: ดู Trend Bias (Structure HH/HL + EMA) และสร้างแนวรับ-แนวต้าน / Supply-Demand Zones
  - **M5 / M1**: ยืนยัน Breakout & Retest + Candlestick Confirmation (Engulfing / Pin Bar)
  - Auto-detect ชื่อ Symbol บน MT5 อัตโนมัติ (`XAUUSD`, `XAUUSDm`, `XAUUSD.c`, `XAUUSD.raw`, `GOLD`)
- **News Filter (ฟรี ไม่มีค่า API เพิ่ม)**:
  - ปฏิทินข่าวเศรษฐกิจ Forex Factory JSON (บล็อกข่าวแดง USD ±30 นาที / ข่าวส้ม ±15 นาที)
  - RSS พาดหัวข่าวด่วน (ForexLive / FXStreet / Kitco Gold) ให้ Antigravity Agent วิเคราะห์ความเสี่ยง Fed / Geopolitics
- **ความปลอดภัยหลายชั้น (Multi-Layer Safety)**:
  - รองรับ 3 โหมด: `dry_run` (ค่าเริ่มต้นตอนติดตั้ง) → `manual_confirm` (ต้องยืนยันก่อนยิงจริง) → `auto_execute`
  - **Antigravity `PreToolUse` Hook (`hooks.json`)**: ตรวจไฟล์ `kill_switch.json` (`deny`) และบังคับยืนยัน (`force_ask`) ก่อนเรียก `execute_order` ทุกครั้งในโหมด `manual_confirm`
  - Hard Circuit Breakers: Max Spread Guard (`<= 30 pts` สำหรับทองคำ), Max Daily Loss (`2.5%`), หยุดหลังแพ้ติดกัน `3` ไม้, เปิดได้ทีละ `1` ไม้ต่อคู่
- **Exit & Alerting**:
  - **Telegram Bot**: ส่งการ์ดสัญญาณ + **รูปกราฟ PNG** (ตีเส้น Zone/Entry/SL/TP1/TP2) + ปุ่ม `✅ Approve & Execute`, `❌ Reject`, `🛑 KILL SWITCH` และคำสั่ง `/kill`, `/resume`, `/status`, `/closeall`
  - เก็บประวัติลง **SQLite** + **Markdown Trade Journal** รายวัน

---

## การติดตั้งบน Windows (เครื่องที่มี MetaTrader 5)

### 1. Clone และรันสคริปต์ติดตั้งอัตโนมัติ

```powershell
git clone https://github.com/Tae92283/antigravity-forex-daytrade.git
cd antigravity-forex-daytrade
powershell -ExecutionPolicy Bypass -File .\install_windows.ps1
```

สคริปต์จะดำเนินการให้ครบอัตโนมัติ:
1. สร้าง `.venv` และติดตั้งแพ็กเกจทั้งหมด (รวม `MetaTrader5`)
2. สร้าง `config.yaml` และ `.env` จากไฟล์ตัวอย่าง
3. ติดตั้งปลั๊กอินลง `%USERPROFILE%\.gemini\config\plugins\forex-daytrade\` พร้อมชี้ path ไปที่ `.venv\Scripts\python.exe`

### 2. ตั้งค่า `.env` และ `config.yaml`

เปิดไฟล์ `.env` แล้วใส่ค่าของตัวเอง:

```env
MT5_ADAPTER=direct
TELEGRAM_BOT_TOKEN=123456:ABC...
TELEGRAM_CHAT_ID=987654321
```

*(หมายเหตุ: ถ้าเปิดโปรแกรม MT5 และล็อกอินบัญชีไว้แล้ว ไม่ต้องกรอก `MT5_LOGIN`/`MT5_PASSWORD` ก็ได้)*

ใน `config.yaml`:
- แนะนำเริ่มทดสอบด้วย `execution.mode: "dry_run"` ก่อน
- เมื่อตรวจสอบสัญญาณและกราฟเรียบร้อยแล้ว ให้เปลี่ยนเป็น `execution.mode: "manual_confirm"`

### 3. เปิด Local Trade Guardian (0 โทเค่น LLM)

เปิด PowerShell แยก 1 หน้าต่างไว้คู่กับ MT5 เพื่อให้ดูแล Partial TP 1R, ย้าย SL กันทุน, ป้องกันก่อนข่าวแดง และรับปุ่ม Telegram `/kill` แบบเรียลไทม์ทุก 3 วินาที:

```powershell
.\.venv\Scripts\python.exe -m forex_daytrade.guardian
```

> **Tip ประหยัดโทเค่นสูงสุด:** หากตั้ง `guardian.local_auto_scan_enabled: true` ใน `config.yaml` ตัว Guardian จะสแกน MT5 ให้เองทุก 60 วินาทีโดยใช้ **0 โทเค่น** และเด้งแจ้งเตือนพร้อมรูปกราฟและปุ่ม Approve เข้า Telegram ทันทีเมื่อเจอ Setup!

### 4. รันสแกนผ่าน Antigravity (Manual หรือ `/schedule`)

รีสตาร์ท Antigravity แล้วพิมพ์สั่งได้เลย เช่น:
- `"สแกนทองคำ XAUUSD ตาม pipeline"`
- `"เช็กสถานะออเดอร์และสรุป Trade Journal 7 วันล่าสุด"`
- `"เปิด Kill Switch หยุดเทรดทันที"`

สำหรับตั้ง `/schedule` แบบประหยัดโทเค่น:
- เลือก `model_tier: "flash_lite"`
- ตั้ง Cron เฉพาะช่วง Killzone (เวลาไทย UTC+7): `*/15 14-17,19-23 * * 1-5`
- คำสั่ง: `Run forex-scalp-pipeline for XAUUSD with auto_alert=true. If SKIP, reply in 1 line.`

---

## (เสริม) กรณี MT5 อยู่บน Windows VPS แยกจากเครื่อง Antigravity

บน Windows VPS ที่มี MT5:
```powershell
$env:MT5_ADAPTER="direct"
$env:MT5_BRIDGE_TOKEN="your-secret-token"
.\.venv\Scripts\python.exe -m forex_daytrade.mt5_adapter.bridge_server
```

บนเครื่องที่รัน Antigravity ตั้งใน `.env`:
```env
MT5_ADAPTER=http_bridge
MT5_BRIDGE_URL=http://<vps-ip>:8765
MT5_BRIDGE_TOKEN=your-secret-token
```

---

## การทดสอบ (Automated Tests)

รันชุดทดสอบทั้งหมดผ่าน `MockMT5Adapter` (ปลอดภัย ไม่กระทบ MT5 จริง):

```bash
pytest -v
```
