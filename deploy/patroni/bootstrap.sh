#!/bin/sh
set -eu

# Wait for the primary and at least one synchronous standby before writing.
export PGHOST=orders-patroni-1,orders-patroni-2,orders-patroni-3
export PGTARGETSESSIONATTRS=read-write
export PGPORT=5432 PGUSER=postgres PGPASSWORD=demo PGDATABASE=postgres PGCONNECT_TIMEOUT=3
export PGOPTIONS='-c statement_timeout=30000'
for attempt in $(seq 1 120); do
    if [ "$(psql -XAtqc "SELECT NOT pg_is_in_recovery() AND EXISTS (SELECT 1 FROM pg_stat_replication WHERE sync_state = 'sync' AND state = 'streaming')" 2>/dev/null || true)" = t ]; then
        break
    fi
    if [ "$attempt" = 120 ]; then
        echo "Primary with a synchronous standby is unavailable" >&2
        exit 1
    fi
    sleep 2
done

psql -X -v ON_ERROR_STOP=1 <<'SQL'
SELECT 'CREATE ROLE demo LOGIN PASSWORD ''demo''' WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'demo') \gexec
ALTER ROLE demo SET statement_timeout = '15s';
ALTER ROLE demo SET lock_timeout = '10s';
SELECT 'CREATE DATABASE orders OWNER demo' WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'orders') \gexec
SQL
