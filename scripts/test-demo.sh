#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

image=semerochka-tests:demo
orders=services/order-payment/tests
catalog=services/catalog_service/tests/test_catalog.py
gateway=services/gateway/tests/test_gateway.py

case "${1:-}" in
    build)
        docker build -t "$image" -f deploy/testing/Dockerfile .
        exit 0
        ;;
    all)
        tests=("$orders" "$catalog" "$gateway")
        ;;
    atomicity)
        tests=("$orders/test_cart_stock.py::test_after_stock_update_failpoint_rolls_back_cart_and_all_effects")
        ;;
    idempotency)
        tests=("$orders/test_integration.py::test_retry_after_lost_http_response_keeps_single_order"
               "$orders/test_integration.py::test_key_with_different_body_is_422"
               "$orders/test_integration.py::test_concurrent_same_key_creates_one_order")
        ;;
    concurrency)
        tests=("$orders/test_integration.py::test_parallel_orders_cannot_oversell")
        ;;
    payment)
        tests=("$orders/test_cart_stock.py::test_paid_cancellation_has_no_side_effects"
               "$orders/test_integration.py::test_payment_and_repeated_events"
               "$orders/test_integration.py::test_expiration_releases_only_once"
               "$orders/test_integration.py::test_late_success_refunds_without_reviving_order"
               "$orders/test_integration.py::test_expiry_racing_payment_is_serialized"
               "$orders/test_integration.py::test_payment_wins_before_deadline_and_expiry_never_releases_consumed")
        ;;
    delivery)
        tests=("$orders/test_integration.py::test_outbox_failure_and_recovery_keeps_same_event_id"
               "$orders/test_broker.py::test_full_outbox_pipeline_with_duplicate_delivery"
               "$orders/test_broker.py::test_commit_before_ack_redelivers_without_second_effect")
        ;;
    security)
        tests=("$gateway")
        ;;
    stock)
        tests=("$catalog::test_initial_stock_is_confirmed_before_product_becomes_visible"
               "$catalog::test_repeated_product_creation_preserves_initial_stock_contract"
               "$orders/test_integration.py::test_stock_initialization_is_idempotent_after_reservation")
        ;;
    *)
        printf 'Запуск: bash scripts/test-demo.sh {build|all|atomicity|idempotency|concurrency|payment|delivery|security|stock}\n'
        exit 2
        ;;
esac

network=$(docker compose config --format json | python3 -c 'import json,sys; print(json.load(sys.stdin)["networks"]["default"]["name"])')

docker run --rm --network "$network" \
    --mount "type=bind,source=$PWD,target=/workspace,readonly" \
    -e PYTHONPATH=/workspace/services/order-payment:/workspace/services/catalog_service:/workspace/services/gateway:/workspace/scripts \
    -e DEMO_MODE=1 \
    -e 'TEST_ORDERS_DATABASE_URL=postgresql+psycopg://demo:demo@/orders?host=orders-patroni-1,orders-patroni-2,orders-patroni-3&port=5432,5432,5432&target_session_attrs=read-write' \
    -e TEST_PAYMENTS_DATABASE_URL=postgresql+psycopg://demo:demo@payments-db:5432/payments \
    -e TEST_RABBITMQ_URL=amqp://demo:demo@rabbitmq:5672/%2F \
    "$image" -c services/order-payment/pyproject.toml --rootdir=/workspace -v -s -rs "${tests[@]}"
