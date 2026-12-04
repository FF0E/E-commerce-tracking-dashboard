// Forms generated from FormField metadata. Nothing here knows which form it is drawing: labels,
// input types, required markers, limits, combo-box sources, cascades and conditional fields all come
// from the database, and the server validates the submission against the same rows.
import { ApiError, api, el, lookup, lookupLabel } from './common.js';

const PLACEHOLDER = /\{([a-z][a-z0-9_]*)\}/g;

export async function metaForm(container, code, { values = {}, submitLabel = 'Save', onSubmit, onCancel, before } = {}) {
  const { fields } = await api('/api/forms/' + encodeURIComponent(code));
  const form = el('form', { class: 'meta', novalidate: true });
  const controls = {};
  const rows = {};

  async function fillOptions(field) {
    const select = controls[field.name];
    const domain = field.lookup.replace(PLACEHOLDER, (_, other) => controls[other]?.value || values[other] || '');
    const keep = select.value || values[field.name] || '';
    const options = await lookup(domain);
    // A list that depends on another field (a country's states) need not exist for every choice of it;
    // without one the field is optional, as the server and the database treat it.
    const required = field.required && (options.length > 0 || !field.lookup.includes('{'));
    rows[field.name].querySelector('.req')?.toggleAttribute('hidden', !required);
    select.replaceChildren(el('option', { value: '', text: required ? 'Choose…' : '(none)' }));
    for (const v of options) select.append(el('option', { value: v.code, text: v.description }));
    select.value = keep;
  }

  function applyConditions() {
    for (const field of fields) {
      if (!field.show_when) continue;
      const other = controls[field.show_when.field];
      const otherValue = other ? other.value : values[field.show_when.field];
      rows[field.name].hidden = otherValue !== field.show_when.value;
    }
  }

  if (before) form.append(before);
  for (const field of fields) {
    let control;
    if (field.read_only) {
      control = el('div', { class: 'readonly', text: '' });
      const raw = values[field.name] ?? '';
      control.textContent = field.lookup ? await lookupLabel(field.lookup.replace(PLACEHOLDER, (_, o) => values[o] || ''), String(raw)) : raw;
    } else if (field.type === 'SELECT') {
      control = el('select', { name: field.name, required: field.required });
    } else if (field.type === 'TEXTAREA') {
      control = el('textarea', { name: field.name, maxlength: field.max_length, required: field.required });
    } else {
      const type = { INTEGER: 'number', EMAIL: 'email', PASSWORD: 'password' }[field.type] || 'text';
      control = el('input', {
        name: field.name, type, required: field.required, maxlength: field.max_length,
        step: field.type === 'INTEGER' ? '1' : null, min: field.type === 'INTEGER' ? field.min : null,
        max: field.type === 'INTEGER' ? field.max : null, inputmode: field.type === 'MONEY' ? 'decimal' : null,
        autocomplete: field.type === 'PASSWORD' ? 'new-password' : 'off',
      });
    }
    if (!field.read_only && values[field.name] !== undefined && values[field.name] !== null && field.type !== 'SELECT') {
      control.value = values[field.name];
    }
    controls[field.name] = field.read_only ? null : control;
    const error = el('span', { class: 'field-error', 'data-field': field.name });
    rows[field.name] = el('label', {}, el('span', {}, field.label, field.required && !field.read_only ? el('span', { class: 'req', text: ' *' }) : ''),
      control, field.help ? el('span', { class: 'help', text: field.help }) : null, error);
    form.append(rows[field.name]);
  }
  for (const field of fields) {
    if (field.type === 'SELECT' && !field.read_only) await fillOptions(field);
  }
  // Cascades: a combo whose list depends on another field reloads when that field changes.
  for (const field of fields) {
    if (field.type !== 'SELECT' || field.read_only) continue;
    for (const [, other] of field.lookup.matchAll(PLACEHOLDER)) {
      controls[other]?.addEventListener('change', () => fillOptions(field));
    }
  }
  for (const control of Object.values(controls)) control?.addEventListener('change', applyConditions);
  applyConditions();

  const formError = el('div', { class: 'inline-error' });
  const submit = el('button', { type: 'submit', class: 'primary', text: submitLabel });
  form.append(formError, el('div', { class: 'actions' }, submit, onCancel ? el('button', { type: 'button', text: 'Cancel', onclick: onCancel }) : null));
  form.addEventListener('submit', async event => {
    event.preventDefault();
    form.querySelectorAll('.field-error').forEach(e => { e.textContent = ''; });
    formError.textContent = '';
    const data = {};
    for (const field of fields) {
      if (field.read_only || rows[field.name].hidden) continue;
      data[field.name] = controls[field.name].value;
    }
    submit.disabled = true;
    try {
      await onSubmit(data);
    } catch (error) {
      if (error instanceof ApiError && error.payload.fields) {
        for (const [name, message] of Object.entries(error.payload.fields)) {
          const target = form.querySelector(`.field-error[data-field="${CSS.escape(name)}"]`);
          if (target) target.textContent = message; else formError.textContent = message;
        }
      }
      if (error instanceof ApiError) {
        formError.textContent = formError.textContent || error.payload.message + (error.payload.action ? ' ' + error.payload.action : '');
      } else {
        formError.textContent = String(error);
      }
    } finally {
      submit.disabled = false;
    }
  });
  container.replaceChildren(form);
  return form;
}

// Open a metadata form in a modal dialog.
export async function formDialog(title, code, options) {
  const dialog = el('dialog', { 'aria-label': title }, el('h2', { text: title }));
  const holder = el('div');
  dialog.append(holder);
  document.body.append(dialog);
  // Cancel, Escape and a successful save all close the dialog, which puts the focus back on the button that
  // opened it; only then is it removed (removing it while open would leave the focus nowhere).
  const close = () => dialog.close();
  dialog.addEventListener('close', () => dialog.remove());
  await metaForm(holder, code, { ...options, onCancel: close, onSubmit: async data => { await options.onSubmit(data); close(); } });
  dialog.showModal();
}
