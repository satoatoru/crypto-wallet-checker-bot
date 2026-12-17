"""Message text (HTML). Everything that comes from a user or a provider is escaped."""

from __future__ import annotations

from decimal import Decimal
from html import escape
from typing import Mapping, Optional, Sequence

from .storage import Wallet

NETWORK_NAMES = {"btc": "Bitcoin (BTC)", "eth": "Ethereum (ETH + USDT/USDC/DAI)", "trc20": "Tron (TRX + USDT)"}
DIGITS = {"BTC": 8, "ETH": 6, "TRX": 4}   # everything else (stablecoins) gets 2

Prices = Mapping[str, Optional[Decimal]]


def amount(token: str, value: Decimal) -> str:
    return f"{value:,.{DIGITS.get(token, 2)}f}".replace(",", " ")


def short(address: str) -> str:
    return address if len(address) <= 14 else f"{address[:6]}…{address[-4:]}"


def usd(value: Optional[Decimal]) -> str:
    return "—" if value is None else f"${value:,.2f}".replace(",", " ")


def value_of(snapshot: Mapping[str, Decimal], prices: Prices) -> Optional[Decimal]:
    """Total in USD, or None if any held token has no price: a partial sum would look like a real total."""
    total = Decimal(0)
    for token, held in snapshot.items():
        if held == 0:
            continue
        price = prices.get(token)
        if price is None:
            return None
        total += held * price
    return total


def wallets_message(wallets: Sequence[Wallet], prices: Prices) -> str:
    if not wallets:
        return "📭 Кошельков пока нет. Добавь первый: /add"
    lines = ["👛 <b>Твои кошельки</b>", ""]
    grand: Optional[Decimal] = Decimal(0)
    for i, w in enumerate(wallets, 1):
        lines.append(f"<b>{i}. {escape(w.name)}</b>  {'🔔' if w.notify else '🔕'}")
        lines.append(f"{w.network.upper()} · <code>{escape(short(w.address))}</code>")
        if w.snapshot is None:
            lines.append("⏳ баланс ещё не получен")
            grand = None
        else:
            held = {t: v for t, v in w.snapshot.items() if v > 0} or {}
            lines.append("\n".join(f"  • {t}: {amount(t, v)}" for t, v in held.items()) or "  • пусто")
            total = value_of(w.snapshot, prices)
            lines.append(f"≈ {usd(total)}")
            grand = None if (grand is None or total is None) else grand + total
        if w.updated:
            lines.append(f"<i>обновлено {escape(w.updated)}</i>")
        lines.append("")
    lines.append(f"💎 <b>Всего: {usd(grand)}</b>")
    return "\n".join(lines)


def change_message(wallet: Wallet, changes: Sequence, prices: Prices) -> str:
    lines = ["🔔 <b>Изменение баланса</b>", "",
             f"📛 {escape(wallet.name)}", f"🌐 {wallet.network.upper()} · <code>{escape(short(wallet.address))}</code>", ""]
    for change in changes:
        sign = "🟢 +" if change.diff > 0 else "🔴 −"
        price = prices.get(change.token)
        worth = f" (≈ {usd(abs(change.diff) * price)})" if price is not None else ""
        lines.append(f"{sign}{amount(change.token, abs(change.diff))} {change.token}{worth}")
        lines.append(f"   было {amount(change.token, change.old)} → стало {amount(change.token, change.new)}")
    return "\n".join(lines)
