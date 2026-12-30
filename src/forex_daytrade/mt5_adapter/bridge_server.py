"""Optional FastAPI HTTP Bridge Server to expose Windows MT5 to remote Antigravity instances."""

from __future__ import annotations

import os
from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel

from forex_daytrade.config import load_config
from forex_daytrade.mt5_adapter.base import MT5Adapter
from forex_daytrade.mt5_adapter.direct import DirectMT5Adapter
from forex_daytrade.mt5_adapter.mock import MockMT5Adapter


class PlaceOrderReq(BaseModel):
    symbol: str
    side: Literal["BUY", "SELL"]
    volume: float
    sl: float
    tp: float
    magic: int
    comment: str = "AGY_SCALP"
    slippage_points: int = 20


class ModifyPosReq(BaseModel):
    sl: float
    tp: float


class ClosePosReq(BaseModel):
    volume: float | None = None
    comment: str = "AGY_CLOSE"


def create_bridge_app(adapter: MT5Adapter | None = None, auth_token: str | None = None) -> FastAPI:
    cfg = load_config()
    expected_token = auth_token if auth_token is not None else cfg.mt5.bridge_token
    if adapter is None:
        adapter = MockMT5Adapter(cfg) if cfg.mt5.adapter == "mock" else DirectMT5Adapter(cfg)
        adapter.connect()

    app = FastAPI(title="Antigravity MT5 Bridge", version="0.1.0")

    def verify_auth(authorization: str | None = Header(default=None)) -> None:
        if not expected_token:
            return
        if authorization != f"Bearer {expected_token}":
            raise HTTPException(status_code=401, detail="Unauthorized bridge token")

    @app.get("/health")
    def health() -> dict:
        return {"connected": adapter.is_connected()}

    @app.get("/symbols", dependencies=[Depends(verify_auth)])
    def symbols() -> list[str]:
        return adapter.list_symbols()

    @app.get("/symbol_info/{symbol}", dependencies=[Depends(verify_auth)])
    def symbol_info(symbol: str) -> dict:
        return adapter.get_symbol_info(symbol).model_dump(mode="json")

    @app.get("/tick/{symbol}", dependencies=[Depends(verify_auth)])
    def tick(symbol: str) -> dict:
        return adapter.get_tick(symbol).model_dump(mode="json")

    @app.get("/candles/{symbol}", dependencies=[Depends(verify_auth)])
    def candles(symbol: str, timeframe: str = "M5", count: int = 120) -> list[dict]:
        return [
            c.model_dump(mode="json")
            for c in adapter.get_candles(symbol, timeframe, count)
        ]

    @app.get("/account", dependencies=[Depends(verify_auth)])
    def account() -> dict:
        return adapter.get_account_info().model_dump(mode="json")

    @app.get("/positions", dependencies=[Depends(verify_auth)])
    def positions(symbol: str | None = None, magic: int | None = None) -> list[dict]:
        return [
            p.model_dump(mode="json")
            for p in adapter.get_open_positions(symbol=symbol, magic=magic)
        ]

    @app.post("/order", dependencies=[Depends(verify_auth)])
    def place_order(req: PlaceOrderReq) -> dict:
        return adapter.place_market_order(**req.model_dump()).model_dump(mode="json")

    @app.post("/positions/{ticket}/modify", dependencies=[Depends(verify_auth)])
    def modify_pos(ticket: int, req: ModifyPosReq) -> dict:
        return adapter.modify_position_sl_tp(
            ticket=ticket, sl=req.sl, tp=req.tp
        ).model_dump(mode="json")

    @app.post("/positions/{ticket}/close", dependencies=[Depends(verify_auth)])
    def close_pos(ticket: int, req: ClosePosReq) -> dict:
        return adapter.close_position(
            ticket=ticket, volume=req.volume, comment=req.comment
        ).model_dump(mode="json")

    return app


def main() -> None:
    import uvicorn

    host = os.getenv("MT5_BRIDGE_HOST", "127.0.0.1")
    port = int(os.getenv("MT5_BRIDGE_PORT", "8765"))
    uvicorn.run(create_bridge_app(), host=host, port=port)


if __name__ == "__main__":
    main()
