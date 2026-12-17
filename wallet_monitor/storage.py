from __future__ import annotations

import json
import sqlite3
import threading
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Optional

SCHEMA = """
CREATE TABLE IF NOT EXISTS wallets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    address TEXT NOT NULL,
    network TEXT NOT NULL,
    name TEXT NOT NULL,
    notify INTEGER NOT NULL DEFAULT 1,
    snapshot TEXT,                 -- JSON {token: amount}, NULL until the first successful read
    updated TEXT,
    UNIQUE (user_id, address, network)
);
CREATE INDEX IF NOT EXISTS idx_wallets_user ON wallets (user_id);
"""


@dataclass(frozen=True)
class Wallet:
    id: int
    user_id: int
    address: str
    network: str
    name: str
    notify: bool
    snapshot: Optional[dict[str, Decimal]]
    updated: Optional[str]


def _decode(text: Optional[str]) -> Optional[dict[str, Decimal]]:
    if text is None:
        return None
    return {k: Decimal(v) for k, v in json.loads(text).items()}


def _encode(snapshot: dict[str, Decimal]) -> str:
    return json.dumps({k: str(v) for k, v in snapshot.items()})


class Storage:
    def __init__(self, path: Path | str) -> None:
        self._lock = threading.Lock()
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        with self._lock:
            self._db.executescript(SCHEMA)

    @staticmethod
    def _wallet(row: sqlite3.Row) -> Wallet:
        return Wallet(row["id"], row["user_id"], row["address"], row["network"], row["name"],
                      bool(row["notify"]), _decode(row["snapshot"]), row["updated"])

    def add(self, user_id: int, address: str, network: str, name: str,
            snapshot: Optional[dict[str, Decimal]], when: str, limit: int) -> Optional[int]:
        """The new wallet's id, or None if the user is at the limit or already has this wallet."""
        with self._lock, self._db:
            count = self._db.execute("SELECT COUNT(*) FROM wallets WHERE user_id=?", (user_id,)).fetchone()[0]
            if count >= limit:
                return None
            try:
                cursor = self._db.execute(
                    "INSERT INTO wallets (user_id, address, network, name, snapshot, updated) VALUES (?,?,?,?,?,?)",
                    (user_id, address, network, name, _encode(snapshot) if snapshot is not None else None, when))
            except sqlite3.IntegrityError:
                return None
            return cursor.lastrowid

    def count(self, user_id: int) -> int:
        with self._lock:
            return self._db.execute("SELECT COUNT(*) FROM wallets WHERE user_id=?", (user_id,)).fetchone()[0]

    def list(self, user_id: int) -> list[Wallet]:
        with self._lock:
            rows = self._db.execute("SELECT * FROM wallets WHERE user_id=? ORDER BY id", (user_id,)).fetchall()
        return [self._wallet(r) for r in rows]

    def get(self, user_id: int, wallet_id: int) -> Optional[Wallet]:
        """Only a wallet that belongs to this user: ids from buttons are never trusted."""
        with self._lock:
            row = self._db.execute("SELECT * FROM wallets WHERE id=? AND user_id=?", (wallet_id, user_id)).fetchone()
        return self._wallet(row) if row else None

    def watched(self, user_id: Optional[int] = None) -> list[Wallet]:
        sql, args = "SELECT * FROM wallets WHERE notify=1", ()
        if user_id is not None:
            sql, args = sql + " AND user_id=?", (user_id,)
        with self._lock:
            rows = self._db.execute(sql + " ORDER BY id", args).fetchall()
        return [self._wallet(r) for r in rows]

    def save_snapshot(self, wallet_id: int, snapshot: dict[str, Decimal], when: str) -> None:
        with self._lock, self._db:
            self._db.execute("UPDATE wallets SET snapshot=?, updated=? WHERE id=?", (_encode(snapshot), when, wallet_id))

    def touch(self, wallet_id: int, when: str) -> None:
        with self._lock, self._db:
            self._db.execute("UPDATE wallets SET updated=? WHERE id=?", (when, wallet_id))

    def toggle(self, user_id: int, wallet_id: int) -> Optional[bool]:
        with self._lock, self._db:
            row = self._db.execute("SELECT notify FROM wallets WHERE id=? AND user_id=?", (wallet_id, user_id)).fetchone()
            if row is None:
                return None
            new = 0 if row["notify"] else 1
            self._db.execute("UPDATE wallets SET notify=? WHERE id=? AND user_id=?", (new, wallet_id, user_id))
            return bool(new)

    def delete(self, user_id: int, wallet_id: int) -> bool:
        with self._lock, self._db:
            return self._db.execute("DELETE FROM wallets WHERE id=? AND user_id=?", (wallet_id, user_id)).rowcount > 0

    def forget(self, user_id: int) -> int:
        with self._lock, self._db:
            return self._db.execute("DELETE FROM wallets WHERE user_id=?", (user_id,)).rowcount

    def close(self) -> None:
        with self._lock:
            self._db.close()
