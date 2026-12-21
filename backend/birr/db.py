"""Postgres access. One transaction per unit of work, scoped to one business
through app.business_id, which row-level security reads."""

from contextlib import contextmanager
from pathlib import Path
from uuid import UUID

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from .clock import Clock

MIGRATIONS = Path(__file__).resolve().parents[2] / "db" / "migrations"


class Conn:
    """q() many rows, one() a row or None, val() one value, run() the row count.
    A dict is sent as JSON and a list as a Postgres array; wrap a JSON list in Jsonb."""

    def __init__(self, raw: psycopg.Connection, business_id: UUID | None):
        self.raw, self.business_id = raw, business_id

    @staticmethod
    def _args(args):
        return [Jsonb(a) if isinstance(a, dict) else a for a in args]

    def q(self, sql: str, *args) -> list[dict]:
        return self.raw.execute(sql, self._args(args)).fetchall()

    def one(self, sql: str, *args) -> dict | None:
        return self.raw.execute(sql, self._args(args)).fetchone()

    def val(self, sql: str, *args):
        row = self.one(sql, *args)
        return None if row is None else next(iter(row.values()))

    def run(self, sql: str, *args) -> int:
        return self.raw.execute(sql, self._args(args)).rowcount


class Database:
    def __init__(self, url: str, max_size: int = 5, clock: Clock | None = None):
        self.clock = clock or Clock()
        self.pool = ConnectionPool(
            url, min_size=1, max_size=max_size, open=True,
            kwargs={"row_factory": dict_row, "options": "-c search_path=birr"},
        )

    @contextmanager
    def tx(self, business_id: UUID | None = None):
        with self.pool.connection() as raw, raw.transaction():
            if business_id is not None:
                raw.execute("select set_config('app.business_id', %s, true)", [str(business_id)])
            if stamp := self.clock.stamp():
                raw.execute("select set_config('app.now', %s, true)", [stamp.isoformat()])
            yield Conn(raw, business_id)

    def close(self):
        self.pool.close()


def migrate(admin_url: str) -> list[str]:
    """Apply new migrations in order. Uses an admin connection, not birr_app."""
    done = []
    with psycopg.connect(admin_url) as c:
        c.execute("create table if not exists public.birr_migrations (name text primary key, applied_at timestamptz default now())")
        have = {r[0] for r in c.execute("select name from public.birr_migrations")}
        for f in sorted(MIGRATIONS.glob("*.sql")):
            if f.name not in have:
                with c.transaction():
                    c.execute(f.read_text())
                    c.execute("insert into public.birr_migrations (name) values (%s)", [f.name])
                    c.execute("reset search_path")
                done.append(f.name)
    return done
