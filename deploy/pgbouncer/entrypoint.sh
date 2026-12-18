#!/bin/sh
set -eu

sed "s/__POSTGRES_HOST__/${POSTGRES_HOST:?}/g" /etc/pgbouncer/pgbouncer.ini > /tmp/pgbouncer.ini
exec /usr/bin/pgbouncer /tmp/pgbouncer.ini
