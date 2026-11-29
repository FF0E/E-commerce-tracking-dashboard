// A read-only view of the metadata tables: what each role can touch, the coded domains, the workflow,
// the forms, the error taxonomy, the audited tables, and the schema version history.
import { api, el, showError } from './common.js';

function table(rows, columns, labels) {
  if (!rows.length) return el('p', { class: 'muted', text: 'No rows.' });
  // Long texts (messages, caller actions, descriptions) wrap, so they are not cut off at the card's edge.
  return el('div', { class: 'table-view wrap', style: { maxHeight: '70vh' } }, el('table', {},
    el('thead', {}, el('tr', {}, (labels || columns).map(c => el('th', { text: c })))),
    el('tbody', {}, rows.map(r => el('tr', {}, columns.map(c => el('td', { text: r[c] === null || r[c] === undefined ? '' : String(r[c]) })))))));
}

function grouped(rows, key, render) {
  const select = el('select');
  const holder = el('div');
  const groups = [...new Set(rows.map(r => r[key]))];
  for (const g of groups) select.append(el('option', { value: g, text: g }));
  const draw = () => holder.replaceChildren(render(rows.filter(r => r[key] === select.value)));
  select.addEventListener('change', draw);
  draw();
  return el('div', {}, el('div', { class: 'filters' }, el('label', {}, key, select)), holder);
}

async function init() {
  const d = await api('/api/metadata');
  const views = {
    'What each role can touch': () => el('div', {},
      el('p', { class: 'muted' }, 'Entitlements are rows, so one query answers this: ',
        el('code', { text: 'SELECT AssetType, AssetName FROM RoleEntitlement WHERE RoleCode = ?' })),
      grouped(d.entitlements, 'RoleCode', rows => table(rows, ['AssetType', 'AssetName', 'Description']))),
    'Indicator values': () => grouped(d.indicators, 'LookupName', rows => table(rows, ['Code', 'Description', 'DisplayOrder', 'IsActive'])),
    'Order workflow': () => el('div', {},
      el('p', { class: 'muted', text: 'Statuses with no outgoing transition are final. A trigger rejects any status change that is not listed here.' }),
      table(d.workflow, ['FromStatus', 'ActionCode', 'ToStatus', 'RoleCode', 'ActionLabel', 'FormCode', 'IsActive'])),
    'Forms': () => grouped(d.forms, 'FormCode', rows => table(rows, ['FieldName', 'FieldLabel', 'InputType', 'IndicatorName', 'IsRequired', 'IsReadOnly',
      'MaxLength', 'MinimumValue', 'MaximumValue', 'ShowWhenField', 'ShowWhenValue', 'IsActive'])),
    'Error catalog': () => el('div', {},
      el('p', { class: 'muted', text: 'WARNING: completed with a note. RETRYABLE: temporary, retry with the same reference. REJECTED: fix the request. CRITICAL: stop and alert.' }),
      table(d.errors, ['ErrorCode', 'ErrorClass', 'HttpStatus', 'UserMessage', 'CallerAction'])),
    'Audited tables': () => table(d.audited, ['TableName', 'RootEntity', 'RootKeyColumn', 'IsActive']),
    'Schema version': () => table(d.version, ['VersionTag', 'CommitSHA', 'AppliedAt', 'Description']),
  };
  const tabs = document.getElementById('tabs');
  const panel = document.getElementById('panel');
  for (const name of Object.keys(views)) {
    const button = el('button', { type: 'button', text: name, 'aria-pressed': 'false', onclick: () => {
      tabs.querySelectorAll('button').forEach(b => { b.classList.remove('active'); b.setAttribute('aria-pressed', 'false'); });
      button.classList.add('active');
      button.setAttribute('aria-pressed', 'true');  // the selected tab is announced, not only colored
      panel.replaceChildren(views[name]());
    } });
    tabs.append(button);
  }
  tabs.querySelector('button').click();
}

init().catch(showError);
