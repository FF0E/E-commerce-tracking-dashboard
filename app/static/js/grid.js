// A generic server-paged grid. The filter bar and columns come from the grid definition the server
// sends; combo boxes come from the generic lookup endpoint. Rows arrive one page at a time:
// keyset grids fetch the next page when the user scrolls near the bottom, offset grids page by number.
import { api, el, fmt, lookup, lookupAll, showError, statusBadge } from './common.js';

export class PagedGrid {
  constructor(container, key, options = {}) {
    this.container = container;
    this.key = key;
    this.options = options;
    this.rows = [];
    this.cursor = null;
    this.page = 1;
    this.loading = false;
    this.hasMore = false;
    this.requests = 0;
  }

  async init() {
    const { grid } = await api('/api/grids/' + this.key);
    this.def = grid;
    this.columns = grid.columns.filter(c => c.kind !== 'hidden');
    const params = new URLSearchParams(window.location.search);
    this.filterInputs = {};
    const bar = el('form', { class: 'filters', onsubmit: e => { e.preventDefault(); this.reload(true); } });
    for (const f of grid.filters) {
      if (this.options.hideFilters?.includes(f.key)) continue;
      let input;
      if (f.kind === 'select' && f.lookup) {
        input = el('select', { name: f.key, onchange: () => this.reload(true) }, el('option', { value: '', text: 'Any' }));
        for (const v of await lookup(f.lookup)) input.append(el('option', { value: v.code, text: v.description }));
      } else if (f.kind === 'flag') {
        input = el('input', { type: 'checkbox', name: f.key, value: '1', onchange: () => this.reload(true) });
      } else if (f.kind === 'date_from' || f.kind === 'date_to') {
        input = el('input', { type: 'date', name: f.key, onchange: () => this.reload(true) });
      } else {
        input = el('input', { type: f.kind === 'int' ? 'number' : 'text', name: f.key, maxlength: 100, placeholder: f.kind === 'text_prefix' ? 'Starts with…' : '' });
      }
      const initial = this.options.initialFilters?.[f.key] ?? params.get(f.key);
      if (initial !== null && initial !== undefined) {
        if (input.type === 'checkbox') input.checked = initial === '1';
        else input.value = initial;
      }
      this.filterInputs[f.key] = input;
      bar.append(el('label', {}, f.label, input));
    }
    bar.append(el('div', { class: 'actions' }, el('button', { type: 'submit', class: 'primary', text: 'Apply' }),
      el('button', { type: 'button', text: 'Clear', onclick: () => this.clear() })));
    this.meta = el('div', { class: 'grid-meta' }, el('span', { text: 'Loading…' }), el('span'));
    this.body = el('tbody');
    const head = el('tr', {}, this.columns.map(c => el('th', { class: ['money', 'int'].includes(c.kind) ? 'num' : '', text: c.label })));
    this.table = el('table', {}, el('thead', {}, head), this.body);
    this.scroller = el('div', { class: 'grid-scroll' }, this.table);
    this.foot = el('div', { class: 'grid-foot' });
    this.wrap = el('div', { class: 'grid-wrap' }, this.meta, this.scroller, this.foot);
    this.container.replaceChildren(this.options.hideFilterBar ? '' : bar, this.wrap);
    if (this.def.paging === 'keyset') {
      this.scroller.addEventListener('scroll', () => {
        const near = this.scroller.scrollTop + this.scroller.clientHeight > this.scroller.scrollHeight - 300;
        if (near && this.hasMore && !this.loading) this.loadPage();
      });
    }
    await this.reload(false);
  }

  filters() {
    const values = { ...(this.options.fixedFilters || {}) };
    for (const [key, input] of Object.entries(this.filterInputs)) {
      if (input.type === 'checkbox') { if (input.checked) values[key] = '1'; }
      else if (input.value.trim() !== '') values[key] = input.value.trim();
    }
    return values;
  }

  clear() {
    for (const input of Object.values(this.filterInputs)) {
      if (input.type === 'checkbox') input.checked = false; else input.value = '';
    }
    this.reload(true);
  }

  async reload(updateUrl) {
    const filters = this.filters();
    if (updateUrl && !this.options.keepUrl) {
      const url = new URL(window.location.href);
      url.search = new URLSearchParams(filters).toString();
      window.history.replaceState(null, '', url);
    }
    this.cursor = null;
    this.page = 1;
    this.requests = 0;
    // Keep the previous rows visible, dimmed, until the new page arrives: no flash, no layout jump.
    this.wrap.classList.add('loading');
    await this.loadPage(true);
    this.wrap.classList.remove('loading');
    this.loadCount(filters);
  }

  async loadPage(reset = false) {
    this.loading = true;
    const query = new URLSearchParams(this.filters());
    if (this.def.paging === 'keyset' && this.cursor && !reset) query.set('after', this.cursor);
    if (this.def.paging === 'offset') query.set('page', String(this.page));
    try {
      const result = await api(`/api/grids/${this.key}/rows?` + query);
      this.requests += 1;
      if (reset || this.def.paging === 'offset') { this.rows = []; this.body.replaceChildren(); this.scroller.scrollTop = 0; }
      this.rows.push(...result.rows);
      this.cursor = result.next;
      this.hasMore = result.has_more;
      for (const row of result.rows) this.body.append(await this.renderRow(row));
      if (!this.rows.length) {
        this.body.append(el('tr', {}, el('td', { colspan: this.columns.length, class: 'empty', text: this.options.emptyText || 'No rows match these filters.' })));
      }
      this.lastTiming = `page ${this.def.paging === 'offset' ? this.page : this.requests}: ${result.rows.length} rows in ${result.elapsed_ms} ms`;
      this.renderFoot();
      this.updateMeta();
    } catch (error) {
      showError(error);
      this.foot.replaceChildren(el('span', { text: 'Could not load rows. ' + (error.payload?.action || '') }));
    } finally {
      this.loading = false;
    }
  }

  async loadCount(filters) {
    this.total = null;
    this.updateMeta();
    try {
      const result = await api(`/api/grids/${this.key}/count?` + new URLSearchParams(filters));
      this.total = result.count;
      this.totalCapped = result.capped;
      this.updateMeta();
      this.renderFoot();
    } catch (error) { /* the rows are still usable without a total */ }
  }

  updateMeta() {
    const total = this.total === null || this.total === undefined ? '…' : (this.totalCapped ? 'more than ' : '') + fmt.int(this.total);
    const mode = this.def.paging === 'keyset' ? 'keyset paging, loads as you scroll' : 'numbered pages';
    this.meta.children[0].textContent = `Showing ${fmt.int(this.rows.length)} of ${total} · ${mode}`;
    this.meta.children[1].textContent = this.lastTiming ? 'Last request: ' + this.lastTiming : '';
  }

  renderFoot() {
    if (this.def.paging === 'offset') {
      const pages = this.total ? Math.ceil(this.total / this.def.page_size) : null;
      this.foot.replaceChildren(el('div', { class: 'pager' },
        el('button', { type: 'button', text: 'Previous', disabled: this.page <= 1, onclick: () => { this.page -= 1; this.loadPage(); } }),
        el('span', { text: `Page ${this.page}${pages ? ' of ' + fmt.int(pages) : ''}` }),
        el('button', { type: 'button', text: 'Next', disabled: !this.hasMore, onclick: () => { this.page += 1; this.loadPage(); } })));
      return;
    }
    if (this.hasMore) {
      this.foot.replaceChildren(el('button', { type: 'button', text: 'Load more', onclick: () => this.loadPage() }), ' or keep scrolling');
    } else {
      this.foot.textContent = this.rows.length ? 'End of results.' : '';
    }
  }

  async renderRow(row) {
    const tr = el('tr', { class: this.options.onRowClick ? 'selectable' : '' });
    if (this.options.onRowClick) {
      const select = () => {
        this.body.querySelectorAll('tr.selected').forEach(r => r.classList.remove('selected'));
        tr.classList.add('selected');
        this.options.onRowClick(row);
      };
      tr.addEventListener('click', select);
      // Rows can be selected from the keyboard too (Tab to a row, then Enter or Space).
      tr.tabIndex = 0;
      tr.addEventListener('keydown', e => { if (e.target === tr && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); select(); } });
    }
    for (const c of this.columns) tr.append(await this.renderCell(c, row));
    return tr;
  }

  async renderCell(column, row) {
    const value = row[column.key];
    const td = el('td');
    if (column.kind === 'money' || column.kind === 'int') td.className = 'num';
    if (value === null || value === undefined || value === '') return td;
    if (column.kind === 'link') td.append(el('a', { href: column.link.replace('{}', encodeURIComponent(value)), text: String(value) }));
    else if (column.kind === 'datetime') td.textContent = fmt.datetime(value);
    else if (column.kind === 'money') td.textContent = fmt.money(value);
    else if (column.kind === 'int') td.textContent = fmt.int(value);
    else if (column.kind === 'status') td.append(statusBadge(value, row.status_name));
    else if (column.kind === 'flag') td.textContent = Number(value) ? 'Yes' : '';
    else if (column.kind.startsWith('lookup:')) {
      const name = column.kind.slice(7);
      td.textContent = (await lookupAll(name)).find(v => v.code === String(value))?.description ?? value;
    } else if (column.kind === 'value') { td.className = 'value-cell'; td.textContent = value; }
    else td.textContent = value;
    return td;
  }
}
