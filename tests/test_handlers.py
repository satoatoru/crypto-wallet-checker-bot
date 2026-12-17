import asyncio
from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage

from tests.conftest import BTC, ETH, TRON, FakeHttp
from tests.test_monitor import FakeChains
from wallet_monitor.config import load_settings
from wallet_monitor.handlers import Flow, Handlers, build_router
from wallet_monitor.http import ProviderError
from wallet_monitor.monitor import Monitor
from wallet_monitor.prices import Prices
from wallet_monitor.storage import Storage

D = Decimal


def run(coro):
    return asyncio.run(coro)


class User:
    """One person in a private chat: what they send, what the bot answers."""

    def __init__(self, world, user_id, chat_type="private"):
        self.w, self.id, self.chat_type = world, user_id, chat_type
        self.out, self.markups = [], []
        self.fsm = FSMContext(world.fsm_storage, StorageKey(bot_id=1, chat_id=user_id, user_id=user_id))

    @property
    def last(self):
        return self.out[-1]

    def buttons(self):
        markup = self.markups[-1]
        return [b.callback_data for row in markup.inline_keyboard for b in row] if markup else []

    async def _answer(self, text, reply_markup=None, **kw):
        self.out.append(text)
        self.markups.append(reply_markup)

    def message(self, text):
        return SimpleNamespace(text=text, from_user=SimpleNamespace(id=self.id), chat=SimpleNamespace(type=self.chat_type),
                               answer=self._answer)

    def query(self, data):
        async def edit_reply_markup(reply_markup=None):
            self.out.append("(keyboard updated)"); self.markups.append(reply_markup)

        async def answer(text=None, show_alert=False):
            self.alerts.append(text)
        self.alerts = getattr(self, "alerts", [])
        return SimpleNamespace(data=data, from_user=SimpleNamespace(id=self.id), answer=answer,
                               message=SimpleNamespace(answer=self._answer, edit_reply_markup=edit_reply_markup))

    def say(self, handler, text=""):
        run(handler(self.message(text), self.fsm) if handler.__name__ in ("start", "cancel", "add", "address", "name")
            else handler(self.message(text)))

    def press(self, handler, data):
        run(handler(self.query(data), self.fsm) if handler.__name__ == "pick_network" else handler(self.query(data)))


@pytest.fixture
def world(tmp_path):
    storage = Storage(tmp_path / "h.db")
    chains = FakeChains({("btc", BTC): {"BTC": D("0.5")}, ("eth", ETH): {"ETH": D(2), "USDT": D(100)}})
    prices = Prices(FakeHttp({"binance": {"price": "60000"}}))
    sent = []

    async def notify(uid, text):
        sent.append((uid, text))
    settings = load_settings({"BOT_TOKEN": "1:x", "MAX_WALLETS_PER_USER": "2", "REFRESH_COOLDOWN_SECONDS": "30"})
    clock = [100.0]
    monitor = Monitor(storage, chains, prices, notify, pause=0, now=lambda: datetime(2026, 12, 17, 12, 0))
    handlers = Handlers(settings, storage, chains, prices, monitor, clock=lambda: clock[0], now=lambda: datetime(2026, 12, 17, 12, 0))
    yield SimpleNamespace(h=handlers, storage=storage, chains=chains, sent=sent, clock=clock, fsm_storage=MemoryStorage(),
                          settings=settings, prices=prices, monitor=monitor)
    storage.close()


def add_wallet(user, h, network, address, name):
    user.say(h.add)
    user.press(h.pick_network, f"net:{network}")
    user.say(h.address, address)
    user.say(h.name, name)


def test_adding_a_wallet_end_to_end(world):
    h, me = world.h, User(world, 1)
    me.say(h.add)
    assert me.buttons() == ["net:btc", "net:eth", "net:trc20"]
    me.press(h.pick_network, "net:btc")
    assert run(me.fsm.get_state()) == Flow.address.state
    me.say(h.address, BTC)
    assert run(me.fsm.get_state()) == Flow.name.state
    me.say(h.name, "Cold <storage>")
    assert "Добавлено" in me.last and "0.50000000" in me.last and "$30 000.00" in me.last
    assert "Cold &lt;storage&gt;" in me.last                         # escaped
    assert run(me.fsm.get_state()) is None
    [w] = world.storage.list(1)
    assert w.snapshot == {"BTC": D("0.5")} and w.notify and w.address == BTC


def test_bad_address_is_rejected_and_the_flow_continues(world):
    h, me = world.h, User(world, 1)
    me.say(h.add); me.press(h.pick_network, "net:btc")
    me.say(h.address, "1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNb")           # one character off
    assert "не похоже" in me.last and run(me.fsm.get_state()) == Flow.address.state
    me.say(h.address, ETH)                                            # an address of another network
    assert "не похоже" in me.last
    me.say(h.cancel)
    assert run(me.fsm.get_state()) is None and world.storage.count(1) == 0


def test_default_name_and_long_name(world):
    h, me = world.h, User(world, 1)
    add_wallet(me, h, "btc", BTC, "-")
    add_wallet(me, h, "eth", ETH, "x" * 100)
    names = [w.name for w in world.storage.list(1)]
    assert names[0].startswith("BTC 1A1zP1") and len(names[1]) == 40


def test_limit_and_duplicates(world):
    h, me = world.h, User(world, 1)
    add_wallet(me, h, "btc", BTC, "a")
    add_wallet(me, h, "btc", BTC, "again")
    assert "уже добавлен" in me.last and world.storage.count(1) == 1
    add_wallet(me, h, "eth", ETH, "b")
    me.say(h.add)
    assert "лимит" in me.last


def test_provider_down_when_adding_still_saves_the_wallet(world):
    world.chains.answers[("btc", BTC)] = ProviderError("down")
    me = User(world, 1)
    add_wallet(me, world.h, "btc", BTC, "Later")
    assert "не удалось получить" in me.last
    assert world.storage.list(1)[0].snapshot is None
    me.say(world.h.wallets)
    assert "ещё не получен" in me.last


def test_wallets_view_and_refresh_cooldown(world):
    h, me = world.h, User(world, 1)
    add_wallet(me, h, "btc", BTC, "Cold")
    world.chains.answers[("btc", BTC)] = {"BTC": D("0.75")}
    me.say(h.refresh)
    assert "0.75000000" in me.last and len(world.sent) == 1              # the change is announced through the same path
    me.say(h.refresh)
    assert "Подожди" in me.last and len(world.sent) == 1
    world.clock[0] += 31
    me.say(h.refresh)
    assert "0.75000000" in me.last


def test_nobody_sees_another_users_wallets(world):
    h, alice, bob = world.h, User(world, 1), User(world, 2)
    add_wallet(alice, h, "btc", BTC, "Alice secret")
    bob.say(h.wallets)
    assert "Alice" not in bob.last and "пока нет" in bob.last
    wid = world.storage.list(1)[0].id
    bob.press(h.toggle, f"ntf:{wid}")
    bob.press(h.delete_do, f"delok:{wid}")
    bob.press(h.delete_ask, f"del:{wid}")
    assert world.storage.count(1) == 1 and world.storage.list(1)[0].notify
    assert "не найден" in bob.last


def test_notifications_toggle_updates_the_keyboard(world):
    h, me = world.h, User(world, 1)
    add_wallet(me, h, "btc", BTC, "Cold")
    me.say(h.notifications)
    assert me.buttons() == [f"ntf:{world.storage.list(1)[0].id}"]
    me.press(h.toggle, me.buttons()[0])
    assert not world.storage.list(1)[0].notify and "🔕" in me.markups[-1].inline_keyboard[0][0].text
    me.press(h.toggle, "ntf:abc")                                          # garbage does not crash
    assert not world.storage.list(1)[0].notify


def test_delete_needs_confirmation(world):
    h, me = world.h, User(world, 1)
    add_wallet(me, h, "btc", BTC, "Cold")
    wid = world.storage.list(1)[0].id
    me.say(h.delete)
    me.press(h.delete_ask, f"del:{wid}")
    assert world.storage.count(1) == 1 and f"delok:{wid}" in me.buttons()
    me.press(h.delete_do, f"delok:{wid}")
    assert world.storage.count(1) == 0 and "Удалено" in me.last


def test_forget_everything(world):
    h, me = world.h, User(world, 1)
    add_wallet(me, h, "btc", BTC, "a"); add_wallet(me, h, "eth", ETH, "b")
    me.say(h.forget)
    assert world.storage.count(1) == 2
    me.press(h.forget_do, "forgetok")
    assert world.storage.count(1) == 0 and "2" in me.last


def test_allowlist_blocks_strangers_everywhere(world):
    world.h.s = load_settings({"BOT_TOKEN": "1:x", "ALLOWED_USER_IDS": "1"})
    stranger, group, member = User(world, 9), User(world, 9, "supergroup"), User(world, 1)
    stranger.say(world.h.start); group.say(world.h.start); member.say(world.h.start)
    assert "Нет доступа" in stranger.last and "9" in stranger.last
    assert group.out == [] and "Wallet Monitor" in member.last
    stranger.press(world.h.pick_network, "net:btc")
    stranger.press(world.h.delete_do, "delok:1")
    assert run(stranger.fsm.get_state()) is None and stranger.alerts == ["Нет доступа"] * 2


def test_unknown_network_button_is_ignored(world):
    me = User(world, 1)
    me.press(world.h.pick_network, "net:doge")
    assert run(me.fsm.get_state()) is None


def test_router_wires_every_handler():
    from wallet_monitor.handlers import build_router
    router = build_router(SimpleNamespace(**{n: (lambda *a: None) for n in (
        "start", "cancel", "add", "wallets", "refresh", "notifications", "delete", "forget", "address", "name",
        "pick_network", "toggle", "delete_ask", "delete_do", "forget_do", "cancel_button")}))
    assert len(router.message.handlers) == 10 and len(router.callback_query.handlers) == 6


def test_callback_data_is_short(world):
    me = User(world, 1)
    add_wallet(me, world.h, "btc", BTC, "a")
    me.say(world.h.notifications)
    me.say(world.h.delete)
    assert all(len(b.encode()) <= 64 for b in me.buttons())
