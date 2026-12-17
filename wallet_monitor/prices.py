from __future__ import annotations

import time
from decimal import Decimal
from typing import Callable, Optional

from .http import JsonClient, ProviderError

PAIRS = {"BTC": "BTCUSDT", "ETH": "ETHUSDT", "TRX": "TRXUSDT"}
STABLE = {"USDT", "USDC", "DAI"}


class Prices:
    """USD-ish prices from Binance, cached. A missing price is None, never zero."""

    def __init__(self, http: JsonClient, ttl: int = 300, clock: Callable[[], float] = time.monotonic) -> None:
        self._http, self._ttl, self._clock = http, ttl, clock
        self._cache: dict[str, tuple[float, Decimal]] = {}

    async def get(self, symbol: str) -> Optional[Decimal]:
        if symbol in STABLE:
            return Decimal(1)
        pair = PAIRS.get(symbol)
        if pair is None:
            return None
        cached = self._cache.get(symbol)
        if cached and self._clock() - cached[0] < self._ttl:
            return cached[1]
        try:
            data = await self._http.get_json("https://api.binance.com/api/v3/ticker/price", params={"symbol": pair})
            price = Decimal(str(data["price"]))
            if price <= 0:
                raise ValueError
        except (ProviderError, KeyError, TypeError, ValueError, ArithmeticError):
            return None
        self._cache[symbol] = (self._clock(), price)
        return price
