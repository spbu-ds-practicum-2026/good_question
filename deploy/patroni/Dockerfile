FROM postgres:17-bookworm

RUN apt-get update \
    && apt-get install -y --no-install-recommends python3-venv \
    && python3 -m venv /opt/patroni \
    && /opt/patroni/bin/pip install --no-cache-dir 'patroni[etcd3]==4.1.6' 'psycopg[binary]>=3.2,<4' \
    && rm -rf /var/lib/apt/lists/*

COPY orders.yml /etc/patroni/orders.yml
COPY entrypoint.sh /usr/local/bin/patroni-entrypoint
RUN chmod +x /usr/local/bin/patroni-entrypoint
ENTRYPOINT ["patroni-entrypoint"]
