# API

Документ сверяет фактические маршруты проекта с требованиями приложенного технического решения. Gateway доступен по адресу `GATEWAY_PORT` (по умолчанию `http://localhost:8000`). Для бизнес-запросов передавайте `Authorization: Bearer <JWT>`. Gateway проверяет JWT; административные операции требуют роль `admin`.

## Сверка с техническим решением

| Требование решения | Фактическая реализация | Итог |
|---|---|---|
| `GET /products` с `q`, `category`, `minPrice`, `maxPrice`, `limit`, `offset`; `GET /products/{sku}` | Совпадает | Соответствует |
| Корзина: `GET /cart`, `POST /cart/items`, `PATCH /cart/items/{sku}`, `DELETE /cart/items/{sku}` | В Gateway и Order Service используется `PUT /cart/items/{sku}` для количества | Метод отличается: PATCH требуется решением, PUT реализован |
| `POST /orders` с `Idempotency-Key`; `GET /orders` и `/orders/{orderId}` | Совпадает по маршрутам; checkout использует серверную корзину и `pickup_point`, `payment_mode` | Частично: решение не фиксирует точную JSON-схему |
| Управление каталогом: `POST /admin/products`, `PUT /admin/products/{sku}`; управление остатками через `/admin/stock/{sku}` | Реализованы `POST /products`, `PATCH /products/{sku}` и `PUT /stock/{sku}/initial` | Маршруты и методы расходятся; отдельной операции изменения остатка нет, есть установка начального остатка |
| `PATCH /admin/orders/{orderId}/status` | Реализован `PATCH /orders/{order_id}/status` | Маршрут отличается; Gateway ограничивает PATCH ролью admin |
| Уведомления: `GET /notifications` | Совпадает | Соответствует |
| Доступность каталога и истории заказов через чтение с реплики после failover | Реплика чтения в API/конфигурации приложения не настроена | Не соответствует инфраструктурному требованию |

Таблица фиксирует расхождения, а не переопределяет контракт техрешения. Пути с `/admin` из документа решения не следует путать с фактическими путями: Gateway сейчас принимает приведённые ниже фактические маршруты.

Ошибки Gateway имеют вид `{"error":{"code":"...","message":"..."}}`. Неизвестный маршрут возвращает 404, неподдерживаемый метод — 405, недействительный токен — 401, недостаточная роль — 403.

## Каталог

| Метод | Путь | Параметры/тело | Доступ |
|---|---|---|---|
| GET | `/products` | `q`, `category`, `minPrice`, `maxPrice`, `limit` (20, максимум 100), `offset` | пользователь |
| GET | `/products/{sku}` | — | пользователь |
| POST | `/products` | `sku`, `name`, `category`, `price` (целое число рублей), `currency` (`RUB`), `initial_stock` | admin |
| PATCH | `/products/{sku}` | одно или более полей: `name`, `category`, `price`, `currency` | admin |

Список возвращается как `{items, total, limit, offset}`. Поиск `q` выполняется по подстроке названия без учёта регистра.

## Корзина и остатки

| Метод | Путь | Тело | Доступ |
|---|---|---|---|
| GET | `/cart` | — | пользователь |
| POST | `/cart/items` | `{ "sku": "MILK-01", "quantity": 2 }` | пользователь |
| PUT | `/cart/items/{sku}` | `{ "quantity": 2 }` | пользователь |
| DELETE | `/cart/items/{sku}` | — | пользователь |
| GET | `/stock/{sku}` | — | пользователь |
| PUT | `/stock/{sku}/initial` | `{ "quantity": 20 }` | admin; Catalog вызывает для начального остатка |

Изменения корзины и установка начального остатка отвечают 204 либо возвращают результат операции согласно сервису.

## Заказы и уведомления

| Метод | Путь | Параметры/тело | Доступ |
|---|---|---|---|
| POST | `/orders` | `Idempotency-Key` обязателен; тело `{ "pickup_point": "Магазин 1", "payment_mode": "success" }` | пользователь |
| GET | `/orders` | `limit` (20, максимум 100), `offset` | пользователь; admin видит заказы всех пользователей |
| GET | `/orders/{order_id}` | UUID заказа | владелец или admin |
| GET | `/orders/{order_id}/history` | UUID заказа | владелец или admin |
| PATCH | `/orders/{order_id}/status` | `{ "status": "READY" }` | admin |
| GET | `/notifications` | `limit`, `offset` | пользователь |

Заказ создаётся из серверной корзины; список товаров и количество в теле checkout не передаются. `payment_mode` принимает `success` или `fail`, по умолчанию `success`. Повтор checkout с тем же ключом и тем же телом идемпотентен.

Допустимые статусы, заданные API: `PENDING_PAYMENT`, `PAID`, `READY`, `COMPLETED`, `CANCELLED`; допустимость перехода проверяет сервис. В решении маршрут статуса имеет префикс `/admin`, а в реализации его нет.

## Внутренние API

Эти маршруты не опубликованы Gateway для клиента:

| Метод | Путь | Назначение |
|---|---|---|
| GET | `/internal/products/{sku}/price` (Catalog) | получение цены Order Service |
| GET/PUT | `/stock/{sku}` и `/stock/{sku}/initial` | Order Service; Gateway публикует соответственно GET и admin PUT |
| GET | `/payments/{order_id}` (Payment Mock) | просмотр платежа; доступен только admin сервиса |

## Служебные маршруты

Сервисы предоставляют `GET /health/live` и `GET /health/ready`. Gateway публикует оба пути. Swagger/OpenAPI включён у Catalog и Order сервисов напрямую; в Gateway он отключён. Внутренний API Payment Mock не проходит через Gateway.
