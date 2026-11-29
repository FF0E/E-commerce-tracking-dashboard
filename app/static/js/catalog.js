// The shop: a paged product grid, a cart, and a delivery form generated from ORDER_SUBMIT metadata.
// One submission reference belongs to the cart until the order is confirmed, so retrying after a
// lost response returns the original order instead of creating a second one.
import { api, el, fmt, newReference, notify, showError, showResult } from './common.js';
import { PagedGrid } from './grid.js';
import { metaForm } from './forms.js';

const cart = new Map(JSON.parse(sessionStorage.getItem('cart') || '[]'));
let reference = sessionStorage.getItem('cart-reference') || newReference('web');
sessionStorage.setItem('cart-reference', reference);

function save() {
  sessionStorage.setItem('cart', JSON.stringify([...cart]));
}

function renderCart() {
  const holder = document.getElementById('cart');
  if (!cart.size) { holder.replaceChildren(el('p', { class: 'muted', text: 'Your order is empty. Select products on the left.' })); return; }
  let total = 0;
  const rows = [...cart.values()].map(item => {
    total += Number(item.price) * item.quantity;
    const qty = el('input', { type: 'number', min: 1, max: Math.max(1, item.available), value: item.quantity, style: { width: '70px' },
      'aria-label': 'Quantity of ' + item.name });
    qty.addEventListener('change', () => { item.quantity = Math.max(1, parseInt(qty.value || '1', 10)); save(); renderCart(); });
    return el('tr', {}, el('td', {}, item.name, el('div', { class: 'small muted', text: item.code })), el('td', {}, qty),
      el('td', { class: 'num', text: fmt.money(Number(item.price) * item.quantity) }),
      el('td', {}, el('button', { type: 'button', class: 'link', text: 'Remove', 'aria-label': 'Remove ' + item.name,
        onclick: () => { cart.delete(item.id); save(); renderCart(); } })));
  });
  holder.replaceChildren(el('table', {}, el('tbody', {}, rows)), el('p', {}, 'Estimated total ', el('strong', { text: fmt.money(total) })),
    el('p', { class: 'small muted' }, 'Submission reference ', el('span', { class: 'mono', text: reference })));
}

const grid = new PagedGrid(document.getElementById('grid'), 'products', {
  keepUrl: true,
  emptyText: 'No products match.',
  onRowClick: row => {
    if (Number(row.available) < 1) { notify('REJECTED', `${row.name} is out of stock.`); return; }
    const item = cart.get(row.product_id) || { id: row.product_id, name: row.name, code: row.code, price: row.price, available: Number(row.available), quantity: 0 };
    item.quantity = Math.min(item.quantity + 1, item.available);
    cart.set(row.product_id, item);
    save();
    renderCart();
  },
});

grid.init().catch(showError);
renderCart();
metaForm(document.getElementById('delivery'), 'ORDER_SUBMIT', {
  values: { country: 'US' },
  submitLabel: 'Place order',
  onSubmit: async delivery => {
    if (!cart.size) { notify('REJECTED', 'Add at least one product first.'); return; }
    const lines = [...cart.values()].map(i => ({ product_id: i.id, quantity: i.quantity }));
    try {
      const result = await api('/api/orders', { method: 'POST', body: { submission_reference: reference, delivery, lines } });
      const order = result.result;
      showResult(result, `Order ${order.OrderID} accepted: ${fmt.money(order.OrderValue)}, status pending.`);
      cart.clear();
      save();
      reference = newReference('web');
      sessionStorage.setItem('cart-reference', reference);
      renderCart();
      grid.reload(false);
      setTimeout(() => { window.location.href = '/orders/' + order.OrderID; }, 1200);
    } catch (error) {
      // Keep the cart and its reference: retrying with the same reference cannot create a duplicate.
      // Field errors are shown under their fields by the form; a message on top would cover those fields.
      if (!error.payload?.fields) showError(error);
      throw error;
    }
  },
}).catch(showError);
