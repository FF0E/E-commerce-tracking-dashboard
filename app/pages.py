"""HTML pages. Each page is a thin shell; its data and its forms come from the JSON API and metadata."""
from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, url_for

from .auth import current_user, requires, sign_in, sign_out, signed_in
from .db import DatabaseError

bp = Blueprint('pages', __name__)

# Menu entries, shown only when the role is entitled to the screen or report (RoleEntitlement).
NAVIGATION = [
    ('SCREEN', 'DASHBOARD', 'Dashboard', '/dashboard'),
    ('SCREEN', 'CATALOG', 'Shop', '/catalog'),
    ('SCREEN', 'MY_ORDERS', 'My orders', '/orders'),
    ('SCREEN', 'ORDERS', 'Orders', '/orders'),
    ('SCREEN', 'PRODUCTS', 'Products', '/products'),
    ('SCREEN', 'LOW_STOCK', 'Low stock', '/products?low_stock=1'),
    ('SCREEN', 'ACCOUNTS', 'Accounts', '/accounts'),
    ('SCREEN', 'AUDIT_TRAIL', 'Audit trail', '/audit'),
    ('SCREEN', 'REJECTED_OPERATIONS', 'Rejected operations', '/rejected'),
    ('REPORT', 'WAREHOUSE', 'Reports', '/reports'),
    ('SCREEN', 'METADATA', 'Metadata', '/metadata'),
    ('SCREEN', 'CONTROL', 'Control', '/control'),
]


@bp.app_context_processor
def navigation():
    user = current_user() if request.endpoint not in ('pages.login', 'static') else None
    items = []
    if user:
        for kind, name, label, url in NAVIGATION:
            if user.can(kind, name) and url not in [i['url'] for i in items]:
                items.append({'label': label, 'url': url})
        # An exact match (such as /products?low_stock=1) wins; otherwise highlight the section the page is in.
        full = request.full_path.rstrip('?')
        exact = any(i['url'] == full for i in items)
        for i in items:
            i['active'] = i['url'] == full if exact else (i['url'] == request.path or request.path.startswith(i['url'] + '/'))
    return {'user': user, 'navigation': items}


@bp.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        # After a refused sign-in the login name stays filled in, so only the password is typed again.
        entered = (request.form.get('login') or '')[:100]
        try:
            user = sign_in(request.form.get('login'), request.form.get('password'))
        except DatabaseError as exc:
            info = current_app.extensions['meta'].error(exc.code)
            return render_template('login.html', title='Sign in', login=entered, error=info['message']), info['status']
        if user is None:
            return render_template('login.html', title='Sign in', login=entered,
                                   error='The login name or password is not correct, or the account is inactive.'), 401
        target = request.args.get('next', '')
        return redirect(target if target.startswith('/') and not target.startswith('//') else url_for('pages.home'))
    return render_template('login.html', title='Sign in')


@bp.post('/logout')
def logout():
    sign_out()
    return redirect(url_for('pages.login'))


@bp.get('/')
@signed_in
def home():
    user = current_user()
    for kind, name, _, url in NAVIGATION:
        if user.can(kind, name):
            return redirect(url)
    abort(403)


@bp.get('/dashboard')
@requires('SCREEN', 'DASHBOARD')
def dashboard():
    return render_template('dashboard.html', title='Dashboard')


@bp.get('/orders')
@requires('SCREEN', 'ORDERS', 'MY_ORDERS')
def orders():
    if current_user().is_customer:  # customers have no dashboard, so their text does not mention its links
        return render_template('grid_page.html', title='My orders', grid='orders',
                               intro='Your orders, newest first. Select an order number to see its details and status history.')
    return render_template('grid_page.html', title='Orders', grid='orders',
                           intro='Rows load one page at a time as you scroll. Filters come from the URL, so dashboard links open the grid already narrowed.')


@bp.get('/orders/<int:order_id>')
@requires('SCREEN', 'ORDER_DETAIL')
def order(order_id):
    return render_template('order.html', title='Order %d' % order_id, order_id=order_id)


@bp.get('/catalog')
@requires('SCREEN', 'CATALOG')
def catalog():
    return render_template('catalog.html', title='Shop')


@bp.get('/products')
@requires('SCREEN', 'PRODUCTS', 'LOW_STOCK')
def products():
    # The Low stock menu entry opens this page filtered; its heading matches the menu entry.
    return render_template('products.html', title='Low stock' if request.args.get('low_stock') == '1' else 'Products')


@bp.get('/accounts')
@requires('SCREEN', 'ACCOUNTS')
def accounts():
    return render_template('accounts.html', title='Accounts')


@bp.get('/audit')
@requires('SCREEN', 'AUDIT_TRAIL')
def audit():
    return render_template('audit.html', title='Audit trail')


@bp.get('/rejected')
@requires('SCREEN', 'REJECTED_OPERATIONS')
def rejected():
    return render_template('grid_page.html', title='Rejected operations', grid='rejected',
                           intro='Every rejected or failed operation, written after its rollback so the attempt is never lost.')


@bp.get('/metadata')
@requires('SCREEN', 'METADATA')
def metadata():
    return render_template('metadata.html', title='Metadata')


@bp.get('/reports')
@requires('REPORT', 'WAREHOUSE', 'MONTHLY_SALES')
def reports():
    return render_template('reports.html', title='Reports')
