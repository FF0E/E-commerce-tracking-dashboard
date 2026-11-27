// Accounts. The create form shows "Customer name" only for the CUSTOMER role (ShowWhen metadata),
// and the edit form shows the role read-only because roles never change after creation.
import { api, el, lookupLabel, showError, showResult } from './common.js';
import { PagedGrid } from './grid.js';
import { formDialog } from './forms.js';

const detail = document.getElementById('detail');
let grid;

async function show(accountId) {
  try {
    const d = await api('/api/accounts/' + accountId);
    const a = d.account;
    const pairs = [['Login', a.LoginName], ['Display name', a.DisplayName], ['Contact e-mail', a.ContactEmail],
      ['Role', await lookupLabel('ROLE', a.RoleCode)], ['Customer name', a.CustomerName || '—'], ['Status', a.IsActive ? 'Active' : 'Inactive']];
    const buttons = el('div', { class: 'actions' });
    if (d.can_edit) buttons.append(el('button', { type: 'button', class: 'primary', text: 'Edit account', onclick: () => formDialog('Edit ' + a.LoginName, 'ACCOUNT_EDIT', {
      values: { role: a.RoleCode, display_name: a.DisplayName, contact_email: a.ContactEmail, customer_name: a.CustomerName, is_active: String(a.IsActive) },
      onSubmit: async data => { const r = await api('/api/accounts/' + accountId, { method: 'POST', body: data }); showResult(r, 'Account saved.'); show(accountId); grid.reload(false); },
    }).catch(showError) }));
    buttons.append(el('a', { class: 'button', href: '/audit?entity=Account&record_id=' + a.AccountID, text: 'History' }));
    detail.replaceChildren(el('h2', { text: a.DisplayName }), el('dl', { class: 'facts' }, pairs.flatMap(([k, v]) => [el('dt', { text: k }), el('dd', { text: v })])), buttons);
    detail.scrollIntoView({ block: 'nearest', behavior: 'smooth' });  // matters when the panel sits under the grid
  } catch (error) { showError(error); }
}

async function init() {
  const me = await api('/api/me');
  if (me.entitlements.includes('PROCEDURE:sp_create_account')) {
    const button = document.getElementById('new-account');
    button.hidden = false;
    button.addEventListener('click', () => formDialog('New account', 'ACCOUNT_CREATE', {
      submitLabel: 'Create account',
      onSubmit: async data => { const r = await api('/api/accounts', { method: 'POST', body: data }); showResult(r, `Account ${data.login_name} created.`); grid.reload(false); show(r.result.AccountID); },
    }).catch(showError));
  }
  grid = new PagedGrid(document.getElementById('grid'), 'accounts', { onRowClick: row => show(row.account_id) });
  await grid.init();
}

init().catch(showError);
