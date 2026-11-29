// Products and stock. Buttons appear only when the role holds the matching procedure entitlement.
import { api, el, fmt, lookupLabel, newReference, showError, showResult } from './common.js';
import { PagedGrid } from './grid.js';
import { formDialog } from './forms.js';

const detail = document.getElementById('detail');
let grid;

function facts(pairs) {
  return el('dl', { class: 'facts' }, pairs.flatMap(([k, v]) => [el('dt', { text: k }), el('dd', {}, v)]));
}

async function show(productId) {
  try {
    const d = await api('/api/products/' + productId);
    const p = d.product;
    const low = p.IsActive && p.AvailableQuantity <= p.LowStockThreshold;
    const buttons = el('div', { class: 'actions' });
    if (d.can_edit) buttons.append(el('button', { type: 'button', text: 'Edit product', onclick: () => formDialog('Edit ' + p.ProductCode, 'PRODUCT_EDIT', {
      values: { product_name: p.ProductName, category: p.CategoryCode, unit_price: p.CurrentUnitPrice, unit_cost: p.CurrentUnitCost,
                low_stock_threshold: p.LowStockThreshold, is_active: String(p.IsActive) },
      onSubmit: async data => { const r = await api('/api/products/' + productId, { method: 'POST', body: data }); showResult(r, 'Product saved.'); show(productId); grid.reload(false); },
    }).catch(showError) }));
    if (d.can_adjust) buttons.append(el('button', { type: 'button', class: 'primary', text: 'Adjust stock', onclick: () => formDialog('Adjust stock · ' + p.ProductCode, 'STOCK_ADJUST', {
      values: { adjustment_reference: newReference('adj') },
      onSubmit: async data => {
        const r = await api(`/api/products/${productId}/stock-adjustments`, { method: 'POST', body: data });
        showResult(r, `Stock changed from ${r.result.BeforeQuantity} to ${r.result.AfterQuantity}.`);
        show(productId); grid.reload(false);
      },
    }).catch(showError) }));
    detail.replaceChildren(el('h2', { text: p.ProductName }), facts([
      ['Code', el('span', { class: 'mono', text: p.ProductCode })],
      ['Category', await lookupLabel('PRODUCT_CATEGORY', p.CategoryCode)],
      ['Price', fmt.money(p.CurrentUnitPrice)],
      ['Cost', fmt.money(p.CurrentUnitCost)],
      ['Available', el('span', {}, fmt.int(p.AvailableQuantity), low ? el('strong', { text: '  ⚠ Low stock' }) : '')],
      ['Low-stock threshold', fmt.int(p.LowStockThreshold)],
      ['Status', p.IsActive ? 'Active' : 'Inactive'],
    ]), buttons, el('h3', { text: 'Recent stock adjustments' }),
    d.adjustments.length ? el('table', {}, el('thead', {}, el('tr', {}, ['When (UTC)', 'Change', 'After', 'Reason', 'By']
      .map(h => el('th', { class: ['Change', 'After'].includes(h) ? 'num' : null, text: h })))),
      el('tbody', {}, d.adjustments.map(a => el('tr', {}, el('td', { text: fmt.datetime(a.AdjustedAt) }), el('td', { class: 'num', text: (a.QuantityChange > 0 ? '+' : '') + a.QuantityChange }),
        el('td', { class: 'num', text: a.AfterQuantity }), el('td', { text: a.Reason }), el('td', { text: a.LoginName })))))
      : el('p', { class: 'muted', text: 'No adjustments yet.' }));
    detail.scrollIntoView({ block: 'nearest', behavior: 'smooth' });  // matters when the panel sits under the grid
  } catch (error) { showError(error); }
}

async function init() {
  const me = await api('/api/me');
  if (me.entitlements.includes('PROCEDURE:sp_create_product')) {
    const button = document.getElementById('new-product');
    button.hidden = false;
    button.addEventListener('click', () => formDialog('New product', 'PRODUCT_CREATE', {
      submitLabel: 'Create product',
      onSubmit: async data => {
        const r = await api('/api/products', { method: 'POST', body: data });
        showResult(r, `Product ${data.product_code} created with zero stock.`);
        grid.reload(false); show(r.result.ProductID);
      },
    }).catch(showError));
  }
  grid = new PagedGrid(document.getElementById('grid'), 'products', { onRowClick: row => show(row.product_id) });
  await grid.init();
}

init().catch(showError);
