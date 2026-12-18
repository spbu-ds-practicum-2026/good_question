#!/bin/sh
set -eu

mkdir -p "$PGDATA"
chown postgres:postgres "$PGDATA"
chmod 700 "$PGDATA"
exec gosu postgres /opt/patroni/bin/patroni /etc/patroni/orders.yml
