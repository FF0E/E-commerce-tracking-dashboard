// The audit trail. The grid is a thin layer over v_audit_grid; the record view shows the two views
// from the temporal-tables design: a timeline for people and an as-of snapshot for proof.
import { api, el, fmt, lookup, showError } from './common.js';
import { PagedGrid } from './grid.js';

const recordCard = document.getElementById('record');
const params = new URLSearchParams(window.location.search);
const METADATA = new Set(['HistoryID', 'PrevHistoryID', 'ValidFrom', 'ValidTo', 'ChangeType', 'ChangedByAccountID', 'ActingSystem', 'ChangeSource', 'CorrelationID', 'ChangeReason']);

function sentence(e) {
  const who = `${e.ChangedBy} through ${e.ActingSystem} (${e.ChangeSource})`;
  if (e.ChangeType === 'DELETE') return `${who} deleted ${e.TableName} ${e.RecordKey}`;
  if (e.OldValue === null) return `${who} set ${e.Attribute} of ${e.TableName} ${e.RecordKey} to ${e.NewValue}`;
  return `${who} changed ${e.Attribute} of ${e.TableName} ${e.RecordKey} from ${e.OldValue} to ${e.NewValue ?? '(none)'}`;
}

async function snapshot(entity, id, asOf) {
  return (await api(`/api/audit/snapshot?entity=${encodeURIComponent(entity)}&id=${encodeURIComponent(id)}&as_of=${encodeURIComponent(asOf)}`)).tables;
}

// Rows are matched across two moments by their table's primary key, which the snapshot API returns.
function versionKey(table, key, row) {
  return table + ' ' + key.map(k => row[k]).join(':');
}

function renderSnapshot(tables, holder) {
  const blocks = [];
  for (const [table, { rows }] of Object.entries(tables)) {
    blocks.push(el('h3', { text: `${table} (${rows.length} version${rows.length === 1 ? '' : 's'} valid at that moment)` }));
    if (!rows.length) { blocks.push(el('p', { class: 'muted', text: 'No version of this table was valid at that moment.' })); continue; }
    const fields = Object.keys(rows[0]).filter(k => !METADATA.has(k));
    blocks.push(el('div', { class: 'table-view' }, el('table', {},
      el('thead', {}, el('tr', {}, [...fields, 'Valid from', 'Valid to', 'By'].map(f => el('th', { text: f })))),
      el('tbody', {}, rows.map(r => el('tr', {}, [...fields.map(f => r[f]), fmt.datetime(r.ValidFrom), r.ValidTo ? fmt.datetime(r.ValidTo) : 'current', r.ChangeSource]
        .map(v => el('td', { class: 'value-cell', text: v ?? '' }))))))));
  }
  holder.replaceChildren(...blocks);
}

function diff(before, after) {
  const changes = [];
  for (const table of new Set([...Object.keys(before), ...Object.keys(after)])) {
    const key = (after[table] || before[table]).key;
    const index = part => new Map((part?.rows || []).map(r => [versionKey(table, key, r), r]));
    const a = index(before[table]), b = index(after[table]);
    for (const key of new Set([...a.keys(), ...b.keys()])) {
      const x = a.get(key), y = b.get(key);
      if (!x) { changes.push([key, '(record)', '(did not exist)', 'created']); continue; }
      if (!y) { changes.push([key, '(record)', 'existed', '(no longer exists)']); continue; }
      for (const f of Object.keys(y)) if (!METADATA.has(f) && String(x[f] ?? '') !== String(y[f] ?? '')) changes.push([key, f, x[f] ?? '(none)', y[f] ?? '(none)']);
    }
  }
  return changes;
}

async function openRecord(entity, id, at) {
  recordCard.hidden = false;
  recordCard.replaceChildren(el('p', { class: 'muted', text: 'Loading…' }));
  try {
    const { events } = await api(`/api/audit/record?entity=${encodeURIComponent(entity)}&id=${encodeURIComponent(id)}`);
    const title = el('div', { class: 'card-head' }, el('h2', { text: `${entity} ${id}` }), el('button', { type: 'button', class: 'link', text: 'Close', onclick: () => { recordCard.hidden = true; } }));
    if (!events.length) {
      recordCard.replaceChildren(title, el('p', { class: 'empty', text: `No changes found for ${entity} ${id}.` }));
      return;
    }
    const latest = events[events.length - 1].EventTime;
    let precise = at || latest;
    const timeline = el('table', {}, el('tbody', {}, events.map(e => {
      const row = el('tr', { class: 'selectable', title: 'Show the snapshot right after this change' },
        el('td', { class: 'small', text: fmt.datetime(e.EventTime) + ' UTC' }),
        el('td', {}, sentence(e), e.ChangeReason ? el('div', { class: 'small muted', text: 'Reason: ' + e.ChangeReason }) : null));
      const pick = () => { precise = e.EventTime; asOf.value = e.EventTime.slice(0, 19).replace(' ', 'T'); showSnap(); };
      row.addEventListener('click', pick);
      row.tabIndex = 0;  // reachable with Tab, opened with Enter or Space, like the grid rows
      row.addEventListener('keydown', k => { if (k.key === 'Enter' || k.key === ' ') { k.preventDefault(); pick(); } });
      return row;
    })));
    const asOf = el('input', { type: 'datetime-local', step: 1, value: precise.slice(0, 19).replace(' ', 'T') });
    // The field holds whole seconds, so the default is the first change rounded up to the next second: the record as it was created.
    const created = new Date(events[0].EventTime.slice(0, 19).replace(' ', 'T') + 'Z');
    created.setUTCSeconds(created.getUTCSeconds() + 1);
    const compareTo = el('input', { type: 'datetime-local', step: 1, value: created.toISOString().slice(0, 19) });
    asOf.addEventListener('input', () => { precise = null; });
    const snapHolder = el('div');
    const diffHolder = el('div');
    async function showSnap() {
      try { renderSnapshot(await snapshot(entity, id, precise || asOf.value), snapHolder); } catch (error) { showError(error); }
    }
    async function showDiff() {
      try {
        const [a, b] = await Promise.all([snapshot(entity, id, compareTo.value), snapshot(entity, id, precise || asOf.value)]);
        const changes = diff(a, b);
        diffHolder.replaceChildren(changes.length ? el('table', {}, el('thead', {}, el('tr', {}, ['Record', 'Field', 'Before', 'After'].map(h => el('th', { text: h })))),
          el('tbody', {}, changes.map(c => el('tr', {}, c.map(v => el('td', { class: 'value-cell', text: v }))))))
          : el('p', { class: 'muted', text: 'Nothing differs between those two moments.' }));
      } catch (error) { showError(error); }
    }
    const tableCount = new Set(events.map(e => e.TableName)).size;
    recordCard.replaceChildren(title,
      el('p', { class: 'muted small', text: `${events.length} attribute change${events.length === 1 ? '' : 's'} across ${tableCount} table${tableCount === 1 ? '' : 's'}. `
        + 'Select a change to see the record right after it.' }),
      el('div', { class: 'cards two' },
        el('div', {}, el('h3', { text: 'Timeline: what happened' }), el('div', { class: 'table-view wrap', style: { maxHeight: '420px' } }, timeline)),
        el('div', {}, el('h3', { text: 'Snapshot: what it looked like' }),
          el('div', { class: 'filters' }, el('label', {}, 'As of (UTC)', asOf), el('button', { type: 'button', class: 'primary', text: 'Show snapshot', onclick: showSnap })),
          snapHolder,
          el('h3', { text: 'Compare two moments' }),
          el('div', { class: 'filters' }, el('label', {}, 'Earlier moment (UTC)', compareTo), el('button', { type: 'button', text: 'Show differences', onclick: showDiff })),
          diffHolder)));
    showSnap();
  } catch (error) { showError(error); }
}

async function init() {
  const entitySelect = document.getElementById('lookup-entity');
  for (const v of await lookup('AUDIT_ENTITY')) entitySelect.append(el('option', { value: v.code, text: v.description }));
  document.getElementById('lookup').addEventListener('submit', e => {
    e.preventDefault();
    openRecord(entitySelect.value, document.getElementById('lookup-id').value.trim());
  });
  // Without filters in the URL, start with today's changes made through the application, rather than
  // the whole history (which also holds the bulk backfill and build rows).
  const hasFilters = [...params.keys()].length > 0;
  const today = new Date().toISOString().slice(0, 10);
  const grid = new PagedGrid(document.getElementById('grid'), 'audit', {
    initialFilters: hasFilters ? undefined : { from: today, to: today, source: 'UI' },
    emptyText: 'No changes found for these filters. Widen the date range or clear a filter.',
    onRowClick: row => openRecord(row.root_entity, row.root_id, row.event_time),
  });
  await grid.init();
  if (params.get('entity') && params.get('record_id')) {
    entitySelect.value = params.get('entity');
    document.getElementById('lookup-id').value = params.get('record_id');
    openRecord(params.get('entity'), params.get('record_id'));
  }
}

init().catch(showError);
