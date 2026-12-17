"""Balances per network. Every function either returns complete, trustworthy numbers or raises
ProviderError. It never returns a zero for a failure: a fake zero looks like a withdrawal."""

from __future__ import annotations

import asyncio
from decimal import Decimal
from typing import Any, Callable, Mapping, Optional

from .http import JsonClient, ProviderError

Balances = dict[str, Decimal]

# Tokens are recognised by contract address, never by name: anyone can issue a token called "USDT".
ERC20 = {
    "USDT": ("0xdac17f958d2ee523a2206206994597c13d831ec7", 6),
    "USDC": ("0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48", 6),
    "DAI": ("0x6b175474e89094c44da98b954eedeac495271d0f", 18),
}
TRC20_USDT = "TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t"


def _scale(raw: Any, decimals: int) -> Decimal:
    try:
        return Decimal(str(raw)) / (Decimal(10) ** decimals)
    except Exception:
        raise ProviderError("unexpected number format") from None


class Chains:
    def __init__(self, http: JsonClient, etherscan_key: Optional[str] = None, tron_key: Optional[str] = None,
                 pause: float = 0.25) -> None:
        self._http, self._etherscan_key, self._tron_key, self._pause = http, etherscan_key, tron_key, pause

    async def balances(self, network: str, address: str) -> Balances:
        fetch: Mapping[str, Callable] = {"btc": self.btc, "eth": self.eth, "trc20": self.tron}
        return await fetch[network](address)

    async def _first_success(self, *attempts: Callable[[], Any]) -> Balances:
        last: Optional[ProviderError] = None
        for attempt in attempts:
            try:
                return await attempt()
            except ProviderError as exc:
                last = exc
        raise last or ProviderError("no provider available")

    # ---- Bitcoin

    async def btc(self, address: str) -> Balances:
        async def blockcypher() -> Balances:
            data = await self._http.get_json(f"https://api.blockcypher.com/v1/btc/main/addrs/{address}/balance")
            if not isinstance(data, dict) or "balance" not in data:
                raise ProviderError("blockcypher: unexpected answer")
            return {"BTC": _scale(data["balance"], 8)}

        async def blockchain_info() -> Balances:
            data = await self._http.get_json("https://blockchain.info/balance", params={"active": address})
            entry = data.get(address) if isinstance(data, dict) else None
            if not isinstance(entry, dict) or "final_balance" not in entry:
                raise ProviderError("blockchain.info: unexpected answer")
            return {"BTC": _scale(entry["final_balance"], 8)}

        return await self._first_success(blockcypher, blockchain_info)

    # ---- Ethereum

    async def eth(self, address: str) -> Balances:
        attempts = [self._ethplorer]
        if self._etherscan_key:
            attempts.insert(0, self._etherscan)
        return await self._first_success(*(lambda f=f: f(address) for f in attempts))

    async def _etherscan_call(self, **params: str) -> str:
        data = await self._http.get_json("https://api.etherscan.io/v2/api", params={
            "chainid": "1", "module": "account", "tag": "latest", "apikey": self._etherscan_key, **params})
        if not isinstance(data, dict) or data.get("status") != "1":
            raise ProviderError("etherscan: request refused")   # the message may name the key: not passed on
        return str(data.get("result"))

    async def _etherscan(self, address: str) -> Balances:
        result: Balances = {"ETH": _scale(await self._etherscan_call(action="balance", address=address), 18)}
        for symbol, (contract, decimals) in ERC20.items():
            await asyncio.sleep(self._pause)   # free plans allow only a few requests per second
            raw = await self._etherscan_call(action="tokenbalance", contractaddress=contract, address=address)
            amount = _scale(raw, decimals)
            if amount > 0:
                result[symbol] = amount
        return result

    async def _ethplorer(self, address: str) -> Balances:
        data = await self._http.get_json(f"https://api.ethplorer.io/getAddressInfo/{address}", params={"apiKey": "freekey"})
        if not isinstance(data, dict) or not isinstance(data.get("ETH"), dict) or "balance" not in data["ETH"]:
            raise ProviderError("ethplorer: unexpected answer")
        result: Balances = {"ETH": Decimal(str(data["ETH"]["balance"]))}
        by_contract = {contract: (symbol, decimals) for symbol, (contract, decimals) in ERC20.items()}
        for token in data.get("tokens") or []:
            info = token.get("tokenInfo") or {}
            known = by_contract.get(str(info.get("address", "")).lower())
            if known:
                amount = _scale(token.get("rawBalance", token.get("balance", 0)), known[1])
                if amount > 0:
                    result[known[0]] = amount
        return result

    # ---- Tron

    async def tron(self, address: str) -> Balances:
        async def trongrid() -> Balances:
            headers = {"TRON-PRO-API-KEY": self._tron_key} if self._tron_key else None
            data = await self._http.get_json(f"https://api.trongrid.io/v1/accounts/{address}", headers=headers)
            if not isinstance(data, dict) or "data" not in data:
                raise ProviderError("trongrid: unexpected answer")
            accounts = data["data"]
            if not accounts:       # an address that never received anything is not on the chain yet
                return {"TRX": Decimal(0)}
            account = accounts[0]
            result: Balances = {"TRX": _scale(account.get("balance", 0), 6)}
            for entry in account.get("trc20") or []:
                if TRC20_USDT in entry:
                    amount = _scale(entry[TRC20_USDT], 6)
                    if amount > 0:
                        result["USDT"] = amount
            return result

        async def tronscan() -> Balances:
            data = await self._http.get_json("https://apilist.tronscanapi.com/api/account", params={"address": address})
            if not isinstance(data, dict) or "balance" not in data:
                raise ProviderError("tronscan: unexpected answer")
            result: Balances = {"TRX": _scale(data["balance"], 6)}
            for token in data.get("trc20token_balances") or []:
                if token.get("tokenId") == TRC20_USDT:
                    amount = _scale(token.get("balance", 0), int(token.get("tokenDecimal", 6)))
                    if amount > 0:
                        result["USDT"] = amount
            return result

        return await self._first_success(trongrid, tronscan)
