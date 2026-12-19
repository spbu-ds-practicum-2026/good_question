#!/usr/bin/env python3
"""Integration checks against a running Compose demo (use an isolated project)."""
import argparse
import json
import os
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

POSTGRES_HOSTS = "orders-patroni-1,orders-patroni-2,orders-patroni-3"


def command(*args, check=True):
    return subprocess.run(args, capture_output=True, text=True, check=check, timeout=90)


def compose(*args, check=True):
    return command("docker", "compose", *args, check=check)


def gateway_address(project_name=None):
    if project_name:
        os.environ["COMPOSE_PROJECT_NAME"] = project_name

    port = compose("port", "gateway", "8000", check=False)
    if port.returncode == 0 and port.stdout.strip():
        return port.stdout.strip()

    if not project_name:
        projects = compose("ls", "--format", "json", check=False)
        candidates = []
        if projects.returncode == 0:
            compose_file = Path(__file__).resolve().parents[1] / "docker-compose.yml"
            for project in json.loads(projects.stdout):
                files = [Path(name.strip()).resolve() for name in project["ConfigFiles"].split(",")]
                if compose_file not in files:
                    continue
                name = project["Name"]
                address = command("docker", "compose", "-p", name, "port", "gateway", "8000",
                                  check=False)
                if address.returncode == 0 and address.stdout.strip():
                    candidates.append((name, address.stdout.strip()))

        if len(candidates) == 1:
            name, address = candidates[0]
            os.environ["COMPOSE_PROJECT_NAME"] = name
            print(f"Используем запущенный Compose-проект {name}, Gateway: {address}", flush=True)
            return address
        if candidates:
            names = ", ".join(name for name, _ in candidates)
            raise SystemExit(f"Найдено несколько запущенных проектов: {names}. Укажите --project-name.")

    details = port.stderr.strip() or "Порт Gateway не опубликован."
    raise SystemExit(f"Gateway недоступен: {details}\nПроверьте docker compose ps и имя проекта.")


def sql(host, query, *, database="orders", user="demo", target="any", check=True):
    return compose(
        "exec", "-T", "-e", "PGPASSWORD=demo", "-e", "PGCONNECT_TIMEOUT=2",
        "-e", f"PGTARGETSESSIONATTRS={target}",
        "payments-db", "psql", "-XAt", "-v", "ON_ERROR_STOP=1",
        "-h", host, "-U", user, "-d", database, "-c", query, check=check,
    )


def wait_for(description, predicate, timeout=120):
    deadline = time.monotonic() + timeout
    last_error = None
    while time.monotonic() < deadline:
        try:
            if value := predicate():
                return value
        except (OSError, subprocess.CalledProcessError, AssertionError) as exc:
            last_error = exc
        time.sleep(1)
    raise AssertionError(f"Timed out: {description}") from last_error


class API:
    def __init__(self, project_name=None):
        self.base = "http://" + gateway_address(project_name)
        self.admin = self.token("admin", "resiliency-admin")
        self.user = self.token("user", f"resiliency-{uuid4().hex}")

    @staticmethod
    def token(role, subject):
        return compose("exec", "-T", "gateway", "python", "-m", "gateway.tokens",
                       role, "--subject", subject).stdout.strip()

    def request(self, method, path, *, token=None, body=None, key=None):
        headers = {"Authorization": f"Bearer {token or self.user}"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        if key:
            headers["Idempotency-Key"] = key
        request = Request(self.base + path, method=method, headers=headers,
                          data=json.dumps(body).encode() if body is not None else None)
        try:
            response = urlopen(request, timeout=12)
        except HTTPError as exc:
            response = exc
        with response:
            payload = response.read()
            return response.status, json.loads(payload) if payload else None, response.headers

    def expect(self, status, method, path, **kwargs):
        actual, body, headers = self.request(method, path, **kwargs)
        assert actual == status, (method, path, actual, body)
        return body, headers

    def product(self, stock):
        sku = f"HA-{uuid4().hex}"
        self.expect(201, "POST", "/admin/products", token=self.admin, body={
            "sku": sku, "name": "Товар проверки HA", "category": "HA", "price": 10,
            "initial_stock": stock,
        })
        return sku

    def cart_add(self, sku, token=None):
        self.expect(204, "POST", "/cart/items", token=token, body={"sku": sku, "quantity": 1})

    def checkout(self, key, token=None):
        return self.request("POST", "/orders", token=token, key=key,
                            body={"pickup_point": "shop-1", "payment_mode": "success"})


def primary():
    leaders = []
    for index in range(1, 4):
        node = f"orders-patroni-{index}"
        result = sql(node, "SELECT pg_is_in_recovery()", database="postgres", user="postgres", check=False)
        if result.returncode == 0 and result.stdout.strip() == "f":
            leaders.append(node)
    if len(leaders) > 1:
        raise RuntimeError(f"Multiple primaries: {leaders}")
    return leaders[0] if leaders else None


def synchronous_ready():
    result = sql(POSTGRES_HOSTS, "SELECT count(*) FROM pg_stat_replication WHERE sync_state = 'sync' AND state = 'streaming'",
                 database="postgres", user="postgres", target="read-write")
    return int(result.stdout.strip()) >= 1


def replica_read():
    return pooled_connection_is_standby(read=True)


def primary_write():
    return not pooled_connection_is_standby(read=False)


def pooled_connection_is_standby(*, read):
    result = compose("exec", "-T", "order-api", "python", "-c", """
from sqlalchemy import text
from order_payment.shared import Settings, make_sessions
import sys

settings = Settings()
url = settings.orders_read_database_url if sys.argv[1] == 'read' else settings.orders_database_url
sessions = make_sessions(url, via_pgbouncer=settings.orders_via_pgbouncer,
                         pgbouncer_hosts=settings.orders_pgbouncer_hosts)
with sessions() as session:
    print(session.scalar(text('SELECT pg_is_in_recovery()')))
""", "read" if read else "write")
    value = result.stdout.strip()
    assert value in {"True", "False"}, value
    return value == "True"


def paid(api, order_id):
    status, body, _ = api.request("GET", f"/orders/{order_id}")
    return status == 200 and body["status"] == "PAID"


def payment_restart(api):
    sku = api.product(2)
    api.cart_add(sku)
    try:
        compose("stop", "payments-consumer")
        status, order, _ = api.checkout(uuid4().hex)
        assert status == 201 and order["status"] == "PENDING_PAYMENT", order
        order_id = order["id"]
        payment_request = (
            "SELECT count(*) FROM outbox WHERE event_type = 'payment.requested' "
            f"AND body->'data'->>'orderId' = '{order_id}' AND published_at IS NOT NULL"
        )
        wait_for("payment command published", lambda: sql(
            POSTGRES_HOSTS, payment_request, target="read-write"
        ).stdout.strip() == "1")
        payment_query = f"SELECT count(*) FROM payments WHERE order_id = '{order_id}'"
        assert sql("payments-db", payment_query, database="payments").stdout.strip() == "0"
        pending, _ = api.expect(200, "GET", f"/orders/{order_id}")
        assert pending["status"] == "PENDING_PAYMENT", pending
        print(f"Payment consumer stopped: {order_id} PENDING_PAYMENT, one published command, no payment", flush=True)

        compose("start", "payments-consumer")
        wait_for("payment after consumer restart", lambda: paid(api, order_id))
        payment_status = sql("payments-db", f"SELECT status FROM payments WHERE order_id = '{order_id}'",
                             database="payments").stdout.strip()
        assert payment_status == "COMPLETED", payment_status
        reserve = sql(POSTGRES_HOSTS, f"SELECT status FROM reservations WHERE order_id = '{order_id}'",
                      target="read-write").stdout.strip()
        assert reserve == "CONSUMED", reserve
        stock, _ = api.expect(200, "GET", f"/stock/{sku}")
        assert stock["available"] == 1, stock
        print(f"OK: {order_id} PAID, payment {payment_status}, reserve {reserve}, available 1", flush=True)
    finally:
        compose("start", "payments-consumer")


def failover(api):
    old_primary = wait_for("initial primary", primary)
    wait_for("synchronous replica", synchronous_ready)
    wait_for("write connection reaches primary", primary_write)
    wait_for("read connection reaches standby", replica_read)
    sku = api.product(3)
    api.cart_add(sku)
    key = uuid4().hex
    status, original, _ = api.checkout(key)
    assert status == 201, original
    order_id = original["id"]
    wait_for("confirmed order", lambda: paid(api, order_id))
    api.cart_add(sku)
    interrupted_key = uuid4().hex

    try:
        compose("stop", "orders-etcd-1")
        compose("exec", "-T", "orders-etcd-2", "etcdctl", "endpoint", "health")
        compose("stop", "-t", "1", old_primary)
        api.expect(200, "GET", "/products")
        confirmed, _ = api.expect(200, "GET", f"/orders/{order_id}")
        assert confirmed["status"] == "PAID", confirmed
        history, _ = api.expect(200, "GET", f"/orders/{order_id}/history")
        assert any(item["status"] == "PAID" for item in history), history
        notifications, _ = api.expect(200, "GET", "/notifications")
        assert any(item["order_id"] == order_id for item in notifications), notifications
        print(f"Primary stopped: catalog and confirmed order {order_id} are available, order PAID", flush=True)
        status, interrupted, _ = api.checkout(interrupted_key)
        assert status in {201, 503, 504}, (status, interrupted)
        print(f"Checkout during promotion: HTTP {status}", flush=True)
        new_primary = wait_for("new primary", lambda: (node if (node := primary()) != old_primary else None))
        wait_for("new synchronous replica", synchronous_ready)
        wait_for("write connection reaches promoted primary", primary_write)
        print(f"Failover {old_primary} → {new_primary}", flush=True)

        def replayed():
            status, body, headers = api.checkout(key)
            return status == 201 and body == original and headers.get("Idempotency-Replayed") == "true"

        wait_for("successful replay after failover", replayed)
        wait_for("write API available", lambda: api.expect(200, "GET", f"/stock/{sku}"))

        def recover_interrupted_checkout():
            status, body, _ = api.checkout(interrupted_key)
            return body if status == 201 else None

        second = wait_for("interrupted checkout recovers", recover_interrupted_checkout)
        assert second["id"] != order_id, second
        if status == 201:
            assert second == interrupted
        wait_for("payment after failover", lambda: paid(api, second["id"]))
        stock, _ = api.expect(200, "GET", f"/stock/{sku}")
        assert stock["available"] == 1, stock

        compose("start", old_primary)
        wait_for("old primary has rejoined as standby", lambda: sql(
            old_primary, "SELECT pg_is_in_recovery()", database="postgres", user="postgres"
        ).stdout.strip() == "t")
        probe = sql(old_primary, "BEGIN; CREATE TABLE resiliency_write_probe (id int); ROLLBACK;", check=False)
        assert probe.returncode != 0 and "read-only" in probe.stderr.lower(), probe.stderr
        assert primary() == new_primary
        wait_for("write connection still reaches primary", primary_write)
        wait_for("read pool routes to replica", replica_read)
        print("OK: confirmed order, replay, new order, quorum and fencing", flush=True)
    finally:
        compose("start", old_primary, "orders-etcd-1", check=False)


def backends(api, path, requests):
    def get(_):
        _, headers = api.expect(200, "GET", path)
        instance = headers.get("X-Backend-Instance")
        assert instance, f"Missing backend header for {path}"
        return instance

    with ThreadPoolExecutor(max_workers=8) as pool:
        return set(pool.map(get, range(requests)))


def scale(api, requests):
    for service, path in (("catalog", "/products"), ("order-api", "/orders")):
        instances = compose("ps", "-q", service).stdout.splitlines()
        assert len(instances) >= 2, f"{service}: expected at least two running containers"
        first = wait_for(f"load balanced {service}", lambda: (
            values if len(values := backends(api, path, requests)) >= 2 else None
        ))
        print(f"{service}: {sorted(first)}", flush=True)
        try:
            command("docker", "stop", instances[0])
            wait_for(f"{service} serves traffic after instance loss", lambda: backends(api, path, requests))
            print(f"{service}: {requests} requests after stopping one instance passed", flush=True)
        finally:
            command("docker", "start", instances[0])
        wait_for(f"{service} rejoined", lambda: len(backends(api, path, requests)) >= 2)

    sku = api.product(2)
    tokens = [api.token("user", f"ha-load-{uuid4().hex}") for _ in range(8)]
    for token in tokens:
        api.cart_add(sku, token)
    with ThreadPoolExecutor(max_workers=8) as pool:
        outcomes = list(pool.map(lambda token: api.checkout(uuid4().hex, token), tokens))
    assert sorted(status for status, _, _ in outcomes) == [201, 201] + [409] * 6, outcomes
    stock, _ = api.expect(200, "GET", f"/stock/{sku}")
    assert stock["available"] == 0, stock
    print("OK: 2 × HTTP 201, 6 × HTTP 409, available 0", flush=True)

    sku = api.product(2)
    api.cart_add(sku)
    key = uuid4().hex
    try:
        # Keep the test order pending while concurrent requests use the same cart.
        compose("stop", "orders-consumer")
        with ThreadPoolExecutor(max_workers=8) as pool:
            outcomes = list(pool.map(lambda _: api.checkout(key), range(8)))
        assert all(status == 201 for status, _, _ in outcomes), outcomes
        assert all(body == outcomes[0][1] for _, body, _ in outcomes), outcomes
        assert len({headers.get("X-Backend-Instance") for _, _, headers in outcomes}) >= 2
        stock, _ = api.expect(200, "GET", f"/stock/{sku}")
        assert stock["available"] == 1, stock
        print(f"OK: eight HTTP 201 responses, one order {outcomes[0][1]['id']}, available 1", flush=True)
    finally:
        compose("start", "orders-consumer")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scenario", choices=["failover", "scale", "payment-restart", "all"])
    parser.add_argument("--requests", type=int, default=24)
    parser.add_argument("--project-name", help="Compose project name")
    args = parser.parse_args()
    if args.requests < 8:
        parser.error("--requests must be at least 8")
    api = API(args.project_name)
    if args.scenario in {"payment-restart", "all"}:
        payment_restart(api)
    if args.scenario in {"failover", "all"}:
        failover(api)
    if args.scenario in {"scale", "all"}:
        scale(api, args.requests)


if __name__ == "__main__":
    main()
