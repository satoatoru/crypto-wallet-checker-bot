# Wallet Monitor Bot

A Telegram bot that watches the **public** balances of Bitcoin, Ethereum and Tron wallets and tells you when the amount of coins changes (a deposit or a withdrawal). It only reads addresses. It never asks for keys or seed phrases and has no way to move funds.

The interface is in Russian (all texts are in `handlers.py`, `render.py`).

## Features

- Networks: **BTC**, **ETH** (ETH, USDT, USDC, DAI) and **Tron** (TRX, USDT)
- Addresses are validated with their checksums (Base58Check, Bech32/Bech32m) so a typo is caught before it is saved. Ethereum is checked for shape only (the mixed-case checksum needs Keccak-256)
- Notification when the *amount* of a coin changes, not its price; values in USD are shown when a price is available
- Several providers per network with fallback: a failure of one is invisible to the user
- Per-user wallet list, notification switch per wallet, delete with confirmation, `/forget` to remove all your data
- Limits: wallets per user, cooldown for `/refresh`, optional allowlist of Telegram ids
- Balances are `Decimal`, never floats

## Design decisions worth knowing

- **A failed request is never a zero balance.** If a provider cannot be read completely, that wallet is skipped for the round: nothing is saved and nothing is announced. (Treating a failure as zero produces false "funds withdrawn" alerts.)
- **Tokens are recognised by contract address, never by name**, so a scam token called "USDT" is not counted as USDT.
- **Token decimals are per token** (USDT and USDC have 6, DAI has 18).
- A slow trickle of dust is not lost: the baseline only moves when a change is large enough to report, so small changes add up.
- A user who blocked the bot does not cause endless retries or stop other users' notifications.
- API keys are sent as parameters or headers, never logged, and error messages carry only the provider's host name.

## Run

Python 3.10 or newer.

```bash
pip install -r requirements.txt
cp .env.example .env      # BOT_TOKEN is the only required value
python -m wallet_monitor
```

Docker: see the `Dockerfile` (the database is kept in the `/data` volume).

## Configuration

Environment variables, described in `.env.example`: `BOT_TOKEN`, `ETHERSCAN_API_KEY`, `TRONGRID_API_KEY`, `ALLOWED_USER_IDS`, `CHECK_INTERVAL_SECONDS`, `MAX_WALLETS_PER_USER`, `REFRESH_COOLDOWN_SECONDS`, `REQUEST_TIMEOUT_SECONDS`, `PAUSE_BETWEEN_WALLETS_MS`, `DB_PATH`, `LOG_FILE`.

## Commands

`/add`, `/wallets`, `/refresh`, `/notifications`, `/delete`, `/forget`, `/cancel`, `/help`

## Tests

```bash
pip install -r requirements-dev.txt
python -m pytest
```

60 tests, no network: address validation with real and corrupted addresses, every provider parser and every fallback path, the monitor (including provider outages, dust, two users watching one address, a blocked user, an unreadable wallet next to a good one), the database (including isolation between users), and the whole chat flow through the handlers.

## What is verified

Checked against the providers' documentation: Etherscan's legacy V1 API was switched off on 15 August 2025, so this bot uses **API V2** (`api.etherscan.io/v2/api?chainid=1`); TronGrid takes an optional `TRON-PRO-API-KEY` header.

**Not verified against the live services** (no keys were used; the response shapes come from documentation and memory and may need small adjustments): BlockCypher, blockchain.info, Ethplorer, TronGrid and TronScan answers, Binance prices, and a real run against Telegram. Try it with one wallet of each network first. If a provider's format changed, the monitor logs `unexpected answer` and skips the round instead of reporting wrong numbers.

## Privacy

Wallet addresses and names are stored in a local SQLite file, only to show them back to the user who added them. Addresses are public blockchain data, but a list of who watches what is still personal: keep the database private. `/forget` deletes a user's wallets.

## Layout

```
wallet_monitor/
  config.py     environment settings
  addresses.py  address validation with checksums
  http.py       outgoing requests (certificates verified, errors without URLs)
  chains.py     balances per network, with fallback providers
  prices.py     cached prices, None when unknown
  storage.py    SQLite, every query scoped to the user
  monitor.py    the monitoring round, change detection
  render.py     message text (HTML, escaped)
  handlers.py   commands and buttons
tests/
```
