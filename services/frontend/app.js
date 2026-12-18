/* Семёрочка: серверная корзина, все бизнес-запросы только через Gateway. */
(() => {
  const cfg = window.APP_CONFIG;
  const $ = id => document.getElementById(id);
  const readJSON = (key, fallback) => { try { return JSON.parse(localStorage.getItem(key)) ?? fallback; } catch { return fallback; } };
  const claims = token => { try { return JSON.parse(atob(token.split('.')[1].replace(/-/g, '+').replace(/_/g, '/'))); } catch { return {}; } };
  const state = {view:'catalog', products:[], cart:{items:[],total:0}, page:0, query:'', category:'', minPrice:'', maxPrice:'', token:localStorage.getItem('sem_token') || '', epoch:0, busy:false, detailId:null};
  const identity = () => claims(state.token).sub || '';
  const isAdmin = () => claims(state.token).role === 'admin'; // Gateway remains the authority.
  const pendingKey = () => `sem_checkout:${identity()}`;
  const attempt = () => identity() ? readJSON(pendingKey(), null) : null;
  const money = value => `${Number(value || 0).toLocaleString('ru-RU')} ₽`;
  const minorMoney = value => money(Number(value || 0) / 100);
  const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const labels = {PENDING_PAYMENT:'Ожидает оплаты', PAID:'Оплачен', READY:'Готов к выдаче', COMPLETED:'Выдан', CANCELLED:'Отменён'};
  const date = value => value ? new Date(value).toLocaleString('ru-RU') : '—';
  const status = value => `<span class="status ${value === 'CANCELLED' ? 'bad' : value === 'PENDING_PAYMENT' ? 'wait' : ''}">${esc(labels[value] || value)}</span>`;
  let toastTimer;
  function toast(message) {
    $('toast').textContent = message; $('toast').classList.add('show');
    for (const [dialog, target] of [['productDialog','productMessage'],['checkoutDialog','checkoutMessage'],['stockDialog','stockMessage']]) {
      if ($(dialog).open) notice(target,message);
    }
    clearTimeout(toastTimer); toastTimer = setTimeout(() => $('toast').classList.remove('show'), 5000);
  }
  const report = e => { if (!e.stale) toast(e.message); };
  function notice(id, message, error = false) { const el = $(id); el.textContent = message; el.classList.toggle('hidden', !message); el.classList.toggle('error', error); }
  async function api(path, options = {}) {
    const epoch = state.epoch;
    const headers = {'Content-Type':'application/json', ...options.headers};
    if (state.token) headers.Authorization = `Bearer ${state.token}`;
    let response;
    try { response = await fetch(`${cfg.API_BASE_URL}${path}`, {signal:AbortSignal.timeout(cfg.REQUEST_TIMEOUT_MS), ...options, headers}); }
    catch (cause) { if (epoch !== state.epoch) throw {stale:true}; throw new Error('Нет связи с сервером. Проверьте подключение и повторите запрос.', {cause}); }
    if (epoch !== state.epoch) throw {stale:true};
    const data = response.status === 204 ? null : await response.json().catch(() => null);
    if (epoch !== state.epoch) throw {stale:true};
    if (!response.ok) { const error = new Error(data?.error?.message || `Ошибка HTTP ${response.status}`); error.status = response.status; error.code = data?.error?.code; throw error; }
    return data;
  }
  function requireLogin() { if (state.token) return true; toast('Войдите с выданным JWT-токеном.'); $('loginDialog').showModal(); return false; }
  function productIcon(category) { return /молоч|сыр|йогурт/i.test(category || '') ? '🥛' : /фрукт|овощ/i.test(category || '') ? '🍎' : /хлеб/i.test(category || '') ? '🥖' : /напит/i.test(category || '') ? '🧃' : '🛍️'; }
  async function loadProducts() {
    if (!state.token) { $('productGrid').innerHTML = ''; notice('catalogMessage','Для просмотра каталога войдите с JWT-токеном.'); return; }
    const params = new URLSearchParams({limit:cfg.PAGE_SIZE, offset:state.page * cfg.PAGE_SIZE});
    if (state.query) params.set('q',state.query);
    if (state.category) params.set('category',state.category);
    if (state.minPrice) params.set('minPrice',state.minPrice);
    if (state.maxPrice) params.set('maxPrice',state.maxPrice);
    try {
      const data = await api(`${cfg.ROUTES.products}?${params}`);
      state.products = data.items;
      $('productGrid').innerHTML = data.items.map(p => `<article class="product-card"><button class="product-visual product-open" data-product="${esc(p.sku)}" aria-label="Открыть ${esc(p.name)}">${productIcon(p.category)}</button><span class="product-category">${esc(p.category)}</span><h3><button class="product-title" data-product="${esc(p.sku)}">${esc(p.name)}</button></h3><div class="product-bottom"><span class="price">${money(p.price)}</span><button class="small-add" data-add="${esc(p.sku)}" ${state.busy ? 'disabled' : ''}>+ В корзину</button></div></article>`).join('');
      $('productTotal').textContent = `Найдено: ${data.total}`;
      $('pageInfo').textContent = `Страница ${state.page + 1}`;
      $('prevPage').disabled = state.page === 0;
      $('nextPage').disabled = (state.page + 1) * cfg.PAGE_SIZE >= data.total;
      const select = $('categoryFilter');
      const categories = [...new Set([...Array.from(select.options).map(o => o.value), ...data.items.map(p => p.category), state.category])].filter(Boolean).sort();
      select.innerHTML = '<option value="">Все категории</option>' + categories.map(c => `<option value="${esc(c)}">${esc(c)}</option>`).join('');
      select.value = state.category;
      notice('catalogMessage',data.items.length ? '' : 'Товары не найдены. Измените фильтры.');
    } catch (e) { if (!e.stale) { $('productGrid').innerHTML = ''; notice('catalogMessage',e.message,true); } }
  }
  async function openProduct(sku) {
    notice('productMessage','');
    $('productDetail').innerHTML = '<p>Загрузка…</p>'; $('productDialog').showModal();
    try {
      const [p, stock] = await Promise.all([api(cfg.ROUTES.product(sku)), api(cfg.ROUTES.stock(sku))]);
      $('productDetail').innerHTML = `<div class="product-visual">${productIcon(p.category)}</div><h2>${esc(p.name)}</h2><p>${esc(p.category)}</p><p class="muted">SKU: ${esc(p.sku)}</p><p class="price">${money(p.price)}</p><p>Доступно: <strong>${stock.available}</strong> шт.</p><button class="button button-primary full" data-add="${esc(p.sku)}" data-sold-out="${stock.available === 0}" ${stock.available === 0 ? 'disabled' : ''}>В корзину</button><p class="muted tiny">Добавление в корзину не резервирует товар. Остаток проверяется повторно при оформлении.</p>`;
    } catch (e) { if (!e.stale) $('productDetail').innerHTML = `<p class="notice error">${esc(e.message)}</p>`; }
  }
  function renderCart() {
    const rows = state.cart.items;
    const pending = attempt();
    $('cartCount').textContent = rows.reduce((sum,row) => sum + row.quantity,0);
    $('cartItems').innerHTML = rows.length ? rows.map(row => `<div class="cart-line"><div><h4>${esc(row.sku)}</h4><span class="muted tiny">${minorMoney(row.unit_price)} за шт.</span></div><div class="qty"><button data-qty="-1" data-sku="${esc(row.sku)}" aria-label="Уменьшить ${esc(row.sku)}">−</button><strong>${row.quantity}</strong><button data-qty="1" data-sku="${esc(row.sku)}" aria-label="Увеличить ${esc(row.sku)}">+</button></div><button class="remove" data-remove="${esc(row.sku)}">Удалить</button></div>`).join('') : '<p class="muted">Корзина пуста. Добавьте товары из каталога.</p>';
    $('cartSubtotal').textContent = $('cartTotal').textContent = minorMoney(state.cart.total);
    $('checkoutButton').disabled = state.busy || !rows.length || !!pending;
    $('pendingCheckout').classList.toggle('hidden', !pending);
    $('retryCheckout').disabled = state.busy;
    document.querySelectorAll('[data-qty],[data-remove],[data-add]').forEach(button => { button.disabled = state.busy || !!pending || button.dataset.soldOut === 'true'; });
  }
  async function loadCart() {
    if (!state.token) { state.cart = {items:[],total:0}; renderCart(); return; }
    try { state.cart = await api(cfg.ROUTES.cart); renderCart(); notice('cartMessage',''); }
    catch (e) { if (!e.stale) notice('cartMessage',e.message,true); }
  }
  async function mutateCart(path, options) {
    if (!requireLogin() || state.busy) return;
    if (attempt()) { toast('Сначала повторите оформление с сохранённым ключом.'); navigate('cart'); return; }
    const epoch = state.epoch;
    state.busy = true; renderCart();
    try { await api(path,options); await loadCart(); toast('Корзина обновлена'); }
    catch (e) { report(e); }
    finally { if (epoch === state.epoch) { state.busy = false; renderCart(); } }
  }
  async function createOrder(retry = false) {
    if (!requireLogin() || state.busy) return;
    const epoch = state.epoch, storageKey = pendingKey();
    let saved = attempt();
    if (!saved) {
      if (retry || !state.cart.items.length) return;
      saved = {key:crypto.randomUUID(), body:{pickup_point:$('pickupPoint').value.trim(), payment_mode:$('paymentMode').value}};
      localStorage.setItem(storageKey,JSON.stringify(saved));
    }
    state.busy = true; $('confirmCheckout').disabled = true; renderCart();
    try {
      const order = await api(cfg.ROUTES.orders,{method:'POST',headers:{'Idempotency-Key':saved.key},body:JSON.stringify(saved.body)});
      localStorage.removeItem(storageKey);
      $('checkoutDialog').close();
      await loadCart(); toast(`Заказ ${order.id} создан`); navigate('orders');
    } catch (e) {
      if (e.stale) return;
      // A definitive 4xx rejected this attempt; 5xx/network can hide a committed order.
      if (e.status >= 400 && e.status < 500) {
        localStorage.removeItem(storageKey); toast(e.message);
      } else {
        $('checkoutDialog').close(); navigate('cart');
        toast(`${e.message} Повторите оформление в корзине: ключ и тело сохранены.`);
      }
    } finally { if (epoch === state.epoch) { state.busy = false; $('confirmCheckout').disabled = false; renderCart(); } }
  }
  function orderCard(order, admin = false) {
    const next = {PENDING_PAYMENT:'CANCELLED',PAID:'READY',READY:'COMPLETED'}[order.status];
    return `<article class="order-card"><div class="order-head"><button class="text-button order-id" data-order="${esc(order.id)}">Заказ ${esc(order.id)}</button>${status(order.status)}</div><p class="muted tiny">${esc(date(order.created_at))}${admin ? ` · ${esc(order.user_id)}` : ''}</p><p>${order.items.map(i => `${esc(i.sku)} × ${i.quantity}`).join(', ')}</p><strong>${minorMoney(order.total)}</strong>${admin && next ? `<button class="button button-ghost status-action" data-status="${next}" data-id="${esc(order.id)}">${esc(labels[next])}</button>` : ''}</article>`;
  }
  async function loadOrders(target = 'ordersList') {
    if (!state.token) { $(target).innerHTML = '<p class="notice">Войдите, чтобы увидеть заказы.</p>'; return; }
    try { const rows = await api(`${cfg.ROUTES.orders}?limit=100`); $(target).innerHTML = rows.length ? rows.map(o => orderCard(o,target === 'adminOrders')).join('') : '<p class="panel muted">Заказов пока нет.</p>'; }
    catch (e) { if (!e.stale) $(target).innerHTML = `<p class="notice error">${esc(e.message)}</p>`; }
  }
  async function openOrder(id) {
    state.detailId = id; $('orderDetail').innerHTML = '<p>Загрузка…</p>'; if (!$('orderDialog').open) $('orderDialog').showModal();
    try {
      const [order,history] = await Promise.all([api(cfg.ROUTES.order(id)),api(cfg.ROUTES.history(id))]);
      if (state.detailId !== id) return;
      $('orderDetail').innerHTML = `<h2>Детали заказа</h2><p class="order-id">${esc(order.id)}</p>${status(order.status)}<p>Самовывоз: ${esc(order.pickup_point)}</p><p>Оплатить до: ${esc(date(order.expires_at))}</p><ul class="detail-lines">${order.items.map(i => `<li><span>${esc(i.sku)} × ${i.quantity}</span><span>${minorMoney(i.unit_price * i.quantity)}</span></li>`).join('')}</ul><p class="price">Итого: ${minorMoney(order.total)}</p>${order.refund_requested ? '<p class="notice">Запрошен возврат запоздавшей оплаты.</p>' : ''}<h3>История статусов</h3><ol class="history">${history.map(h => `<li>${esc(labels[h.status] || h.status)}<small>${esc(date(h.created_at))} · ${esc(h.reason)}</small></li>`).join('')}</ol>`;
    } catch (e) { if (!e.stale) $('orderDetail').innerHTML = `<p class="notice error">${esc(e.message)}</p>`; }
  }
  async function loadNotifications() {
    if (!state.token) { $('notificationsList').innerHTML = '<p class="notice">Войдите, чтобы увидеть уведомления.</p>'; return; }
    try { const rows = await api(`${cfg.ROUTES.notifications}?limit=100`); $('notificationsList').innerHTML = rows.length ? rows.map(n => `<article class="panel"><p>${esc(n.message)}</p><small class="muted">${esc(date(n.created_at))}</small><button class="text-button" data-order="${esc(n.order_id)}">Открыть заказ</button></article>`).join('') : '<p class="panel muted">Уведомлений пока нет.</p>'; }
    catch (e) { if (!e.stale) $('notificationsList').innerHTML = `<p class="notice error">${esc(e.message)}</p>`; }
  }
  async function changeStatus(id, next, button) {
    const epoch = state.epoch;
    button.disabled = true;
    try { await api(cfg.ROUTES.status(id),{method:'PATCH',body:JSON.stringify({status:next})}); await loadOrders('adminOrders'); toast('Статус обновлён'); }
    catch (e) { report(e); }
    finally { if (epoch === state.epoch) button.disabled = false; }
  }
  async function loadAdmin() {
    if (!isAdmin()) { $('adminProducts').innerHTML = '<p class="notice">Нужен JWT администратора.</p>'; $('adminOrders').innerHTML = ''; return; }
    try {
      const data = await api(`${cfg.ROUTES.products}?limit=100`);
      $('adminProducts').innerHTML = data.items.map(p => `<div class="admin-product"><div><strong>${esc(p.name)}</strong><small>${esc(p.sku)} · ${money(p.price)}</small></div><div><button class="text-button" data-edit="${esc(p.sku)}">Изменить товар</button><button class="text-button" data-stock="${esc(p.sku)}">Остаток</button></div></div>`).join('') || '<p>Товаров нет.</p>';
      await loadOrders('adminOrders');
    } catch (e) { report(e); }
  }
  function clearProductForm() { $('productForm').reset(); $('editingSku').value = ''; $('adminSku').disabled = false; $('adminStock').disabled = false; $('productFormTitle').textContent = 'Добавить товар'; }
  async function editProduct(sku) {
    try { const p = await api(cfg.ROUTES.product(sku)); $('editingSku').value = p.sku; $('adminSku').value = p.sku; $('adminSku').disabled = true; $('adminName').value = p.name; $('adminCategory').value = p.category; $('adminPrice').value = p.price; $('adminStock').disabled = true; $('productFormTitle').textContent = 'Редактировать товар'; $('adminName').focus(); }
    catch (e) { report(e); }
  }
  async function saveProduct(event) {
    event.preventDefault(); if (!isAdmin()) return;
    const button = event.submitter; if (button) button.disabled = true;
    const editing = $('editingSku').value;
    const body = {name:$('adminName').value.trim(),category:$('adminCategory').value.trim(),price:Number($('adminPrice').value),currency:'RUB'};
    if (!editing) { body.sku = $('adminSku').value.trim(); body.initial_stock = Number($('adminStock').value); }
    try { await api(editing ? cfg.ROUTES.product(editing) : cfg.ROUTES.products,{method:editing ? 'PATCH' : 'POST',body:JSON.stringify(body)}); clearProductForm(); await loadAdmin(); await loadProducts(); toast('Товар сохранён'); }
    catch (e) { report(e); } finally { if (button) button.disabled = false; }
  }
  async function openStock(sku) {
    try { const stock = await api(cfg.ROUTES.stock(sku)); $('stockSku').value = sku; $('stockExpected').value = stock.available; $('stockQuantity').value = stock.available; $('stockTitle').textContent = `Остаток ${sku}`; $('stockDialog').showModal(); }
    catch (e) { report(e); }
  }
  async function saveStock(event) {
    event.preventDefault(); const button = $('saveStock'); button.disabled = true;
    try { await api(cfg.ROUTES.stock($('stockSku').value),{method:'PUT',body:JSON.stringify({quantity:Number($('stockQuantity').value),expected_available:Number($('stockExpected').value)})}); $('stockDialog').close(); toast('Доступный остаток сохранён'); }
    catch (e) { report(e); if (e.code === 'stock_changed') { $('stockDialog').close(); await openStock($('stockSku').value); } }
    finally { button.disabled = false; }
  }
  function navigate(view) {
    state.view = view;
    document.querySelectorAll('.view').forEach(el => el.classList.add('hidden')); $(`${view}View`).classList.remove('hidden');
    document.querySelectorAll('.nav-link').forEach(el => el.classList.toggle('active',el.dataset.view === view));
    if (view === 'catalog') loadProducts();
    if (view === 'cart') loadCart();
    if (view === 'orders') loadOrders();
    if (view === 'notifications') loadNotifications();
    if (view === 'admin') loadAdmin();
    window.scrollTo({top:0,behavior:'smooth'});
  }
  function applyLogin(token) {
    state.epoch++; state.token = token; state.busy = false; state.cart = {items:[],total:0}; state.products = []; state.detailId = null;
    localStorage.setItem('sem_token',token); localStorage.removeItem('sem_cart'); localStorage.removeItem('sem_role');
    document.querySelectorAll('dialog[open]').forEach(dialog => dialog.close());
    ['ordersList','adminOrders','adminProducts','notificationsList','productDetail','orderDetail'].forEach(id => $(id).innerHTML = '');
    $('categoryFilter').innerHTML = '<option value="">Все категории</option>'; state.category = '';
    $('loginButton').textContent = token ? `Вход: ${identity() || 'токен'}` : 'Войти';
    $('logoutButton').classList.toggle('hidden',!token);
    clearProductForm(); renderCart(); loadCart(); navigate('catalog');
  }
  document.addEventListener('click',event => {
    const button = event.target.closest('button,a'); if (!button || button.disabled) return;
    if (button.dataset.view) { event.preventDefault(); navigate(button.dataset.view); }
    else if (button.dataset.close) $(button.dataset.close).close();
    else if (button.dataset.product) openProduct(button.dataset.product);
    else if (button.dataset.add) mutateCart(cfg.ROUTES.cartItems,{method:'POST',body:JSON.stringify({sku:button.dataset.add,quantity:1})});
    else if (button.dataset.qty) {
      const row = state.cart.items.find(item => item.sku === button.dataset.sku); if (!row) return;
      const quantity = row.quantity + Number(button.dataset.qty);
      mutateCart(cfg.ROUTES.cartItem(row.sku),quantity > 0 ? {method:'PUT',body:JSON.stringify({quantity})} : {method:'DELETE'});
    } else if (button.dataset.remove) mutateCart(cfg.ROUTES.cartItem(button.dataset.remove),{method:'DELETE'});
    else if (button.dataset.order) openOrder(button.dataset.order);
    else if (button.dataset.status) changeStatus(button.dataset.id,button.dataset.status,button);
    else if (button.dataset.edit) editProduct(button.dataset.edit);
    else if (button.dataset.stock) openStock(button.dataset.stock);
  });
  let searchTimer;
  $('searchInput').addEventListener('input',event => { clearTimeout(searchTimer); searchTimer = setTimeout(() => { state.query = event.target.value.trim(); state.page = 0; loadProducts(); },300); });
  $('categoryFilter').onchange = event => { state.category = event.target.value; state.page = 0; loadProducts(); };
  ['minPrice','maxPrice'].forEach(id => $(id).onchange = event => { state[id] = event.target.value; state.page = 0; loadProducts(); });
  $('resetFilters').onclick = () => { ['searchInput','minPrice','maxPrice','categoryFilter'].forEach(id => $(id).value = ''); state.query = state.category = state.minPrice = state.maxPrice = ''; state.page = 0; loadProducts(); };
  $('prevPage').onclick = () => { if (state.page > 0) { state.page--; loadProducts(); } };
  $('nextPage').onclick = () => { state.page++; loadProducts(); };
  $('refreshOrders').onclick = () => loadOrders(); $('refreshNotifications').onclick = loadNotifications;
  $('refreshAdminProducts').onclick = loadAdmin; $('refreshAdminOrders').onclick = () => loadOrders('adminOrders');
  $('refreshOrderDetail').onclick = () => { if (state.detailId) openOrder(state.detailId); };
  $('checkoutButton').onclick = () => { if (requireLogin()) { notice('checkoutMessage',''); $('checkoutDialog').showModal(); } };
  $('retryCheckout').onclick = () => createOrder(true);
  $('checkoutForm').onsubmit = event => { event.preventDefault(); createOrder(); };
  $('productForm').onsubmit = saveProduct; $('cancelEdit').onclick = clearProductForm; $('stockForm').onsubmit = saveStock;
  $('loginButton').onclick = () => { $('tokenInput').value = state.token; $('loginDialog').showModal(); };
  $('logoutButton').onclick = () => applyLogin('');
  $('loginForm').onsubmit = event => { event.preventDefault(); applyLogin($('tokenInput').value.trim()); };
  applyLogin(state.token);
})();
