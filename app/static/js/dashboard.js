// The dashboard: one date filter scopes every tile and chart; every figure drills into its records.
import { api, el, fmt, showError } from './common.js';
import { columnChart, rankedBars, segmentedBar, seriesColors } from './charts.js';

const dayInput = document.getElementById('day');
const params = new URLSearchParams(window.location.search);

function ordersLink(filters) {
  return '/orders?' + new URLSearchParams(filters).toString();
}

function delta(now, before, upIsGood, format) {
  const a = Number(now), b = Number(before);
  if (!b && !a) return el('div', { class: 'delta', text: 'No change from a week earlier' });
  const change = a - b;
  const pct = b ? Math.round((change / b) * 100) : null;
  const good = upIsGood ? change > 0 : change < 0;
  const text = (change > 0 ? '▲ +' : change < 0 ? '▼ ' : '') + format(change) + (pct !== null ? ` (${pct > 0 ? '+' : ''}${pct}%)` : '') + ' vs a week earlier';
  return el('div', { class: 'delta' + (good ? ' up-good' : ''), text: change === 0 ? 'Same as a week earlier' : text });
}

function tile(label, value, href, extra) {
  return el('a', { class: 'tile', href }, el('div', { class: 'label', text: label }), el('div', { class: 'value', text: value }), extra,
    el('div', { class: 'drill', text: 'View records →' }));
}

async function load(day) {
  document.body.classList.add('loading');
  try {
    const d = await api('/api/dashboard' + (day ? '?date=' + day : ''));
    day = d.day;
    dayInput.value = day;
    // Days after today (UTC) have no orders yet.
    document.querySelector('[data-shift="1"]').disabled = day >= new Date().toISOString().slice(0, 10);
    const url = new URL(window.location.href);
    url.searchParams.set('date', day);
    window.history.replaceState(null, '', url);
    document.getElementById('as-of').textContent = 'Live data as of ' + fmt.datetime(d.as_of) + ' UTC';
    const on = { submitted_from: day, submitted_to: day };
    const shipped = { dispatched_from: day, dispatched_to: day };
    const avg = Number(d.placed.orders) ? Number(d.placed.value) / Number(d.placed.orders) : 0;
    const avgBefore = Number(d.placed_last_week.orders) ? Number(d.placed_last_week.value) / Number(d.placed_last_week.orders) : 0;
    const tiles = [
      tile('Orders placed', fmt.int(d.placed.orders), ordersLink(on), delta(d.placed.orders, d.placed_last_week.orders, true, fmt.int)),
      tile('Order value placed', fmt.compactMoney(d.placed.value), ordersLink(on), delta(d.placed.value, d.placed_last_week.value, true, fmt.compactMoney)),
      tile('Average order value', fmt.money(avg), ordersLink(on), delta(avg, avgBefore, true, fmt.money)),
      tile('Orders shipped', fmt.int(d.shipped.orders), ordersLink(shipped), delta(d.shipped.orders, d.shipped_last_week.orders, true, fmt.int)),
      tile('Shipped revenue', fmt.compactMoney(d.shipped.value), ordersLink(shipped), el('div', { class: 'delta', text: 'Profit ' + fmt.compactMoney(d.shipped.profit) })),
      tile('Orders cancelled', fmt.int(d.cancelled.orders), ordersLink({ status: 'CANCELLED', cancelled_from: day, cancelled_to: day }),
        delta(d.cancelled.orders, d.cancelled_last_week.orders, false, fmt.int)),
      ...d.open_orders.map(o => tile(o.name + ' now', fmt.int(o.orders), ordersLink({ status: o.status }), el('div', { class: 'delta', text: 'Open orders waiting on staff' }))),
      tile('Low-stock products', fmt.int(d.low_stock), '/products?low_stock=1', el('div', { class: 'delta', text: 'At or below their threshold now' })),
    ];
    document.getElementById('tiles').replaceChildren(...tiles);

    columnChart(document.getElementById('trend'), d.trend.map(t => ({
      key: t.day, value: Number(t.orders), label: t.day, short: t.day.slice(5), detail: fmt.money(t.value) + ' placed',
    })), { format: fmt.int, tickFormat: v => fmt.int(Math.round(v)), selected: day, valueName: 'Orders placed', onSelect: load });

    const pretty = new Date(day + 'T00:00:00Z').toLocaleDateString('en-US', { timeZone: 'UTC', month: 'short', day: 'numeric', year: 'numeric' });
    document.getElementById('category-title').textContent = 'Order value by category, ' + pretty;
    rankedBars(document.getElementById('categories'), d.categories.map(c => ({
      key: c.code, label: c.name, value: Number(c.value), detail: fmt.int(c.units) + ' units',
    })), { format: fmt.money, valueName: 'Order value', href: c => ordersLink({ ...on, category: c.key }) });
    document.getElementById('region-title').textContent = 'Top states by order value, ' + pretty;
    rankedBars(document.getElementById('regions'), d.regions.map(r => ({
      key: r.code, label: r.name, value: Number(r.value), detail: fmt.int(r.orders) + ' orders',
    })), { format: fmt.money, valueName: 'Order value', href: r => ordersLink({ ...on, region: r.key }) });

    document.getElementById('status-title').textContent = 'Orders placed on ' + pretty + ' by current status';
    const palette = seriesColors();
    const order = ['PENDING', 'READY_TO_SHIP', 'SHIPPED', 'CANCELLED'];
    const colors = {}, onFill = {};
    d.by_status.forEach(s => {
      const slot = order.indexOf(s.status);
      colors[s.status] = palette[slot >= 0 ? slot : 0];
      // Labels inside fills are white, except near-black on the light-mode yellow.
      onFill[s.status] = s.status === 'CANCELLED' && !matchMedia('(prefers-color-scheme: dark)').matches ? '#0b0b0b' : '#ffffff';
    });
    segmentedBar(document.getElementById('statuses'), d.by_status.map(s => ({ key: s.status, label: s.name, value: Number(s.orders) })),
      { colors, onFill, format: fmt.int, href: s => ordersLink({ ...on, status: s.key }) });
  } catch (error) {
    showError(error);
  } finally {
    document.body.classList.remove('loading');
  }
}

function shift(days) {
  if (days === 0) { load(null); return; }
  const base = new Date((dayInput.value || new Date().toISOString().slice(0, 10)) + 'T00:00:00Z');
  base.setUTCDate(base.getUTCDate() + days);
  load(base.toISOString().slice(0, 10));
}

document.querySelectorAll('[data-shift]').forEach(b => b.addEventListener('click', () => shift(Number(b.dataset.shift))));
document.getElementById('refresh').addEventListener('click', () => load(dayInput.value));
dayInput.addEventListener('change', () => load(dayInput.value));
load(params.get('date'));
