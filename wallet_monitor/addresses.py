"""Address validation including checksums, so a typo is caught before it is saved.

Ethereum: shape only. The mixed-case (EIP-55) checksum needs Keccak-256, which the standard library
does not have, so a wrong-case address is accepted."""

from __future__ import annotations

import hashlib
import re
from typing import Optional

NETWORKS = ("btc", "eth", "trc20")
B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
BECH32 = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"
ETH_RE = re.compile(r"^0x[0-9a-fA-F]{40}$")


def b58check_decode(text: str) -> Optional[bytes]:
    """The payload (version byte first) if the string is valid Base58Check, else None."""
    if not text or any(c not in B58 for c in text):
        return None
    number = 0
    for char in text:
        number = number * 58 + B58.index(char)
    raw = number.to_bytes((number.bit_length() + 7) // 8, "big")
    raw = b"\x00" * (len(text) - len(text.lstrip("1"))) + raw
    if len(raw) < 5:
        return None
    body, checksum = raw[:-4], raw[-4:]
    if hashlib.sha256(hashlib.sha256(body).digest()).digest()[:4] != checksum:
        return None
    return body


def _polymod(values: list[int]) -> int:
    generator = (0x3B6A57B2, 0x26508E6D, 0x1EA119FA, 0x3D4233DD, 0x2A1462B3)
    chk = 1
    for value in values:
        top = chk >> 25
        chk = (chk & 0x1FFFFFF) << 5 ^ value
        for i in range(5):
            if (top >> i) & 1:
                chk ^= generator[i]
    return chk


def _bech32_ok(address: str) -> bool:
    if address != address.lower() and address != address.upper():
        return False
    address = address.lower()
    pos = address.rfind("1")
    if pos < 1 or not 14 <= len(address) <= 74 or address[:pos] != "bc":
        return False
    data = [BECH32.find(c) for c in address[pos + 1:]]
    if len(data) < 7 or -1 in data:
        return False
    const = _polymod([ord(c) >> 5 for c in "bc"] + [0] + [ord(c) & 31 for c in "bc"] + data)
    version = data[0]
    if version == 0:
        return const == 1            # bech32
    return version <= 16 and const == 0x2BC830A3   # bech32m


def valid_btc(address: str) -> bool:
    body = b58check_decode(address)
    if body is not None:
        return len(body) == 21 and body[0] in (0x00, 0x05)
    return _bech32_ok(address)


def valid_tron(address: str) -> bool:
    body = b58check_decode(address)
    return body is not None and len(body) == 21 and body[0] == 0x41


def valid_eth(address: str) -> bool:
    return bool(ETH_RE.match(address))


def normalize(network: str, address: str) -> Optional[str]:
    """The address in the form we store, or None if it is not valid for the network."""
    address = (address or "").strip()
    if network == "btc":
        if not valid_btc(address):
            return None
        return address.lower() if address.lower().startswith("bc1") else address
    if network == "trc20":
        return address if valid_tron(address) else None
    if network == "eth":
        return address.lower() if valid_eth(address) else None   # stored lower-case, so duplicates match
    return None
