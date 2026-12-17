import asyncio
from decimal import Decimal

import pytest

from tests.conftest import BTC, ETH, TRON, FakeHttp
from wallet_monitor.config import ConfigError, load_settings
from wallet_monitor.http import Http, ProviderError
from wallet_monitor.prices import Prices
from wallet_monitor.render import value_of, wallets_message
from wallet_monitor.storage import Storage

D = Decimal


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def storage(tmp_path):
    s = Storage(tmp_path / "s.db")
    yield s
    s.close()


def test_roundtrip_limit_and_duplicates(storage):
    first = storage.add(1, BTC, "btc", "A", {"BTC": D("0.12345678")}, "t", 2)
    assert storage.list(1)[0].snapshot == {"BTC": D("0.12345678")}
    assert storage.add(1, BTC, "btc", "again", None, "t", 2) is None        # duplicate
    assert storage.add(2, BTC, "btc", "other user", None, "t", 2) is not None  # same address, other user is fine
    assert storage.add(1, ETH, "eth", "B", None, "t", 2) is not None
    assert storage.add(1, TRON, "trc20", "C", None, "t", 2) is None         # limit of 2
    assert first is not None


def test_users_cannot_touch_each_others_wallets(storage):
    wid = storage.add(1, BTC, "btc", "Mine", None, "t", 5)
    assert storage.get(2, wid) is None
    assert storage.toggle(2, wid) is None and storage.list(1)[0].notify
    assert not storage.delete(2, wid) and storage.count(1) == 1
    assert storage.toggle(1, wid) is False and storage.toggle(1, wid) is True
    assert storage.delete(1, wid)


def test_forget_removes_only_that_user(storage):
    storage.add(1, BTC, "btc", "A", None, "t", 5); storage.add(2, ETH, "eth", "B", None, "t", 5)
    assert storage.forget(1) == 1 and storage.count(1) == 0 and storage.count(2) == 1


def test_sql_injection_in_name_is_just_text(storage):
    storage.add(1, BTC, "btc", "x'); DROP TABLE wallets;--", None, "t", 5)
    assert storage.list(1)[0].name == "x'); DROP TABLE wallets;--"


def test_prices_cache_stable_coins_and_failures():
    http = FakeHttp({"binance": {"price": "50000.5"}})
    now = [0.0]
    prices = Prices(http, ttl=300, clock=lambda: now[0])
    assert run(prices.get("BTC")) == D("50000.5") and run(prices.get("BTC")) == D("50000.5") and len(http.calls) == 1
    now[0] = 301
    run(prices.get("BTC"))
    assert len(http.calls) == 2
    assert run(prices.get("USDT")) == 1 and run(prices.get("DOGE")) is None
    assert run(Prices(FakeHttp({"binance": ProviderError("down")})).get("ETH")) is None     # unknown, not zero
    assert run(Prices(FakeHttp({"binance": {"price": "oops"}})).get("ETH")) is None
    assert run(Prices(FakeHttp({"binance": {"price": "0"}})).get("ETH")) is None


def test_total_is_unknown_when_any_price_is_missing():
    assert value_of({"BTC": D(1), "USDT": D(10)}, {"BTC": D(100), "USDT": D(1)}) == D(110)
    assert value_of({"BTC": D(1), "USDT": D(10)}, {"BTC": None, "USDT": D(1)}) is None
    assert value_of({"BTC": D(0)}, {"BTC": None}) == 0


def test_wallet_list_escapes_names_and_shows_unknown_total(storage):
    storage.add(1, BTC, "btc", "<b>evil</b>&", {"BTC": D(1)}, "t", 5)
    text = wallets_message(storage.list(1), {"BTC": None})
    assert "&lt;b&gt;evil&lt;/b&gt;&amp;" in text and "<b>evil" not in text and "Всего: —" in text


def test_http_errors_never_contain_the_url_or_key():
    async def go():
        http = Http(timeout=1)
        try:
            await http.get_json("http://127.0.0.1:9/secret/path", params={"apikey": "TOPSECRET"})
        finally:
            await http.close()
    with pytest.raises(ProviderError) as info:
        run(go())
    assert "TOPSECRET" not in str(info.value) and "secret/path" not in str(info.value)


def test_config():
    s = load_settings({"BOT_TOKEN": "TOKEN-1", "ETHERSCAN_API_KEY": "KEY-1", "ALLOWED_USER_IDS": "1, 2"})
    assert s.allowed_user_ids == {1, 2} and "TOKEN-1" not in repr(s) and "KEY-1" not in repr(s)
    for bad in ({}, {"BOT_TOKEN": "t", "ALLOWED_USER_IDS": "x"}, {"BOT_TOKEN": "t", "CHECK_INTERVAL_SECONDS": "5"},
                {"BOT_TOKEN": "t", "MAX_WALLETS_PER_USER": "0"}):
        with pytest.raises(ConfigError):
            load_settings(bad)
