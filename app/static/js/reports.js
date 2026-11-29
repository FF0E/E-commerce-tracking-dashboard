// Warehouse status, the intraday sweep button, Power BI style reports, and RQ-03 from the ODS.
import { api, el, fmt, notify, showError } from './common.js';
import { lineChart, seriesColors } from './charts.js';

function simpleTable(columns, rows, numeric = []) {
  if (!rows.length) return el('p', { class: 'muted', text: 'No rows.' });
  return el('div', { class: 'table-view', style: { maxHeight: '420px' } }, el('table', {},
    el('thead', {}, el('tr', {}, columns.map((c, i) => el('th', { class: numeric.includes(i) ? 'num' : '', text: c })))),
    el('tbody', {}, rows.map(r => el('tr', {}, r.map((v, i) => el('td', { class: numeric.includes(i) ? 'num' : '', text: v ?? '' })))))));
}

async function loadWarehouse() {
  const holder = document.getElementById('warehouse');
  const s = await api('/api/warehouse/status');
  const button = el('button', { type: 'button', class: 'primary', text: 'Run intraday sweep now' });
  button.addEventListener('click', async () => {
    button.disabled = true;
    button.textContent = 'Sweeping…';
    try {
      const r = await api('/api/warehouse/sweep', { method: 'POST', body: {} });
      const total = Object.values(r.sweep.extracted).reduce((a, b) => a + b, 0);
      notify(r.sweep.reconciliation === 'MATCH' ? 'ok' : 'WARNING', `Sweep ${r.sweep.sweep_id} loaded ${fmt.int(total)} changed rows in ${r.sweep.seconds} s.`,
        'Reconciliation with the operational database: ' + r.sweep.reconciliation);
      await loadAll();
    } catch (error) {
      showError(error);
      await loadAll();  // the failed sweep is listed with its reason
    } finally { button.disabled = false; button.textContent = 'Run intraday sweep now'; }
  });
  const sweeps = () => el('div', {}, el('h3', { text: 'Recent sweeps' }), simpleTable(['Sweep', 'Started (UTC)', 'Status', 'By', 'Rows', 'Reconciliation', 'Seconds'],
    s.sweeps.map(r => [r[0], fmt.datetime(r[1]), r[2], r[3], fmt.int(r[4]), r[2] === 'FAILED' ? 'Failed: ' + (r[7] || 'see the sweep log') : r[5], r[6]]),
    [0, 4, 6]));
  if (!s.ready) {
    holder.replaceChildren(el('div', { class: 'card-head' }, el('h2', { text: 'Warehouse' }), button), el('p', { class: 'muted', text: s.message }),
      s.sweeps ? sweeps() : '');
    return false;
  }
  holder.replaceChildren(
    el('div', { class: 'card-head' }, el('h2', { text: 'Warehouse and intraday sweeps' }), button),
    el('p', { class: 'muted' }, `Reporting data as of ${fmt.datetime(s.refresh?.data_as_of)} UTC (sweep ${s.refresh?.sweep_id}). `,
      `Core: ${fmt.int(s.core.orders)} orders, ${fmt.int(s.core.order_lines)} lines, ${fmt.int(s.core.shipments)} shipments. `,
      `Numbers for the current quarter are provisional until it closes.`),
    el('div', { class: 'cards two' }, sweeps(),
      el('div', {}, el('h3', { text: 'Watermarks (newest change already swept)' }), simpleTable(['Source table', 'Watermark (UTC)'],
        s.watermarks.map(r => [r[0], r[1]])))));
  document.getElementById('storage').replaceChildren(simpleTable(['Column', 'Compression', 'Segments'], s.storage, [2]));
  return true;
}

async function loadReports() {
  const q = await api('/api/warehouse/report/quarterly_region');
  document.getElementById('as-of').textContent = q.refresh ? 'Data as of ' + fmt.datetime(q.refresh.data_as_of) + ' UTC' : '';
  const quarters = [...new Set(q.rows.map(r => r[0]))];
  const regions = [...new Set(q.rows.map(r => r[1]))].sort();
  const colors = seriesColors();
  const pick = (metric) => regions.map((region, i) => ({
    name: region, color: colors[i % colors.length],
    values: quarters.map(quarter => Number(q.rows.find(r => r[0] === quarter && r[1] === region)?.[metric] ?? 0)),
  }));
  lineChart(document.getElementById('revenue-chart'), quarters, pick(4), { format: fmt.money, tickFormat: fmt.compactMoney, valueName: 'Revenue by region' });
  lineChart(document.getElementById('profit-chart'), quarters, pick(6), { format: fmt.money, tickFormat: fmt.compactMoney, valueName: 'Profit by region' });
  document.getElementById('quarterly').replaceChildren(simpleTable(['Quarter', 'Region', 'Orders', 'Units', 'Revenue', 'Cost', 'Profit', 'Margin %'],
    q.rows.map(r => [r[0], r[1], fmt.int(r[2]), fmt.int(r[3]), fmt.money(r[4]), fmt.money(r[5]), fmt.money(r[6]), r[7]]), [2, 3, 4, 5, 6, 7]));
  const t = await api('/api/warehouse/report/top_products_last_quarter');
  if (t.rows.length) document.getElementById('top-title').textContent = 'Top products by profit, ' + t.rows[0][0];
  document.getElementById('top-products').replaceChildren(simpleTable(['Code', 'Product', 'Units', 'Revenue', 'Profit'],
    t.rows.map(r => [r[1], r[2], fmt.int(r[4]), fmt.money(r[5]), fmt.money(r[6])]), [2, 3, 4]));
}

async function loadAll() {
  try {
    if (await loadWarehouse()) await loadReports();
  } catch (error) { showError(error); }
}

const form = document.getElementById('monthly-form');
const now = new Date();
form.start.value = `${now.getUTCFullYear()}-01-01`;
form.end.value = now.toISOString().slice(0, 10);
form.addEventListener('submit', async e => {
  e.preventDefault();
  const holder = document.getElementById('monthly');
  try {
    const r = await api(`/api/reports/monthly-sales?start=${form.start.value}&end=${form.end.value}`);
    holder.replaceChildren(r.months.length ? simpleTable(['Month', 'Orders', 'Sales', 'Profit'],
      [...r.months.map(m => [m.month, fmt.int(m.orders), fmt.money(m.sales), fmt.money(m.profit)]),
       ['Total', fmt.int(r.total.orders), fmt.money(r.total.sales), fmt.money(r.total.profit)]], [1, 2, 3])
      : el('p', { class: 'muted', text: 'No orders were shipped between these dates.' }));
  } catch (error) {
    holder.replaceChildren();  // the previous result belongs to other dates
    showError(error);
  }
});
form.requestSubmit();
loadAll();
