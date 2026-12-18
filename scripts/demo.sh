#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

dc() { docker compose "$@"; }
say() { printf '%s\n' "$*"; }
fail() { say "$*" >&2; exit 1; }
token() { dc exec -T gateway python -m gateway.tokens "$@"; }
json_expect() {
    python - "$response" "$1" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as source:
    data = json.load(source)
check = sys.argv[2]
checks = {
    "one_item": lambda: isinstance(data.get("items"), list) and len(data["items"]) == 1,
    "stock_two": lambda: data.get("available") == 2,
    "upstream_unavailable": lambda: data.get("error", {}).get("code") == "upstream_unavailable",
    "payment_pending": lambda: data.get("status") == "PENDING_PAYMENT",
}
if not checks[check]():
    raise SystemExit(f"JSON assertion failed: {check}")
PY
}

expect_http() {
    local expected=$1 path=$2 status
    shift 2
    status=$(curl -sS --max-time 15 -o "$response" -w '%{http_code}' "$@" "$base$path")
    say "$path → HTTP $status"
    if [[ $status != "$expected" ]]; then
        cat "$response" >&2
        fail "Ожидался HTTP $expected"
    fi
}

primary_service() {
    local node role
    for node in orders-patroni-1 orders-patroni-2 orders-patroni-3; do
        role=$(dc exec -T "$node" curl -fsS http://127.0.0.1:8008/patroni | python -c 'import json,sys; print(json.load(sys.stdin)["role"])' 2>/dev/null || true)
        if [[ $role == primary ]]; then
            printf '%s\n' "$node"
            return 0
        fi
    done
    fail "Не удалось определить primary Patroni"
}

orders_sql() {
<<<<<<< HEAD
    local leader
    leader=$(primary_service)
    dc exec -T "$leader" psql -X -qAt -v ON_ERROR_STOP=1 -v "order_id=$order_id" -U postgres -d orders
=======
    dc exec -T -e PGPASSWORD=demo -e PGTARGETSESSIONATTRS=read-write -e PGCONNECT_TIMEOUT=2 \
        payments-db psql -X -qAt -v ON_ERROR_STOP=1 -v "order_id=$order_id" \
        -h orders-patroni-1,orders-patroni-2,orders-patroni-3 -U demo -d orders
>>>>>>> origin/main
}

poll() {
    local attempt
    for ((attempt = 0; attempt < 180; attempt++)); do
        if "$@"; then return; fi
        sleep 1
    done
    fail "Проверка не прошла вовремя: $*"
}

pending_outbox() {
    [[ $(orders_sql <<'SQL'
SELECT count(*) FROM outbox
WHERE event_type = 'payment.requested' AND body->'data'->>'orderId' = :'order_id'
  AND published_at IS NULL AND attempts > 0;
SQL
) == 1 ]]
}

paid_order() {
    curl -fsS --max-time 8 -H "$user_header" "$base/orders/$order_id" |
        python -c 'import json,sys; sys.exit(json.load(sys.stdin).get("status") != "PAID")' >/dev/null
}

catalog_available() {
    curl -fsS --max-time 8 -H "$user_header" "$base/products?limit=1" >/dev/null
}

payment_effect() {
    orders_sql <<'SQL'
SELECT json_build_object(
    'status', (SELECT status FROM orders WHERE id = :'order_id'),
    'reserves', (SELECT array_agg(status ORDER BY sku) FROM reservations WHERE order_id = :'order_id'),
    'history', (SELECT count(*) FROM order_history WHERE order_id = :'order_id'),
    'notifications', (SELECT count(*) FROM notifications WHERE order_id = :'order_id')
);
SQL
}

republish_result() {
    dc exec -T payment-mock python - "$order_id" <<'PY'
import sys
from sqlalchemy import select
from order_payment.messaging import RabbitPublisher
from order_payment.payments import Outbox
from order_payment.shared import Settings, make_sessions

settings = Settings()
with make_sessions(settings.payments_database_url)() as session:
    event = session.scalars(select(Outbox).where(
        Outbox.event_type == "payment.completed",
        Outbox.body["data"]["orderId"].astext == sys.argv[1],
    )).one()
    RabbitPublisher(settings).publish(event.body, event.event_type, event.event_id)
    print(event.event_id)
PY
}

consume_duplicate() {
    dc exec -T order-api python - "$1" <<'PY'
import sys
import time
from order_payment.messaging import consume_once
from order_payment.orders.service import OrderService
from order_payment.shared import Settings, make_sessions

settings = Settings()
sessions = make_sessions(settings.orders_database_url, via_pgbouncer=settings.orders_via_pgbouncer,
                         pgbouncer_hosts=settings.orders_pgbouncer_hosts)
orders = OrderService(sessions, None)
duplicate_seen = False

def handle(event):
    global duplicate_seen
    applied = orders.handle_payment(event)
    if str(event.event_id) == sys.argv[1]:
        if applied:
            raise RuntimeError("Duplicate event was applied again")
        duplicate_seen = True

deadline = time.monotonic() + 15
while not duplicate_seen and time.monotonic() < deadline:
    if not consume_once(settings, "orders.payments", handle):
        time.sleep(0.25)
if not duplicate_seen:
    raise RuntimeError("Duplicate event did not arrive")
PY
}

case "${1:-}" in
    auth|catalog-outage|broker-outage) ;;
    *) fail "Запуск: bash scripts/demo.sh {auth|catalog-outage|broker-outage}" ;;
esac

response=$(mktemp)
recovery=
cleanup() {
    if [[ -n $recovery ]]; then dc start "$recovery" >/dev/null 2>&1 || true; fi
    rm -f "$response"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
base="http://$(dc port gateway 8000)"
demo_id="$(date +%s)-$$"
user_header="Authorization: Bearer $(token user --subject "demo-$demo_id")"

case "$1" in
    auth)
        expect_http 401 /products
        expect_http 200 '/products?limit=1' -H "$user_header"
        json_expect one_item
        data="{\"sku\":\"DEMO-$demo_id\",\"name\":\"Gateway test product\",\"category\":\"Demo\",\"price\":100,\"initial_stock\":2}"
        expect_http 403 /products -H "$user_header" -H "Content-Type: application/json" --data "$data"
        admin_header="Authorization: Bearer $(token admin)"
        expect_http 201 /products -H "$admin_header" -H "Content-Type: application/json" --data "$data"
        expect_http 200 "/stock/DEMO-$demo_id" -H "$user_header"
        json_expect stock_two
        ;;
    catalog-outage)
        expect_http 200 /products -H "$user_header"
        recovery=catalog
        dc stop catalog
        expect_http 503 /products -H "$user_header"
        json_expect upstream_unavailable
        expect_http 200 /orders -H "$user_header"
        dc start --wait --wait-timeout 60 catalog
        recovery=
        poll catalog_available
        expect_http 200 /products -H "$user_header"
        ;;
    broker-outage)
        expect_http 204 /cart/items -H "$user_header" -H "Content-Type: application/json" \
            --data '{"sku":"MILK-001","quantity":1}'
        recovery=rabbitmq
        dc stop rabbitmq
        expect_http 201 /orders -H "$user_header" -H "Content-Type: application/json" \
            -H "Idempotency-Key: demo-$demo_id" \
            --data '{"pickup_point":"shop-1","payment_mode":"success"}'
        order_id=$(python -c 'import json,sys; print(json.load(open(sys.argv[1], encoding="utf-8"))["id"])' "$response")
        json_expect payment_pending
        say "Заказ $order_id создан; ждём фиксацию неудачной попытки публикации в Outbox"
        poll pending_outbox
        say "Заказ $order_id · PENDING_PAYMENT · payment.requested остался в Outbox"
        dc start --wait --wait-timeout 75 rabbitmq
        recovery=
        poll paid_order
        published_event=$(orders_sql <<'SQL'
SELECT event_id FROM outbox
WHERE event_type = 'payment.requested' AND body->'data'->>'orderId' = :'order_id'
  AND published_at IS NOT NULL;
SQL
)
        [[ -n $published_event ]] || fail "Outbox не подтвердил публикацию"
        say "Брокер восстановлен · $published_event опубликован · заказ PAID"
        before=$(payment_effect)
        recovery=orders-consumer
        dc stop orders-consumer
        duplicate_id=$(republish_result)
        consume_duplicate "$duplicate_id"
        [[ $before == "$(payment_effect)" ]] || fail "Повторное событие изменило состояние заказа"
        dc start orders-consumer
        recovery=
        say "Повтор payment.completed ($duplicate_id) обработан один раз. Состояние заказа:"
        python -m json.tool <<<"$before"
        ;;
esac
