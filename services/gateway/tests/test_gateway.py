import asyncio
import unittest
from datetime import timedelta
from unittest.mock import AsyncMock, patch

import httpx
from fastapi.testclient import TestClient

from gateway.app import create_app
from gateway.tokens import issue_token

KEY = "local-tests-key-which-is-longer-than-32-bytes"


def auth(role="user", key=KEY, hours=1):
    token = issue_token(key, "test-user", role, timedelta(hours=hours))
    return {"Authorization": f"Bearer {token}"}


class GatewayTest(unittest.TestCase):
    def setUp(self):
        self.app = create_app(key=KEY, timeout=0.1, discover_upstreams=False)
        self.client = self.enterContext(TestClient(self.app))

    def use_upstream(self, handler):
        transport = httpx.MockTransport(handler)
        self.app.state.client = httpx.AsyncClient(transport=transport)
        self.addCleanup(asyncio.run, self.app.state.client.aclose())

    def test_signature_expiration_and_role(self):
        headers_list = [{}, auth(key="#" * 32), auth(hours=-1)]
        for headers in headers_list:
            response = self.client.get("/products", headers=headers)
            self.assertEqual(response.status_code, 401)
            self.assertEqual(response.json()["error"]["code"], "unauthorized")
        response = self.client.put("/admin/products/MILK-001", headers=auth())
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.client.get("/cart", headers=auth("guest")).status_code, 403)

    def test_admin_routes_and_trusted_headers(self):
        def upstream(request):
            self.assertEqual(request.url.host, "catalog")
            self.assertEqual(request.method, "PUT")
            self.assertEqual(request.url.path, "/admin/products/MILK-001")
            self.assertEqual(request.url.params["tag"], "A+B")
            self.assertEqual(request.headers.get_list("x-user-id"), ["test-user"])
            self.assertEqual(request.headers.get_list("x-user-role"), ["admin"])
            self.assertNotIn("authorization", request.headers)
            self.assertEqual(request.content, b'{"price":90}')
            return httpx.Response(200, json={"price": 90})

        self.use_upstream(upstream)
        response = self.client.put(
            "/admin/products/MILK-001?tag=A%2BB",
            headers={**auth("admin"), "X-User-Id": "another-user", "X-User-Role": "user"},
            json={"price": 90},
        )
        self.assertEqual(response.json(), {"price": 90})

    def test_idempotency_headers_and_internal_routes(self):
        def upstream(request):
            self.assertEqual(request.url.host, "order-api")
            self.assertEqual(request.headers["Idempotency-Key"], "order-1")
            return httpx.Response(201, headers={"Idempotency-Replayed": "true"})

        self.use_upstream(upstream)
        response = self.client.post("/orders", headers={**auth(), "Idempotency-Key": "order-1"})
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.headers["Idempotency-Replayed"], "true")
        for path in ("/internal/products/MILK-001/price", "/orders/%2e%2e", "/products%3Fhidden"):
            self.assertEqual(self.client.get(path, headers=auth("admin")).status_code, 404)

    def test_upstream_errors(self):
        error = {"error": {"code": "sold_out", "message": "Товара нет"}}
        self.use_upstream(lambda request: httpx.Response(409, json=error))
        response = self.client.post("/orders", headers=auth())
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json(), error)

        def unavailable(request):
            raise httpx.ConnectError("Connection refused", request=request)

        self.use_upstream(unavailable)
        response = self.client.get("/products", headers=auth())
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["error"]["code"], "upstream_unavailable")

    def test_new_admin_routes_and_pool_unavailable(self):
        def upstream(request):
            self.assertEqual(request.url.path, path)
            self.assertEqual(request.method, method)
            self.assertEqual(request.url.host, host)
            return httpx.Response(200, json={"ok":True},
                                  headers={"X-Service-Instance":"backend"})

        self.use_upstream(upstream)
        for path, method, host in [("/admin/products", "POST", "catalog"),
                                   ("/admin/products/MILK", "PUT", "catalog"),
                                   ("/products", "POST", "catalog"),
                                   ("/products/MILK", "PATCH", "catalog"),
                                   ("/admin/stock/MILK", "PUT", "order-api"),
                                   ("/stock/MILK", "PUT", "order-api"),
                                   ("/admin/orders/order-1/status", "PATCH", "order-api"),
                                   ("/orders/order-1/status", "PATCH", "order-api")]:
            self.assertEqual(self.client.request(method, path).status_code, 401)
            self.assertEqual(self.client.request(method, path, headers=auth()).status_code, 403)
            response = self.client.request(method, path, headers=auth('admin'))
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers['x-service-instance'], 'backend')
        for path, method, allowed in [("/admin/products", "GET", "POST"),
                                      ("/admin/products/MILK", "PATCH", "PUT"),
                                      ("/admin/stock/MILK", "PATCH", "PUT"),
                                      ("/admin/orders/order-1/status", "PUT", "PATCH")]:
            response = self.client.request(method, path, headers=auth("admin"))
            self.assertEqual(response.status_code, 405)
            self.assertEqual(response.headers["Allow"], allowed)
        self.use_upstream(lambda request: httpx.Response(503, headers={'X-Pool-Unavailable':'1'}))
        response = self.client.get('/products', headers=auth())
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()['error']['code'], 'upstream_unavailable')

    def test_patch_cart_item(self):
        def upstream(request):
            self.assertEqual(request.url.host, "order-api")
            self.assertEqual(request.url.path, "/cart/items/MILK")
            self.assertEqual(request.method, "PATCH")
            self.assertEqual(request.headers["X-User-Role"], "user")
            self.assertEqual(request.content, b'{"quantity":2}')
            return httpx.Response(204)

        self.use_upstream(upstream)
        self.assertEqual(self.client.patch("/cart/items/MILK", json={"quantity": 2}).status_code, 401)
        response = self.client.patch("/cart/items/MILK", headers=auth(), json={"quantity": 2})
        self.assertEqual(response.status_code, 204)

    def test_total_timeout(self):
        async def slow(request):
            await asyncio.sleep(5)
            return httpx.Response(200)

        self.use_upstream(slow)
        response = self.client.get("/products", headers=auth())
        self.assertEqual(response.status_code, 504)
        self.assertEqual(response.json()["error"]["code"], "upstream_timeout")

    def test_load_balancer_errors_are_normalized(self):
        for status in (502, 503, 504):
            with self.subTest(status=status):
                self.use_upstream(lambda request: httpx.Response(status, text="Load balancer error"))
                response = self.client.get("/products", headers=auth())
                self.assertEqual(response.status_code, 504 if status == 504 else 503)
                self.assertEqual(response.json()["error"]["code"],
                                 "upstream_timeout" if status == 504 else "upstream_unavailable")

    def test_gateway_discovers_and_balances_live_instances(self):
        app = create_app(key=KEY, discover_upstreams=True)
        down = set()

        def backend(request):
            if request.url.host in down:
                raise httpx.ConnectError("Instance stopped", request=request)
            return httpx.Response(200, json={"ok": True})

        addresses = AsyncMock(return_value=["10.0.0.1", "10.0.0.2"])
        with patch("gateway.app.resolve_addresses", addresses), TestClient(app) as client:
            app.state.client = httpx.AsyncClient(transport=httpx.MockTransport(backend))
            self.addCleanup(asyncio.run, app.state.client.aclose())
            first = client.get("/products", headers=auth())
            second = client.get("/products", headers=auth())
            self.assertEqual({first.headers["X-Backend-Instance"], second.headers["X-Backend-Instance"]},
                             {"10.0.0.1:8001", "10.0.0.2:8001"})
            down.add("10.0.0.1")
            response = client.get("/products", headers=auth())
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers["X-Backend-Instance"], "10.0.0.2:8001")


if __name__ == "__main__":
    unittest.main()
