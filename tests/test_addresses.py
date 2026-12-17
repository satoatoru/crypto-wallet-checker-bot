import pytest

from wallet_monitor.addresses import normalize, valid_btc, valid_eth, valid_tron
from tests.conftest import BTC, ETH, TRON


@pytest.mark.parametrize("address", [BTC, "3J98t1WpEZ73CNmQviecrnyiWrnqRhWNLy", "bc1qar0srrr7xfkvy5l643lydnw9re59gtzzwf5mdq",
                                     "bc1p0xlxvlhemja6c4dqv22uapctqupfhlxm9h8z3k2e72q4k9hcz7vqzk5jj0",
                                     "BC1QW508D6QEJXTDG4Y5R3ZARVARY0C5XW7KV8F3T4"])
def test_valid_btc(address):
    assert valid_btc(address)


@pytest.mark.parametrize("address", ["", "1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNb",           # one character changed
                                     "bc1qar0srrr7xfkvy5l643lydnw9re59gtzzwf5mdr",
                                     "bc1Qar0srrr7xfkvy5l643lydnw9re59gtzzwf5mdq",     # mixed case
                                     "tb1qw508d6qejxtdg4y5r3zarvary0c5xw7kxpjzsx",     # testnet
                                     TRON, ETH, "hello"])
def test_invalid_btc(address):
    assert not valid_btc(address)


def test_tron_and_eth():
    assert valid_tron(TRON) and not valid_tron(TRON[:-1] + "u") and not valid_tron(BTC) and not valid_tron(ETH)
    assert valid_eth(ETH) and valid_eth(ETH.upper().replace("0X", "0x"))
    assert not valid_eth(ETH[:-1]) and not valid_eth("0x" + "g" * 40) and not valid_eth(ETH[2:])


def test_normalize():
    assert normalize("eth", f"  {ETH.upper().replace('0X', '0x')} ") == ETH            # stored lower-case
    assert normalize("btc", "BC1QW508D6QEJXTDG4Y5R3ZARVARY0C5XW7KV8F3T4") == "bc1qw508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t4"
    assert normalize("btc", BTC) == BTC                                                 # legacy is case-sensitive
    assert normalize("trc20", TRON) == TRON
    assert normalize("btc", ETH) is None and normalize("eth", BTC) is None and normalize("doge", BTC) is None
    assert normalize("eth", None) is None
