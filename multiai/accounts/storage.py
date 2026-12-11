"""SQLite persistence for account metadata and small pieces of app state.

The database never contains secrets. API keys live in the credential store
(see :mod:`multiai.auth.credential_manager`), keyed by the account's
immutable ``id``, so renaming an account never touches the credential.
"""

from __future__ import annotations

import json
import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from multiai.accounts.models import Account, AuthStatus, AuthType, Provider
from multiai.errors import AccountExistsError

SCHEMA_VERSION = 1

_SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    id                TEXT PRIMARY KEY,
    provider          TEXT NOT NULL,
    name              TEXT NOT NULL,
    auth_type         TEXT NOT NULL,
    created_at        TEXT NOT NULL,
    updated_at        TEXT NOT NULL,
    status            TEXT NOT NULL DEFAULT 'unverified',
    status_detail     TEXT NOT NULL DEFAULT '',
    last_verified_at  TEXT,
    last_used_at      TEXT,
    use_count         INTEGER NOT NULL DEFAULT 0,
    settings          TEXT NOT NULL DEFAULT '{}',
    models            TEXT NOT NULL DEFAULT '[]',
    models_fetched_at TEXT,
    rate_limits       TEXT NOT NULL DEFAULT '{}',
    UNIQUE (provider, name COLLATE NOCASE)
);
CREATE TABLE IF NOT EXISTS state (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

_COLUMNS = (
    "id, provider, name, auth_type, created_at, updated_at, status, status_detail, "
    "last_verified_at, last_used_at, use_count, settings, models, models_fetched_at, rate_limits"
)


def _dt(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


class AccountStore:
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        if str(path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        # timeout: several terminals may use MultiAI at once; wait for their locks.
        self._conn = sqlite3.connect(str(path), isolation_level=None, timeout=15)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._conn.execute("PRAGMA busy_timeout = 15000")
        self._migrate()
        if str(path) != ":memory:" and os.name == "posix":
            try:
                self.path.chmod(0o600)
            except OSError:  # pragma: no cover
                pass

    # -- lifecycle -----------------------------------------------------------------
    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> AccountStore:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _migrate(self) -> None:
        version = self._conn.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            raise RuntimeError(
                f"Database {self.path} was created by a newer MultiAI version "
                f"(schema {version} > {SCHEMA_VERSION}). Please upgrade multiai-manager."
            )
        self._conn.executescript(_SCHEMA)
        self._conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            yield self._conn
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise
        else:
            self._conn.execute("COMMIT")

    # -- accounts ------------------------------------------------------------------
    def add(self, account: Account) -> None:
        try:
            self._conn.execute(
                f"INSERT INTO accounts ({_COLUMNS}) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                self._to_row(account),
            )
        except sqlite3.IntegrityError as exc:
            raise AccountExistsError(
                f"A {account.provider.value} account named {account.name!r} already exists."
            ) from exc

    def update(self, account: Account) -> None:
        row = self._to_row(account)
        try:
            self._conn.execute(
                "UPDATE accounts SET provider=?, name=?, auth_type=?, created_at=?, updated_at=?, "
                "status=?, status_detail=?, last_verified_at=?, last_used_at=?, use_count=?, "
                "settings=?, models=?, models_fetched_at=?, rate_limits=? WHERE id=?",
                (*row[1:], row[0]),
            )
        except sqlite3.IntegrityError as exc:
            raise AccountExistsError(
                f"A {account.provider.value} account named {account.name!r} already exists."
            ) from exc

    def delete(self, account_id: str) -> None:
        self._conn.execute("DELETE FROM accounts WHERE id = ?", (account_id,))

    def get(self, account_id: str) -> Account | None:
        row = self._conn.execute(
            f"SELECT {_COLUMNS} FROM accounts WHERE id = ?", (account_id,)
        ).fetchone()
        return self._from_row(row) if row else None

    def find(self, provider: Provider, name: str) -> Account | None:
        row = self._conn.execute(
            f"SELECT {_COLUMNS} FROM accounts WHERE provider = ? AND name = ? COLLATE NOCASE",
            (provider.value, name),
        ).fetchone()
        return self._from_row(row) if row else None

    def find_by_name(self, name: str) -> list[Account]:
        rows = self._conn.execute(
            f"SELECT {_COLUMNS} FROM accounts WHERE name = ? COLLATE NOCASE ORDER BY provider",
            (name,),
        ).fetchall()
        return [self._from_row(r) for r in rows]

    def list(self, provider: Provider | None = None) -> list[Account]:
        if provider is None:
            rows = self._conn.execute(
                f"SELECT {_COLUMNS} FROM accounts ORDER BY provider, created_at, name"
            ).fetchall()
        else:
            rows = self._conn.execute(
                f"SELECT {_COLUMNS} FROM accounts WHERE provider = ? ORDER BY created_at, name",
                (provider.value,),
            ).fetchall()
        return [self._from_row(r) for r in rows]

    def count(self, provider: Provider | None = None) -> int:
        if provider is None:
            return self._conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]
        return self._conn.execute(
            "SELECT COUNT(*) FROM accounts WHERE provider = ?", (provider.value,)
        ).fetchone()[0]

    # -- state ---------------------------------------------------------------------
    def get_state(self, key: str) -> str | None:
        row = self._conn.execute("SELECT value FROM state WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def set_state(self, key: str, value: str | None) -> None:
        if value is None:
            self._conn.execute("DELETE FROM state WHERE key = ?", (key,))
        else:
            self._conn.execute(
                "INSERT INTO state (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )

    # -- mapping -------------------------------------------------------------------
    @staticmethod
    def _to_row(a: Account) -> tuple:
        return (
            a.id,
            a.provider.value,
            a.name,
            a.auth_type.value,
            _iso(a.created_at),
            _iso(a.updated_at),
            a.status.value,
            a.status_detail,
            _iso(a.last_verified_at),
            _iso(a.last_used_at),
            a.use_count,
            json.dumps(a.settings, sort_keys=True),
            json.dumps(a.models),
            _iso(a.models_fetched_at),
            json.dumps(a.rate_limits, sort_keys=True),
        )

    @staticmethod
    def _from_row(row: sqlite3.Row) -> Account:
        return Account(
            id=row["id"],
            provider=Provider(row["provider"]),
            name=row["name"],
            auth_type=AuthType(row["auth_type"]),
            created_at=_dt(row["created_at"]),  # type: ignore[arg-type]
            updated_at=_dt(row["updated_at"]),  # type: ignore[arg-type]
            status=AuthStatus(row["status"]),
            status_detail=row["status_detail"],
            last_verified_at=_dt(row["last_verified_at"]),
            last_used_at=_dt(row["last_used_at"]),
            use_count=row["use_count"],
            settings=json.loads(row["settings"]),
            models=json.loads(row["models"]),
            models_fetched_at=_dt(row["models_fetched_at"]),
            rate_limits=json.loads(row["rate_limits"]),
        )
