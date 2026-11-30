// One order: its facts, lines, shipment, status timeline, audit events, and the workflow actions
// that WorkflowTransition allows for its current status and the signed-in role.
import { api, el, fmt, lookupLabel, pageData, showError, showResult, statusBadge } from './common.js';
import { formDialog } from './forms.js';

const id = pageData('order');

function facts(pairs) {
  return el('dl', { class: 'facts' }, pairs.filter(p => p[1] !== null && p[1] !== undefined && p[1] !== '').flatMap(([k, v]) => [el('dt', { text: k }), el('dd', {}, v)]));
}

async function run(action) {
  const send = async inputs => {
    const result = await api(`/api/orders/${id}/actions/${action.action}`, { method: 'POST', body: { inputs } });
    showResult(result, `${action.label}: order ${id} is now ${result.result.StatusCode.replaceAll('_', ' ').toLowerCase()}.`);
    load();
  };
  if (action.form) {
    await formDialog(action.label + ' · order ' + id, action.form, { submitLabel: action.label, onSubmit: send });
  } else if (window.confirm(`${action.label} for order ${id}?`)) {
    try { await send({}); } catch (error) { showError(error); }
  }
}

async function load() {
  try {
    const d = await api('/api/orders/' + id);
    const o = d.order;
    document.getElementById('order-intro').replaceChildren(statusBadge(o.StatusCode, o.StatusName), `  · submitted ${fmt.datetime(o.SubmittedAt)} UTC`);
    const region = o.Region ? await lookupLabel('REGION_' + o.Country, o.Region) : '';
    const country = await lookupLabel('COUNTRY', o.Country);
    document.getElementById('summary').replaceChildren(el('h2', { text: 'Order ' + o.OrderID }), facts([
      ['Status', statusBadge(o.StatusCode, o.StatusName)],
      ['Customer', o.CustomerName],
      ['Submission reference', el('span', { class: 'mono', text: o.SubmissionReference })],
      ['Deliver to', [o.RecipientName, o.StreetAddress, `${o.City}, ${region} ${o.PostalCode}`, country].join(' · ')],
      ['Merchandise value', fmt.money(d.totals.value)],
      ['Cost', d.totals.cost !== undefined ? fmt.money(d.totals.cost) : null],
      ['Profit', d.totals.profit !== undefined ? fmt.money(d.totals.profit) : null],
      ['Cancelled', o.CancelledAt ? `${fmt.datetime(o.CancelledAt)} UTC · ${o.CancellationReason}` : null],
    ]));
    const showCost = d.lines.length && d.lines[0].AcceptedUnitCost !== undefined;
    const numeric = new Set(['Qty', 'Accepted price', 'Accepted cost', 'Line value']);
    document.getElementById('lines').replaceChildren(el('table', {},
      el('thead', {}, el('tr', {}, ['#', 'Product', 'Qty', 'Accepted price', showCost ? 'Accepted cost' : null, 'Line value'].filter(Boolean)
        .map(h => el('th', { class: numeric.has(h) ? 'num' : null, text: h })))),
      el('tbody', {}, d.lines.map(l => el('tr', {}, el('td', { text: l.LineNumber }), el('td', {}, el('span', { class: 'mono', text: l.ProductCode }), ' ', l.ProductName),
        el('td', { class: 'num', text: l.Quantity }), el('td', { class: 'num', text: fmt.money(l.AcceptedUnitPrice) }),
        showCost ? el('td', { class: 'num', text: fmt.money(l.AcceptedUnitCost) }) : null, el('td', { class: 'num', text: fmt.money(l.LineValue) }))))));
    const s = d.shipment;
    document.getElementById('shipment').replaceChildren(el('h2', { text: 'Shipment' }), s
      ? facts([['Carrier', s.CarrierName], ['Tracking number', el('span', { class: 'mono', text: s.TrackingNumber })], ['Dispatched', fmt.datetime(s.DispatchedAt) + ' UTC']])
      : el('p', { class: 'muted', text: o.StatusCode === 'CANCELLED' ? 'Not dispatched. The order was cancelled.' : 'Not dispatched yet.' }));
    const actions = document.getElementById('actions');
    // Cancelling is not the usual next step, so it does not get the main button style.
    actions.replaceChildren(...d.actions.map(a => el('button', { type: 'button', class: a.to_status === 'CANCELLED' ? null : 'primary', text: a.label,
      onclick: () => run(a).catch(showError) })));
    if (!d.actions.length) actions.append(el('p', { class: 'muted', text: 'No actions are available for this status and role.' }));
    document.getElementById('timeline').replaceChildren(el('table', {}, el('tbody', {}, d.timeline.map(t =>
      el('tr', {}, el('td', { text: fmt.datetime(t.ChangedAt) + ' UTC' }), el('td', {}, statusBadge(t.StatusCode, t.StatusName)))))));
    if (d.events.length) {
      document.getElementById('events-card').hidden = false;
      if (d.can_audit) {
        const link = document.getElementById('audit-link');
        link.href = '/audit?entity=Order&record_id=' + id;
        link.hidden = false;
      }
      document.getElementById('events').replaceChildren(el('div', { class: 'table-view', style: { maxHeight: '520px' } }, el('table', { class: 'events-table' },
        el('thead', {}, el('tr', {}, ['When (UTC)', 'Change', 'By', 'Source', 'Reason'].map(h => el('th', { text: h })))),
        el('tbody', {}, d.events.map(e => el('tr', {}, el('td', { text: fmt.datetime(e.EventTime) }),
          el('td', {}, el('strong', { text: `${e.TableName}.${e.Attribute}` }), el('div', { class: 'small muted value-cell', text: `${e.OldValue ?? '(new)'} → ${e.NewValue ?? '(none)'}` })),
          el('td', {}, e.ChangedBy, el('div', { class: 'small muted', text: e.ActingSystem })),
          el('td', { text: e.ChangeSource }), el('td', { class: 'small', text: e.ChangeReason || '' })))))));
    }
  } catch (error) {
    const layout = document.querySelector('#page .split');
    const summary = document.getElementById('summary');
    if (layout && summary && !summary.childElementCount) {
      // Nothing has loaded (for example, an order that is not found): say so in place of the empty cards.
      const p = error.payload || {};
      document.getElementById('order-intro').hidden = true;
      layout.replaceWith(el('div', { class: 'card' },
        el('p', {}, el('strong', { text: p.message || 'Could not load this order.' })),
        p.action ? el('p', { class: 'muted', text: p.action }) : null,
        p.reference ? el('p', { class: 'small muted', text: 'Reference ' + p.reference }) : null,
        el('p', {}, el('a', { href: '/orders', text: 'Back to orders' }))));
    } else {
      showError(error);  // a reload after an action failed; the order shown so far stays on the page
    }
  }
}

load();
