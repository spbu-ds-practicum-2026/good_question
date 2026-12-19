import os
os.environ.setdefault("CATALOG_DATABASE_URL", "sqlite://")

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from catalog_service.app import create_app
from catalog_service.config import Settings
from catalog_service.database import Base


class FakeOrderClient:
    def __init__(self):
        self.calls = []
        self.fail = False
        self.initial = {}

    def set_initial_stock(self, sku: str, quantity: int):
        self.calls.append((sku, quantity))
        if self.fail:
            from catalog_service.clients.order_client import OrderServiceUnavailable
            raise OrderServiceUnavailable
        if sku in self.initial and self.initial[sku] != quantity:
            from catalog_service.clients.order_client import OrderServiceRejected
            raise OrderServiceRejected(409)
        self.initial[sku] = quantity


def make_client():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=__import__("sqlalchemy").pool.StaticPool)
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine, expire_on_commit=False)
    fake_order = FakeOrderClient()
    settings = Settings(
        catalog_database_url="sqlite://",
        auto_create_schema=False,
        order_service_url="http://order.test",
    )
    app = create_app(settings, session_factory=sessions, engine=engine, order_client=fake_order)
    return TestClient(app), fake_order


def admin_headers():
    return {"X-User-Id": "admin-1", "X-User-Role": "admin"}


def test_product_crud_search_and_price():
    client, order = make_client()
    response = client.post("/admin/products", headers=admin_headers(), json={
        "sku": "MILK-01", "name": "Молоко", "category": "Молочные продукты",
        "price": 90, "currency": "RUB", "initial_stock": 0,
    })
    assert response.status_code == 201
    assert response.json()["price"] == 90

    assert client.get("/products?q=Мол",).json()["total"] == 1
    assert client.get("/internal/products/MILK-01/price").json() == {
        "sku": "MILK-01", "price": 90, "currency": "RUB"
    }
    updated = client.put("/admin/products/MILK-01", headers=admin_headers(), json={"price": 95})
    assert updated.status_code == 200
    assert updated.json()["price"] == 95
    assert client.get("/products/MILK-01").json()["price"] == 95
    assert order.calls == [("MILK-01", 0)]


def test_initial_stock_is_confirmed_before_product_becomes_visible():
    client, order = make_client()
    order.fail = True
    response = client.post("/admin/products", headers=admin_headers(), json={
        "sku": "BREAD-01", "name": "Хлеб", "category": "Хлеб",
        "price": 50, "initial_stock": 7,
    })
    assert response.status_code == 503
    hidden = client.get('/products/BREAD-01').status_code
    assert hidden == 404
    if os.environ.get('DEMO_MODE') == '1':
        from demo_support import get_presenter
        get_presenter().text('Контрактный этап с FakeOrderClient и SQLite; это НЕ отказ живого Order.')
        get_presenter().check('Catalog скрывает товар без подтверждения начального остатка',
                              {'create_HTTP': response.status_code, 'get_product_HTTP': hidden},
                              {'create_HTTP': 503, 'get_product_HTTP': 404})

    order.fail = False
    response = client.post("/admin/products", headers=admin_headers(), json={
        "sku": "BREAD-01", "name": "Хлеб", "category": "Хлеб",
        "price": 50, "initial_stock": 7,
    })
    assert response.status_code == 201
    assert client.get("/products/BREAD-01").status_code == 200
    if os.environ.get('DEMO_MODE') == '1':
        get_presenter().check('После подтверждения начального остатка товар стал видимым',
                              {'create_HTTP': response.status_code,
                               'get_product_HTTP': client.get('/products/BREAD-01').status_code},
                              {'create_HTTP': 201, 'get_product_HTTP': 200})
    assert order.calls == [("BREAD-01", 7), ("BREAD-01", 7)]


def test_admin_required_and_validation():
    client, _ = make_client()
    payload = {"sku": "EGG-01", "name": "Яйца", "category": "Яйца", "price": 100, "initial_stock": 0}
    user_headers = {"X-User-Id": "user-1", "X-User-Role": "user"}
    assert client.post("/admin/products", json=payload).status_code == 401
    assert client.post("/admin/products", headers=admin_headers(),
                       json={**payload, "price": -1}).status_code == 422
    assert client.post("/admin/products", headers=user_headers, json=payload).status_code == 403
    assert client.put("/admin/products/EGG-01", json={"price": 100}).status_code == 401
    assert client.put("/admin/products/EGG-01", headers=user_headers,
                      json={"price": 100}).status_code == 403


def test_repeated_product_creation_preserves_initial_stock_contract():
    client, order = make_client()
    payload = {"sku":"P2", "name":"Товар", "category":"Тест", "price":20, "initial_stock":20}
    assert client.post('/admin/products', headers=admin_headers(), json=payload).status_code == 201
    assert client.post('/admin/products', headers=admin_headers(), json=payload).status_code == 201
    assert order.calls == [('P2',20), ('P2',20)]
    assert client.post('/admin/products', headers=admin_headers(),
                       json={**payload, 'initial_stock':21}).status_code == 409
    assert client.post('/admin/products', headers=admin_headers(),
                       json={**payload, 'name':'Другой'}).status_code == 409
    assert client.get('/products').json()['total'] == 1
