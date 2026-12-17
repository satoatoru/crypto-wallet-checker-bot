import asyncio
import contextlib
import logging
import sys

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from dotenv import load_dotenv

from .chains import Chains
from .config import load_settings
from .handlers import Handlers, build_router
from .http import Http
from .monitor import Monitor
from .prices import Prices
from .storage import Storage

log = logging.getLogger("wallet_monitor")


async def run() -> None:
    load_dotenv()
    settings = load_settings()
    outputs = [logging.StreamHandler(sys.stdout)]
    if settings.log_file:
        outputs.append(logging.FileHandler(settings.log_file, encoding="utf-8"))
    logging.basicConfig(level=logging.INFO, handlers=outputs, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    for noisy in ("aiohttp", "asyncio"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    bot = Bot(settings.bot_token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    http = Http(settings.request_timeout)
    storage = Storage(settings.db_path)
    chains = Chains(http, settings.etherscan_key, settings.tron_key)
    prices = Prices(http)

    async def notify(user_id: int, text: str) -> None:
        await bot.send_message(user_id, text)

    monitor = Monitor(storage, chains, prices, notify, pause=settings.pause_between_wallets)
    dp = Dispatcher()
    dp.include_router(build_router(Handlers(settings, storage, chains, prices, monitor)))

    if not settings.etherscan_key:
        log.warning("ETHERSCAN_API_KEY is not set: Ethereum balances come from Ethplorer only.")
    task = asyncio.create_task(monitor.run_forever(settings.check_interval))
    log.info("Started")
    try:
        await dp.start_polling(bot)
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        await http.close()
        await bot.session.close()
        storage.close()


def main() -> None:
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
