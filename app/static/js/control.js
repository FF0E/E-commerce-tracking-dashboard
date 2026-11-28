// The Control page: query plans, refused direct writes, and a refused workflow action, each shown with
// the database's own answer.
import { api, el, showError } from './common.js';

const planSelect = document.getElementById('plan-select');
const line = (label, value) => el('p', { class: 'small' }, el('strong', { text: label + ': ' }), value === null || value === undefined ? '' : String(value));

async function run(holder, request, render) {
  holder.replaceChildren(el('p', { class: 'muted', text: 'Running…' }));
  try {
    holder.replaceChildren(...render(await request()));
  } catch (error) {
    holder.replaceChildren();
    showError(error);
  }
}

// The audit view plans repeat a long CASE expression; the access paths are the lines that read a table (by an
// index or a scan) or window it, each with its estimated and, after EXPLAIN ANALYZE, actual rows.
function accessLine(text) {
  const estimated = /\(cost=[^)]*rows=([\d.e+]+)\)/.exec(text);
  const actual = /\(actual time=[^)]*rows=([\d.e+]+) loops=(\d+)\)/.exec(text);
  let step = text.replace(/\s+\(cost=.*$/, '').replace(/^-> /, '');
  if (step.length > 150) step = step.slice(0, 150) + ' …';
  const rows = [estimated ? 'estimated rows ' + estimated[1] : null,
    actual ? 'actual rows ' + actual[1] + (actual[2] === '1' ? '' : ' per loop, ' + actual[2] + ' loops') : null].filter(Boolean);
  return rows.length ? step + '   [' + rows.join(', ') + ']' : step;
}
const accessPaths = tree => [...new Set(tree.split('\n').map(l => l.trim())
  .filter(l => /\b(using|scan on|Window aggregate)\b/.test(l)).map(accessLine))];
const shorten = tree => tree.split('\n').map(l => l.length > 220 ? l.slice(0, 220) + ' …' : l).join('\n');

document.getElementById('plan-form').addEventListener('submit', event => {
  event.preventDefault();
  run(document.getElementById('plan'), () => api('/api/control/plan', { method: 'POST', body: { plan: planSelect.value } }), r => [
    line('Index the design expects', r.index),
    line(r.analyzed ? 'Ran with EXPLAIN ANALYZE in' : 'Planned with EXPLAIN, not run, in', r.elapsed_ms + ' ms'),
    el('p', { class: 'small' }, el('strong', { text: 'Access paths in the plan' })),
    el('pre', { class: 'plan', text: accessPaths(r.tree).join('\n') }),
    el('details', { open: true }, el('summary', { text: 'Full plan, with estimated and actual rows and times' }),
      el('pre', { class: 'plan', text: shorten(r.tree) })),
    el('details', {}, el('summary', { text: 'Statement and parameters' }),
      el('pre', { class: 'plan', text: r.sql }), line('Parameters', r.params.join(', ') || 'none')),
  ]);
});

document.getElementById('writes-button').addEventListener('click', () => {
  run(document.getElementById('writes'), () => api('/api/control/direct-writes', { method: 'POST', body: {} }), r => [
    ...r.attempts.map(a => el('div', { class: 'check' },
      el('p', {}, el('strong', { text: a.label })),
      el('pre', { class: 'plan', text: a.sql.replace('%s', a.params[0]) }),
      line(a.refused ? 'Refused by MySQL, error ' + a.errno : 'NOT refused (rolled back)', a.message))),
    line('Product ' + r.product_id + ' price before and after', r.price_before + ' and ' + r.price_after),
    line('Its history versions before and after', r.versions_before + ' and ' + r.versions_after),
  ]);
});

document.getElementById('action-form').addEventListener('submit', event => {
  event.preventDefault();
  const order = Number(document.getElementById('action-order').value);
  run(document.getElementById('action'), () => api('/api/control/unentitled-action', { method: 'POST', body: { order_id: order } }), r => [
    line('Called', `sp_order_action for order ${r.order_id}, action ${r.action}, as role ${r.role}`),
    line('Database answer', r.refused ? `refused with ${r.code}: ${r.error.message}` : 'NOT refused'),
    line('Order status before and after', r.status_before + ' and ' + r.status_after),
    line('Recorded in rejected operations', r.rejection ? `${r.rejection.OperationName}, ${r.rejection.ErrorCode}, reference ${r.rejection.ContextReference}` : 'no'),
  ]);
});

api('/api/control').then(d => {
  for (const p of d.plans) planSelect.append(el('option', { value: p.key, text: p.title }));
  if (d.pending_order) document.getElementById('action-order').value = d.pending_order;
}).catch(showError);
