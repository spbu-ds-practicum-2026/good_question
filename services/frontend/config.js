/* Все публичные маршруты проходят через JWT Gateway. */
window.APP_CONFIG = {
  API_BASE_URL: '/api',
  ROUTES: {
    products: '/products',
    product: sku => `/products/${encodeURIComponent(sku)}`,
    adminProducts: '/admin/products',
    adminProduct: sku => `/admin/products/${encodeURIComponent(sku)}`,
    stock: sku => `/stock/${encodeURIComponent(sku)}`,
    adminStock: sku => `/admin/stock/${encodeURIComponent(sku)}`,
    cart: '/cart',
    cartItems: '/cart/items',
    cartItem: sku => `/cart/items/${encodeURIComponent(sku)}`,
    orders: '/orders',
    order: id => `/orders/${encodeURIComponent(id)}`,
    history: id => `/orders/${encodeURIComponent(id)}/history`,
    status: id => `/admin/orders/${encodeURIComponent(id)}/status`,
    notifications: '/notifications'
  },
  PAGE_SIZE: 12,
  REQUEST_TIMEOUT_MS: 20000,
  CURRENCY: 'RUB'
};
