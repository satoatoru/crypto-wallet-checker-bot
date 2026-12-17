import asyncio
from decimal import Decimal

import pytest

from tests.conftest import BTC, ETH, TRON, FakeHttp
from wallet_monitor.chains import Chains, ERC20, TRC20_USDT
from wallet_monitor.http import ProviderError


def run(coro):
    return asyncio.run(coro)


def chains(routes, **kw):
    http = FakeHttp(routes)
    return Chains(http, pause=0, **kw), http


def test_btc_primary_and_fallback():
    c, _ = chains({"blockcypher": {"balance": 150000000}})
    assert run(c.btc(BTC)) == {"BTC": Decimal("1.5")}
    c, http = chains({"blockcypher": ProviderError("down"), "blockchain.info": {BTC: {"final_balance": 12345}}})
    assert run(c.btc(BTC)) == {"BTC": Decimal("0.00012345")}


def test_btc_all_providers_down_raises_instead_of_returning_zero():
    c, _ = chains({"blockcypher": ProviderError("down"), "blockchain.info": ProviderError("down")})
    with pytest.raises(ProviderError):
        run(c.btc(BTC))


def test_btc_garbage_answer_is_an_error_not_zero():
    c, _ = chains({"blockcypher": {"error": "rate limited"}, "blockchain.info": ["not a dict"]})
    with pytest.raises(ProviderError):
        run(c.btc(BTC))


def etherscan_routes(**tokens):
    def answer(wei):
        return {"status": "1", "message": "OK", "result": str(wei)}
    return answer


class EtherscanHttp(FakeHttp):
    def __init__(self, balances, fail_on=None):
        super().__init__()
        self.balances, self.fail_on = balances, fail_on

    async def get_json(self, url, params=None, headers=None):
        self.calls.append((url, dict(params or {}), dict(headers or {})))
        if "etherscan" not in url:
            raise ProviderError("only etherscan here")
        key = params["contractaddress"] if params["action"] == "tokenbalance" else "eth"
        if key == self.fail_on:
            return {"status": "0", "message": "NOTOK", "result": "Max rate limit reached"}
        return {"status": "1", "result": str(self.balances.get(key, 0))}


def test_etherscan_v2_with_correct_decimals_for_every_token():
    http = EtherscanHttp({"eth": 2 * 10**18, ERC20["USDT"][0]: 5_500_000, ERC20["USDC"][0]: 0, ERC20["DAI"][0]: 3 * 10**18})
    result = run(Chains(http, etherscan_key="KEY", pause=0).eth(ETH))
    assert result == {"ETH": Decimal(2), "USDT": Decimal("5.5"), "DAI": Decimal(3)}   # DAI has 18 decimals, not 6
    url, params, _ = http.calls[0]
    assert url == "https://api.etherscan.io/v2/api" and params["chainid"] == "1" and params["apikey"] == "KEY"


def test_one_failing_token_call_fails_the_whole_provider_not_just_that_token():
    http = EtherscanHttp({"eth": 10**18}, fail_on=ERC20["USDC"][0])
    c = Chains(http, etherscan_key="KEY", pause=0)
    with pytest.raises(ProviderError):          # no ethplorer route in this fake, so the fallback fails too
        run(c.eth(ETH))


def test_eth_without_key_uses_ethplorer_and_matches_tokens_by_contract_only():
    fake_usdt = {"tokenInfo": {"address": "0xbad", "symbol": "USDT", "decimals": "6"}, "rawBalance": "999000000"}
    real_usdt = {"tokenInfo": {"address": ERC20["USDT"][0].upper().replace("0X", "0x"), "symbol": "USDT", "decimals": "6"},
                 "rawBalance": "2500000"}
    c, http = chains({"ethplorer": {"ETH": {"balance": 0.5}, "tokens": [fake_usdt, real_usdt]}})
    assert run(c.eth(ETH)) == {"ETH": Decimal("0.5"), "USDT": Decimal("2.5")}
    assert not any("etherscan" in url for url, *_ in http.calls)


def test_eth_falls_back_to_ethplorer_when_etherscan_refuses():
    http = EtherscanHttp({}, fail_on="eth")
    original = http.get_json

    async def get(url, params=None, headers=None):
        if "ethplorer" in url:
            return {"ETH": {"balance": 1}, "tokens": []}
        return await original(url, params, headers)
    http.get_json = get
    assert run(Chains(http, etherscan_key="KEY", pause=0).eth(ETH)) == {"ETH": Decimal(1)}


def test_error_from_etherscan_does_not_carry_the_key():
    http = EtherscanHttp({}, fail_on="eth")
    with pytest.raises(ProviderError) as info:
        run(Chains(http, etherscan_key="SECRETKEY", pause=0)._etherscan(ETH))
    assert "SECRETKEY" not in str(info.value)


def test_tron_trongrid_ignores_fake_usdt():
    account = {"balance": 12_500_000, "trc20": [{"TFakeContract": "999000000"}, {TRC20_USDT: "42500000"}]}
    c, http = chains({"trongrid": {"data": [account], "success": True}}, tron_key="TK")
    assert run(c.tron(TRON)) == {"TRX": Decimal("12.5"), "USDT": Decimal("42.5")}
    assert http.calls[0][2] == {"TRON-PRO-API-KEY": "TK"}


def test_tron_unactivated_address_is_a_real_zero():
    c, _ = chains({"trongrid": {"data": [], "success": True}})
    assert run(c.tron(TRON)) == {"TRX": Decimal(0)}


def test_tron_fallback_and_total_failure():
    c, _ = chains({"trongrid": ProviderError("down"),
                   "tronscan": {"balance": 3_000_000, "trc20token_balances": [{"tokenId": TRC20_USDT, "balance": "1000000", "tokenDecimal": 6}]}})
    assert run(c.tron(TRON)) == {"TRX": Decimal(3), "USDT": Decimal(1)}
    c, _ = chains({"trongrid": ProviderError("down"), "tronscan": ProviderError("down")})
    with pytest.raises(ProviderError):
        run(c.tron(TRON))


def test_no_key_header_when_no_key_configured():
    c, http = chains({"trongrid": {"data": [], "success": True}})
    run(c.tron(TRON))
    assert http.calls[0][2] == {}
