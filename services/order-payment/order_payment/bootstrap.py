"""Idempotent local-demo bootstrap; Patroni owns PostgreSQL, not database DDL."""
import os
import time

import psycopg
from psycopg import sql


def main():
    url = os.environ["ORDERS_BOOTSTRAP_URL"]
    deadline = time.monotonic() + 180
    while True:
        try:
            with psycopg.connect(url, autocommit=True, connect_timeout=3) as conn:
                if not conn.execute("SELECT 1 FROM pg_roles WHERE rolname = 'demo'").fetchone():
                    conn.execute(sql.SQL("CREATE ROLE demo LOGIN PASSWORD {}").format(sql.Literal("demo")))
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
