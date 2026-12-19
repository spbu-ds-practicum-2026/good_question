from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, func, select

from order_payment.orders import models as m
from order_payment.orders.api import create_app
from order_payment.orders.service import Checkout
from order_payment.shared import DomainError

pytestmark = pytest.mark.integration
REQUEST = Checkout(pickup_point="shop-1")


def count(session, model):
    return session.scalar(select(func.count()).select_from(model))


def test_cart_checks_accumulated_stock_without_reserving(system):
    system.orders.initialize_stock("MILK", 3)
    system.orders.change_cart("u", "MILK", 2, add=True)
    with pytest.raises(DomainError, match="Недостаточно"):
        system.orders.change_cart("u", "MILK", 2, add=True)
    with pytest.raises(DomainError):
        system.orders.change_cart("u", "MILK", 4)
    with pytest.raises(DomainError):
        system.orders.change_cart("u", "UNKNOWN", 1)
    assert system.orders.cart("u")["items"] == [{"sku":"MILK", "quantity":2, "unit_price":12550}]
    with system.order_sessions() as session:
        assert session.get(m.Stock, "MILK").available == 3
        assert count(session, m.Reservation) == 0
    system.orders.change_cart("u", "MILK", None)
    assert system.orders.cart("u")["items"] == []


def test_checkout_clears_cart_before_payment_and_preserves_readded_sku(system):
    system.orders.initialize_stock("MILK", 5)
    system.orders.change_cart("u", "MILK", 2)
    order, _ = system.orders.checkout("u", "key", REQUEST)
    assert order["status"] == "PENDING_PAYMENT"
    assert system.orders.cart("u")["items"] == []
    system.orders.change_cart("u", "MILK", 1)
    from order_payment.messaging import Event, PaymentData
    system.orders.handle_payment(Event(event_type="payment.completed", data=PaymentData(
        order_id=order["id"], amount=order["total"],
    )))
    assert system.orders.cart("u")["items"][0]["quantity"] == 1
    assert system.orders.checkout("u", "key", REQUEST) == (order, True)


def test_after_stock_update_failpoint_rolls_back_cart_and_all_effects(system, demo):
    system.orders.initialize_stock("MILK", 5)
    system.orders.change_cart("u", "MILK", 3)
    engine = system.order_sessions.kw["bind"]
    with system.order_sessions() as session:
        initial = session.get(m.Stock, 'MILK').available
    demo.check('Исходные данные: склад 5, корзина 3',
               {'stock': initial, 'cart_quantity': system.orders.cart('u')['items'][0]['quantity']},
               {'stock': 5, 'cart_quantity': 3})
    updated = []

    def after_stock_update(conn, cursor, statement, parameters, context, executemany):
        if statement.startswith("UPDATE stock SET available="):
            updated.append({'sql': statement, 'stock_after_update': conn.exec_driver_sql(
                "SELECT available FROM stock WHERE sku='MILK'").scalar()})
            raise RuntimeError("after_stock_update")

    event.listen(engine, "after_cursor_execute", after_stock_update)
    try:
        with pytest.raises(RuntimeError, match="after_stock_update"):
            system.orders.checkout("u", "atomic", REQUEST)
    finally:
        event.remove(engine, "after_cursor_execute", after_stock_update)
    demo.evidence('Реальный SQL перед ожидаемым исключением', statements=updated, exception='RuntimeError: after_stock_update')
    assert len(updated) == 1 and updated[0]['stock_after_update'] == 2
    demo.check('До отката UPDATE реально уменьшил остаток с 5 до 2; COMMIT ещё не было',
               {'updates': len(updated), 'stock_inside_failed_transaction': updated[0]['stock_after_update']},
               {'updates': 1, 'stock_inside_failed_transaction': 2})
    with system.order_sessions() as session:
        assert session.get(m.Stock, "MILK").available == 5
        rollback = {'stock': session.get(m.Stock, 'MILK').available}
        for model in [m.Order, m.OrderItem, m.Reservation, m.IdempotencyKey,
                      m.Outbox, m.Notification, m.History]:
            rollback[model.__tablename__] = count(session, model)
            assert count(session, model) == 0
    assert system.orders.cart("u")["items"][0]["quantity"] == 3
    rollback['cart_quantity'] = system.orders.cart('u')['items'][0]['quantity']
    demo.check('Полный rollback: нет заказа/резервов/ключа/Outbox, склад и корзина сохранены',
               rollback, {k: (5 if k == 'stock' else 3 if k == 'cart_quantity' else 0) for k in rollback})
    order, replay = system.orders.checkout("u", "atomic", REQUEST)
    assert not replay and order["status"] == "PENDING_PAYMENT"
    with system.order_sessions() as session:
        assert session.get(m.Stock, "MILK").available == 2
        assert count(session, m.Reservation) == 1
        assert count(session, m.Outbox) == 2
        success = {'stock': session.get(m.Stock, 'MILK').available,
                   'orders': count(session, m.Order), 'reserves': count(session, m.Reservation),
                   'keys': count(session, m.IdempotencyKey), 'outbox': count(session, m.Outbox)}
    demo.check('Повтор тем же ключом без failpoint: один заказ, остаток 2',
               success, {'stock': 2, 'orders': 1, 'reserves': 1, 'keys': 1, 'outbox': 2})
    demo.finish('Integration-1: атомарность')


def test_stock_adjustment_preserves_initial_quantity_and_reservations(system):
    system.orders.initialize_stock("MILK", 5)
    system.orders.change_cart("u", "MILK", 2)
    order, _ = system.orders.checkout("u", "key", REQUEST)
    assert system.orders.set_stock("MILK", 7, 3)["initial_quantity"] == 5
    with pytest.raises(DomainError) as exc:
        system.orders.set_stock("MILK", 9, 3)
    assert exc.value.code == "stock_changed"
    system.orders.change_status(order["id"], "CANCELLED")
    with system.order_sessions() as session:
        assert session.get(m.Stock, "MILK").available == 9
        assert session.get(m.Reservation, (order["id"], "MILK")).status == "RELEASED"
    with pytest.raises(DomainError):
        system.orders.set_stock("UNKNOWN", 1, 0)
    assert system.orders.initialize_stock("MILK", 5)["available"] == 9


def test_paid_cancellation_has_no_side_effects(system):
    from order_payment.messaging import Event, PaymentData
    system.orders.initialize_stock("MILK", 5)
    system.orders.change_cart("u", "MILK", 1)
    order, _ = system.orders.checkout("u", "key", REQUEST)
    system.orders.handle_payment(Event(event_type="payment.completed", data=PaymentData(
        order_id=order["id"], amount=order["total"],
    )))

    def snapshot():
        with system.order_sessions() as session:
            return (session.get(m.Order, order["id"]).status,
                    session.get(m.Reservation, (order["id"], "MILK")).status,
                    session.get(m.Stock, "MILK").available,
                    count(session, m.Notification), count(session, m.History), count(session, m.Outbox))

    before = snapshot()
    app = create_app(sessions=system.order_sessions, catalog=system.catalog)
    with TestClient(app) as client:
        response = client.patch(f'/admin/orders/{order["id"]}/status',
                                headers={"X-User-Id":"a", "X-User-Role":"admin"},
                                json={"status":"CANCELLED"})
    assert response.status_code == 409
    assert snapshot() == before
    assert before[:3] == ("PAID", "CONSUMED", 4)


def test_stock_api_validation_and_roles(system):
    system.orders.initialize_stock("MILK", 5)
    app = create_app(sessions=system.order_sessions, catalog=system.catalog)
    admin = {"X-User-Id":"a", "X-User-Role":"admin"}
    with TestClient(app) as client:
        assert client.put('/admin/stock/MILK', json={"quantity":3,"expected_available":5}).status_code == 401
        assert client.put('/admin/stock/MILK', headers={**admin,"X-User-Role":"user"},
                          json={"quantity":3,"expected_available":5}).status_code == 403
        for value in [-1, 1.5, True, "3", 2_000_000_001]:
            assert client.put('/admin/stock/MILK', headers=admin,
                              json={"quantity":value,"expected_available":5}).status_code == 422
        response = client.put('/admin/stock/MILK', headers=admin,
                              json={"quantity":3,"expected_available":5})
        assert response.status_code == 200
        assert response.json()["available"] == 3
        assert client.get('/stock/MILK', headers=admin).json()["available"] == 3
        assert client.put('/admin/stock/MILK', headers=admin,
                          json={"quantity":2,"expected_available":5}).status_code == 409


def test_stock_adjustment_racing_checkout_does_not_overwrite_decrement(system):
    system.orders.initialize_stock("MILK", 5)
    system.orders.change_cart("u", "MILK", 1)
    barrier = Barrier(2)

    def buy():
        barrier.wait(timeout=5)
        return system.orders.checkout("u", "race", REQUEST)

    def adjust():
        barrier.wait(timeout=5)
        try:
            return system.orders.set_stock("MILK", 10, 5)
        except DomainError as exc:
            assert exc.code == "stock_changed"
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        bought, adjusted = pool.submit(buy), pool.submit(adjust)
        bought.result(timeout=15)
        result = adjusted.result(timeout=15)
    with system.order_sessions() as session:
        assert session.get(m.Stock, "MILK").available == (9 if result else 4)
        assert count(session, m.Reservation) == 1
