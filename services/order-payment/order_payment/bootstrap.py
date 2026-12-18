"""Idempotent local-demo bootstrap; Patroni owns PostgreSQL, not database DDL."""
import os
import time

import psycopg
from psycopg import sql


def main():
    url = os.environ["ORDERS_BOOTSTRAP_URL"]
    deadline = time.monotonic() + 240
    while True:
        try:
            with psycopg.connect(url, autocommit=True, connect_timeout=3) as conn:
                conn.execute("SET statement_timeout = '30s'")
                ready = conn.execute(
                    "SELECT NOT pg_is_in_recovery() AND EXISTS ("
                    "SELECT 1 FROM pg_stat_replication "
                    "WHERE sync_state = 'sync' AND state = 'streaming')"
                ).fetchone()[0]
                if not ready:
                    raise psycopg.OperationalError("Primary with a synchronous standby is unavailable")
                if not conn.execute("SELECT 1 FROM pg_roles WHERE rolname = 'demo'").fetchone():
                    conn.execute(sql.SQL("CREATE ROLE demo LOGIN PASSWORD {}").format(sql.Literal("demo")))
                conn.execute("ALTER ROLE demo SET statement_timeout = '15s'")
                conn.execute("ALTER ROLE demo SET lock_timeout = '10s'")
                if not conn.execute("SELECT 1 FROM pg_database WHERE datname = 'orders'").fetchone():
                    conn.execute("CREATE DATABASE orders OWNER demo")
            print("Orders database and demo role ready", flush=True)
            return
        except psycopg.OperationalError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(2)


if __name__ == "__main__":
    main()
