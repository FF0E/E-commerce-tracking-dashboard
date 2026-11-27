// Shared helpers. Every value from the server is inserted with textContent, never as HTML.

const csrf = document.querySelector('meta[name="csrf-token"]')?.content;

export function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value === null || value === undefined || value === false) continue;
    if (key === 'class') node.className = value;
    // Style objects are applied through the DOM: the Content Security Policy blocks style attributes.
    else if (key === 'style') Object.assign(node.style, value);
    else if (key === 'text') node.textContent = value;
    else if (key.startsWith('on')) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value === true ? '' : value);
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

export class ApiError extends Error {
  constructor(payload, status) {
    super(payload.message || 'Request failed');
    this.payload = payload;
    this.status = status;
  }
}

export async function api(path, { method = 'GET', body } = {}) {
  const options = { method, headers: { Accept: 'application/json' }, credentials: 'same-origin' };
  if (body !== undefined) {
    options.headers['Content-Type'] = 'application/json';
    options.headers['X-CSRFToken'] = csrf;
    options.body = JSON.stringify(body);
  }
  let response;
  try {
    response = await fetch(path, options);
  } catch (error) {
    throw new ApiError({ class: 'RETRYABLE', code: 'unavailable', message: 'The server could not be reached.', action: 'Check your connection and try again.' }, 0);
  }
  const payload = await response.json().catch(() => ({ class: 'CRITICAL', code: 'unexpected', message: 'The server sent an unreadable response.' }));
  if (response.status === 401) {
    window.location.href = '/login?next=' + encodeURIComponent(window.location.pathname + window.location.search);
  }
  if (!response.ok || payload.outcome === 'error') throw new ApiError(payload, response.status);
  return payload;
}

const KIND = { ok: 'Done', WARNING: 'Warning', RETRYABLE: 'Try again', REJECTED: 'Not saved', CRITICAL: 'Critical' };

export function notify(kind, message, detail) {
  const box = el('div', { class: 'message ' + kind, role: kind === 'ok' ? 'status' : 'alert' },
    el('span', { class: 'kind', text: KIND[kind] || kind }), message, detail ? el('span', { class: 'detail', text: detail }) : null);
  document.getElementById('messages').append(box);
  setTimeout(() => box.remove(), kind === 'ok' ? 5000 : 12000);
}

// Show an API failure in the catalog's terms: class, message, what to do, and the reference.
export function showError(error) {
  const p = error.payload || {};
  const detail = [p.action, p.reference ? 'Reference ' + p.reference : null].filter(Boolean).join(' · ');
  notify(p.class || 'CRITICAL', p.message || String(error), detail);
}

export function showResult(payload, message) {
  notify('ok', message);
  if (payload.warning) notify('WARNING', payload.warning.message, payload.warning.action);
}

const lookupCache = new Map();
export async function lookup(name) {
  if (!name) return [];
  if (!lookupCache.has(name)) lookupCache.set(name, api('/api/indicators/' + encodeURIComponent(name)).then(r => r.values));
  return lookupCache.get(name);
}

// Decoding stored data includes retired values; only new entries are limited to active ones.
const decodeCache = new Map();
export async function lookupAll(name) {
  if (!name) return [];
  if (!decodeCache.has(name)) decodeCache.set(name, api('/api/indicators/' + encodeURIComponent(name) + '?all=1').then(r => r.values));
  return decodeCache.get(name);
}

export async function lookupLabel(name, code) {
  const values = await lookupAll(name);
  return values.find(v => v.code === code)?.description ?? code;
}

const money = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD' });
const count = new Intl.NumberFormat('en-US');
export const fmt = {
  money: v => (v === null || v === undefined || v === '') ? '' : money.format(Number(v)),
  int: v => (v === null || v === undefined || v === '') ? '' : count.format(Number(v)),
  compact: v => new Intl.NumberFormat('en-US', { notation: 'compact', maximumFractionDigits: 1 }).format(Number(v)),
  compactMoney: v => '$' + new Intl.NumberFormat('en-US', { notation: 'compact', maximumFractionDigits: 1 }).format(Number(v)),
  datetime: v => v ? String(v).replace('T', ' ').slice(0, 16) : '',
  date: v => v ? String(v).slice(0, 10) : '',
};

export function statusBadge(code, name) {
  return el('span', { class: 'status ' + code, text: name || code });
}

export function newReference(prefix) {
  return prefix + '-' + crypto.randomUUID();
}

export function pageData(key) {
  return document.getElementById('page')?.dataset[key];
}
