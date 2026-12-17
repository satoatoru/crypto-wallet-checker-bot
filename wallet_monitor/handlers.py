from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime
from html import escape
from typing import Callable, Optional

from aiogram import F, Router
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from .addresses import NETWORKS, normalize
from .chains import Chains
from .config import Settings
from .http import ProviderError
from .monitor import Monitor
from .prices import Prices
from .render import NETWORK_NAMES, short, wallets_message
from .storage import Storage

log = logging.getLogger(__name__)
NAME_LIMIT = 40

HELP = (
    "👛 <b>Wallet Monitor</b>\n\n"
    "Слежу за публичными балансами и пишу, когда они меняются. Адреса только читаю: "
    "ключи и сид-фразы мне присылать не нужно, и никогда не присылай.\n\n"
    "/add — добавить кошелёк\n/wallets — мои кошельки\n/refresh — обновить сейчас\n"
    "/notifications — вкл/выкл уведомления\n/delete — удалить кошелёк\n/forget — удалить все мои данные\n"
    "/cancel — отменить ввод\n\n"
    "Сети: BTC, ETH (ETH, USDT, USDC, DAI), TRC20 (TRX, USDT).\n"
    "Уведомление приходит при изменении количества монет, а не курса."
)


class Flow(StatesGroup):
    address = State()
    name = State()


def keyboard(*rows: list[tuple[str, str]]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=t, callback_data=d) for t, d in row] for row in rows])


class Handlers:
    def __init__(self, settings: Settings, storage: Storage, chains: Chains, prices: Prices, monitor: Monitor,
                 clock: Callable[[], float] = time.monotonic, now: Callable[[], datetime] = datetime.now) -> None:
        self.s, self.storage, self.chains, self.prices, self.monitor = settings, storage, chains, prices, monitor
        self._clock, self._now = clock, now
        self._last_refresh: dict[int, float] = {}

    def _allowed(self, user_id: int) -> bool:
        return not self.s.allowed_user_ids or user_id in self.s.allowed_user_ids

    async def _guard(self, event: Message | CallbackQuery) -> bool:
        if self._allowed(event.from_user.id):
            return True
        chat = getattr(event, "chat", None)      # a message has a chat, a button press does not
        if chat is None:
            await event.answer("Нет доступа", show_alert=True)
        elif chat.type == "private":
            await event.answer(f"Нет доступа. Твой id: {event.from_user.id}")
        return False

    async def _price_table(self, wallets) -> dict:
        tokens = {t for w in wallets if w.snapshot for t in w.snapshot}
        return {t: await self.prices.get(t) for t in tokens}

    # ---- simple commands

    async def start(self, message: Message, state: FSMContext) -> None:
        if await self._guard(message):
            await state.clear()
            await message.answer(HELP)

    async def cancel(self, message: Message, state: FSMContext) -> None:
        if await self._guard(message):
            await state.clear()
            await message.answer("Отменено.")

    # ---- adding a wallet

    async def add(self, message: Message, state: FSMContext) -> None:
        if not await self._guard(message):
            return
        await state.clear()
        if await asyncio.to_thread(self.storage.count, message.from_user.id) >= self.s.max_wallets_per_user:
            await message.answer(f"Достигнут лимит: {self.s.max_wallets_per_user} кошельков. Удали ненужный: /delete")
            return
        await message.answer("🌐 Выбери сеть:", reply_markup=keyboard([(n.upper(), f"net:{n}") for n in NETWORKS]))

    async def pick_network(self, query: CallbackQuery, state: FSMContext) -> None:
        if not await self._guard(query):
            return
        network = (query.data or "").partition(":")[2]
        if network not in NETWORKS:
            await query.answer()
            return
        await state.set_state(Flow.address)
        await state.update_data(network=network)
        await query.message.answer(f"📥 Пришли адрес кошелька в сети {NETWORK_NAMES[network]}.\nОтмена: /cancel")
        await query.answer()

    async def address(self, message: Message, state: FSMContext) -> None:
        if not await self._guard(message):
            return
        network = (await state.get_data()).get("network")
        address = normalize(network, message.text or "")
        if address is None:
            await message.answer("❌ Это не похоже на адрес этой сети (проверка контрольной суммы не прошла). "
                                 "Проверь и пришли ещё раз или /cancel.")
            return
        await state.update_data(address=address)
        await state.set_state(Flow.name)
        await message.answer(f"📝 Как назвать этот кошелёк? (до {NAME_LIMIT} символов, «-» чтобы оставить имя по умолчанию)")

    async def name(self, message: Message, state: FSMContext) -> None:
        if not await self._guard(message):
            return
        data = await state.get_data()
        network, address = data["network"], data["address"]
        text = (message.text or "").strip()
        name = f"{network.upper()} {short(address)}" if text in ("", "-") else text[:NAME_LIMIT]
        await state.clear()

        try:
            snapshot: Optional[dict] = await self.chains.balances(network, address)
        except ProviderError as exc:
            log.warning("First read failed: %s", exc)
            snapshot = None   # the first successful round of the monitor becomes the baseline

        wallet_id = await asyncio.to_thread(self.storage.add, message.from_user.id, address, network, name, snapshot,
                                            self._now().strftime("%Y-%m-%d %H:%M"), self.s.max_wallets_per_user)
        if wallet_id is None:
            await message.answer("Такой кошелёк уже добавлен или достигнут лимит. Смотри /wallets")
            return
        if snapshot is None:
            await message.answer(f"✅ Кошелёк «{escape(name)}» добавлен, но баланс пока не удалось получить. "
                                 "Начальный баланс запомню при следующей проверке, уведомления начнутся после неё.")
            return
        wallets = [w for w in await asyncio.to_thread(self.storage.list, message.from_user.id) if w.id == wallet_id]
        await message.answer("✅ Добавлено.\n\n" + wallets_message(wallets, await self._price_table(wallets)))

    # ---- viewing

    async def wallets(self, message: Message) -> None:
        if not await self._guard(message):
            return
        wallets = await asyncio.to_thread(self.storage.list, message.from_user.id)
        await message.answer(wallets_message(wallets, await self._price_table(wallets)))

    async def refresh(self, message: Message) -> None:
        if not await self._guard(message):
            return
        user_id = message.from_user.id
        now = self._clock()
        last = self._last_refresh.get(user_id)
        if last is not None and now - last < self.s.refresh_cooldown:
            await message.answer(f"⏳ Подожди {int(self.s.refresh_cooldown - (now - last)) + 1} с: провайдеры ограничивают запросы.")
            return
        self._last_refresh[user_id] = now
        await message.answer("🔄 Обновляю...")
        await self.monitor.check(user_id, include_muted=True)
        await self.wallets(message)

    # ---- notifications

    def _notify_keyboard(self, wallets) -> InlineKeyboardMarkup:
        return keyboard(*[[(f"{'🔔' if w.notify else '🔕'} {w.name} ({w.network.upper()})", f"ntf:{w.id}")] for w in wallets])

    async def notifications(self, message: Message) -> None:
        if not await self._guard(message):
            return
        wallets = await asyncio.to_thread(self.storage.list, message.from_user.id)
        if not wallets:
            await message.answer("📭 Кошельков пока нет.")
            return
        await message.answer("🔔 Нажми на кошелёк, чтобы включить или выключить уведомления:",
                             reply_markup=self._notify_keyboard(wallets))

    async def toggle(self, query: CallbackQuery) -> None:
        if not await self._guard(query):
            return
        raw = (query.data or "").partition(":")[2]
        user_id = query.from_user.id
        if raw.isdigit():
            await asyncio.to_thread(self.storage.toggle, user_id, int(raw))
        wallets = await asyncio.to_thread(self.storage.list, user_id)
        await query.message.edit_reply_markup(reply_markup=self._notify_keyboard(wallets))
        await query.answer()

    # ---- deleting

    async def delete(self, message: Message) -> None:
        if not await self._guard(message):
            return
        wallets = await asyncio.to_thread(self.storage.list, message.from_user.id)
        if not wallets:
            await message.answer("📭 Кошельков пока нет.")
            return
        await message.answer("🗑 Какой кошелёк удалить?", reply_markup=keyboard(
            *[[(f"{w.name} ({w.network.upper()})", f"del:{w.id}")] for w in wallets]))

    async def delete_ask(self, query: CallbackQuery) -> None:
        if not await self._guard(query):
            return
        raw = (query.data or "").partition(":")[2]
        wallet = await asyncio.to_thread(self.storage.get, query.from_user.id, int(raw)) if raw.isdigit() else None
        if wallet is None:
            await query.message.answer("❌ Кошелёк не найден.")
        else:
            await query.message.answer(f"Удалить «{escape(wallet.name)}»?", reply_markup=keyboard(
                [("Да, удалить", f"delok:{wallet.id}"), ("Отмена", "cancel")]))
        await query.answer()

    async def delete_do(self, query: CallbackQuery) -> None:
        if not await self._guard(query):
            return
        raw = (query.data or "").partition(":")[2]
        done = raw.isdigit() and await asyncio.to_thread(self.storage.delete, query.from_user.id, int(raw))
        await query.message.answer("🗑 Удалено." if done else "❌ Кошелёк не найден.")
        await query.answer()

    async def forget(self, message: Message) -> None:
        if await self._guard(message):
            await message.answer("Удалить ВСЕ мои кошельки из бота? Это нельзя отменить.", reply_markup=keyboard(
                [("Да, удалить всё", "forgetok"), ("Отмена", "cancel")]))

    async def forget_do(self, query: CallbackQuery) -> None:
        if await self._guard(query):
            count = await asyncio.to_thread(self.storage.forget, query.from_user.id)
            await query.message.answer(f"🗑 Удалено кошельков: {count}")
            await query.answer()

    async def cancel_button(self, query: CallbackQuery) -> None:
        if await self._guard(query):
            await query.message.answer("Отменено.")
            await query.answer()


def build_router(h: Handlers) -> Router:
    router = Router()
    for names, callback in ((("start", "help"), h.start), (("cancel",), h.cancel), (("add",), h.add),
                            (("wallets",), h.wallets), (("refresh",), h.refresh),
                            (("notifications",), h.notifications), (("delete",), h.delete), (("forget",), h.forget)):
        router.message.register(callback, Command(*names))
    router.message.register(h.address, StateFilter(Flow.address), F.text)
    router.message.register(h.name, StateFilter(Flow.name), F.text)
    router.callback_query.register(h.pick_network, F.data.startswith("net:"))
    router.callback_query.register(h.toggle, F.data.startswith("ntf:"))
    router.callback_query.register(h.delete_ask, F.data.startswith("del:"))
    router.callback_query.register(h.delete_do, F.data.startswith("delok:"))
    router.callback_query.register(h.forget_do, F.data == "forgetok")
    router.callback_query.register(h.cancel_button, F.data == "cancel")
    return router
