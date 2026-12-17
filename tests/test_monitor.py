import asyncio
from datetime import datetime
from decimal import Decimal

import pytest

from tests.conftest import BTC, ETH, FakeHttp
from wallet_monitor.http import ProviderError
from wallet_monitor.monitor import Monitor, diff_snapshots
from wallet_monitor.prices import Prices
from wallet_monitor.storage import Storage

D = Decimal


def run(coro):
    return asyncio.run(coro)


class FakeChains:
    def __init__(self, answers):
        self.answers, self.calls = answers, []

    async def balances(self, network, address):
        self.calls.append((network, address))
        answer = self.answers[(network, address)]
        if isinstance(answer, Exception):
            raise answer
        return answer


@pytest.fixture
def world(tmp_path):
    storage = Storage(tmp_path / "w.db")
    sent = []

    async def notify(user_id, text):
        if user_id == 666:
            raise RuntimeError("Forbidden: bot was blocked by the user")
        sent.append((user_id, text))

    prices = Prices(FakeHttp({"binance": {"price": "50000"}}))
    yield storage, sent, notify, prices
    storage.close()


def make(world, answers):
    storage, sent, notify, prices = world
    chains = FakeChains(answers)
    return Monitor(storage, chains, prices, notify, pause=0, now=lambda: datetime(2026, 12, 17, 12, 0)), chains


def test_diff_ignores_dust_and_handles_new_and_vanished_tokens():
    assert diff_snapshots({"USDT": D(100)}, {"USDT": D("100.005")}) == []
    assert diff_snapshots({"BTC": D(1)}, {"BTC": D("1.000001")}) == []
    [c] = diff_snapshots({"BTC": D(1)}, {"BTC": D("1.000002")})
    assert c.diff == D("0.000002")
    changes = {c.token: c.diff for c in diff_snapshots({"ETH": D(1), "USDT": D(50)}, {"ETH": D(1), "DAI": D(7)})}
    assert changes == {"USDT": D(-50), "DAI": D(7)}


def test_deposit_is_announced_once_and_baseline_moves(world):
    storage, sent, *_ = world
    storage.add(1, BTC, "btc", "Cold", {"BTC": D(1)}, "t", 10)
    monitor, _ = make(world, {("btc", BTC): {"BTC": D("1.5")}})
    assert run(monitor.check()) == 1
    assert len(sent) == 1 and "Cold" in sent[0][1] and "0.50000000 BTC" in sent[0][1] and "25 000.00" in sent[0][1]
    assert run(monitor.check()) == 0                       # same balance again: silence
    assert len(sent) == 1


def test_provider_outage_is_not_mistaken_for_a_withdrawal(world):
    """The main bug of the original: a failed request became a zero balance and a 'funds withdrawn' alert."""
    storage, sent, *_ = world
    storage.add(1, BTC, "btc", "Cold", {"BTC": D(10)}, "t", 10)
    monitor, _ = make(world, {("btc", BTC): ProviderError("all providers down")})
    assert run(monitor.check()) == 0 and sent == []
    assert storage.list(1)[0].snapshot == {"BTC": D(10)}  # the baseline is untouched


def test_first_successful_read_sets_the_baseline_without_an_alert(world):
    storage, sent, *_ = world
    storage.add(1, ETH, "eth", "New", None, "t", 10)
    monitor, _ = make(world, {("eth", ETH): {"ETH": D(3)}})
    assert run(monitor.check()) == 0 and sent == []
    assert storage.list(1)[0].snapshot == {"ETH": D(3)}


def test_slow_dust_accumulates_until_it_matters(world):
    storage, sent, *_ = world
    storage.add(1, ETH, "eth", "W", {"USDT": D(100)}, "t", 10)
    for amount in ("100.004", "100.008", "100.012"):
        monitor, _ = make(world, {("eth", ETH): {"USDT": D(amount)}})
        run(monitor.check())
    assert len(sent) == 1        # 0.012 total drift crosses the 0.01 limit on the third round


def test_same_address_watched_by_two_users_is_read_once(world):
    storage, sent, *_ = world
    storage.add(1, BTC, "btc", "A", {"BTC": D(1)}, "t", 10)
    storage.add(2, BTC, "btc", "B", {"BTC": D(1)}, "t", 10)
    monitor, chains = make(world, {("btc", BTC): {"BTC": D(2)}})
    assert run(monitor.check()) == 2 and len(chains.calls) == 1
    assert {u for u, _ in sent} == {1, 2}


def test_muted_wallets_are_not_announced_but_stay_current(world):
    storage, sent, *_ = world
    wid = storage.add(1, BTC, "btc", "Quiet", {"BTC": D(1)}, "t", 10)
    storage.toggle(1, wid)
    monitor, chains = make(world, {("btc", BTC): {"BTC": D(2)}})
    assert run(monitor.check()) == 0 and chains.calls == []                 # background rounds skip it
    assert run(monitor.check(1, include_muted=True)) == 0 and sent == []    # /refresh updates it silently
    assert storage.list(1)[0].snapshot == {"BTC": D(2)}


def test_blocked_user_does_not_break_the_round_or_repeat(world):
    storage, sent, *_ = world
    storage.add(666, BTC, "btc", "Gone", {"BTC": D(1)}, "t", 10)
    storage.add(1, ETH, "eth", "Fine", {"ETH": D(1)}, "t", 10)
    monitor, _ = make(world, {("btc", BTC): {"BTC": D(2)}, ("eth", ETH): {"ETH": D(2)}})
    assert run(monitor.check()) == 1 and [u for u, _ in sent] == [1]
    assert run(monitor.check()) == 0                                         # no endless retries for the blocked user


def test_missing_price_still_notifies_without_a_value(world):
    storage, sent, notify, _ = world
    storage.add(1, BTC, "btc", "W", {"BTC": D(1)}, "t", 10)
    monitor = Monitor(storage, FakeChains({("btc", BTC): {"BTC": D(2)}}), Prices(FakeHttp({})), notify, pause=0)
    assert run(monitor.check()) == 1 and "≈" not in sent[0][1]


def test_one_bad_wallet_does_not_stop_the_others(world):
    storage, sent, *_ = world
    storage.add(1, BTC, "btc", "Broken", {"BTC": D(1)}, "t", 10)
    storage.add(1, ETH, "eth", "Fine", {"ETH": D(1)}, "t", 10)
    monitor, _ = make(world, {("btc", BTC): KeyError("surprise"), ("eth", ETH): {"ETH": D(2)}})
    assert run(monitor.check()) == 1
