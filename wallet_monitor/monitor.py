from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Awaitable, Callable, Mapping, Optional

from .chains import Balances, Chains
from .http import ProviderError
from .prices import Prices
from .render import change_message
from .storage import Storage, Wallet

log = logging.getLogger(__name__)

DUST = {"BTC": Decimal("0.000001"), "ETH": Decimal("0.000001")}
DEFAULT_DUST = Decimal("0.01")
Notify = Callable[[int, str], Awaitable[None]]


@dataclass(frozen=True)
class Change:
    token: str
    old: Decimal
    new: Decimal

    @property
    def diff(self) -> Decimal:
        return self.new - self.old


def diff_snapshots(old: Mapping[str, Decimal], new: Mapping[str, Decimal]) -> list[Change]:
    """Changes larger than the dust limit. A token missing on one side counts as zero there."""
    changes = []
    for token in sorted(set(old) | set(new)):
        before, after = old.get(token, Decimal(0)), new.get(token, Decimal(0))
        if abs(after - before) > DUST.get(token, DEFAULT_DUST):
            changes.append(Change(token, before, after))
    return changes


class Monitor:
    def __init__(self, storage: Storage, chains: Chains, prices: Prices, notify: Notify,
                 pause: float = 1.0, now: Callable[[], datetime] = datetime.now) -> None:
        self._storage, self._chains, self._prices, self._notify = storage, chains, prices, notify
        self._pause, self._now = pause, now

    def _stamp(self) -> str:
        return self._now().strftime("%Y-%m-%d %H:%M")

    async def check(self, user_id: Optional[int] = None, include_muted: bool = False) -> int:
        """One round. Returns how many notifications were sent.

        A wallet whose balance could not be read completely is skipped for this round: nothing is
        saved and nothing is announced, so a provider outage never looks like an empty wallet."""
        if user_id is not None and include_muted:
            wallets = await asyncio.to_thread(self._storage.list, user_id)
        else:
            wallets = await asyncio.to_thread(self._storage.watched, user_id)

        groups: dict[tuple[str, str], list[Wallet]] = {}
        for wallet in wallets:                      # the same address watched by two users is read once
            groups.setdefault((wallet.network, wallet.address), []).append(wallet)

        sent = 0
        for (network, address), members in groups.items():
            try:
                balances = await self._chains.balances(network, address)
            except ProviderError as exc:
                log.warning("Skipping a %s wallet this round: %s", network, exc)
                continue
            except Exception:
                log.exception("Unexpected error while reading a %s wallet", network)
                continue
            for wallet in members:
                sent += await self._apply(wallet, balances)
            if self._pause:
                await asyncio.sleep(self._pause)
        return sent

    async def _apply(self, wallet: Wallet, balances: Balances) -> int:
        changes = diff_snapshots(wallet.snapshot, balances) if wallet.snapshot is not None else []
        if wallet.snapshot is None or changes:
            await asyncio.to_thread(self._storage.save_snapshot, wallet.id, balances, self._stamp())
        else:
            await asyncio.to_thread(self._storage.touch, wallet.id, self._stamp())   # keep the baseline: slow dust must add up
        if not changes or not wallet.notify:
            return 0
        prices = {c.token: await self._prices.get(c.token) for c in changes}
        try:
            await self._notify(wallet.user_id, change_message(wallet, changes, prices))
            return 1
        except Exception as exc:    # e.g. the user blocked the bot; the baseline is already updated, so no repeats
            log.warning("Could not notify a user: %s", type(exc).__name__)
            return 0

    async def run_forever(self, interval: int) -> None:
        while True:
            try:
                await self.check()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Monitoring round failed")
            await asyncio.sleep(interval)
